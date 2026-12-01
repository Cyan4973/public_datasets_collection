#!/usr/bin/env python3
"""Semantic validation of one EIA-930 six-month BALANCE CSV.

EIA reissues these files (sizes and checksums drift), so nothing is pinned by
hash. Instead the file must be a real BALANCE table for the declared half-year:
exact required header columns, a plausible row count and BA count, Data Date
values inside the declared months, and a majority of parseable integer demand
cells. Prints one machine-readable line with the observed size, md5, row count,
and BA count for the download log.

Usage: validate_download.py <csv> <period_id> <year> <first_month> <last_month>
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import sys
from pathlib import Path

REQUIRED = [
    "Balancing Authority",
    "Data Date",
    "UTC Time at End of Hour",
    "Demand (MW)",
    "Net Generation (MW)",
    "Total Interchange (MW)",
]
MIN_BYTES = 10_000_000
MAX_BYTES = 250_000_000
MIN_ROWS = 100_000
MAX_ROWS = 1_500_000
MIN_BAS = 30
MAX_BAS = 150
MAX_BAD_FRACTION = 0.01
INT_RE = re.compile(r"^[+-]?\d+$")


def fail(message: str) -> None:
    raise SystemExit(f"INVALID: {message}")


def main() -> None:
    path = Path(sys.argv[1])
    period_id = sys.argv[2]
    year = int(sys.argv[3])
    first_month = int(sys.argv[4])
    last_month = int(sys.argv[5])

    size = path.stat().st_size
    if not MIN_BYTES <= size <= MAX_BYTES:
        fail(f"{period_id}: implausible size {size}")
    md5 = hashlib.md5()
    with path.open("rb") as handle:
        head = handle.read(4096)
        md5.update(head)
        while block := handle.read(8 * 1024 * 1024):
            md5.update(block)
    lowered = head.lower()
    if b"<html" in lowered or b"<!doctype" in lowered or head.lstrip().startswith(b"<"):
        fail(f"{period_id}: HTML payload instead of CSV")

    rows = 0
    bad_width = 0
    bad_date = 0
    demand_int = 0
    bas: set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if not header:
            fail(f"{period_id}: empty file")
        header = [h.strip() for h in header]
        for name in REQUIRED:
            if header.count(name) != 1:
                fail(f"{period_id}: header column {name!r} found {header.count(name)} times")
        col = {name: header.index(name) for name in REQUIRED}
        width = len(header)
        for row in reader:
            if not row:
                continue
            rows += 1
            if len(row) != width:
                bad_width += 1
                continue
            bas.add(row[col["Balancing Authority"]].strip())
            date = row[col["Data Date"]].strip()
            parts = date.split("/")
            try:
                month, _day, yy = (int(p) for p in parts)
                if yy != year or not first_month <= month <= last_month:
                    bad_date += 1
            except ValueError:
                bad_date += 1
            cell = row[col["Demand (MW)"]].strip().replace(",", "")
            if INT_RE.match(cell):
                demand_int += 1

    if not MIN_ROWS <= rows <= MAX_ROWS:
        fail(f"{period_id}: implausible data row count {rows}")
    if bad_width > MAX_BAD_FRACTION * rows:
        fail(f"{period_id}: {bad_width} rows with wrong column count")
    if bad_date > MAX_BAD_FRACTION * rows:
        fail(f"{period_id}: {bad_date} rows with Data Date outside {year} months {first_month}-{last_month}")
    if not MIN_BAS <= len(bas) <= MAX_BAS:
        fail(f"{period_id}: implausible balancing-authority count {len(bas)}")
    if demand_int < 0.5 * rows:
        fail(f"{period_id}: only {demand_int}/{rows} parseable integer Demand (MW) cells")
    print(
        f"validation=ok period={period_id} bytes={size} md5={md5.hexdigest()} "
        f"rows={rows} columns={width} bas={len(bas)} demand_int_cells={demand_int} "
        f"bad_width={bad_width} bad_date={bad_date}"
    )


if __name__ == "__main__":
    main()
