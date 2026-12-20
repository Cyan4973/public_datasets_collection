#!/usr/bin/env python3
"""Pure-stdlib helpers for the 1000G NYGC 30x FORMAT/PL (uint16) recipe.

Used by discover.py (window resolution), download.sh (payload validation)
and build.sh (decode). verify.sh deliberately re-implements the BGZF walk
and the PL extraction on its own.

Sub-commands (for download.sh):
  check-header <header_range.bgzf> <chrom>
        validate the 0..N header range: VCFv4.2, FORMAT/PL Number=G, contig,
        and the pinned 3,202-sample #CHROM column order
  check-range <range.bgzf> <chrom> <first_pos>
        validate a window range: it starts on a BGZF block, decodes, and its
        first complete record is <chrom>:<first_pos>
  self-test
        run the parser on synthetic BGZF data (no network, no files)
"""
from __future__ import annotations

import hashlib
import struct
import sys
import zlib
from array import array

N_SAMPLES = 3202
N_FIXED = 9
U16_MAX = 65535
MIN_VALUES = 1000  # records with fewer kept PL[1/1] values (< 1,000 called samples) are skipped
# sha256 of the complete '#CHROM ...' header line (no newline); byte-identical
# in all 22 autosome VCFs (probed 2026-12-20).
CHROM_LINE_SHA256 = "34fdaf91a476d05faa1a073a887b70646dd6ca4b55022439c940000b09d7eaad"
PL_HEADER = (b'##FORMAT=<ID=PL,Number=G,Type=Integer,Description="Normalized, Phred-scaled '
             b'likelihoods for genotypes as defined in the VCF specification">')
NOCALL_GT = {b"./.", b".|.", b"."}
BGZF_MAGIC = b"\x1f\x8b\x08\x04"


class PLError(Exception):
    pass


# ---------------------------------------------------------------------- BGZF
def bgzf_bsize(data: bytes, pos: int) -> int | None:
    """BSIZE of a BGZF block header at `pos`, or None if it is not one.

    A BGZF header is the gzip magic with FLG=FEXTRA (1f 8b 08 04), XLEN >= 6,
    and a 'BC' subfield (SLEN=2) holding BSIZE-1. htslib/bgzip always writes
    the BC subfield first (offset +12), which is what is checked here.
    """
    if pos + 18 > len(data) or data[pos:pos + 4] != BGZF_MAGIC:
        return None
    (xlen,) = struct.unpack_from("<H", data, pos + 10)
    if xlen < 6 or data[pos + 12:pos + 14] != b"BC":
        return None
    if struct.unpack_from("<H", data, pos + 14)[0] != 2:
        return None
    return struct.unpack_from("<H", data, pos + 16)[0] + 1


def bgzf_resync(data: bytes, start: int = 0) -> int:
    """First offset >= start holding a BGZF header whose successor is one too."""
    p = start
    while True:
        p = data.find(BGZF_MAGIC, p)
        if p < 0:
            raise PLError("no BGZF block boundary found")
        bs = bgzf_bsize(data, p)
        if bs is not None and (p + bs == len(data) or bgzf_bsize(data, p + bs) is not None):
            # confirm by inflating the candidate block
            try:
                zlib.decompress(data[p:p + bs], 31)
                return p
            except zlib.error:
                pass
        p += 1


def bgzf_complete_blocks(data: bytes) -> list[bytes]:
    """Inflate every complete BGZF block from offset 0 of `data`.

    The block cut by the end of the byte range is dropped; a malformed or
    corrupt complete block is fatal.
    """
    blocks: list[bytes] = []
    pos = 0
    n = len(data)
    while pos + 18 <= n:
        bs = bgzf_bsize(data, pos)
        if bs is None:
            raise PLError(f"no BGZF block header at range offset {pos}")
        if pos + bs > n:
            break
        member = data[pos:pos + bs]
        payload = zlib.decompress(member, 31)
        if len(payload) != struct.unpack_from("<I", member, bs - 4)[0]:
            raise PLError(f"BGZF ISIZE mismatch at {pos}")
        blocks.append(payload)
        pos += bs
    return blocks


def window_lines(data: bytes) -> list[bytes]:
    """Complete VCF lines of a range that starts on a BGZF block boundary.

    The text before the first newline (the tail of a record that began before
    the range) and the text after the last newline (a record cut by the range
    end) are always discarded, even if the block happens to start on a line.
    """
    text = b"".join(bgzf_complete_blocks(data))
    a = text.find(b"\n")
    b = text.rfind(b"\n")
    if a < 0 or b <= a:
        return []
    return text[a + 1:b].split(b"\n")


# -------------------------------------------------------------------- header
def header_text(data: bytes) -> tuple[bytes, bytes]:
    """Return (meta lines before #CHROM, #CHROM line) of a 0..N header range."""
    text = b"".join(bgzf_complete_blocks(data))
    if not text.startswith(b"##fileformat=VCFv4.2\n"):
        raise PLError("header range does not start with ##fileformat=VCFv4.2")
    k = text.find(b"\n#CHROM\t")
    if k < 0:
        raise PLError("no #CHROM line in header range")
    e = text.find(b"\n", k + 1)
    if e < 0:
        raise PLError("#CHROM line truncated in header range")
    return text[:k], text[k + 1:e]


def check_header(data: bytes, chrom: str, pinned_sha: str = CHROM_LINE_SHA256) -> dict:
    meta, line = header_text(data)
    cols = line.split(b"\t")
    if len(cols) != N_FIXED + N_SAMPLES or cols[8] != b"FORMAT":
        raise PLError(f"#CHROM has {len(cols) - N_FIXED} sample columns, expected {N_SAMPLES}")
    sha = hashlib.sha256(line).hexdigest()
    if pinned_sha and sha != pinned_sha:
        raise PLError("#CHROM sample column order differs from the pinned order")
    if PL_HEADER not in meta:
        raise PLError("FORMAT/PL definition missing or changed")
    if f"##contig=<ID={chrom},".encode() not in meta:
        raise PLError(f"contig {chrom} not declared")
    return {"samples": len(cols) - N_FIXED, "chrom_line_sha256": sha}


# -------------------------------------------------------------------- record
def parse_record(line: bytes, chrom: str):
    """Parse one VCF record.

    Returns (meta, pl_array | None, skip_reason | None, counts) where
    pl_array is array('H') of PL[1/1] (Number=G index 2) of every called
    sample in sample-column order. The full triplet is parsed and validated
    (three non-negative integers, <= 65535, normalized: min == 0); only its
    third element is emitted.
    """
    f = line.split(b"\t")
    if len(f) != N_FIXED + N_SAMPLES:
        raise PLError(f"record has {len(f)} columns, expected {N_FIXED + N_SAMPLES}")
    if f[0] != chrom.encode():
        raise PLError(f"record CHROM {f[0]!r} != {chrom}")
    fmt = f[8].split(b":")
    meta = {
        "pos": int(f[1]),
        "ref_len": len(f[3]),
        "alt": f[4].decode() if len(f[4]) <= 8 else f"len{len(f[4])}",
        "filter": f[6].decode(),
        "format": f[8].decode(),
    }
    counts = {"called": 0, "pl_missing": 0, "nocall_with_pl": 0}
    if b"," in f[4]:
        return meta, None, "multiallelic", counts
    if b"PL" not in fmt or fmt[0] != b"GT":
        return meta, None, "format_without_gt_pl", counts
    k = fmt.index(b"PL")
    out = array("H")
    for s in f[N_FIXED:]:
        sub = s.split(b":")
        pl = sub[k] if k < len(sub) else b"."
        if pl == b".":
            counts["pl_missing"] += 1
            continue
        if sub[0] in NOCALL_GT:
            counts["nocall_with_pl"] += 1
            continue
        toks = pl.split(b",")
        if len(toks) != 3:
            return meta, None, "pl_not_triplet", counts
        if b"." in toks:
            return meta, None, "partial_missing_pl", counts
        trip = []
        for t in toks:
            if not t.isdigit():
                raise PLError(f"pos {meta['pos']}: invalid PL token {t!r}")
            v = int(t)
            if v > U16_MAX:
                raise PLError(f"pos {meta['pos']}: PL {v} exceeds uint16")
            trip.append(v)
        if min(trip) != 0:
            raise PLError(f"pos {meta['pos']}: PL triplet {trip} is not normalized")
        out.append(trip[2])
        counts["called"] += 1
    if len(out) < MIN_VALUES:
        return meta, None, "too_few_values", counts
    if min(out) == max(out):
        return meta, None, "constant_record", counts
    return meta, out, None, counts


def pl_bytes(arr: array) -> bytes:
    a = array("H", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


# ----------------------------------------------------------------- self-test
def _bgzf_block(payload: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = c.compress(payload) + c.flush()
    bsize = 18 + len(body) + 8
    hdr = BGZF_MAGIC + b"\x00\x00\x00\x00\x00\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, bsize - 1)
    return hdr + body + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))


def self_test() -> None:
    global N_SAMPLES, MIN_VALUES
    saved = (N_SAMPLES, MIN_VALUES)
    N_SAMPLES, MIN_VALUES = 4, 2
    try:
        rec = [
            b"chrT\t100\t.\tA\tG\t50\tPASS\tAC=1\tGT:AD:DP:GQ:PL\t0/0:3,0:3:9:0,9,104\t0/1:2,2:4:30:30,0,65535\t./.:0,0:0:.:.\t./.:0,0:0:0:0,0,0",
            b"chrT\t101\t.\tA\tG,T\t50\tPASS\tAC=1\tGT:AD:DP:GQ:PL\t0/0:1:1:1:0,1,2,3,4,5\t.\t.\t.",
            b"chrT\t102\t.\tC\tT\t50\tLowQual\tAC=1\tGT:AB:AD:DP:GQ:PGT:PID:PL\t1|1:.:0,5:5:15:1|1:x:150,15,0\t0/0:.:9,0:9:27:.:.:0,27,405\t.\t0/1:.5:3,3:6:60:.:.:60,0,90",
            b"chrT\t103\t.\tC\tT\t50\tPASS\tAC=1\tGT:AD:DP:GQ:PL\t0/0:3,0:3:9:0,.,104\t0/0:3,0:3:9:0,9,104\t.\t.",
            b"chrT\t104\t.\tC\tT\t50\tPASS\tAC=1\tGT:AD:DP:GQ:PL\t0/0:3,0:3:9:0,9,104\t./.:0,0:0\t.\t.",
        ]
        text = b"PARTIAL\tTAIL\n" + b"\n".join(rec) + b"\nchrT\t105\tTRUNC"
        # cut the text over several blocks at awkward places
        cuts = [5, 40, 41, 200, 333, len(text)]
        blocks, prev = [], 0
        for c in cuts:
            blocks.append(_bgzf_block(text[prev:c]))
            prev = c
        stream = b"".join(blocks)
        junk = b"\x1f\x8b\x08\x04garbage-before-boundary" + stream[:3]
        data = junk + stream + blocks[0][:10]  # trailing partial block
        p = bgzf_resync(data)
        assert p == len(junk), p
        lines = window_lines(data[p:])
        assert [ln.split(b"\t")[1] for ln in lines] == [b"100", b"101", b"102", b"103", b"104"], lines
        m, a, skip, cnt = parse_record(lines[0], "chrT")
        assert skip is None and list(a) == [104, 65535], (skip, a)
        assert cnt == {"called": 2, "pl_missing": 1, "nocall_with_pl": 1}, cnt
        assert pl_bytes(a) == struct.pack("<2H", 104, 65535)
        assert parse_record(lines[1], "chrT")[2] == "multiallelic"
        m, a, skip, cnt = parse_record(lines[2], "chrT")
        assert skip is None and list(a) == [0, 405, 90], a
        assert parse_record(lines[3], "chrT")[2] == "partial_missing_pl"
        assert parse_record(lines[4], "chrT")[2] == "too_few_values"
        bad = lines[0].replace(b"65535", b"65536")
        try:
            parse_record(bad, "chrT")
            raise AssertionError("overflow not rejected")
        except PLError:
            pass
        unnorm = lines[0].replace(b"0,9,104", b"1,9,104")
        try:
            parse_record(unnorm, "chrT")
            raise AssertionError("unnormalized triplet not rejected")
        except PLError:
            pass
        const = lines[2].replace(b"0,27,405", b"27,27,0").replace(b"60,0,90", b"60,0,0")
        assert parse_record(const, "chrT")[2] == "constant_record"
        neg = lines[0].replace(b"0,9,104", b"0,-9,104")
        try:
            parse_record(neg, "chrT")
            raise AssertionError("negative not rejected")
        except PLError:
            pass
        # header
        hdr = (b"##fileformat=VCFv4.2\n" + PL_HEADER + b"\n##contig=<ID=chrT,length=9>\n"
               b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC\tD\nchrT\t1")
        hb = _bgzf_block(hdr[:30]) + _bgzf_block(hdr[30:])
        info = check_header(hb, "chrT", pinned_sha="")
        assert info["samples"] == 4
    finally:
        N_SAMPLES, MIN_VALUES = saved
    print("self_test_ok")


# ----------------------------------------------------------------------- CLI
def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "self-test":
            self_test()
        elif cmd == "check-header":
            with open(argv[2], "rb") as fh:
                info = check_header(fh.read(), argv[3])
            print(f"header_ok chrom={argv[3]} samples={info['samples']}")
        elif cmd == "check-range":
            path, chrom, first_pos = argv[2], argv[3], int(argv[4])
            with open(path, "rb") as fh:
                head = fh.read(1024 * 1024)
            if bgzf_bsize(head, 0) is None:
                raise PLError("range does not start on a BGZF block header")
            lines = window_lines(head)
            if not lines:
                raise PLError("no complete record in the first 1 MiB of the range")
            fields = lines[0].split(b"\t", 2)
            if fields[0] != chrom.encode() or int(fields[1]) != first_pos:
                raise PLError(f"first record {fields[0]!r}:{fields[1]!r} != {chrom}:{first_pos}")
            print(f"range_ok chrom={chrom} first_pos={first_pos} records_in_first_MiB={len(lines)}")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (PLError, OSError, ValueError, IndexError, zlib.error, AssertionError) as exc:
        print(f"FATAL: {cmd}: {exc!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
