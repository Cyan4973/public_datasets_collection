#!/usr/bin/env python3
"""Apply the pinned frame-selection rule to an ESO TAP (dbo.raw) CSV result.

Rule: target days are the 15th of every even month (Feb, Apr, Jun, Aug, Oct, Dec) from
2018-04 to 2022-12. For each target, take the first row (dp_id order = time order) with
tpl_expno = 1 (first exposure of a HARPS_ech_cal_tunAB sequence), ins_mode = HARPS,
date_obs on or after the 15th and still within the same calendar month. Targets without
such a row are skipped (reported), never padded from another month.

Usage: discover_select.py <tap.csv>   -> prints "target<TAB>dp_id<TAB>date_obs<TAB>exposure<TAB>tpl_start<TAB>tpl_nexp"
"""
from __future__ import annotations

import csv
import sys

YEARS = range(2018, 2023)
MONTHS = (2, 4, 6, 8, 10, 12)
FIRST_DP = "HARPS.2018-04-05T20:46:51.705"  # first row of the TAP result (2018-01-01..2022-12-31)


def main() -> int:
    with open(sys.argv[1], newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) < 5000 or rows[0]["dp_id"] != FIRST_DP:
        raise SystemExit(f"unexpected TAP result: {len(rows)} rows, first {rows[0]['dp_id'] if rows else None}")
    rows.sort(key=lambda r: r["dp_id"])
    for year in YEARS:
        for month in MONTHS:
            target = f"{year}-{month:02d}-15"
            if target < "2018-04-15":
                continue
            hit = next(
                (r for r in rows
                 if r["date_obs"] >= target and r["date_obs"][:7] == target[:7]
                 and r["tpl_expno"] == "1" and r["ins_mode"] == "HARPS"),
                None,
            )
            if hit is None:
                print(f"skip {target}: no first-of-sequence 25 s HAM flat on/after the 15th", file=sys.stderr)
                continue
            print("\t".join((target, hit["dp_id"], hit["date_obs"], hit["exposure"], hit["tpl_start"], hit["tpl_nexp"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
