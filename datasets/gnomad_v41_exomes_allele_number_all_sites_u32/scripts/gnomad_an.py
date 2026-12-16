#!/usr/bin/env python3
"""BGZF walker and AN parser for the gnomAD v4.1 exomes allele_number_all_sites TSV.

Pure standard library. Subcommands (used by download.sh / build.sh):

  check-header <file>
      The file is the first BGZF block of the object; its text must be exactly
      the pinned header line.
  check-range <file> <chrom> <prev_last_locus> <first_locus> <last_locus> <next_first_locus>
      The byte range must tile exactly into complete, CRC-valid BGZF blocks.
      Decoding its first three and last three blocks must show the transition
      prev_last_locus -> first_locus at the start and last_locus ->
      next_first_locus at the end (proof that the chromosome is whole).
  parse-range <file> <chrom> <prev_chrom> <next_chrom> <first_locus> <last_locus> <out.bin>
      Full decode: emit AN of every <chrom> row as '<I' into out.bin and print
      a JSON stats line.
"""
from __future__ import annotations

import array
import json
import struct
import sys
import zlib

MAGIC = b"\x1f\x8b\x08\x04"
HEADER_LINE = (b"locus\tAN\toutside_broad_capture_region\toutside_ukb_capture_region\t"
               b"outside_broad_calling_region\toutside_ukb_calling_region\n")
N_EXOMES = 730947
AN_MAX = 2 * N_EXOMES  # autosomes: diploid, at most every exome called
FLAGS = (b"true", b"false")


def block_size(buf: bytes, i: int) -> int:
    """Total size of the BGZF block starting at buf[i]; raises if not a BGZF header."""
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


def iter_text(buf: bytes):
    for i, s in block_table(buf):
        yield inflate(buf, i, s)


def check_header(path: str) -> None:
    buf = open(path, "rb").read()
    tab = block_table(buf)
    text = b"".join(inflate(buf, i, s) for i, s in tab)
    if text != HEADER_LINE:
        raise SystemExit(f"FATAL: header block text {text[:200]!r} != pinned header")
    print(f"header_ok blocks={len(tab)}")


def check_range(path, chrom, prev_last, first, last, next_first) -> None:
    buf = open(path, "rb").read()
    tab = block_table(buf)
    if len(tab) < 6:
        raise SystemExit(f"FATAL: {path}: only {len(tab)} blocks")
    # The range starts one block before the block holding the first line of
    # <chrom> and ends one block after the block holding the first line of the
    # next chromosome, so both transitions lie within 3 edge blocks.
    head = b"".join(inflate(buf, i, s) for i, s in tab[:3])
    tail = b"".join(inflate(buf, i, s) for i, s in tab[-3:])
    for text, a, b, where in ((head, prev_last, first, "start"), (tail, last, next_first, "end")):
        lines = text.split(b"\n")[1:-1]  # drop partial first/last lines
        loci = [ln.split(b"\t", 1)[0].decode() for ln in lines]
        ok = any(loci[k] == a and loci[k + 1] == b for k in range(len(loci) - 1))
        if not ok:
            raise SystemExit(f"FATAL: {path}: {where} transition {a} -> {b} not found")
    print(f"range_ok {chrom} blocks={len(tab)} bytes={len(buf)}")


def parse_range(path, chrom, prev_chrom, next_chrom, first, last, out_path) -> dict:
    buf = open(path, "rb").read()
    tag = chrom.encode() + b":"
    prev_tag = prev_chrom.encode() + b":"
    next_tag = next_chrom.encode() + b":"
    an = array.array("I")
    if an.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    state = 0  # 0: before (prev chrom), 1: in chrom, 2: after (next chrom)
    n_prev = n_next = 0
    last_pos = -1
    first_pos = None
    zeros = gt16 = 0
    flag_counts = [0, 0, 0, 0]
    carry = b""
    started = False
    for chunk in iter_text(buf):
        text = carry + chunk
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
            if state == 1 and ln.startswith(tag):
                cols = ln.split(b"\t")
            elif state == 0:
                if ln.startswith(prev_tag):
                    n_prev += 1
                    continue
                if not ln.startswith(tag) or n_prev == 0:
                    raise SystemExit(f"FATAL: {path}: unexpected line before {chrom}: {ln[:60]!r}")
                state = 1
                cols = ln.split(b"\t")
            else:
                if ln.startswith(next_tag) and state >= 1:
                    state = 2
                    n_next += 1
                    continue
                raise SystemExit(f"FATAL: {path}: unexpected line {ln[:60]!r} (state {state})")
            if len(cols) != 6:
                raise SystemExit(f"FATAL: {path}: {len(cols)} columns in {ln[:80]!r}")
            p = cols[0][len(tag):]
            a = cols[1]
            if not (p.isdigit() and a.isdigit()):
                raise SystemExit(f"FATAL: {path}: non-integer locus/AN in {ln[:80]!r}")
            pos = int(p)
            v = int(a)
            if pos <= last_pos:
                raise SystemExit(f"FATAL: {path}: position {pos} not strictly increasing")
            if v > AN_MAX or v & 1:
                raise SystemExit(f"FATAL: {path}: AN {v} odd or above {AN_MAX} at {chrom}:{pos}")
            for k in range(4):
                f = cols[2 + k]
                if f == b"true":
                    flag_counts[k] += 1
                elif f != b"false":
                    raise SystemExit(f"FATAL: {path}: bad flag {f!r}")
            if first_pos is None:
                first_pos = pos
            last_pos = pos
            if v == 0:
                zeros += 1
            elif v > 65535:
                gt16 += 1
            an.append(v)
    if state != 2 or n_next == 0:
        raise SystemExit(f"FATAL: {path}: {chrom} not followed by {next_chrom} (incomplete range)")
    if f"{chrom}:{first_pos}" != first or f"{chrom}:{last_pos}" != last:
        raise SystemExit(f"FATAL: {path}: loci {first_pos}..{last_pos} != pinned {first}..{last}")
    if sys.byteorder != "little":
        an.byteswap()
    with open(out_path, "wb") as fh:
        an.tofile(fh)
    n = len(an)
    return {
        "chrom": chrom, "rows": n, "first_pos": first_pos, "last_pos": last_pos,
        "zeros": zeros, "zero_fraction": round(zeros / n, 6), "above_65535": gt16,
        "above_65535_fraction": round(gt16 / n, 6), "min": min(an), "max": max(an),
        "distinct_values": len(set(an)),
        "flags_true": dict(zip(["outside_broad_capture_region", "outside_ukb_capture_region",
                                "outside_broad_calling_region", "outside_ukb_calling_region"],
                               flag_counts)),
        "context_rows_prev": n_prev, "context_rows_next": n_next,
    }


def main(argv: list[str]) -> None:
    cmd = argv[1]
    if cmd == "check-header":
        check_header(argv[2])
    elif cmd == "check-range":
        check_range(*argv[2:8])
    elif cmd == "parse-range":
        print(json.dumps(parse_range(*argv[2:9])))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
