#!/usr/bin/env python3
"""Resolve the pinned file set from the DWD CDC frost_depth directory listing.

Usage: discover.py <listing.html> <out.tsv>

Selection rule (fixed, not content-based): every monthly archive
grids_germany_daily_frost_depth_YYYYMM.tgz with MM in {01, 02} and
YYYY in 2010..2026. Output columns: file_name, size_bytes, listing_mtime.
The listing is nginx autoindex text: '<a href="NAME">NAME</a>  DD-Mon-YYYY HH:MM:SS  SIZE'.
"""
import re
import sys

FIRST_YEAR, LAST_YEAR, MONTHS = 2010, 2026, ("01", "02")
ROW = re.compile(
    r'<a href="(grids_germany_daily_frost_depth_(\d{4})(\d{2})\.tgz)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)'
)


def main() -> int:
    listing, out = sys.argv[1], sys.argv[2]
    text = open(listing, encoding="utf-8", errors="replace").read()
    rows = []
    for m in ROW.finditer(text):
        name, year, month, mtime, size = m.groups()
        if FIRST_YEAR <= int(year) <= LAST_YEAR and month in MONTHS:
            rows.append((name, int(size), mtime))
    rows.sort()
    expected = [f"grids_germany_daily_frost_depth_{y}{m}.tgz" for y in range(FIRST_YEAR, LAST_YEAR + 1) for m in MONTHS]
    got = [r[0] for r in rows]
    if got != expected:
        missing = sorted(set(expected) - set(got))
        sys.exit(f"listing does not contain the expected 34 Jan/Feb archives; missing={missing}")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("file_name\tsize_bytes\tlisting_mtime\n")
        for name, size, mtime in rows:
            fh.write(f"{name}\t{size}\t{mtime}\n")
    print(f"discovered={len(rows)} bytes={sum(r[1] for r in rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
