#!/usr/bin/env python3
"""Parse the tail of a single-member ZIP file (fetched by an HTTP suffix range)
and print the central-directory facts of its only member as TSV:

    member_name  method  crc32_hex  compressed_size  uncompressed_size

Usage: zip_tail.py TAIL_FILE TOTAL_FILE_SIZE
Used only by discover.sh to pin resources.tsv; pure standard library.
"""
from __future__ import annotations

import struct
import sys


def parse_tail(tail: bytes, total_size: int) -> tuple[str, int, int, int, int]:
    eocd_pos = tail.rfind(b"PK\x05\x06")
    if eocd_pos < 0 or len(tail) - eocd_pos < 22:
        raise SystemExit("no end-of-central-directory record in tail")
    (_sig, disk, cd_disk, n_here, n_total, cd_size, cd_offset, _clen) = struct.unpack(
        "<IHHHHIIH", tail[eocd_pos:eocd_pos + 22])
    if disk != 0 or cd_disk != 0 or n_here != 1 or n_total != 1:
        raise SystemExit(f"expected exactly one member, got {n_total}")
    tail_start = total_size - len(tail)
    rel = cd_offset - tail_start
    if rel < 0 or rel + 46 > len(tail):
        raise SystemExit("central directory not inside fetched tail")
    if tail[rel:rel + 4] != b"PK\x01\x02":
        raise SystemExit("bad central directory signature")
    (method, _t, _d, crc, csize, usize, nlen) = struct.unpack("<HHHIIIH", tail[rel + 10:rel + 30])
    name = tail[rel + 46:rel + 46 + nlen].decode("ascii")
    if cd_offset + cd_size + 22 > total_size:
        raise SystemExit("inconsistent central directory size")
    return name, method, crc, csize, usize


def main() -> None:
    tail = open(sys.argv[1], "rb").read()
    total = int(sys.argv[2])
    name, method, crc, csize, usize = parse_tail(tail, total)
    print(f"{name}\t{method}\t{crc:08x}\t{csize}\t{usize}")


if __name__ == "__main__":
    main()
