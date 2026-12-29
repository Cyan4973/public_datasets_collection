#!/usr/bin/env python3
"""Semantic validation of one ENA Portal API read_run TSV (download stage).

Usage:
  check_tsv.py count <count_response_file>          -> prints the integer count
  check_tsv.py tsv <tsv_file> <expected_rows>       -> prints "rows sha256"
  check_tsv.py concat <out_file> <part1> <part2>... -> joins parts, one header

Exit status is non-zero on any violation; the message goes to stderr.
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

HEADER = b"run_accession\tbase_count"
ACCESSION = re.compile(rb"^[DES]RR[0-9]{6,9}$")
# "-1" is ENA's "not computed" sentinel (read_count is -1 too); it is the
# only negative value the API returns and is treated as missing downstream.
BASE_COUNT = re.compile(rb"^(?:[0-9]{0,20}|-1)$")


def fail(message: str) -> None:
    print(f"check_tsv: {message}", file=sys.stderr)
    raise SystemExit(2)


def parse_count(path: Path) -> int:
    text = path.read_bytes().decode("ascii", "replace").strip().splitlines()
    # The count endpoint answers "count\n<N>" (format tsv default).
    if len(text) != 2 or text[0].strip() != "count" or not text[1].strip().isdigit():
        fail(f"{path}: unexpected count response {text[:3]!r}")
    return int(text[1].strip())


def check_tsv(path: Path, expected: int) -> tuple[int, str]:
    data = path.read_bytes()
    if not data.endswith(b"\n"):
        fail(f"{path}: payload does not end with a newline (truncated?)")
    lines = data[:-1].split(b"\n")
    if lines[0].rstrip(b"\r") != HEADER:
        fail(f"{path}: header {lines[0][:80]!r} != {HEADER!r}")
    seen: set[bytes] = set()
    for number, line in enumerate(lines[1:], 2):
        parts = line.rstrip(b"\r").split(b"\t")
        if len(parts) != 2:
            fail(f"{path}:{number}: expected 2 fields, got {len(parts)}")
        accession, value = parts
        if not ACCESSION.match(accession):
            fail(f"{path}:{number}: bad run_accession {accession[:40]!r}")
        if not BASE_COUNT.match(value) or (value and value != b"-1" and int(value) >= 1 << 64):
            fail(f"{path}:{number}: bad base_count {value[:40]!r}")
        if accession in seen:
            fail(f"{path}:{number}: duplicate run_accession {accession!r}")
        seen.add(accession)
    rows = len(lines) - 1
    if rows != expected:
        fail(f"{path}: {rows} data rows != count endpoint {expected}")
    return rows, hashlib.sha256(data).hexdigest()


def concat(out: Path, parts: list[Path]) -> None:
    chunks = []
    for index, part in enumerate(parts):
        data = part.read_bytes()
        head, sep, body = data.partition(b"\n")
        if head.rstrip(b"\r") != HEADER or not sep:
            fail(f"{part}: bad header in half-month part")
        chunks.append(data if index == 0 else body)
    out.write_bytes(b"".join(chunks))


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "count":
        print(parse_count(Path(sys.argv[2])))
    elif len(sys.argv) == 4 and sys.argv[1] == "tsv":
        rows, digest = check_tsv(Path(sys.argv[2]), int(sys.argv[3]))
        print(rows, digest)
    elif len(sys.argv) >= 4 and sys.argv[1] == "concat":
        concat(Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]])
    else:
        fail(__doc__ or "usage")


if __name__ == "__main__":
    main()
