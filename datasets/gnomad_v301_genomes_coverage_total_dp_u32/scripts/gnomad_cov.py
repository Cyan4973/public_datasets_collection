#!/usr/bin/env python3
"""BGZF walker and total_DP parser for the gnomAD v3.0.1 genome coverage summary TSV.

Pure standard library. Subcommands (used by download.sh / build.sh):

  check-header <file>
      The file is the first BGZF block of the object. Its text must start with
      the pinned header line followed by rows of chr1.
  check-range <file> <chrom> <before_locus> <first_locus> <last_locus> <after_locus>
      The byte range must tile exactly into complete, CRC-valid BGZF blocks.
      Its first three blocks must show the row transition before -> first and
      its last three blocks the transition last -> after (proof that the
      window WIN_START..WIN_END is whole inside the range).
  parse-range <file> <chrom> <first_locus> <last_locus> <out.u32>
      Full decode: emit total_DP of every <chrom> row with WIN_START <= pos <=
      WIN_END as '<I' into out.u32 and print a JSON stats line.
"""
from __future__ import annotations

import array
import json
import struct
import sys
import zlib

MAGIC = b"\x1f\x8b\x08\x04"
HEADER_LINE = (b"locus\tmean\tmedian_approx\ttotal_DP\tover_1\tover_5\tover_10\tover_15\t"
               b"over_20\tover_25\tover_30\tover_50\tover_100\n")
N_COLS = 13
N_GENOMES = 71702  # gnomAD v3.0/v3.0.1 genomes; mean = total_DP / N_GENOMES
WIN_START = 31_000_001  # 1-based GRCh38, inclusive, same on every chromosome
WIN_END = 32_250_000
U32_MAX = 2**32 - 1


def block_size(buf: bytes, i: int) -> int:
    if buf[i:i + 4] != MAGIC or len(buf) < i + 18:
        raise ValueError(f"no BGZF header at {i}")
    xlen = struct.unpack_from("<H", buf, i + 10)[0]
    if xlen != 6 or buf[i + 12:i + 16] != b"BC\x02\x00":
        raise ValueError(f"unexpected BGZF extra field at {i}")
    return struct.unpack_from("<H", buf, i + 16)[0] + 1


def inflate(buf: bytes, i: int, size: int) -> bytes:
    data = zlib.decompress(buf[i + 18:i + size - 8], -15)
    crc, isize = struct.unpack_from("<II", buf, i + size - 8)
    if len(data) != isize or zlib.crc32(data) != crc:
        raise ValueError(f"BGZF block at {i}: CRC/ISIZE mismatch")
    return data


def block_table(buf: bytes) -> list[tuple[int, int]]:
    out = []
    i = 0
    n = len(buf)
    while i < n:
        s = block_size(buf, i)
        if i + s > n:
            raise ValueError(f"truncated BGZF block at {i} (size {s}, file {n})")
        out.append((i, s))
        i += s
    return out


def check_header(path: str) -> None:
    buf = open(path, "rb").read()
    tab = block_table(buf)
    text = b"".join(inflate(buf, i, s) for i, s in tab)
    if not text.startswith(HEADER_LINE) or not text[len(HEADER_LINE):].startswith(b"chr1:10001\t"):
        raise SystemExit(f"FATAL: header block text {text[:200]!r} does not start with the pinned header")
    print(f"header_ok blocks={len(tab)}")


def check_range(path, chrom, before, first, last, after) -> None:
    buf = open(path, "rb").read()
    try:
        tab = block_table(buf)
        head = b"".join(inflate(buf, i, s) for i, s in tab[:3])
        tail = b"".join(inflate(buf, i, s) for i, s in tab[-3:])
    except ValueError as e:
        raise SystemExit(f"FATAL: {path}: {e}")
    if len(tab) < 6:
        raise SystemExit(f"FATAL: {path}: only {len(tab)} blocks")
    for text, a, b, where in ((head, before, first, "start"), (tail, last, after, "end")):
        lines = text.split(b"\n")[1:-1]  # drop partial first/last lines
        loci = [ln.split(b"\t", 1)[0].decode() for ln in lines]
        if not any(loci[k] == a and loci[k + 1] == b for k in range(len(loci) - 1)):
            raise SystemExit(f"FATAL: {path}: {where} transition {a} -> {b} not found")
    print(f"range_ok {chrom} blocks={len(tab)} bytes={len(buf)}")


def mean_matches(mean_tok: bytes, dp: int) -> bool:
    """mean is total_DP / 71702 printed with 5 significant digits (e.g. 2.4117e+00)."""
    m = float(mean_tok)
    return abs(m * N_GENOMES - dp) <= 6e-5 * m * N_GENOMES + 1.0


def parse_range(path, chrom, first, last, out_path) -> dict:
    buf = open(path, "rb").read()
    tag = chrom.encode() + b":"
    vals = array.array("I")
    if vals.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    n_before = n_after = 0
    prev_pos = -1
    first_pos = None
    win_prev = None
    gaps = []  # (after_pos, next_pos) inside the window
    carry = b""
    started = False
    for i, s in block_table(buf):
        text = carry + inflate(buf, i, s)
        cut = text.rfind(b"\n")
        if cut < 0:
            carry = text
            continue
        body, carry = text[:cut], text[cut + 1:]
        lines = body.split(b"\n")
        if not started:
            lines = lines[1:]  # partial first line of the range
            started = True
        for ln in lines:
            if not ln.startswith(tag):
                raise SystemExit(f"FATAL: {path}: row of another contig {ln[:60]!r}")
            cols = ln.split(b"\t")
            if len(cols) != N_COLS:
                raise SystemExit(f"FATAL: {path}: {len(cols)} columns in {ln[:80]!r}")
            p = cols[0][len(tag):]
            if not p.isdigit():
                raise SystemExit(f"FATAL: {path}: bad locus {cols[0]!r}")
            pos = int(p)
            if pos <= prev_pos:
                raise SystemExit(f"FATAL: {path}: position {pos} not strictly increasing")
            prev_pos = pos
            if pos < WIN_START:
                if n_after or vals:
                    raise SystemExit(f"FATAL: {path}: order error at {pos}")
                n_before += 1
                continue
            if pos > WIN_END:
                n_after += 1
                continue
            if n_before == 0:
                raise SystemExit(f"FATAL: {path}: range does not start before {chrom}:{WIN_START}")
            tok = cols[3]
            if not tok.isdigit():
                raise SystemExit(f"FATAL: {path}: non-integer total_DP {tok!r} at {chrom}:{pos}")
            dp = int(tok)
            if dp > U32_MAX:
                raise SystemExit(f"FATAL: {path}: total_DP {dp} exceeds uint32 at {chrom}:{pos}")
            if not mean_matches(cols[1], dp):
                raise SystemExit(f"FATAL: {path}: mean {cols[1]!r} * {N_GENOMES} != total_DP {dp} at {chrom}:{pos}")
            if first_pos is None:
                first_pos = pos
            elif pos != win_prev + 1:
                gaps.append((win_prev, pos))
            win_prev = pos
            vals.append(dp)
    if n_after == 0:
        raise SystemExit(f"FATAL: {path}: no row after {chrom}:{WIN_END} (incomplete range)")
    if not vals:
        raise SystemExit(f"FATAL: {path}: empty window")
    if f"{chrom}:{first_pos}" != first or f"{chrom}:{win_prev}" != last:
        raise SystemExit(f"FATAL: {path}: window loci {first_pos}..{win_prev} != pinned {first}..{last}")
    if sys.byteorder != "little":
        vals.byteswap()
    with open(out_path, "wb") as fh:
        vals.tofile(fh)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    return {
        "chrom": chrom, "rows": n, "first_pos": first_pos, "last_pos": win_prev,
        "gap_count": len(gaps), "missing_positions": (WIN_END - WIN_START + 1) - n,
        "gaps": gaps[:50],
        "zeros": vals.count(0), "above_65535": sum(1 for v in vals if v > 65535),
        "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
        "context_rows_before": n_before, "context_rows_after": n_after,
    }


def main(argv: list[str]) -> None:
    cmd = argv[1]
    if cmd == "check-header":
        check_header(argv[2])
    elif cmd == "check-range":
        check_range(*argv[2:8])
    elif cmd == "parse-range":
        print(json.dumps(parse_range(*argv[2:7])))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
