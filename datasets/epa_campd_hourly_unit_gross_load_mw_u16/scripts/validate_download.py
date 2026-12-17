#!/usr/bin/env python3
"""Validate one downloaded CAMPD 2023 state hourly-emissions CSV.

Checks, in order (any failure exits non-zero):
  1. byte size equals the pinned Content-Length from sources.tsv;
  2. the S3 multipart ETag recomputed locally (MD5 of the concatenated MD5
     digests of consecutive 5 MiB parts, suffixed "-<parts>") equals the
     pinned ETag. That makes it a real content checksum of the exact object;
  3. the header row equals the pinned 32-column CAMPD hourly header;
  4. every data row parses to 32 fields, State equals the file's state,
     Date is a valid 2023 calendar date (YYYY-MM-DD) and Hour is 0..23;
  5. the file ends with a newline and has at least 8,760 data rows.

On success prints one line:
  ok state=XX bytes=N etag=... sha256=... rows=N units=N
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import sys

PART_SIZE = 5 * 1024 * 1024
EXPECTED_HEADER = [
    "State", "Facility Name", "Facility ID", "Unit ID", "Associated Stacks",
    "Date", "Hour", "Operating Time", "Gross Load (MW)", "Steam Load (1000 lb/hr)",
    "SO2 Mass (lbs)", "SO2 Mass Measure Indicator", "SO2 Rate (lbs/mmBtu)",
    "SO2 Rate Measure Indicator", "CO2 Mass (short tons)", "CO2 Mass Measure Indicator",
    "CO2 Rate (short tons/mmBtu)", "CO2 Rate Measure Indicator", "NOx Mass (lbs)",
    "NOx Mass Measure Indicator", "NOx Rate (lbs/mmBtu)", "NOx Rate Measure Indicator",
    "Heat Input (mmBtu)", "Heat Input Measure Indicator", "Primary Fuel Type",
    "Secondary Fuel Type", "Unit Type", "SO2 Controls", "NOx Controls", "PM Controls",
    "Hg Controls", "Program Code",
]
YEAR = 2023


def multipart_etag_and_sha256(path: str) -> tuple[str, str, int, bool]:
    digests = []
    sha = hashlib.sha256()
    size = 0
    last = b""
    with open(path, "rb") as fh:
        while True:
            block = fh.read(PART_SIZE)
            if not block:
                break
            digests.append(hashlib.md5(block).digest())
            sha.update(block)
            size += len(block)
            last = block[-1:]
    etag = hashlib.md5(b"".join(digests)).hexdigest() + "-%d" % len(digests)
    return etag, sha.hexdigest(), size, last == b"\n"


def fail(msg: str) -> None:
    print(f"INVALID: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    if len(sys.argv) != 5:
        fail("usage: validate_download.py <file> <STATE> <size_bytes> <etag>")
    path, state, size_s, etag_expected = sys.argv[1:]
    size_expected = int(size_s)

    etag, sha256, size, ends_nl = multipart_etag_and_sha256(path)
    if size != size_expected:
        fail(f"{path}: size {size} != pinned {size_expected}")
    if etag != etag_expected:
        fail(f"{path}: multipart etag {etag} != pinned {etag_expected}")
    if not ends_nl:
        fail(f"{path}: does not end with a newline (truncated?)")

    valid_dates: set[str] = set()
    day = datetime.date(YEAR, 1, 1)
    while day.year == YEAR:
        valid_dates.add(day.isoformat())
        day += datetime.timedelta(days=1)

    rows = 0
    units: set[tuple[str, str]] = set()
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != EXPECTED_HEADER:
            fail(f"{path}: header mismatch: {header!r}")
        for lineno, row in enumerate(reader, start=2):
            if len(row) != 32:
                fail(f"{path}:{lineno}: {len(row)} fields")
            if row[0] != state:
                fail(f"{path}:{lineno}: State {row[0]!r} != {state}")
            if row[5] not in valid_dates:
                fail(f"{path}:{lineno}: Date {row[5]!r} not a {YEAR} date")
            if row[6] not in HOURS:
                fail(f"{path}:{lineno}: Hour {row[6]!r}")
            if not row[2].isdigit() or not row[3]:
                fail(f"{path}:{lineno}: bad Facility ID / Unit ID {row[2]!r}/{row[3]!r}")
            units.add((row[2], row[3]))
            rows += 1
    if rows < 8760:
        fail(f"{path}: only {rows} data rows")
    print(f"ok state={state} bytes={size} etag={etag} sha256={sha256} rows={rows} units={len(units)}")


HOURS = {str(h) for h in range(24)}

if __name__ == "__main__":
    main()
