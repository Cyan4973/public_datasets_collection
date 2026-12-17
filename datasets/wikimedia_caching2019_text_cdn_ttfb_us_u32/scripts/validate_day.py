#!/usr/bin/env python3
"""Semantic validation of one downloaded cache-t-NN.gz day file.

Usage: validate_day.py <path> <day NN> <expected_size>

Checks: exact byte size, gzip magic, a full decompression (Python's gzip
module verifies every member's CRC-32 and length at EOF), the exact TSV
header, 4 tab-separated fields on every row, integer relative_unix, and that
the first row lies in the first hour of day NN (relative_unix starts at
NN * 86400 in this release). Prints one JSON summary line including the
whole-file SHA-256.
"""

import gzip
import hashlib
import io
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from days import HEADER, SECONDS_PER_DAY  # noqa: E402


def main() -> int:
    path, day, expected_size = sys.argv[1], sys.argv[2], int(sys.argv[3])
    size = os.path.getsize(path)
    if size != expected_size:
        raise SystemExit(f"{path}: size {size} != expected {expected_size}")
    with open(path, "rb") as fh:
        magic = fh.read(2)
    if magic != b"\x1f\x8b":
        raise SystemExit(f"{path}: not a gzip file (magic {magic!r})")
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            sha.update(chunk)

    day_start = int(day) * SECONDS_PER_DAY
    rows = 0
    rel_min = rel_max = None
    with gzip.open(path, "rb") as gz:
        reader = io.BufferedReader(gz, buffer_size=1 << 20)
        header = reader.readline().rstrip(b"\n")
        if header != HEADER:
            raise SystemExit(f"{path}: unexpected header {header[:200]!r}")
        for line in reader:
            parts = line.rstrip(b"\n").split(b"\t")
            if len(parts) != 4:
                raise SystemExit(f"{path}: row {rows + 1} has {len(parts)} fields: {line[:200]!r}")
            rel = int(parts[0])
            if rel_min is None:
                if not (day_start <= rel < day_start + 3600):
                    raise SystemExit(f"{path}: first relative_unix {rel} not in first hour of day {day}")
                rel_min = rel_max = rel
            else:
                if rel < rel_min:
                    rel_min = rel
                if rel > rel_max:
                    rel_max = rel
            rows += 1
    if rows < 1_000_000:
        raise SystemExit(f"{path}: only {rows} rows; a 24 h text-cluster file holds millions")
    print(json.dumps({
        "file": os.path.basename(path), "day": day, "bytes": size, "sha256": sha.hexdigest(),
        "rows": rows, "relative_unix_min": rel_min, "relative_unix_max": rel_max,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
