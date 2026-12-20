#!/usr/bin/env python3
"""Deterministic blockface selection for the SDOT 2024 paid parking recipe.

Input: the CSV result of the per-blockface group query documented in
discover.sh (columns sourceelementkey, parkingcategory, n, mx, s, cmin, cmax),
i.e. for every (sourceelementkey, parkingcategory) of view snbb-v8b9:
row count, max(paidoccupancy), sum(paidoccupancy), min/max(parkingspacecount).

Rule (pinned):
  1. parkingcategory == 'Paid Parking' (drops Restricted Parking Zone and
     Carpool Parking keys; no key carries two categories);
  2. n >= 150,000 rows in 2024 (near-full-year blockfaces; drops blockfaces
     added, removed or re-keyed mid-year);
  3. sort by integer sourceelementkey, keep positions 0, 2, 4, ... (every
     second key).
Output: TSV on stdout with header
  sourceelementkey  year_rows  max_paidoccupancy  sum_paidoccupancy  spaces_min  spaces_max
"""
import csv
import sys

MIN_YEAR_ROWS = 150_000
STRIDE = 2


def main() -> int:
    path = sys.argv[1]
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    paid = [r for r in rows if r["parkingcategory"] == "Paid Parking" and int(r["n"]) >= MIN_YEAR_ROWS]
    paid.sort(key=lambda r: int(r["sourceelementkey"]))
    keys = [int(r["sourceelementkey"]) for r in paid]
    if len(keys) != len(set(keys)):
        raise SystemExit("duplicate sourceelementkey in group result")
    selected = paid[::STRIDE]
    out = sys.stdout
    out.write("sourceelementkey\tyear_rows\tmax_paidoccupancy\tsum_paidoccupancy\tspaces_min\tspaces_max\n")
    for r in selected:
        out.write("\t".join(str(int(r[c])) for c in ("sourceelementkey", "n", "mx", "s", "cmin", "cmax")) + "\n")
    print(f"eligible={len(paid)} selected={len(selected)} rows={sum(int(r['n']) for r in selected)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
