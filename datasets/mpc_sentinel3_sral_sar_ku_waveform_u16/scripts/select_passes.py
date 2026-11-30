#!/usr/bin/env python3
"""Deterministic pass selection from Planetary Computer STAC search pages.

Usage: select_passes.py <month_index> <search.json>  -> TSV rows on stdout

Rules (documented in README.md / manifest.toml):
* collection sentinel-3-sral-wat-l2-netcdf, one UTC day (the 15th) per month;
* keep items with s3:processing_timeliness == NT, s3:sar_mode == 100,
  s3:open_ocean >= 90, processing baseline G62 (``..._G62.SEN3`` href) and an
  enhanced-measurement asset with file:size and an MD5 file:checksum;
* even month index -> 2 Sentinel-3A + 1 Sentinel-3B, odd -> 1 A + 2 B;
* within each platform, sort by start_datetime and take evenly spaced
  positions floor((j + 0.5) * n / k), so passes spread over the day (and over
  ascending/descending half-orbits and ocean basins).
"""
from __future__ import annotations

import json
import re
import sys

MIN_OPEN_OCEAN = 90.0


def main() -> None:
    month_index = int(sys.argv[1])
    doc = json.load(open(sys.argv[2], encoding="utf-8"))
    by_platform: dict[str, list[dict]] = {"Sentinel-3A": [], "Sentinel-3B": []}
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("enhanced-measurement")
        if asset is None or p.get("platform") not in by_platform:
            continue
        href = asset["href"]
        if p.get("s3:processing_timeliness") != "NT" or float(p.get("s3:sar_mode", -1)) != 100.0:
            continue
        if float(p.get("s3:open_ocean", -1)) < MIN_OPEN_OCEAN:
            continue
        if not re.search(r"_MAR_O_NT_G62\.SEN3/S3[AB]_SR_2_WAT_ENH__NT_[^/]+_G62\.nc$", href):
            continue
        checksum = str(asset.get("file:checksum", ""))
        if not re.fullmatch(r"[0-9a-f]{32}", checksum) or not int(asset.get("file:size", 0)):
            continue
        by_platform[p["platform"]].append(feat)
    want = {"Sentinel-3A": 2, "Sentinel-3B": 1} if month_index % 2 == 0 else {"Sentinel-3A": 1, "Sentinel-3B": 2}
    rows = []
    for platform, k in want.items():
        items = sorted(by_platform[platform], key=lambda f: f["properties"]["start_datetime"])
        n = len(items)
        if n < k:
            raise SystemExit(f"only {n} eligible {platform} items, need {k}")
        for j in range(k):
            feat = items[int((j + 0.5) * n / k)]
            p = feat["properties"]
            a = feat["assets"]["enhanced-measurement"]
            rows.append((p["start_datetime"], [
                feat["id"], p["platform"], p["start_datetime"], p["end_datetime"],
                p["sat:orbit_state"], str(p["sat:absolute_orbit"]), str(p["sat:relative_orbit"]),
                f'{float(p["s3:open_ocean"]):g}', a["href"], str(int(a["file:size"])), a["file:checksum"],
            ]))
    for _start, row in sorted(rows):
        print("\t".join(row))


if __name__ == "__main__":
    main()
