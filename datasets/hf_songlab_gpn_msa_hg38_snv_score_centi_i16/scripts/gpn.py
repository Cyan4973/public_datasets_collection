"""Pure-stdlib helpers for the GPN-MSA hg38 score recipe.

- parse_tbi / query_voffsets: tabix (.tbi) index reader and region query
  (UCSC binning scheme + 16 kb linear index, 64-bit virtual offsets).
- byte_span: compressed byte range [start, end) to fetch for one region.
- iter_bgzf_blocks: walk BGZF members (gzip + 'BC' extra field), CRC32 and
  ISIZE checked; a trailing incomplete member is reported, not decoded.
- extract_gene: decode one fetched range from the record start given by the
  region's first virtual offset and return the exact integer centi-unit
  scores of every row with chrom == gene chrom and start <= pos <= end.

Run `python3 gpn.py selftest` for the synthetic self-test.
"""
from __future__ import annotations

import gzip
import re
import struct
import sys
import zlib

TBI_MAGIC = b"TBI\x01"
PSEUDO_BIN = 37450
MAX_BGZF_BLOCK = 65536
TAIL_MARGIN = 2 * MAX_BGZF_BLOCK  # two whole BGZF blocks past the last chunk
EXPECTED_NAMES = [str(i) for i in range(1, 23)] + ["X", "Y"]
INT16_MIN, INT16_MAX = -32768, 32767

# chrom, pos, ref, alt, score with exactly two decimals.
ROW_RE = re.compile(rb"([0-9XY]{1,2})\t([0-9]+)\t([ACGT])\t([ACGT])\t(-?)([0-9]+)\.([0-9]{2})")
ALT_ORDER = {b"A": 0, b"C": 1, b"G": 2, b"T": 3}


class RecipeError(Exception):
    pass


# --------------------------------------------------------------------- TBI
def parse_tbi(path: str) -> dict:
    """Return {'names': [...], 'refs': {name: (bins, linear)}}."""
    with gzip.open(path, "rb") as fh:
        d = fh.read()
    if d[:4] != TBI_MAGIC:
        raise RecipeError("not a tabix index (bad magic)")
    n_ref, fmt, col_seq, col_beg, col_end, meta, skip, l_nm = struct.unpack_from("<8i", d, 4)
    if (fmt, col_seq, col_beg, col_end) != (0, 1, 2, 2):
        raise RecipeError(f"unexpected tabix columns fmt={fmt} seq={col_seq} beg={col_beg} end={col_end}")
    names = [x.decode("ascii") for x in d[36:36 + l_nm].split(b"\0")[:-1]]
    if len(names) != n_ref:
        raise RecipeError("tabix name count mismatch")
    p = 36 + l_nm
    refs = {}
    for name in names:
        (n_bin,) = struct.unpack_from("<i", d, p)
        p += 4
        bins = {}
        for _ in range(n_bin):
            b, n_chunk = struct.unpack_from("<Ii", d, p)
            p += 8
            chunks = [struct.unpack_from("<QQ", d, p + 16 * k) for k in range(n_chunk)]
            p += 16 * n_chunk
            if b != PSEUDO_BIN:
                bins[b] = chunks
        (n_intv,) = struct.unpack_from("<i", d, p)
        p += 4
        linear = list(struct.unpack_from(f"<{n_intv}Q", d, p))
        p += 8 * n_intv
        refs[name] = (bins, linear)
    if len(d) - p not in (0, 8):
        raise RecipeError(f"trailing bytes in tabix index: {len(d) - p}")
    return {"names": names, "refs": refs}


def reg2bins(beg: int, end: int) -> list[int]:
    """Bins overlapping the 0-based half-open interval [beg, end)."""
    end -= 1
    out = [0]
    for shift, offset in ((26, 1), (23, 9), (20, 73), (17, 585), (14, 4681)):
        out.extend(range(offset + (beg >> shift), offset + (end >> shift) + 1))
    return out


def query_voffsets(tbi: dict, chrom: str, start1: int, end1: int) -> tuple[int, int, int]:
    """Virtual-offset span covering every record with start1 <= pos <= end1 (1-based).

    Returns (min_beg_voffset, max_end_voffset, n_chunks)."""
    bins, linear = tbi["refs"][chrom]
    beg0, end0 = start1 - 1, end1
    w = beg0 >> 14
    min_off = linear[w] if w < len(linear) else (linear[-1] if linear else 0)
    lo = hi = None
    n = 0
    for b in reg2bins(beg0, end0):
        for cb, ce in bins.get(b, ()):
            if ce <= min_off:
                continue
            n += 1
            cb = max(cb, min_off)
            lo = cb if lo is None else min(lo, cb)
            hi = ce if hi is None else max(hi, ce)
    if lo is None:
        raise RecipeError(f"no tabix chunks for {chrom}:{start1}-{end1}")
    return lo, hi, n


def byte_span(lo_voff: int, hi_voff: int, file_size: int) -> tuple[int, int]:
    start = lo_voff >> 16
    end = min((hi_voff >> 16) + TAIL_MARGIN, file_size)
    return start, end


# -------------------------------------------------------------------- BGZF
def iter_bgzf_blocks(buf: bytes):
    """Yield (offset, payload) for every complete BGZF member in buf.

    Stops silently at a trailing incomplete member (the margin past the
    last chunk normally ends mid-member); raises on any corrupt member."""
    p = 0
    n = len(buf)
    while p < n:
        if n - p < 18:
            return
        if buf[p:p + 4] != b"\x1f\x8b\x08\x04":
            raise RecipeError(f"bad BGZF magic at range offset {p}")
        xlen = struct.unpack_from("<H", buf, p + 10)[0]
        # locate BC subfield
        q = p + 12
        bsize = None
        while q < p + 12 + xlen:
            si1, si2, slen = buf[q], buf[q + 1], struct.unpack_from("<H", buf, q + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", buf, q + 4)[0] + 1
            q += 4 + slen
        if bsize is None:
            raise RecipeError(f"BGZF member without BC field at {p}")
        if p + bsize > n:
            return
        cdata = buf[p + 12 + xlen:p + bsize - 8]
        crc, isize = struct.unpack_from("<II", buf, p + bsize - 8)
        payload = zlib.decompress(cdata, -15)
        if len(payload) != isize or (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
            raise RecipeError(f"BGZF CRC/ISIZE mismatch at range offset {p}")
        yield p, payload
        p += bsize


# ------------------------------------------------------------------ values
def centi(sign: bytes, ip: bytes, fp: bytes) -> int:
    v = int(ip) * 100 + int(fp)
    return -v if sign else v


def extract_gene(buf: bytes, lo_voff: int, chrom: str, start1: int, end1: int) -> dict:
    """Decode a fetched range and return the gene's scores.

    buf must start at compressed offset lo_voff >> 16. Decoding begins at the
    record boundary lo_voff & 0xffff of the first member; it stops once a row
    beyond the gene (pos > end1 or another chromosome) is seen. Fails if the
    range ends before such a row (incomplete range)."""
    uoff = lo_voff & 0xFFFF
    want = chrom.encode()
    vals: list[int] = []
    positions = 0
    bad_groups = 0
    prev_pos = 0
    prev_alt = -1
    group = 0
    first_pos = last_pos = None
    pending = b""
    first = True
    done = False
    for off, payload in iter_bgzf_blocks(buf):
        if first:
            if off != 0:
                raise RecipeError("range does not start at a BGZF member")
            payload = payload[uoff:]
            first = False
        data = pending + payload
        cut = data.rfind(b"\n")
        if cut < 0:
            pending = data
            continue
        pending = data[cut + 1:]
        for line in data[:cut].split(b"\n"):
            m = ROW_RE.fullmatch(line)
            if m is None:
                raise RecipeError(f"malformed row {line[:80]!r}")
            c, pos_s, ref, alt, sign, ip, fp = m.groups()
            pos = int(pos_s)
            if c != want or pos > end1:
                done = True
                break
            if pos < start1:
                continue
            if ref == alt:
                raise RecipeError(f"ref == alt at {chrom}:{pos}")
            a = ALT_ORDER[alt]
            if pos == prev_pos:
                if a <= prev_alt:
                    raise RecipeError(f"alt order not increasing at {chrom}:{pos}")
                group += 1
            else:
                if pos < prev_pos:
                    raise RecipeError(f"positions not sorted at {chrom}:{pos}")
                if prev_pos and group != 3:
                    bad_groups += 1
                positions += 1
                group = 1
                if first_pos is None:
                    first_pos = pos
            prev_pos, prev_alt = pos, a
            last_pos = pos
            v = centi(sign, ip, fp)
            if not INT16_MIN <= v <= INT16_MAX:
                raise RecipeError(f"score {line!r} does not fit int16")
            vals.append(v)
        if done:
            break
    if not done:
        raise RecipeError(f"range ended before the end of {chrom}:{start1}-{end1} (incomplete range)")
    if prev_pos and group != 3:
        bad_groups += 1
    return {"values": vals, "positions": positions, "bad_groups": bad_groups,
            "first_pos": first_pos, "last_pos": last_pos}


# ---------------------------------------------------------------- selftest
def _bgzf_member(payload: bytes) -> bytes:
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = co.compress(payload) + co.flush()
    bsize = 12 + 6 + len(cdata) + 8
    hdr = b"\x1f\x8b\x08\x04" + b"\0\0\0\0" + b"\0\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, bsize - 1)
    return hdr + cdata + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))


def selftest() -> None:
    assert reg2bins(0, 1) == [0, 1, 9, 73, 585, 4681]
    assert centi(b"-", b"13", b"37") == -1337 and centi(b"", b"0", b"05") == 5
    assert centi(b"-", b"0", b"00") == 0
    rows = []
    bases = "ACGT"
    for pos in range(100, 140):
        ref = bases[pos % 4]
        for alt in bases:
            if alt != ref:
                rows.append(f"7\t{pos}\t{ref}\t{alt}\t{'-' if pos % 3 else ''}{pos % 10}.{pos % 100:02d}\n")
    rows.append("8\t5\tA\tC\t1.00\n")
    text = "".join(rows).encode()
    # split into 3 members, the cut falling mid-line
    cuts = [0, len(text) // 3 + 7, 2 * len(text) // 3 + 3, len(text)]
    members = [_bgzf_member(text[cuts[i]:cuts[i + 1]]) for i in range(3)]
    buf = b"".join(members) + members[0][:10]  # trailing incomplete member
    # record boundary of the first row with pos >= 110 in member 0
    off = text.index(b"7\t110\t")
    assert off < cuts[1]
    r = extract_gene(buf, off, "7", 110, 129)
    assert r["positions"] == 20 and len(r["values"]) == 60 and r["bad_groups"] == 0
    assert r["first_pos"] == 110 and r["last_pos"] == 129
    exp = []
    for pos in range(110, 130):
        v = (pos % 10) * 100 + pos % 100
        exp.extend([-v if pos % 3 else v] * 3)
    assert r["values"] == exp, (r["values"][:6], exp[:6])
    # gene reaching the last row of chrom 7: terminated by the chrom-8 row
    r = extract_gene(buf, off, "7", 110, 139)
    assert r["positions"] == 30
    # incomplete range must fail
    try:
        extract_gene(b"".join(members[:2]), off, "7", 110, 139)
        raise AssertionError("incomplete range accepted")
    except RecipeError:
        pass
    # one-decimal score must be rejected
    bad = _bgzf_member(b"7\t110\tA\tC\t1.5\n7\t200\tA\tC\t1.50\n")
    try:
        extract_gene(bad, 0, "7", 100, 150)
        raise AssertionError("1-decimal score accepted")
    except RecipeError:
        pass
    # int16 overflow must fail
    bad = _bgzf_member(b"7\t110\tA\tC\t400.00\n7\t200\tA\tC\t1.50\n")
    try:
        extract_gene(bad, 0, "7", 100, 150)
        raise AssertionError("int16 overflow accepted")
    except RecipeError:
        pass
    print("gpn.py selftest ok")


def check_range(path: str, lo_voff: int, chrom: str, start1: int, end1: int) -> None:
    with open(path, "rb") as fh:
        buf = fh.read()
    r = extract_gene(buf, lo_voff, chrom, start1, end1)
    n = len(r["values"])
    if n < 1000 or r["bad_groups"]:
        raise RecipeError(f"{chrom}:{start1}-{end1}: {n} values, {r['bad_groups']} positions without 3 alt rows")
    print(f"  range_ok {chrom}:{start1}-{end1} values={n} positions={r['positions']} "
          f"first={r['first_pos']} last={r['last_pos']}")


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a == ["selftest"]:
            selftest()
        elif a and a[0] == "check-range" and len(a) == 6:
            check_range(a[1], int(a[2]), a[3], int(a[4]), int(a[5]))
        else:
            raise SystemExit("usage: gpn.py selftest | check-range <file> <lo_voff> <chrom> <start> <end>")
    except RecipeError as e:
        raise SystemExit(f"FATAL: {e}")
