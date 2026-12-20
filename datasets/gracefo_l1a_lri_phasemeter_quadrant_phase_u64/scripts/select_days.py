#!/usr/bin/env python3
"""Deterministic day selection for gracefo_l1a_lri_phasemeter_quadrant_phase_u64.

Used by discover.sh only. download.sh and build.sh never re-select; they read
the pinned sources.tsv.

Input: the Apache directory listings of
https://isdc-data.gfz.de/grace-fo/Level-1A/JPL/INSTRUMENT/RL04/<YYYY>/ for
2019, 2020, 2021 and 2022.

Rule (documented in README.md):
  * candidates: every daily ``gracefo_1A_<YYYY-MM-DD>_RL04.ascii.LRI.tgz``
    dated 2019-01-01..2022-12-31 whose listed size is at least 90M. Tarballs
    without LRI phase data are about 11M (empty LRI1A members); partial-LRI
    days fall between. The ``noLRI`` siblings (about 400M, no LRI1A member)
    are never used.
  * minus the role-swap window SWAP_FIRST..SWAP_LAST (2022-02-22..2022-09-17),
    during which GRACE C ran the LRI as the offset-phase-locked transponder
    instead of the cavity-stabilised reference ('master'). Probed 2026-12-20
    from the LHK1A_<date>_C_04.txt housekeeping member: 'role: transponder'
    records and pdh_error_max identically 0 from 2022-02-23 (mixed day)
    through 2022-09-16 (mixed day); 'role: master' / nonzero pdh_error_max on
    2022-02-11..2022-02-21 and 2022-09-17..2022-09-24. One day of margin on
    each side.
  * sort the candidates by date and keep COUNT of them at evenly spaced
    positions round(i * (N - 1) / (COUNT - 1)), i = 0..COUNT-1.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

ROW_RE = re.compile(
    r'href="(gracefo_1A_(\d{4}-\d{2}-\d{2})_RL04\.ascii\.LRI\.tgz)">[^<]*</a>\s+'
    r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}\s+([0-9.]+)([KMG]?)\s')
FIRST_DAY = dt.date(2019, 1, 1)
LAST_DAY = dt.date(2022, 12, 31)
MIN_MIB = 90.0
SWAP_FIRST = dt.date(2022, 2, 22)
SWAP_LAST = dt.date(2022, 9, 17)
COUNT = 30


def mib(num: str, unit: str) -> float:
    v = float(num)
    return {"": v / 1048576, "K": v / 1024, "M": v, "G": v * 1024}[unit]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("listings", nargs="+", type=Path)
    args = parser.parse_args()
    found: dict[dt.date, str] = {}
    seen = 0
    for path in args.listings:
        text = path.read_text(encoding="utf-8", errors="replace")
        for name, day, num, unit in ROW_RE.findall(text):
            date = dt.date.fromisoformat(day)
            if not (FIRST_DAY <= date <= LAST_DAY):
                continue
            seen += 1
            if SWAP_FIRST <= date <= SWAP_LAST:
                continue
            if mib(num, unit) < MIN_MIB:
                continue
            if date in found and found[date] != name:
                raise SystemExit(f"duplicate LRI entry for {day}")
            found[date] = name
    days = sorted(found)
    if len(days) < COUNT:
        raise SystemExit(f"only {len(days)} candidates")
    n = len(days)
    picks = [round(i * (n - 1) / (COUNT - 1)) for i in range(COUNT)]
    if len(set(picks)) != COUNT:
        raise SystemExit("selection collision")
    print(f"listed={seen} candidates={n} first={days[0]} last={days[-1]} picked={COUNT}", file=sys.stderr)
    for k in picks:
        print(f"{k}\t{days[k].isoformat()}\t{found[days[k]]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
