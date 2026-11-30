#!/usr/bin/env python3
"""Select the pinned BOTPTA301 day files from saved OOI directory listings.

Usage: select_days.py LISTING_HTML... > selection.tsv

Eligible file: BOTPTA301_10.31.6.5_9338_YYYYMMDDT0000_UTC.dat (a log opened at
00:00 UTC, not a mid-day restart), listed size >= 100M, and closed by the port
agent at the end of its day (listing time 23:5x on the file date or 00:0x on
the next date). Window 2021-02-01 .. 2024-08-31: the 20 Hz NANO,P era (from
2024-09 the same instrument logs NANO,P at 1 Hz, ~16 MB/day, a different
cadence regime that is excluded). Targets are the 15th of every second month
(2021-02, 2021-04, ..., 2024-08: 22 targets); an ineligible target is replaced
by the next eligible day of the same month. Prints day, filename, month dir.
"""
import re
import sys
from datetime import date, datetime, timedelta

ROW = re.compile(
    r'href="(BOTPTA301_10\.31\.6\.5_9338_(\d{4})(\d\d)(\d\d)T0000_UTC\.dat)">[^<]*</a>\s+'
    r'(\d{4}-\d\d-\d\d) (\d\d):(\d\d)\s+([0-9.]+)([KMG])'
)
FIRST = date(2021, 2, 1)
LAST = date(2024, 8, 31)


def targets():
    y, m = 2021, 2
    while date(y, m, 15) <= LAST:
        yield date(y, m, 15)
        m += 2
        if m > 12:
            y, m = y + 1, m - 12


def main() -> int:
    eligible = {}
    for path in sys.argv[1:]:
        text = open(path, encoding="utf-8", errors="replace").read()
        for m in ROW.finditer(text):
            fname, y, mo, d, ldate, hh, mm, size, unit = m.groups()
            day = date(int(y), int(mo), int(d))
            if not (FIRST <= day <= LAST):
                continue
            if unit != "M" or float(size) < 100:
                continue
            closed = datetime.strptime(f"{ldate} {hh}:{mm}", "%Y-%m-%d %H:%M")
            end = datetime(day.year, day.month, day.day) + timedelta(days=1)
            if not (end - timedelta(minutes=10) <= closed <= end + timedelta(minutes=10)):
                continue
            eligible[day] = fname
    chosen = []
    for t in targets():
        c = t
        while c.month == t.month and c not in eligible:
            c += timedelta(days=1)
        if c.month != t.month:
            print(f"no eligible day for target {t}", file=sys.stderr)
            return 1
        chosen.append(c)
    print(f"eligible={len(eligible)} chosen={len(chosen)}", file=sys.stderr)
    for c in chosen:
        print(f"{c.strftime('%Y%m%d')}\t{eligible[c]}\t{c.strftime('%Y/%m')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
