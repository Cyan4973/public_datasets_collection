#!/usr/bin/env python3
"""Derive sources.tsv from the probe screen (documentation; not run by build/verify).

Clear-fraction rule (computed on the DECODED Day_view_angl layer, not on
header QA percentages or STAC eo:cloud_cover):

  keep a (tile, date) iff the strict decode succeeded (IFD0 structure,
  metadata, every pixel in 0..130 or 255) and the fill (255) fraction of the
  1200x1200 grid is <= MAX_FILL_FRACTION.

Tile-dates that fail are dropped, never substituted, cropped or patched.
build.sh and verify.sh re-apply the same threshold to the real downloads and
fail if any pinned sample violates it.

Usage: select_plan.py PROBE.tsv [PROBE.tsv ...] OUT_sources.tsv
"""
from __future__ import annotations

import csv
import sys

MAX_FILL_FRACTION = 0.50
FIELDS = ["region", "area", "tile", "date", "day_of_year", "item_id", "size_bytes", "content_md5_hex",
          "probe_fill_fraction", "url"]


def main() -> None:
    *probes, out = sys.argv[1:]
    rows = []
    for p in probes:
        with open(p, encoding="utf-8", newline="") as fh:
            rows.extend(csv.DictReader(fh, delimiter="\t"))
    kept, dropped = [], []
    for r in rows:
        ok = r["decode_ok"] == "1" and float(r["fill_fraction"]) <= MAX_FILL_FRACTION
        (kept if ok else dropped).append(r)
    kept.sort(key=lambda r: (r["region"], r["tile"], r["date"]))
    keys = {(r["tile"], r["date"]) for r in kept}
    assert len(keys) == len(kept), "duplicate tile-date in probe screens"
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(FIELDS)
        for r in kept:
            w.writerow([r["region"], r["area"], r["tile"], r["date"], r["day_of_year"], r["item_id"],
                        r["size_bytes"], r["content_md5_hex"], f"{float(r['fill_fraction']):.4f}", r["url"]])
    print(f"kept={len(kept)} dropped={len(dropped)} tiles={len({r['tile'] for r in kept})} "
          f"bytes={sum(int(r['size_bytes']) for r in kept)}", file=sys.stderr)
    for r in dropped:
        print(f"dropped {r['tile']} {r['date']} fill={r['fill_fraction']} ok={r['decode_ok']} {r['error']}",
              file=sys.stderr)


if __name__ == "__main__":
    main()
