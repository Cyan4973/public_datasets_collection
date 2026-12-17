#!/usr/bin/env python3
"""Pure-stdlib BGZF / BAM window parser for encode_rnaseq_star_bam_template_length_i32.

A "window" is a byte range of a coordinate-sorted BAM.  Window 0 starts at
byte 0 (BGZF block 0, BAM header, first record).  Later windows start at an
arbitrary byte offset, so the parser
  1. locates the first BGZF block header that chains to further valid block
     headers and whose payload inflates with matching CRC32 / ISIZE,
  2. inflates every complete BGZF block of the window (the trailing partial
     block is dropped),
  3. finds the first BAM record boundary in the inflated stream: the first
     offset at which SYNC_CHAIN consecutive records pass strict structural
     checks (sizes, reference ids and positions inside the header's @SQ
     lengths, printable NUL-terminated read name, BAI bin == reg2bin of the
     CIGAR span, coordinate order),
  4. walks every complete record from there, checking each one strictly
     (a failure after sync is fatal), and drops the trailing partial record.

Sub-commands (used by download.sh / build.sh / verify.sh):
  selftest                         synthetic BGZF/BAM round trip
  header PATH                      parse a window-0 file, print JSON header facts
  check-window PATH HEADER_JSON K  validate one window file, print JSON stats
"""
from __future__ import annotations

import json
import struct
import sys
import zlib

BGZF_MAGIC = b"\x1f\x8b\x08\x04"
SYNC_CHAIN = 64
FIXED = struct.Struct("<iiBBHHHiiii")  # refID pos l_read_name mapq bin n_cigar flag l_seq next_refID next_pos tlen
REF_CONSUMING = (1, 0, 1, 1, 0, 0, 0, 1, 1)  # M I D N S H P = X -> consumes reference


class BamError(ValueError):
    pass


# ----------------------------------------------------------------- BGZF --
def bgzf_block_size(buf: bytes, off: int) -> int:
    """Return total block size (BSIZE+1) if a BGZF header starts at off, else 0."""
    if off + 18 > len(buf) or buf[off:off + 4] != BGZF_MAGIC:
        return 0
    xlen = struct.unpack_from("<H", buf, off + 10)[0]
    if off + 12 + xlen > len(buf):
        return 0
    p = off + 12
    end = p + xlen
    bsize = 0
    while p + 4 <= end:
        si1, si2, slen = buf[p], buf[p + 1], struct.unpack_from("<H", buf, p + 2)[0]
        if si1 == 66 and si2 == 67 and slen == 2 and p + 6 <= end:
            bsize = struct.unpack_from("<H", buf, p + 4)[0] + 1
        p += 4 + slen
    if p != end or bsize < 12 + xlen + 8:
        return 0
    return bsize


def bgzf_inflate_block(buf: bytes, off: int, bsize: int) -> bytes:
    xlen = struct.unpack_from("<H", buf, off + 10)[0]
    cdata = buf[off + 12 + xlen: off + bsize - 8]
    crc, isize = struct.unpack_from("<II", buf, off + bsize - 8)
    d = zlib.decompressobj(-15)
    out = d.decompress(cdata)
    out += d.flush()
    if not d.eof or d.unused_data:
        raise BamError(f"bgzf block at {off}: deflate stream not exactly consumed")
    if len(out) != isize or (zlib.crc32(out) & 0xFFFFFFFF) != crc:
        raise BamError(f"bgzf block at {off}: isize/crc mismatch")
    return out


def bgzf_find_block(buf: bytes, start: int = 0, chain: int = 3) -> int:
    """First offset >= start where a BGZF block starts, chains to `chain`
    further valid headers (or the buffer end) and inflates with a good CRC."""
    i = buf.find(BGZF_MAGIC, start)
    while i >= 0:
        ok = True
        p = i
        for _ in range(chain + 1):
            bs = bgzf_block_size(buf, p)
            if bs == 0:
                ok = p >= len(buf) - 18 and p != i  # ran into the buffer end
                break
            p += bs
            if p > len(buf):
                ok = p != i + bs  # first block itself must be complete
                break
        if ok:
            try:
                bgzf_inflate_block(buf, i, bgzf_block_size(buf, i))
                return i
            except (BamError, zlib.error):
                pass
        i = buf.find(BGZF_MAGIC, i + 1)
    raise BamError("no valid BGZF block start found")


def bgzf_inflate_window(buf: bytes, start: int) -> tuple[bytes, int, int, bool]:
    """Inflate every complete block from start. Returns (data, n_blocks,
    end_offset, saw_eof_block)."""
    parts = []
    off = start
    n = 0
    eof = False
    while off < len(buf):
        bs = bgzf_block_size(buf, off)
        if bs == 0:
            if len(buf) - off >= 18 + 65536:
                raise BamError(f"broken BGZF chain at {off}")
            break  # partial trailing header
        if off + bs > len(buf):
            break  # partial trailing block
        out = bgzf_inflate_block(buf, off, bs)
        if not out:
            eof = True
        parts.append(out)
        off += bs
        n += 1
    return b"".join(parts), n, off, eof


# ------------------------------------------------------------------ BAM --
def parse_header(data: bytes) -> dict:
    if data[:4] != b"BAM\x01":
        raise BamError("missing BAM\\1 magic")
    l_text = struct.unpack_from("<i", data, 4)[0]
    if l_text < 0 or 8 + l_text + 4 > len(data):
        raise BamError("header text truncated")
    text = data[8:8 + l_text].split(b"\x00", 1)[0].decode("ascii", "replace")
    p = 8 + l_text
    n_ref = struct.unpack_from("<i", data, p)[0]
    p += 4
    if not 0 < n_ref < 100000:
        raise BamError(f"implausible n_ref {n_ref}")
    names, lens = [], []
    for _ in range(n_ref):
        if p + 4 > len(data):
            raise BamError("reference list truncated")
        l_name = struct.unpack_from("<i", data, p)[0]
        if p + 8 + l_name > len(data) or l_name < 1:
            raise BamError("reference list truncated")
        names.append(data[p + 4:p + 4 + l_name - 1].decode("ascii"))
        lens.append(struct.unpack_from("<i", data, p + 4 + l_name)[0])
        p += 8 + l_name
    hd = [ln for ln in text.splitlines() if ln.startswith("@HD")]
    pg = [ln for ln in text.splitlines() if ln.startswith("@PG")]
    return {"text": text, "names": names, "lens": lens, "first_record": p,
            "hd": hd, "pg": pg}


def reg2bin(beg: int, end: int) -> int:
    end -= 1
    if beg >> 14 == end >> 14:
        return ((1 << 15) - 1) // 7 + (beg >> 14)
    if beg >> 17 == end >> 17:
        return ((1 << 12) - 1) // 7 + (beg >> 17)
    if beg >> 20 == end >> 20:
        return ((1 << 9) - 1) // 7 + (beg >> 20)
    if beg >> 23 == end >> 23:
        return ((1 << 6) - 1) // 7 + (beg >> 23)
    if beg >> 26 == end >> 26:
        return ((1 << 3) - 1) // 7 + (beg >> 26)
    return 0


def check_record(data: bytes, off: int, lens: list[int]):
    """Strictly decode the record at off. Returns (next_off, fields) or None
    if the record is incomplete; raises BamError if it is malformed."""
    if off + 4 > len(data):
        return None
    bsz = struct.unpack_from("<i", data, off)[0]
    if bsz < 32 or bsz > 1 << 20:
        raise BamError("bad block_size")
    if off + 4 + bsz > len(data):
        return None
    ref, pos, lrn, mapq, bin_, ncig, flag, lseq, nref, npos, tlen = FIXED.unpack_from(data, off + 4)
    nrefs = len(lens)
    if not -1 <= ref < nrefs or not -1 <= nref < nrefs:
        raise BamError("bad refID")
    if ref >= 0 and not 0 <= pos < lens[ref]:
        raise BamError("pos outside reference")
    if ref < 0 and pos != -1:
        raise BamError("unplaced record with pos")
    if nref >= 0 and not -1 <= npos < lens[nref]:
        raise BamError("next_pos outside reference")
    if lrn < 2 or lseq < 0 or lseq > 100000:
        raise BamError("bad name/seq length")
    var = lrn + 4 * ncig + (lseq + 1) // 2 + lseq
    if 32 + var > bsz:
        raise BamError("variable part exceeds block_size")
    q = off + 36
    name = data[q:q + lrn]
    if name[-1] != 0 or any(c < 33 or c > 126 for c in name[:-1]):
        raise BamError("bad read name")
    q += lrn
    rlen = 0
    for k in range(ncig):
        c = struct.unpack_from("<I", data, q + 4 * k)[0]
        op = c & 15
        if op > 8:
            raise BamError("bad cigar op")
        if REF_CONSUMING[op]:
            rlen += c >> 4
    if ref >= 0:
        end = pos + (rlen if (not flag & 4 and rlen > 0) else 1)
        if bin_ != reg2bin(pos, end):
            raise BamError("bin mismatch")
    return off + 4 + bsz, (ref, pos, flag, tlen, mapq)


def sync_records(data: bytes, start: int, lens: list[int], chain: int = SYNC_CHAIN) -> int:
    """First offset >= start where `chain` consecutive coordinate-ordered
    records decode strictly."""
    limit = len(data) - 36
    for i in range(start, limit):
        bsz = struct.unpack_from("<i", data, i)[0]
        if bsz < 32 or bsz > 4096 or i + 4 + bsz > len(data):
            continue
        p = i
        last = None
        ok = True
        for _ in range(chain):
            try:
                r = check_record(data, p, lens)
            except BamError:
                ok = False
                break
            if r is None:
                ok = False
                break
            p, f = r
            key = (f[0] if f[0] >= 0 else 1 << 30, f[1])
            if last is not None and key < last:
                ok = False
                break
            last = key
        if ok:
            return i
    raise BamError("no BAM record sync point found")


def keep_record(flag: int) -> bool:
    """Record policy: paired, mapped, mate mapped. Secondary (0x100),
    QC-fail and duplicate records are kept in native file order."""
    return bool(flag & 1) and not flag & 4 and not flag & 8


def window_tlens(buf: bytes, lens: list[int], is_first: bool, header_first_record: int = 0):
    """Decode one window. Returns (array('i') of kept TLEN, stats dict)."""
    from array import array
    blk = 0 if is_first else bgzf_find_block(buf, 0)
    if is_first and bgzf_block_size(buf, 0) == 0:
        raise BamError("window 0 does not start with a BGZF block")
    data, nblk, end_off, eof = bgzf_inflate_window(buf, blk)
    if is_first:
        start = header_first_record
        if data[:4] != b"BAM\x01":
            raise BamError("window 0 lacks BAM magic")
    else:
        start = sync_records(data, 0, lens)
    out = array("i")
    st = {"bgzf_skip": blk, "bgzf_blocks": nblk, "bgzf_end": end_off, "eof_block": eof,
          "inflated": len(data), "sync_offset": start, "records": 0, "kept": 0,
          "secondary_kept": 0, "zero_kept": 0, "unplaced": 0, "first_ref": None,
          "first_pos": None, "last_ref": None, "last_pos": None}
    p = start
    last = None
    while True:
        r = check_record(data, p, lens)
        if r is None:
            break
        p, (ref, pos, flag, tlen, _mapq) = r
        key = (ref if ref >= 0 else 1 << 30, pos)
        if last is not None and key < last:
            raise BamError(f"coordinate order violated at inflated offset {p}")
        last = key
        st["records"] += 1
        if st["first_ref"] is None:
            st["first_ref"], st["first_pos"] = ref, pos
        st["last_ref"], st["last_pos"] = ref, pos
        if ref < 0:
            st["unplaced"] += 1
        if keep_record(flag):
            out.append(tlen)
            st["kept"] += 1
            if flag & 0x100:
                st["secondary_kept"] += 1
            if tlen == 0:
                st["zero_kept"] += 1
    st["tail_unparsed"] = len(data) - p
    return out, st


# ------------------------------------------------- genomic-locus search --
INF_KEY = (1 << 30, 0)


def record_key(ref: int, pos: int) -> tuple[int, int]:
    return (ref, pos) if ref >= 0 else INF_KEY


def probe_key(buf: bytes, lens: list[int]) -> tuple[int, int]:
    """(ref, pos) sort key of the first record that starts inside the probe."""
    blk = bgzf_find_block(buf, 0)
    data, nblk, _end, _eof = bgzf_inflate_window(buf, blk)
    if nblk == 0 or not data:
        return INF_KEY  # only the EOF marker: past every record
    start = sync_records(data, 0, lens, chain=16)
    r = check_record(data, start, lens)
    return record_key(r[1][0], r[1][1])


def parse_target(t: str, names: list[str]) -> tuple[int, int]:
    chrom, pos = t.split(":")
    return names.index(chrom), int(pos.replace(",", ""))


def bisect_step(keys: dict[int, tuple[int, int]], target: tuple[int, int],
                file_size: int, stop_gap: int) -> tuple[str, int]:
    """keys: probe byte offset -> first-record key. Offset 0 is implicitly
    below every target. Returns ("probe", offset) or ("window", lo)."""
    lo = 0
    for off, k in keys.items():
        if k < target and off > lo:
            lo = off
    hi = file_size
    for off, k in keys.items():
        if k >= target and lo < off < hi:
            hi = off
    if hi - lo <= stop_gap:
        return "window", lo
    return "probe", (lo + hi) // 2


def target_tlens(buf: bytes, lens: list[int], target: tuple[int, int], at_zero: bool,
                 first_record: int = 0):
    """Decode one locus window: kept TLEN of every complete record whose key
    is >= target, in file order, up to the end of the fetched range."""
    from array import array
    if at_zero:
        if bgzf_block_size(buf, 0) == 0:
            raise BamError("window at offset 0 does not start with a BGZF block")
        blk = 0
    else:
        blk = bgzf_find_block(buf, 0)
    data, nblk, end_off, eof = bgzf_inflate_window(buf, blk)
    if at_zero:
        if data[:4] != b"BAM\x01":
            raise BamError("offset-0 window lacks BAM magic")
        start = first_record
    else:
        start = sync_records(data, 0, lens)
    out = array("i")
    st = {"bgzf_skip": blk, "bgzf_blocks": nblk, "bgzf_end": end_off, "eof_block": eof,
          "inflated": len(data), "sync_offset": start, "records_seen": 0, "records_before_target": 0,
          "records": 0, "kept": 0, "secondary_kept": 0, "zero_kept": 0, "abs_gt_32767": 0,
          "unplaced": 0, "first_key": None, "last_key": None}
    p = start
    last = None
    while True:
        r = check_record(data, p, lens)
        if r is None:
            break
        p, (ref, pos, flag, tlen, _mapq) = r
        key = record_key(ref, pos)
        if last is not None and key < last:
            raise BamError(f"coordinate order violated at inflated offset {p}")
        last = key
        st["records_seen"] += 1
        if key < target:
            st["records_before_target"] += 1
            continue
        st["records"] += 1
        if st["first_key"] is None:
            st["first_key"] = list(key)
        st["last_key"] = list(key)
        if ref < 0:
            st["unplaced"] += 1
        if keep_record(flag):
            out.append(tlen)
            st["kept"] += 1
            if flag & 0x100:
                st["secondary_kept"] += 1
            if tlen == 0:
                st["zero_kept"] += 1
            if abs(tlen) > 32767:
                st["abs_gt_32767"] += 1
    st["tail_unparsed"] = len(data) - p
    if st["records_before_target"] == st["records_seen"] and not eof:
        raise BamError("window ends before the target locus (search bracket too wide)")
    if st["records_before_target"] == 0 and not at_zero:
        raise BamError("window starts after the target locus (bracket lo not below target)")
    return out, st


# ------------------------------------------------------------- selftest --
def _bgzf_compress(payload: bytes, chunk: int) -> bytes:
    out = bytearray()
    for i in range(0, len(payload), chunk):
        piece = payload[i:i + chunk]
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = c.compress(piece) + c.flush()
        bsize = 12 + 6 + len(cdata) + 8
        out += BGZF_MAGIC + b"\x00\x00\x00\x00\x00\xff" + struct.pack("<H", 6)
        out += b"BC" + struct.pack("<HH", 2, bsize - 1) + cdata
        out += struct.pack("<II", zlib.crc32(piece) & 0xFFFFFFFF, len(piece))
    out += BGZF_MAGIC + b"\x00\x00\x00\x00\x00\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, 27) + b"\x03\x00" + struct.pack("<II", 0, 0)
    return bytes(out)


def _record(ref, pos, flag, tlen, name, cigar, lseq, nref, npos):
    rlen = sum(n for n, op in cigar if REF_CONSUMING[op])
    end = pos + (rlen if (not flag & 4 and rlen > 0) else 1)
    bin_ = reg2bin(pos, end) if ref >= 0 else 4680
    nm = name.encode() + b"\x00"
    body = FIXED.pack(ref, pos, len(nm), 255, bin_, len(cigar), flag, lseq, nref, npos, tlen)
    body += nm + b"".join(struct.pack("<I", (n << 4) | op) for n, op in cigar)
    body += b"\x11" * ((lseq + 1) // 2) + b"\x1e" * lseq + b"NHC\x01"
    return struct.pack("<i", len(body)) + body


def selftest() -> None:
    import random
    rng = random.Random(7)
    lens = [2_000_000, 500_000]
    text = b"@HD\tVN:1.4\tSO:coordinate\n@SQ\tSN:c1\tLN:2000000\n@SQ\tSN:c2\tLN:500000\n@PG\tID:STAR\tPN:STAR\tVN:STAR_2.5.1b\n"
    hdr = b"BAM\x01" + struct.pack("<i", len(text)) + text + struct.pack("<i", 2)
    for nm, ln in (("c1", lens[0]), ("c2", lens[1])):
        hdr += struct.pack("<i", len(nm) + 1) + nm.encode() + b"\x00" + struct.pack("<i", ln)
    recs, expect = [], []
    for ref in (0, 1):
        pos = 0
        while True:
            pos += rng.randint(0, 40)
            if pos >= lens[ref] - 300_000:
                break
            flag = rng.choice([99, 147, 83, 163, 355, 403, 73, 137, 0, 16])
            gap = rng.choice([0, 0, 0, 1200, 250_000])
            cig = [(50, 0), (gap, 3), (51, 0)] if gap else [(101, 0)]
            tlen = rng.choice([1, -1]) * rng.randint(100, 300_000) if flag & 1 and not flag & 8 else 0
            recs.append(_record(ref, pos, flag, tlen, f"r{len(recs)}:{rng.randint(1, 99999)}", cig, 101, ref, pos + 50))
            if keep_record(flag):
                expect.append(tlen)
    for _ in range(50):  # unmapped pairs at the end
        recs.append(_record(-1, -1, 77, 0, f"u{len(recs)}", [], 101, -1, -1))
    payload = hdr + b"".join(recs)
    bam = _bgzf_compress(payload, 65280 - 17)
    h = parse_header(bgzf_inflate_window(bam, 0)[0])
    assert h["names"] == ["c1", "c2"] and h["lens"] == lens and h["pg"]
    full, st = window_tlens(bam, h["lens"], True, h["first_record"])
    assert list(full) == expect and st["eof_block"] and st["tail_unparsed"] == 0, st
    # truncated prefix: trailing partial block and record dropped, values are a prefix
    pre, st = window_tlens(bam[:len(bam) // 3], h["lens"], True, h["first_record"])
    assert 0 < len(pre) < len(expect) and list(pre) == expect[:len(pre)]
    # arbitrary-offset windows: must resync onto a true record and reproduce a contiguous run
    exp_str = ",".join(map(str, expect))
    for frac in (0.11, 0.37, 0.5, 0.73):
        a = int(len(bam) * frac)
        w, st = window_tlens(bam[a:a + len(bam) // 5], h["lens"], False)
        assert len(w) > 1000, st
        s = ",".join(map(str, w))
        assert ("," + s + ",") in ("," + exp_str + ","), f"window at {frac} not a contiguous run"
    # corruption is detected
    bad = bytearray(bam)
    bad[200] ^= 0xFF
    try:
        window_tlens(bytes(bad), h["lens"], True, h["first_record"])
        raise AssertionError("corruption not detected")
    except (BamError, zlib.error):
        pass
    print(f"selftest ok records={len(recs)} kept={len(expect)} blocks~{len(bam) // 65000}")


# ----------------------------------------------------------------- main --
def main(argv: list[str]) -> None:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "selftest":
        selftest()
    elif cmd == "header":
        buf = open(argv[2], "rb").read()
        data = bgzf_inflate_window(buf, 0)[0]
        h = parse_header(data)
        h.pop("text")
        print(json.dumps(h))
    elif cmd == "check-window":
        buf = open(argv[2], "rb").read()
        h = json.load(open(argv[3]))
        k = int(argv[4])
        vals, st = window_tlens(buf, h["lens"], k == 0, h["first_record"])
        print(json.dumps(st))
    elif cmd == "probe-key":
        buf = open(argv[2], "rb").read()
        h = json.load(open(argv[3]))
        k = probe_key(buf, h["lens"])
        print(f"{k[0]} {k[1]}")
    elif cmd == "bisect-step":
        # bisect-step HEADER_JSON KEYS_TSV TARGET FILE_SIZE STOP_GAP
        h = json.load(open(argv[2]))
        keys = {}
        with open(argv[3]) as fh:
            for ln in fh:
                if ln.strip():
                    o, r, p = ln.split()
                    keys[int(o)] = (int(r), int(p))
        tgt = parse_target(argv[4], h["names"])
        kind, off = bisect_step(keys, tgt, int(argv[5]), int(argv[6]))
        print(f"{kind} {off}")
    elif cmd == "check-target":
        # check-target WINDOW HEADER_JSON TARGET OFFSET
        buf = open(argv[2], "rb").read()
        h = json.load(open(argv[3]))
        tgt = parse_target(argv[4], h["names"])
        vals, st = target_tlens(buf, h["lens"], tgt, int(argv[5]) == 0, h["first_record"])
        if st["kept"] < 1000:
            raise BamError(f"only {st['kept']} kept records at {argv[4]}")
        print(json.dumps(st))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv)
    except BamError as exc:
        raise SystemExit(f"BAM error: {exc}")
