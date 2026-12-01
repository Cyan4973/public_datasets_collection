#!/usr/bin/env python3
"""Deterministic granule selection from one month of Planetary Computer STAC results.

Usage: select_granules.py <month_index> <search.json>  -> TSV rows on stdout

Rules (documented in README.md / manifest.toml):
* collection sentinel-3-olci-wfr-l2-netcdf, one calendar month per search,
  server-side query s3:saline_water >= 80, eo:cloud_cover <= 20,
  s3:processing_timeliness == NT;
* client-side: s3:land == 0 (open ocean, no land in the frame), platform
  Sentinel-3A or 3B, chl-oc4me asset href ending
  ``_MAR_O_NT_003.SEN3/chl_oc4me.nc`` (collection-3 baseline, NT), s3:shape
  [4090 or 4091, 4865], an MD5 file:checksum and a file:size;
* even month index -> 2 Sentinel-3A + 1 Sentinel-3B, odd -> 1 A + 2 B;
* within each platform, sort by UTC time of day of start_datetime (a proxy
  for longitude, i.e. ocean basin, for these sun-synchronous daytime frames;
  ties broken by item id) and take evenly spaced positions
  floor((j + 0.5) * n / k).
"""
from __future__ import annotations

import json
import re
import sys

MIN_SALINE = 80.0
MAX_CLOUD = 20.0
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_WFR___/\d{4}/\d{2}/\d{2}/"
    r"S3[AB]_OL_2_WFR____\d{8}T\d{6}_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_MAR_O_NT_003\.SEN3/chl_oc4me\.nc$"
)


def time_of_day(iso: str) -> str:
    return iso.split("T", 1)[1]


def main() -> None:
    month_index = int(sys.argv[1])
    doc = json.load(open(sys.argv[2], encoding="utf-8"))
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC search paginated; raise limit")
    by_platform: dict[str, list[dict]] = {"Sentinel-3A": [], "Sentinel-3B": []}
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("chl-oc4me")
        if asset is None or p.get("platform") not in by_platform:
            continue
        if p.get("s3:processing_timeliness") != "NT":
            continue
        if float(p.get("s3:saline_water", -1)) < MIN_SALINE or float(p.get("eo:cloud_cover", 101)) > MAX_CLOUD:
            continue
        if float(p.get("s3:land", -1)) != 0.0:
            continue
        if not HREF_RE.match(asset["href"]):
            continue
        shape = asset.get("s3:shape")
        if not (isinstance(shape, list) and len(shape) == 2 and shape[0] in (4090, 4091) and shape[1] == 4865):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", str(asset.get("file:checksum", ""))) or not int(asset.get("file:size", 0)):
            continue
        by_platform[p["platform"]].append(feat)
    want = {"Sentinel-3A": 2, "Sentinel-3B": 1} if month_index % 2 == 0 else {"Sentinel-3A": 1, "Sentinel-3B": 2}
    rows = []
    for platform, k in want.items():
        items = sorted(by_platform[platform], key=lambda f: (time_of_day(f["properties"]["start_datetime"]), f["id"]))
        n = len(items)
        if n < k:
            raise SystemExit(f"only {n} eligible {platform} items, need {k}")
        for j in range(k):
            feat = items[int((j + 0.5) * n / k)]
            p = feat["properties"]
            a = feat["assets"]["chl-oc4me"]
            rows.append((p["start_datetime"], [
                feat["id"], p["platform"], p["start_datetime"], str(p["sat:absolute_orbit"]),
                str(p["sat:relative_orbit"]), f'{float(p["s3:saline_water"]):g}', f'{float(p["eo:cloud_cover"]):g}',
                f'{float(p["s3:invalid"]):g}', f'{a["s3:shape"][0]}x{a["s3:shape"][1]}',
                a["href"], str(int(a["file:size"])), a["file:checksum"],
            ]))
    for _start, row in sorted(rows):
        print("\t".join(row))


if __name__ == "__main__":
    main()
