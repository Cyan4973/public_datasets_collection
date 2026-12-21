#!/usr/bin/env python3
"""Deterministic granule selection from one month of Planetary Computer STAC results.

Usage: select_granules.py <search.json>  -> TSV rows (rank 1 and rank 2) on stdout

Rules (documented in README.md / manifest.toml):
* collection sentinel-3-olci-lfr-l2-netcdf, one calendar month per search,
  server-side query platform == Sentinel-3A, sat:orbit_state == descending
  (the daytime half-orbit of the 10:00 LTDN sun-synchronous orbit),
  s3:land >= 50, 20 <= eo:cloud_cover <= 50;
* client-side: the same predicates re-checked, s3:saline_water <= 5 (land
  frames, not coastal-sea frames), s3:processing_timeliness NT, lqsf asset
  href ending ``_PS1_O_NT_003.SEN3/lqsf.nc`` (Sentinel-3A, collection-3
  baseline, NT), lqsf s3:shape [4090 or 4091, 4865] (full 3-minute dump), an
  MD5 file:checksum and a file:size;
* rank by (s3:land descending, eo:cloud_cover ascending, item id) and emit the
  first two: rank 1 is the month's sample, rank 2 its documented backup, used
  by build.sh only when rank 1 fails the content rule (modal word share
  > 0.70, share of words >= 2**16 < 0.05, or < 20 distinct words).

Why partly cloudy land and not simply the highest land fraction: probes on
2026-01-02 and 2026-07-24 (s3:land 96, cloud 0, Sahara) gave a single word
(0x142004) covering 68-75 % of the granule with only 27-53 distinct words;
s3:land and eo:cloud_cover are complementary in this catalogue, so requiring
some cloud is what brings the cloud / cloud-margin / ambiguous / snow / water
classes into a land-dominant frame.
"""
from __future__ import annotations

import json
import re
import sys

MIN_LAND = 50.0
CLOUD_RANGE = (20.0, 50.0)
MAX_SALINE = 5.0
PER_MONTH = 2
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_LFR___/\d{4}/\d{2}/\d{2}/"
    r"S3A_OL_2_LFR____\d{8}T\d{6}_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_PS1_O_NT_003\.SEN3/lqsf\.nc$"
)


def main() -> None:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC search paginated; raise limit")
    eligible = []
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("lqsf")
        if asset is None or p.get("platform") != "Sentinel-3A" or p.get("sat:orbit_state") != "descending":
            continue
        if p.get("s3:processing_timeliness") != "NT":
            continue
        land, cloud = float(p.get("s3:land", -1)), float(p.get("eo:cloud_cover", -1))
        if land < MIN_LAND or not (CLOUD_RANGE[0] <= cloud <= CLOUD_RANGE[1]):
            continue
        if float(p.get("s3:saline_water", 101)) > MAX_SALINE:
            continue
        if not HREF_RE.match(asset["href"]):
            continue
        shape = asset.get("s3:shape")
        if not (isinstance(shape, list) and len(shape) == 2 and shape[0] in (4090, 4091) and shape[1] == 4865):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", str(asset.get("file:checksum", ""))) or not int(asset.get("file:size", 0)):
            continue
        eligible.append(feat)
    eligible.sort(key=lambda f: (-float(f["properties"]["s3:land"]), float(f["properties"]["eo:cloud_cover"]), f["id"]))
    if len(eligible) < PER_MONTH:
        raise SystemExit(f"only {len(eligible)} eligible items")
    for rank, feat in enumerate(eligible[:PER_MONTH], start=1):
        p = feat["properties"]
        a = feat["assets"]["lqsf"]
        print("\t".join([
            feat["id"], str(rank), p["start_datetime"], str(p["sat:absolute_orbit"]), str(p["sat:relative_orbit"]),
            f'{float(p["s3:land"]):g}', f'{float(p["eo:cloud_cover"]):g}', f'{float(p["s3:saline_water"]):g}',
            f'{float(p["s3:fresh_inland_water"]):g}', f'{a["s3:shape"][0]}x{a["s3:shape"][1]}',
            a["href"], str(int(a["file:size"])), a["file:checksum"],
        ]))
    print(f"eligible={len(eligible)}", file=sys.stderr)


if __name__ == "__main__":
    main()
