#!/usr/bin/env python3
"""Pure-stdlib helpers for the MalariaGEN Pf7 FORMAT/GQ recipe.

Used by download.sh (payload validation) and build.sh (decode). verify.sh
deliberately re-implements the BGZF walk and GQ extraction on its own.

Sub-commands (for download.sh):
  tbi-voffset <file.tbi> <chrom> <window>   print the tabix linear-index virtual offset
  check-header <header_range.bin> <chrom>   validate the 0-131071 header range
  check-range <range.bin> <chrom> <block_offset> <first_pos>
                                            validate a window range (BGZF, first record)
"""
from __future__ import annotations

import gzip
import hashlib
import re
import struct
import sys
import zlib

N_SAMPLES = 20864
N_FIXED = 9
MISSING = 255
GQ_MAX = 99
# sha256 of the complete '#CHROM ...' header line (no trailing newline); it is
# byte-identical in all 14 nuclear-chromosome VCFs (probed 2026-11-30).
CHROM_LINE_SHA256 = "1274747351fc4bb73f1f8c7bfc1872f09790cc8cea7f9d2897a0cf7399909c74"
REGION_RE = re.compile(rb"(?:^|;)RegionType=([^;]*)")


class Pf7Error(Exception):
    pass


# --------------------------------------------------------------------- tabix
def tabix_linear_index(path: str) -> dict[str, tuple[int, ...]]:
    """Return {sequence name: linear-index virtual offsets (16 kb windows)}."""
    with open(path, "rb") as fh:
        data = gzip.decompress(fh.read())
    if data[:4] != b"TBI\x01":
        raise Pf7Error(f"{path}: not a tabix index")
    n_ref, _fmt, _cs, _cb, _ce, _meta, _skip, l_nm = struct.unpack_from("<8i", data, 4)
    pos = 36
    names = [n.decode("ascii") for n in data[pos : pos + l_nm].split(b"\0")[:-1]]
    pos += l_nm
    if len(names) != n_ref:
        raise Pf7Error(f"{path}: name count {len(names)} != n_ref {n_ref}")
    out: dict[str, tuple[int, ...]] = {}
    for r in range(n_ref):
        (n_bin,) = struct.unpack_from("<i", data, pos)
        pos += 4
        for _ in range(n_bin):
            _bin, n_chunk = struct.unpack_from("<Ii", data, pos)
            pos += 8 + 16 * n_chunk
        (n_intv,) = struct.unpack_from("<i", data, pos)
        pos += 4
        out[names[r]] = struct.unpack_from(f"<{n_intv}Q", data, pos)
        pos += 8 * n_intv
    return out


# ---------------------------------------------------------------------- BGZF
def bgzf_complete_blocks(data: bytes) -> list[bytes]:
    """Decompress every complete BGZF block from the start of `data`.

    Each block is a gzip member with FEXTRA and a 'BC' subfield holding
    BSIZE-1. The trailing block cut by the byte range is dropped; a corrupt
    complete block is fatal.
    """
    blocks: list[bytes] = []
    pos = 0
    n = len(data)
    while pos + 18 <= n:
        if data[pos : pos + 4] != b"\x1f\x8b\x08\x04":
            raise Pf7Error(f"bad BGZF magic at range offset {pos}")
        (xlen,) = struct.unpack_from("<H", data, pos + 10)
        extra = data[pos + 12 : pos + 12 + xlen]
        bsize = None
        i = 0
        while i + 4 <= len(extra):
            si1, si2, slen = extra[i], extra[i + 1], struct.unpack_from("<H", extra, i + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", extra, i + 4)[0] + 1
            i += 4 + slen
        if bsize is None:
            raise Pf7Error(f"BGZF block at {pos} lacks BC subfield")
        if pos + bsize > n:
            break  # truncated final block of the byte range
        member = data[pos : pos + bsize]
        payload = zlib.decompress(member, 31)
        isize = struct.unpack_from("<I", member, bsize - 4)[0]
        if len(payload) != isize:
            raise Pf7Error(f"BGZF ISIZE mismatch at {pos}")
        blocks.append(payload)
        pos += bsize
    return blocks


def window_lines(data: bytes, block_offset: int) -> list[bytes]:
    """Complete VCF lines starting at virtual offset (0, block_offset)."""
    blocks = bgzf_complete_blocks(data)
    if not blocks:
        raise Pf7Error("no complete BGZF block in range")
    if block_offset > len(blocks[0]):
        raise Pf7Error("block offset beyond first block")
    text = blocks[0][block_offset:] + b"".join(blocks[1:])
    cut = text.rfind(b"\n")
    if cut < 0:
        return []
    # Everything after the last newline is the truncated final record.
    return text[:cut].split(b"\n")


# -------------------------------------------------------------------- header
def check_header(data: bytes, chrom: str) -> dict:
    blocks = bgzf_complete_blocks(data)
    text = b"".join(blocks)
    if not text.startswith(b"##fileformat=VCFv4.2\n"):
        raise Pf7Error("header range does not start with ##fileformat=VCFv4.2")
    k = text.find(b"\n#CHROM\t")
    if k < 0:
        raise Pf7Error("no #CHROM line in header range")
    e = text.find(b"\n", k + 1)
    if e < 0:
        raise Pf7Error("#CHROM line truncated in header range")
    line = text[k + 1 : e]
    cols = line.split(b"\t")
    if len(cols) != N_FIXED + N_SAMPLES:
        raise Pf7Error(f"#CHROM has {len(cols) - N_FIXED} samples, expected {N_SAMPLES}")
    if cols[8] != b"FORMAT":
        raise Pf7Error("column 9 is not FORMAT")
    if hashlib.sha256(line).hexdigest() != CHROM_LINE_SHA256:
        raise Pf7Error("#CHROM sample column order differs from the pinned order")
    if f"##contig=<ID={chrom},".encode() not in text[:k]:
        raise Pf7Error(f"contig {chrom} not declared")
    if b'##FORMAT=<ID=GQ,Number=1,Type=Integer,Description="Genotype Quality">' not in text[:k]:
        raise Pf7Error("FORMAT/GQ definition missing or changed")
    first = text[e + 1 : e + 64].split(b"\t", 1)[0]
    if first and first != chrom.encode():
        raise Pf7Error(f"first record CHROM {first!r} != {chrom}")
    return {"samples": len(cols) - N_FIXED}


# -------------------------------------------------------------------- record
def parse_record(line: bytes, chrom: str):
    """Return (meta, gq_bytes | None, skip_reason | None, missing_breakdown)."""
    fields = line.split(b"\t")
    if len(fields) != N_FIXED + N_SAMPLES:
        raise Pf7Error(f"record has {len(fields)} columns, expected {N_FIXED + N_SAMPLES}")
    if fields[0] != chrom.encode():
        raise Pf7Error(f"record CHROM {fields[0]!r} != {chrom}")
    pos = int(fields[1])
    m = REGION_RE.search(fields[7])
    region = m.group(1).decode() if m else ""
    fmt = fields[8].split(b":")
    meta = {
        "pos": pos,
        "ref_len": len(fields[3]),
        "n_alt": len(fields[4].split(b",")),
        "filter": fields[6].decode(),
        "region_type": region,
        "format": fields[8].decode(),
    }
    if region != "Core":
        return meta, None, "non_core_region", None
    if b"GQ" not in fmt:
        return meta, None, "format_without_gq", None
    k = fmt.index(b"GQ")
    out = bytearray(N_SAMPLES)
    miss = {"sample_dot": 0, "truncated_before_gq": 0, "gq_dot": 0}
    for i, s in enumerate(fields[N_FIXED:]):
        parts = s.split(b":", k + 1)
        if len(parts) <= k:
            out[i] = MISSING
            miss["sample_dot" if s == b"." else "truncated_before_gq"] += 1
            continue
        g = parts[k]
        if g == b".":
            out[i] = MISSING
            miss["gq_dot"] += 1
        elif g.isdigit() and int(g) <= GQ_MAX:
            out[i] = int(g)
        else:
            raise Pf7Error(f"pos {pos}: invalid GQ token {g!r} in sample column {i}")
    return meta, bytes(out), None, miss


# ----------------------------------------------------------------------- CLI
def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "tbi-voffset":
            idx = tabix_linear_index(argv[2])
            print(idx[argv[3]][int(argv[4])])
        elif cmd == "check-header":
            with open(argv[2], "rb") as fh:
                info = check_header(fh.read(), argv[3])
            print(f"header_ok chrom={argv[3]} samples={info['samples']}")
        elif cmd == "check-range":
            path, chrom, boff, first_pos = argv[2], argv[3], int(argv[4]), int(argv[5])
            with open(path, "rb") as fh:
                head = fh.read(4 * 1024 * 1024)
            lines = window_lines(head, boff)
            if not lines:
                raise Pf7Error("no complete record in the first 4 MiB of the range")
            fields = lines[0].split(b"\t", 2)
            if fields[0] != chrom.encode() or int(fields[1]) != first_pos:
                raise Pf7Error(f"first record {fields[0]!r}:{fields[1]!r} != {chrom}:{first_pos}")
            print(f"range_ok chrom={chrom} first_pos={first_pos} records_in_first_4MiB={len(lines)}")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (Pf7Error, OSError, ValueError, KeyError, IndexError, zlib.error) as exc:
        print(f"FATAL: {cmd}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
