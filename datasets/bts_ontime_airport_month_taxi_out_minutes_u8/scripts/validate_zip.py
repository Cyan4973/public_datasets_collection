#!/usr/bin/env python3
"""Semantic validation of one BTS PREZIP monthly On-Time Performance zip.

Usage: validate_zip.py <zip_path> <year> <month>

Checks (stdlib only):
  * the file starts with the ZIP local-header magic (rejects HTML error pages
    that transtats can serve with HTTP 200);
  * the archive members are exactly the month's CSV plus the BTS readme.html;
  * the CSV member's CRC-32 is intact (full streaming decompression);
  * the quoted CSV header contains every column the build uses;
  * the first data rows carry the expected Year/Month.
"""
from __future__ import annotations

import csv
import io
import sys
import zipfile
import zlib

REQUIRED_COLUMNS = (
    "Year", "Month", "FlightDate", "Origin", "CRSDepTime", "DepTime",
    "DepDelay", "TaxiOut", "Cancelled", "Diverted",
)


def member_name(year: int, month: int) -> str:
    return f"On_Time_Reporting_Carrier_On_Time_Performance_(1987_present)_{year}_{month}.csv"


def main() -> int:
    path, year, month = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    with open(path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            raise SystemExit(f"{path}: not a ZIP archive (missing PK local-header magic)")
    csv_name = member_name(year, month)
    with zipfile.ZipFile(path) as zf:
        names = sorted(zf.namelist())
        if names != sorted([csv_name, "readme.html"]):
            raise SystemExit(f"{path}: unexpected members {names}")
        info = zf.getinfo(csv_name)
        if info.file_size < 50_000_000:
            raise SystemExit(f"{path}: CSV member implausibly small ({info.file_size} bytes)")
        crc = 0
        total = 0
        with zf.open(info) as raw:
            head = raw.read(1 << 20)
            crc = zlib.crc32(head, crc)
            total += len(head)
            while True:
                chunk = raw.read(1 << 22)
                if not chunk:
                    break
                crc = zlib.crc32(chunk, crc)
                total += len(chunk)
        if total != info.file_size or (crc & 0xFFFFFFFF) != info.CRC:
            raise SystemExit(f"{path}: CSV member CRC/size mismatch")
    text = head.decode("latin-1")
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    missing = [c for c in REQUIRED_COLUMNS if header.count(c) != 1]
    if missing:
        raise SystemExit(f"{path}: header lacks unique columns {missing}")
    ix = {name: i for i, name in enumerate(header)}
    checked = 0
    for row in reader:
        if len(row) != len(header):
            break  # last, truncated line of the 1 MiB head
        if int(row[ix["Year"]]) != year or int(row[ix["Month"]]) != month:
            raise SystemExit(f"{path}: row Year/Month {row[ix['Year']]}/{row[ix['Month']]} != {year}/{month}")
        checked += 1
        if checked >= 1000:
            break
    if checked < 1000:
        raise SystemExit(f"{path}: fewer than 1000 parseable rows in the head")
    print(f"zip_ok path={path} csv_bytes={info.file_size} crc={info.CRC:08x} header_columns={len(header)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
