#!/usr/bin/env python3
"""Deterministic granule selection from one month of Planetary Computer STAC results.

Usage: select_granules.py <search.json> <month YYYY-MM>  -> TSV rows on stdout

Rules (documented in README.md / manifest.toml):
* collection sentinel-3-slstr-lst-l2-netcdf, one calendar month per search,
  server-side query platform == Sentinel-3A, sat:orbit_state == descending
  (the daytime half-orbit of the 10:00 LTDN sun-synchronous orbit),
  15 <= eo:cloud_cover <= 85, bbox [-180, -62, 180, 62];
* client-side: the same predicates re-checked, s3:processing_timeliness NT,
  slstr-flags-in asset href ending ``_PS1_O_NT_004.SEN3/flags_in.nc``
  (Sentinel-3A, PS1 processing centre, baseline 004), flags_in s3:shape
  [1200..1202, 1500] (full 3-minute frame; shorter end-of-dump frames are
  dropped), an MD5 file:checksum and a file:size;
* latitude band from the bbox centre latitude: B0 [-60,-30), B1 [-30,0),
  B2 [0,30), B3 [30,60); items whose centre falls outside +-60 are dropped;
* within each (month, band) cell rank by sha256(item id) (a fixed pseudo-random
  order, so the pick is spread over days, orbits and surfaces rather than
  biased to one cloud fraction) and emit the first PER_CELL items.  Rank 1 is
  the cell's sample; ranks 2..PER_CELL are documented backups used by build.sh
  only when the better-ranked granules fail the day / content rule.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

CLOUD_RANGE = (15.0, 85.0)
BANDS = ((-60.0, -30.0), (-30.0, 0.0), (0.0, 30.0), (30.0, 60.0))
PER_CELL = 3
ROWS = (1200, 1201, 1202)
COLUMNS = 1500
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/SLSTR/SL_2_LST___/\d{4}/\d{2}/\d{2}/"
    r"S3A_SL_2_LST____\d{8}T\d{6}_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_PS1_O_NT_004\.SEN3/flags_in\.nc$"
)


def main() -> None:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    month = sys.argv[2]
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC search paginated; shard the month")
    cells: dict[int, list] = {i: [] for i in range(len(BANDS))}
    seen = set()
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("slstr-flags-in")
        if asset is None or feat["id"] in seen:
            continue
        seen.add(feat["id"])
        if p.get("platform") != "Sentinel-3A" or p.get("sat:orbit_state") != "descending":
            continue
        if p.get("s3:processing_timeliness") != "NT" or not p.get("start_datetime", "").startswith(month):
            continue
        cloud = float(p.get("eo:cloud_cover", -1))
        if not (CLOUD_RANGE[0] <= cloud <= CLOUD_RANGE[1]):
            continue
        if not HREF_RE.match(asset["href"]):
            continue
        shape = asset.get("s3:shape")
        if not (isinstance(shape, list) and len(shape) == 2 and shape[0] in ROWS and shape[1] == COLUMNS):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", str(asset.get("file:checksum", ""))) or not int(asset.get("file:size", 0)):
            continue
        bbox = feat["bbox"]
        lat = (float(bbox[1]) + float(bbox[3])) / 2.0
        for i, (lo, hi) in enumerate(BANDS):
            if lo <= lat < hi:
                cells[i].append((hashlib.sha256(feat["id"].encode()).hexdigest(), lat, feat))
                break
    counts = []
    for band, items in cells.items():
        items.sort(key=lambda t: t[0])
        counts.append(len(items))
        if len(items) < PER_CELL:
            raise SystemExit(f"month {month} band B{band}: only {len(items)} eligible items")
        for rank, (_h, lat, feat) in enumerate(items[:PER_CELL], start=1):
            p = feat["properties"]
            a = feat["assets"]["slstr-flags-in"]
            print("\t".join([
                month, f"B{band}", str(rank), feat["id"], p["start_datetime"], str(p["sat:absolute_orbit"]),
                str(p["sat:relative_orbit"]), f"{lat:.4f}", f'{float(p.get("s3:land", 0)):.3f}',
                f'{float(p["eo:cloud_cover"]):.3f}', f'{a["s3:shape"][0]}x{a["s3:shape"][1]}',
                a["href"], str(int(a["file:size"])), a["file:checksum"],
            ]))
    print(f"eligible_per_band={counts}", file=sys.stderr)


if __name__ == "__main__":
    main()
