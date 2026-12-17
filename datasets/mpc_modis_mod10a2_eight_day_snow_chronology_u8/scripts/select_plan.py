#!/usr/bin/env python3
"""Deterministic download plan for mpc_modis_mod10a2_eight_day_snow_chronology_u8.

Reads the probe table written by probe.py (scripts/probe_candidates.tsv) and
writes the pinned download plan (sources.tsv). verify.sh imports select()
and re-derives the plan, so sources.tsv must always equal
select(probe table).

Candidate pool, fixed before any pixel data was read:
  * every Terra MOD10A2.061 item in MODIS sinusoidal rows v02-v04 (about
    40-70 N; the product has 60 land tiles there, h06-h29);
  * six 8-day periods, every fourth period, 32 days apart, across the
    2023/24 Northern-Hemisphere snow season: start dates 2023-11-01,
    2023-12-03, 2024-01-01, 2024-02-02, 2024-03-05, 2024-04-06;
  * 360 items in all, each with a valid header (structure and metadata).

Stage 1 (this script, the download plan): keep an item when the zero
fraction of its 300x300 overview is <= 0.40.

Stage 2 (build.sh, on the full-resolution grid; see scripts/rule.py):
keep a downloaded item when its zero fraction is <= 0.60, its most common
value covers < 80% of cells, and it holds >= 32 distinct values.

Why stage 1 uses the overview, and why 0.40:
  The overview is average-resampled. Averaging a block that holds any
  nonzero value gives a nonzero result, so the overview zero fraction is a
  lower bound of the full-resolution zero fraction. On 12 calibration tiles
  it read 0.03-0.25 lower than the full grid. An overview value <= 0.40 is
  therefore a cheap necessary pre-screen for the full-resolution
  zero <= 0.60 rule. The 0.40 threshold was set after inspecting the
  header/overview probe table. It bounds the output by construction: at
  most 148 items x 5,760,000 bytes = 852,480,000 bytes, below the
  1,000,000,000-byte cap, even if every item passes stage 2. With 0.50 or
  0.60 the bound would have been 182 or 207 items, which could exceed the
  cap. No item was added or removed by hand. There is no ranking and no
  capping.

Usage: select_plan.py PROBE.tsv OUT_SOURCES.tsv
"""
from __future__ import annotations

import csv
import math
import sys

PERIOD_STARTS = ["2023-11-01", "2023-12-03", "2024-01-01", "2024-02-02", "2024-03-05", "2024-04-06"]
ROWS = {2, 3, 4}
MAX_OV_ZERO_FRACTION = 0.40
COLUMNS = [
    "period_start", "period_end", "doy", "tile", "center_lat", "center_lon", "item_id",
    "production_datetime", "size_bytes", "content_md5_hex", "ov_zero_fraction",
    "hdr_snow_cover_percent", "hdr_cloud_percent", "url",
]


def tile_center(tile: str) -> tuple[float, float]:
    """Center of a MODIS sinusoidal 10x10 degree tile (lat, lon in degrees)."""
    h, v = int(tile[1:3]), int(tile[4:6])
    lat = 85.0 - 10.0 * v
    lon = (h - 18 + 0.5) * 10.0 / math.cos(math.radians(lat))
    return lat, lon


def select(candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    plan = []
    for r in candidates:
        if r["period_start"] not in PERIOD_STARTS or int(r["tile"][4:6]) not in ROWS:
            continue
        if r["struct_ok"] != "1" or r["meta_ok"] != "1" or not r["item_id"].startswith("MOD10A2."):
            continue
        if float(r["ov_zero_fraction"]) > MAX_OV_ZERO_FRACTION:
            continue
        lat, lon = tile_center(r["tile"])
        plan.append({
            "period_start": r["period_start"], "period_end": r["period_end"], "doy": r["doy"],
            "tile": r["tile"], "center_lat": f"{lat:.1f}", "center_lon": f"{lon:.1f}",
            "item_id": r["item_id"], "production_datetime": r["production_datetime"],
            "size_bytes": r["size_bytes"], "content_md5_hex": r["md5_hex"],
            "ov_zero_fraction": r["ov_zero_fraction"],
            "hdr_snow_cover_percent": r["hdr_snowcoverpercent"],
            "hdr_cloud_percent": r["hdr_cloudpercent"],
            "url": r["href"],
        })
    plan.sort(key=lambda r: (r["period_start"], r["tile"]))
    return plan


def read_tsv(path: str) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> None:
    probe_path, out_path = sys.argv[1], sys.argv[2]
    plan = select(read_tsv(probe_path))
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(plan)
    total = sum(int(r["size_bytes"]) for r in plan)
    print(f"selected {len(plan)} items, {len({r['tile'] for r in plan})} tiles, {total} bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
