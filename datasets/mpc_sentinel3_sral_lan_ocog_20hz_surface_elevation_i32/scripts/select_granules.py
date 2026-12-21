#!/usr/bin/env python3
"""Deterministic granule selection from one Planetary Computer STAC search page.

Usage: select_granules.py <search.json>  -> TSV rows on stdout (no header)

The page is the result of one STAC POST /search on collection
sentinel-3-sral-lan-l2-netcdf for the UTC window [YYYY-MM-01, YYYY-MM-11)
with the CQL2 filter s3:continental_ice >= 30 AND
s3:processing_timeliness = 'NT' (see discover.sh).  Rules:

* keep items with s3:processing_timeliness == NT, s3:sar_mode == 100,
  s3:continental_ice >= 30, a standard-measurement asset whose .SEN3 name
  ends in ``_O_NT_004.SEN3`` (processing baseline 004 only), a positive
  file:size and an MD5 file:checksum;
* drop reprocessing duplicates: the key is (platform, cycle, relative orbit,
  orbit state).  The relative orbit counts full orbits, so the ascending and
  descending half-orbits of one orbit are two distinct granules; two products
  with the same key would be the same half-orbit processed twice, and the one
  with the latest creation time in the product name is kept;
* take PER_PLATFORM items for Sentinel-3A and PER_PLATFORM for Sentinel-3B,
  sorted by start_datetime, at evenly spaced positions floor((j + 0.5) * n / k),
  so granules spread over the 10-day window (and over Antarctic and
  Greenland crossings, ascending and descending).
"""
from __future__ import annotations

import json
import re
import sys

PER_PLATFORM = 5
MIN_CONTINENTAL_ICE = 30.0
SEN3_RE = re.compile(
    r"^(S3[AB])_SR_2_LAN____(\d{8}T\d{6})_(\d{8}T\d{6})_(\d{8}T\d{6})_(\d{4})_(\d{3})_(\d{3})_{6}([A-Z0-9]{3})_O_NT_(004)\.SEN3$"
)
HREF_PREFIX = "https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_LAN___/"


def main() -> None:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC page has a next link: window too wide, results would be truncated")
    best: dict[tuple, tuple] = {}
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("standard-measurement")
        if asset is None or p.get("platform") not in ("Sentinel-3A", "Sentinel-3B"):
            continue
        if p.get("s3:processing_timeliness") != "NT" or float(p.get("s3:sar_mode", -1)) != 100.0:
            continue
        if float(p.get("s3:continental_ice", -1)) < MIN_CONTINENTAL_ICE:
            continue
        href = asset["href"]
        if not href.startswith(HREF_PREFIX) or not href.endswith("/standard_measurement.nc"):
            continue
        sen3 = href.split("/")[-2]
        m = SEN3_RE.match(sen3)
        if not m:
            continue
        checksum = str(asset.get("file:checksum", ""))
        size = int(asset.get("file:size", 0) or 0)
        if not re.fullmatch(r"[0-9a-f]{32}", checksum) or size <= 0:
            continue
        key = (p["platform"], m.group(6), m.group(7), p["sat:orbit_state"])
        rank = m.group(4)  # creation time
        if key not in best or rank > best[key][0]:
            best[key] = (rank, feat, m)
    rows = []
    for platform in ("Sentinel-3A", "Sentinel-3B"):
        items = sorted((v for k, v in best.items() if k[0] == platform),
                       key=lambda v: v[1]["properties"]["start_datetime"])
        n = len(items)
        if n < PER_PLATFORM:
            raise SystemExit(f"only {n} eligible {platform} items, need {PER_PLATFORM}")
        for j in range(PER_PLATFORM):
            _rank, feat, m = items[int((j + 0.5) * n / PER_PLATFORM)]
            p = feat["properties"]
            a = feat["assets"]["standard-measurement"]
            rows.append((p["start_datetime"], [
                feat["id"], p["platform"], p["start_datetime"], p["end_datetime"], p["sat:orbit_state"],
                str(p["sat:absolute_orbit"]), m.group(6), str(p["sat:relative_orbit"]), m.group(9),
                f'{float(p["s3:continental_ice"]):g}', f'{float(p.get("s3:open_ocean", -1)):g}',
                a["href"], str(int(a["file:size"])), a["file:checksum"],
            ]))
    for _start, row in sorted(rows):
        print("\t".join(row))


if __name__ == "__main__":
    main()
