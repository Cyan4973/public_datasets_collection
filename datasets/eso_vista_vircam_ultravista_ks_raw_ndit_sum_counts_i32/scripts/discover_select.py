#!/usr/bin/env python3
"""Fixed, header-metadata-only frame selection for the UltraVISTA Ks raw-frame recipe.

Input: the ESO TAP CSV written by discover.sh (dbo.raw rows). Output (stdout,
TSV): for each selected month, the month, its rank, and an ordered list of
candidate dp_ids (the primary pick first, then fallbacks).

Rule (decided before any pixel content was looked at; uses TAP columns only):
  1. keep rows with instrument VIRCAM, dp_cat SCIENCE, filter_path Ks,
     det_dit 10.0, det_ndit 6, prog_id starting with 179.A-2005 (UltraVISTA)
     or 198.A-2003 (Completing the legacy of UltraVISTA);
  2. group by calendar month of the dp_id timestamp (UTC), sort months;
  3. with M months and N = 40 targets, take month indices
     round(i * (M - 1) / (N - 1)) for i = 0 .. N-1 (evenly spread over the
     whole 2009-12 .. 2021-11 survey span, first and last month included);
  4. in each selected month sort rows by dp_id and pick the middle row
     (index len // 2); fallbacks, used only if the header check in
     discover.sh rejects the pick, are the next rows by distance from the
     middle (middle+1, middle-1, middle+2, ...).
No sky level, pixel statistic or image property enters the selection.
"""

from __future__ import annotations

import csv
import sys

N_TARGETS = 40
PROGRAMMES = ("179.A-2005", "198.A-2003")
N_FALLBACK = 6


def main() -> None:
    rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline="")))
    keep = []
    for r in rows:
        try:
            ok = (r["instrument"] == "VIRCAM" and r["dp_cat"] == "SCIENCE" and r["filter_path"] == "Ks"
                  and abs(float(r["det_dit"]) - 10.0) < 1e-9 and int(float(r["det_ndit"])) == 6
                  and r["prog_id"].startswith(PROGRAMMES) and r["dp_id"].startswith("VCAM."))
        except (KeyError, ValueError):
            ok = False
        if ok:
            keep.append(r)
    if len({r["dp_id"] for r in keep}) != len(keep):
        raise SystemExit("discover_select: duplicate dp_id in TAP result")
    months: dict[str, list[str]] = {}
    for r in keep:
        months.setdefault(r["dp_id"][5:12], []).append(r["dp_id"])
    order = sorted(months)
    m = len(order)
    if m < N_TARGETS:
        raise SystemExit(f"discover_select: only {m} months")
    picks = sorted({round(i * (m - 1) / (N_TARGETS - 1)) for i in range(N_TARGETS)})
    if len(picks) != N_TARGETS:
        raise SystemExit("discover_select: month indices collided")
    print(f"# rows={len(rows)} kept={len(keep)} months={m} first={order[0]} last={order[-1]}", file=sys.stderr)
    for rank, idx in enumerate(picks):
        month = order[idx]
        ids = sorted(months[month])
        mid = len(ids) // 2
        cand = [ids[mid]]
        k = 1
        while len(cand) < min(N_FALLBACK, len(ids)):
            for j in (mid + k, mid - k):
                if 0 <= j < len(ids) and len(cand) < N_FALLBACK:
                    cand.append(ids[j])
            k += 1
        print(f"{month}\t{rank}\t{len(ids)}\t{','.join(cand)}")


if __name__ == "__main__":
    main()
