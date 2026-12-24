#!/usr/bin/env python3
"""Deterministic granule selection from one month of Planetary Computer STAC results.

Usage: select_granules.py <search.json> <month> <sector> [<sector> ...]
       -> TSV rows (rank 1 and rank 2 for each requested sector) on stdout

Rules (documented in README.md / manifest.toml):
* collection sentinel-3-olci-lfr-l2-netcdf, one calendar month per search,
  server-side query platform == Sentinel-3A, sat:orbit_state == descending
  (the daytime half-orbit), s3:land >= 60;
* client-side: the same predicates re-checked, s3:processing_timeliness NT,
  iwv asset href ending ``_PS1_O_NT_003.SEN3/iwv.nc`` (Sentinel-3A,
  collection-3 baseline, PS1 centre, NT), iwv s3:shape [4090 or 4091, 4865]
  (complete 3-minute frame), an MD5 file:checksum and a file:size, and a bbox
  that does not cross the antimeridian;
* longitude sector of the bbox centre: AMER [-180, -20), AFR_EUR [-20, 60),
  ASIA_AUS [60, 180];
* within a (month, sector): rank by (s3:land descending, eo:cloud_cover
  ascending, item id); rank 1 is the slot's sample, rank 2 its backup, used by
  build.sh only when rank 1 fails the content rule (valid share < 0.30,
  modal share > 0.70 or < 20 distinct valid codes).
"""
from __future__ import annotations

import json
import re
import sys

MIN_LAND = 60.0
PER_SLOT = 2
SECTORS = ("AMER", "AFR_EUR", "ASIA_AUS")
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_LFR___/\d{4}/\d{2}/\d{2}/"
    r"S3A_OL_2_LFR____\d{8}T\d{6}_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_PS1_O_NT_003\.SEN3/iwv\.nc$"
)


def sector_of(bbox: list) -> str | None:
    west, _south, east, _north = bbox[:4]
    if west > east:
        return None
    lon = (west + east) / 2.0
    if -180.0 <= lon < -20.0:
        return "AMER"
    if -20.0 <= lon < 60.0:
        return "AFR_EUR"
    if 60.0 <= lon <= 180.0:
        return "ASIA_AUS"
    return None


def main() -> None:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    month = sys.argv[2]
    wanted = sys.argv[3:]
    if not wanted or any(s not in SECTORS for s in wanted):
        raise SystemExit(f"sectors must be among {SECTORS}")
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC search paginated; raise limit")
    eligible: dict[str, list] = {s: [] for s in SECTORS}
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("iwv")
        if asset is None or p.get("platform") != "Sentinel-3A" or p.get("sat:orbit_state") != "descending":
            continue
        if p.get("s3:processing_timeliness") != "NT" or not p.get("start_datetime", "").startswith(month):
            continue
        if float(p.get("s3:land", -1)) < MIN_LAND:
            continue
        if not HREF_RE.match(asset["href"]):
            continue
        shape = asset.get("s3:shape")
        if not (isinstance(shape, list) and len(shape) == 2 and shape[0] in (4090, 4091) and shape[1] == 4865):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", str(asset.get("file:checksum", ""))) or not int(asset.get("file:size", 0)):
            continue
        sec = sector_of(feat["bbox"])
        if sec is None:
            continue
        eligible[sec].append(feat)
    counts = []
    for sec in wanted:
        feats = sorted(eligible[sec], key=lambda f: (-float(f["properties"]["s3:land"]),
                                                      float(f["properties"]["eo:cloud_cover"]), f["id"]))
        counts.append(f"{sec}={len(feats)}")
        if len(feats) < PER_SLOT:
            raise SystemExit(f"{month} {sec}: only {len(feats)} eligible items")
        for rank, feat in enumerate(feats[:PER_SLOT], start=1):
            p = feat["properties"]
            a = feat["assets"]["iwv"]
            b = feat["bbox"]
            print("\t".join([
                month, sec, feat["id"], str(rank), p["start_datetime"], str(p["sat:absolute_orbit"]),
                str(p["sat:relative_orbit"]), f'{float(p["s3:land"]):g}', f'{float(p["eo:cloud_cover"]):g}',
                f'{float(p.get("s3:saline_water", -1)):g}', f'{(b[1] + b[3]) / 2:.2f}', f'{(b[0] + b[2]) / 2:.2f}',
                f'{a["s3:shape"][0]}x{a["s3:shape"][1]}', a["href"], str(int(a["file:size"])), a["file:checksum"],
            ]))
    print("eligible " + " ".join(counts), file=sys.stderr)


if __name__ == "__main__":
    main()
