#!/usr/bin/env python3
"""Pure-stdlib helpers for the 1kGP high-coverage phased panel haplotype recipe.

Used by discover.py (window resolution), download.sh (payload validation)
and build.sh (decode). verify.sh deliberately re-implements the gzip walk
and the GT parsing on its own.

Sub-commands (for download.sh):
  check-header <header_range.bgzf> <chrom>
        validate the 0..N header range: VCFv4.2, ##source=shapeit4.2.2,
        FORMAT/GT definition, contig, and the pinned 3,202-sample #CHROM
        column order
  check-range <range.bgzf> <chrom> <first_pos>
        validate a window range: it starts on a BGZF block, decodes, its first
        complete record is <chrom>:<first_pos>, and every complete record
        parses (FORMAT GT, 3,202 phased 0/1 genotypes, INFO AC consistent)
  self-test
        run the parser on synthetic BGZF data (no network, no files)
"""
from __future__ import annotations

import hashlib
import re
import struct
import sys
import zlib

N_SAMPLES = 3202
N_FIXED = 9
# sha256 of the complete '#CHROM ...' header line (no newline); pinned from the
# 2026-12-21 discovery, identical in all 22 autosome phased-panel VCFs.
CHROM_LINE_SHA256 = "34fdaf91a476d05faa1a073a887b70646dd6ca4b55022439c940000b09d7eaad"
GT_HEADER = b'##FORMAT=<ID=GT,Number=1,Type=String,Description="Phased genotypes">'
SOURCE_HEADER = b"##source=shapeit4.2.2"
BGZF_MAGIC = b"\x1f\x8b\x08\x04"
# GT byte -> allele value; any byte other than '0'/'1' maps to 0xFF (invalid)
_ALLELE = bytes((0 if b == 0x30 else 1 if b == 0x31 else 0xFF) for b in range(256))
AC_RE = re.compile(rb"(?:^|;)AC=([0-9]+)(?:;|$)")
AN_RE = re.compile(rb"(?:^|;)AN=([0-9]+)(?:;|$)")


class PhasedError(Exception):
    pass


# ---------------------------------------------------------------------- BGZF
def bgzf_bsize(data: bytes, pos: int) -> int | None:
    """BSIZE of a BGZF block header at `pos`, or None if it is not one.

    A BGZF header is the gzip magic with FLG=FEXTRA (1f 8b 08 04), XLEN >= 6,
    and a 'BC' subfield (SLEN=2) holding BSIZE-1, written first by htslib.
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
    """First offset >= start holding a BGZF header whose successor is one too
    and whose block inflates."""
    p = start
    while True:
        p = data.find(BGZF_MAGIC, p)
        if p < 0:
            raise PhasedError("no BGZF block boundary found")
        bs = bgzf_bsize(data, p)
        if bs is not None and p + bs <= len(data) and (
                p + bs == len(data) or bgzf_bsize(data, p + bs) is not None):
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
            raise PhasedError(f"no BGZF block header at range offset {pos}")
        if pos + bs > n:
            break
        member = data[pos:pos + bs]
        payload = zlib.decompress(member, 31)
        if len(payload) != struct.unpack_from("<I", member, bs - 4)[0]:
            raise PhasedError(f"BGZF ISIZE mismatch at {pos}")
        blocks.append(payload)
        pos += bs
    return blocks


def window_lines(data: bytes) -> list[bytes]:
    """Complete VCF lines of a range that starts on a BGZF block boundary.

    The text before the first newline (tail of a record that began before the
    range) and after the last newline (a record cut by the range end) are
    always discarded, even if the block happens to start on a line boundary.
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
        raise PhasedError("header range does not start with ##fileformat=VCFv4.2")
    k = text.find(b"\n#CHROM\t")
    if k < 0:
        raise PhasedError("no #CHROM line in header range")
    e = text.find(b"\n", k + 1)
    if e < 0:
        raise PhasedError("#CHROM line truncated in header range")
    return text[:k], text[k + 1:e]


def check_header(data: bytes, chrom: str, pinned_sha: str | None = None) -> dict:
    if pinned_sha is None:
        pinned_sha = CHROM_LINE_SHA256
    meta, line = header_text(data)
    cols = line.split(b"\t")
    if len(cols) != N_FIXED + N_SAMPLES or cols[8] != b"FORMAT":
        raise PhasedError(f"#CHROM has {len(cols) - N_FIXED} sample columns, expected {N_SAMPLES}")
    sha = hashlib.sha256(line).hexdigest()
    if pinned_sha and sha != pinned_sha:
        raise PhasedError("#CHROM sample column order differs from the pinned order")
    if GT_HEADER not in meta:
        raise PhasedError("FORMAT/GT definition missing or changed")
    if SOURCE_HEADER not in meta.split(b"\n"):
        raise PhasedError("##source=shapeit4.2.2 line missing")
    if f"##contig=<ID={chrom},".encode() not in meta:
        raise PhasedError(f"contig {chrom} not declared")
    return {"samples": len(cols) - N_FIXED, "chrom_line_sha256": sha}


# -------------------------------------------------------------------- record
def parse_record(line: bytes, chrom: str):
    """Parse one phased-panel VCF record.

    Returns (meta, haplotype_bytes | None, skip_reason | None).
    haplotype_bytes holds 2 * N_SAMPLES uint8 allele indices (0 = REF,
    1 = ALT) in #CHROM sample order, both haplotypes of a sample adjacent
    (sample1 hap1, sample1 hap2, sample2 hap1, ...), i.e. GT 'a|b' -> a, b.

    Fatal: wrong column count or CHROM, FORMAT != 'GT', an unphased or haploid
    GT, a GT allele that is not a digit or '.', INFO AC/AN inconsistent with
    the genotypes. Skipped and counted: multiallelic ALT (comma), any '.'
    allele ('missing_allele'), any allele index >= 2 ('allele_index_ge2'),
    a monomorphic row ('monomorphic').
    """
    f = line.split(b"\t", N_FIXED)
    if len(f) != N_FIXED + 1:
        raise PhasedError(f"record has {len(f)} fields before the samples")
    if f[0] != chrom.encode():
        raise PhasedError(f"record CHROM {f[0]!r} != {chrom}")
    pos = int(f[1])
    meta = {
        "pos": pos,
        "ref_len": len(f[3]),
        "alt_len": len(f[4]),
        "alt_symbolic": f[4].startswith(b"<"),
        "filter": f[6].decode(),
    }
    if f[8] != b"GT":
        raise PhasedError(f"pos {pos}: FORMAT {f[8]!r} != 'GT'")
    if b"," in f[4]:
        return meta, None, "multiallelic"
    s = f[9]
    if len(s) != 4 * N_SAMPLES - 1:
        n_cols = s.count(b"\t") + 1
        if n_cols != N_SAMPLES:
            raise PhasedError(f"pos {pos}: {n_cols} sample columns, expected {N_SAMPLES}")
        toks = s.split(b"\t")
        bad = [t for t in toks if len(t) != 3]
        if any(b"." in t for t in bad):
            return meta, None, "missing_allele"
        if all(len(t) >= 3 and t.count(b"|") == 1 and all(x.isdigit() for x in t.split(b"|")) for t in bad):
            return meta, None, "allele_index_ge2"
        raise PhasedError(f"pos {pos}: malformed GT token(s) {bad[:3]!r}")
    seps = s[1::4]
    tabs = s[3::4]
    if seps != b"|" * N_SAMPLES:
        if b"/" in seps:
            raise PhasedError(f"pos {pos}: unphased GT separator '/'")
        raise PhasedError(f"pos {pos}: GT separator not '|' ({set(seps)!r})")
    if tabs != b"\t" * (N_SAMPLES - 1):
        raise PhasedError(f"pos {pos}: GT tokens are not 3 bytes each")
    raw = bytearray(2 * N_SAMPLES)
    raw[0::2] = s[0::4]
    raw[1::2] = s[2::4]
    hap = bytes(raw).translate(_ALLELE)
    if b"\xff" in hap:
        bad = set(bytes(raw)) - {0x30, 0x31}
        if 0x2E in bad:  # '.'
            return meta, None, "missing_allele"
        if all(0x32 <= b <= 0x39 for b in bad):
            return meta, None, "allele_index_ge2"
        raise PhasedError(f"pos {pos}: invalid GT allele bytes {sorted(bad)!r}")
    ones = hap.count(1)
    m_ac = AC_RE.search(f[7])
    m_an = AN_RE.search(f[7])
    if m_ac is None or m_an is None:
        raise PhasedError(f"pos {pos}: INFO lacks AC or AN")
    if int(m_ac.group(1)) != ones or int(m_an.group(1)) != 2 * N_SAMPLES:
        raise PhasedError(f"pos {pos}: INFO AC={m_ac.group(1)!r} AN={m_an.group(1)!r} "
                          f"!= genotype ALT count {ones} / {2 * N_SAMPLES}")
    meta["ac"] = ones
    if ones == 0 or ones == len(hap):
        return meta, None, "monomorphic"
    return meta, hap, None


# ----------------------------------------------------------------- self-test
def _bgzf_block(payload: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = c.compress(payload) + c.flush()
    bsize = 18 + len(body) + 8
    hdr = BGZF_MAGIC + b"\x00\x00\x00\x00\x00\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, bsize - 1)
    return hdr + body + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))


def _expect_fatal(line: bytes, what: str) -> None:
    try:
        parse_record(line, "chrT")
    except PhasedError:
        return
    raise AssertionError(f"{what} not rejected")


def self_test() -> None:
    global N_SAMPLES
    saved = N_SAMPLES
    N_SAMPLES = 4
    try:
        fix = b"chrT\t%d\t.\tA\tG\t.\t.\tAC=%d;AF=0.1;AN=8\tGT\t"
        rec = [
            fix % (100, 3) + b"0|0\t0|1\t1|1\t0|0",
            fix % (101, 1) + b"0|0\t0|0\t0|0\t1|0",
            b"chrT\t102\t.\tA\tG,T\t.\t.\tAC=1;AN=8\tGT\t0|0\t0|2\t0|0\t0|0",
            fix % (103, 1) + b"0|0\t.|1\t0|0\t0|0",
            fix % (104, 0) + b"0|0\t0|0\t0|0\t0|0",
            fix % (105, 1) + b"0|0\t0|2\t0|0\t0|1",
            fix % (105, 8) + b"1|1\t1|1\t1|1\t1|1",
            b"chrT\t106\t.\tAC\t<DEL>\t.\t.\tAN=8;SVTYPE=DEL;AC=2\tGT\t0|1\t1|0\t0|0\t0|0",
            fix % (107, 2) + b"0|0\t.\t0|1\t1|0",
        ]
        text = b"PARTIAL\tTAIL\n" + b"\n".join(rec) + b"\nchrT\t108\tTRUNC"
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
        assert [ln.split(b"\t")[1] for ln in lines] == [b"100", b"101", b"102", b"103", b"104",
                                                         b"105", b"105", b"106", b"107"], lines
        m, h, skip = parse_record(lines[0], "chrT")
        assert skip is None and h == bytes([0, 0, 0, 1, 1, 1, 0, 0]) and m["ac"] == 3, (skip, h)
        m, h, skip = parse_record(lines[1], "chrT")
        assert skip is None and h == bytes([0, 0, 0, 0, 0, 0, 1, 0]), h
        assert parse_record(lines[2], "chrT")[2] == "multiallelic"
        assert parse_record(lines[3], "chrT")[2] == "missing_allele"
        assert parse_record(lines[4], "chrT")[2] == "monomorphic"
        assert parse_record(lines[5], "chrT")[2] == "allele_index_ge2"
        assert parse_record(lines[6], "chrT")[2] == "monomorphic"
        m, h, skip = parse_record(lines[7], "chrT")
        assert skip is None and h == bytes([0, 1, 1, 0, 0, 0, 0, 0]) and m["alt_symbolic"], (skip, h)
        assert parse_record(lines[8], "chrT")[2] == "missing_allele"
        _expect_fatal(lines[0].replace(b"0|1", b"0/1"), "unphased separator")
        _expect_fatal(lines[0].replace(b"AC=3", b"AC=4"), "AC mismatch")
        _expect_fatal(lines[0].replace(b"AN=8", b"AN=6"), "AN mismatch")
        _expect_fatal(lines[0].replace(b"\tGT\t", b"\tGT:GQ\t"), "non-GT FORMAT")
        _expect_fatal(lines[0].replace(b"\t0|0", b"\t0|0\t0|0", 1), "extra sample column")
        _expect_fatal(lines[0].replace(b"1|1", b"1"), "haploid GT")
        _expect_fatal(lines[0].replace(b"1|1", b"x|1"), "non-digit allele")
        _expect_fatal(lines[0].replace(b"chrT", b"chrU"), "wrong CHROM")
        # header
        hdr = (b"##fileformat=VCFv4.2\n" + SOURCE_HEADER + b"\n" + GT_HEADER + b"\n##contig=<ID=chrT,length=9>\n"
               b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC\tD\nchrT\t1")
        hb = _bgzf_block(hdr[:30]) + _bgzf_block(hdr[30:])
        info = check_header(hb, "chrT", pinned_sha="")
        assert info["samples"] == 4
        try:
            check_header(hb, "chrT", pinned_sha="0" * 64)
            raise AssertionError("column order change not rejected")
        except PhasedError:
            pass
    finally:
        N_SAMPLES = saved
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
                data = fh.read()
            if bgzf_bsize(data, 0) is None:
                raise PhasedError("range does not start on a BGZF block header")
            lines = window_lines(data)
            if not lines:
                raise PhasedError("no complete record in the range")
            fields = lines[0].split(b"\t", 2)
            if fields[0] != chrom.encode() or int(fields[1]) != first_pos:
                raise PhasedError(f"first record {fields[0]!r}:{fields[1]!r} != {chrom}:{first_pos}")
            kept = 0
            for ln in lines:
                if parse_record(ln, chrom)[1] is not None:
                    kept += 1
            print(f"range_ok chrom={chrom} first_pos={first_pos} records={len(lines)} kept={kept}")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (PhasedError, OSError, ValueError, IndexError, zlib.error, AssertionError) as exc:
        print(f"FATAL: {cmd}: {exc!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
