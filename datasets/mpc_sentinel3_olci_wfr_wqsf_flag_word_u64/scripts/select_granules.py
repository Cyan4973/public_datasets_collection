#!/usr/bin/env python3
"""Deterministic granule selection for one water-regime slot.

Usage:
  select_granules.py body <slot>             -> STAC search JSON body on stdout
  select_granules.py rank <slot> <search.json> -> all eligible items, ranked, as TSV
  select_granules.py slots                   -> slot ids, one per line

Six slots, one per distinct water regime, each with its own region and its
own date window inside the IPF-OL-2 08.01 / OL__L2M.004.01.00 processing
period (first seen 2026-07-10; 2026-11-25 items already carry
OL__L2M.004.02.00).  The regions are disjoint seas, so no two samples can be
adjacent frames of one orbit, and the windows spread the dates from July to
November.

Common predicates (server side, re-checked client side):
  collection sentinel-3-olci-wfr-l2-netcdf, slot bbox intersection,
  sat:orbit_state descending (daytime half-orbit), s3:saline_water >= 50
  (water-dominated frame), eo:cloud_cover <= 40.
Client side only: footprint centre (vertex mean of the item geometry) inside
the slot bbox, so the frame is *in* the region rather than clipping it;
s3:processing_timeliness NT; wqsf href ending ``_MAR_O_NT_004.SEN3/wqsf.nc``;
wqsf s3:shape [4090|4091, 4865] (complete 3-minute frame; partial dumps
exist); MD5 file:checksum and file:size present.
Ranking: (eo:cloud_cover asc, s3:saline_water desc, item id).  discover.sh
walks the ranking, skips items whose header is not OL__L2M.004.01.00 /
IPF-OL-2 08.01 (not a STAC property; checked from a 64 KiB range read), and
pins the first three: rank 1 = sample, ranks 2..3 = backups used by build.sh
only when the earlier ranks fail the content rule.
"""
from __future__ import annotations

import json
import re
import sys

COLLECTION = "sentinel-3-olci-wfr-l2-netcdf"
MIN_SALINE = 50.0
MAX_CLOUD = 40.0
PER_SLOT = 3
# slot id -> (description, bbox [W, S, E, N], window start, window end (exclusive))
SLOTS = {
    "north_pacific_gyre": ("oligotrophic North Pacific subtropical gyre around Hawaii (clear blue water, sun glint)",
                           [-160.0, 10.0, -130.0, 30.0], "2026-07-10", "2026-09-10"),
    "mediterranean": ("central/eastern Mediterranean (oligotrophic basin framed by coasts and islands)",
                      [-6.0, 30.0, 36.0, 46.0], "2026-09-10", "2026-09-24"),
    "yellow_east_china_sea": ("Yellow Sea / East China Sea shelf (sediment-laden turbid coastal water)",
                              [118.0, 25.0, 128.0, 40.0], "2026-09-10", "2026-11-16"),
    "amazon_plume": ("Amazon/Para river plume and the equatorial Atlantic shelf (CDOM- and sediment-rich)",
                     [-52.0, -3.0, -42.0, 7.0], "2026-09-24", "2026-10-08"),
    "arabian_sea_gulfs": ("Arabian Sea, Gulf of Aden and Gulf of Oman (desert-dust aerosol over water)",
                          [48.0, 12.0, 62.0, 28.0], "2026-10-08", "2026-10-20"),
    "patagonian_shelf": ("Patagonian shelf and Rio de la Plata outflow in austral spring (shelf-break blooms)",
                         [-70.0, -56.0, -52.0, -36.0], "2026-10-20", "2026-11-16"),
}
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/OLCI/OL_2_WFR___/\d{4}/\d{2}/\d{2}/"
    r"S3[AB]_OL_2_WFR____\d{8}T\d{6}_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_MAR_O_NT_004\.SEN3/wqsf\.nc$"
)


def body(slot: str) -> str:
    _desc, bbox, start, end = SLOTS[slot]
    return json.dumps({
        "collections": [COLLECTION],
        "bbox": bbox,
        "datetime": f"{start}T00:00:00Z/{end}T00:00:00Z",
        "limit": 1000,
        "query": {"sat:orbit_state": {"eq": "descending"}, "s3:saline_water": {"gte": MIN_SALINE},
                  "eo:cloud_cover": {"lte": MAX_CLOUD}},
    }, sort_keys=True)


def frame_centre(feat: dict) -> tuple[float, float]:
    """Vertex mean of the item footprint (Polygon / MultiPolygon exterior
    rings), longitudes unwrapped against the running reference so that
    dateline-crossing frames stay contiguous.  (The item bbox is not used:
    for high-latitude frames it is inflated to the pole.)"""
    geom = feat["geometry"]
    if geom["type"] == "Polygon":
        rings = [geom["coordinates"][0]]
    elif geom["type"] == "MultiPolygon":
        rings = [poly[0] for poly in geom["coordinates"]]
    else:
        raise SystemExit(f"unexpected geometry {geom['type']} for {feat['id']}")
    ref = None
    lons, lats = [], []
    for ring in rings:
        for lon, lat in (pt[:2] for pt in ring):
            if ref is not None:
                while lon - ref > 180.0:
                    lon -= 360.0
                while lon - ref < -180.0:
                    lon += 360.0
            ref = lon
            lons.append(lon)
            lats.append(lat)
    lon = sum(lons) / len(lons)
    lon = (lon + 180.0) % 360.0 - 180.0
    return lon, sum(lats) / len(lats)


def centre_inside(feat: dict, bbox: list) -> bool:
    """The frame must be centred in the slot region, not merely clip it."""
    lon, lat = frame_centre(feat)
    if not (bbox[1] <= lat <= bbox[3]):
        return False
    if bbox[0] <= -180.0 and bbox[2] >= 180.0:
        return True
    return bbox[0] <= lon <= bbox[2]


def rank(slot: str, path: str) -> None:
    _desc, _bbox, start, end = SLOTS[slot]
    doc = json.load(open(path, encoding="utf-8"))
    if any(link.get("rel") == "next" for link in doc.get("links", [])):
        raise SystemExit("STAC search paginated; narrow the slot")
    eligible = []
    for feat in doc["features"]:
        p = feat["properties"]
        asset = feat["assets"].get("wqsf")
        if asset is None or p.get("sat:orbit_state") != "descending" or p.get("s3:processing_timeliness") != "NT":
            continue
        if p.get("platform") not in ("Sentinel-3A", "Sentinel-3B"):
            continue
        if not (start <= p["start_datetime"][:10] < end):
            continue
        if float(p.get("s3:saline_water", -1)) < MIN_SALINE or float(p.get("eo:cloud_cover", 101)) > MAX_CLOUD:
            continue
        if not HREF_RE.match(asset["href"]):
            continue
        shape = asset.get("s3:shape")
        if not (isinstance(shape, list) and len(shape) == 2 and shape[0] in (4090, 4091) and shape[1] == 4865):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", str(asset.get("file:checksum", ""))) or not int(asset.get("file:size", 0)):
            continue
        if not centre_inside(feat, SLOTS[slot][1]):
            continue
        eligible.append(feat)
    eligible.sort(key=lambda f: (float(f["properties"]["eo:cloud_cover"]),
                                 -float(f["properties"]["s3:saline_water"]), f["id"]))
    for pos, feat in enumerate(eligible, start=1):
        p = feat["properties"]
        a = feat["assets"]["wqsf"]
        print("\t".join([
            slot, feat["id"], str(pos), p["start_datetime"], str(p["sat:absolute_orbit"]),
            str(p["sat:relative_orbit"]), f'{float(p["s3:saline_water"]):g}', f'{float(p["s3:land"]):g}',
            f'{float(p["eo:cloud_cover"]):g}', f'{float(p["s3:coastal"]):g}', f'{float(p["s3:fresh_inland_water"]):g}',
            f'{a["s3:shape"][0]}x{a["s3:shape"][1]}', a["href"], str(int(a["file:size"])), a["file:checksum"],
        ]))
    print(f"eligible={len(eligible)}", file=sys.stderr)


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "slots":
        print("\n".join(SLOTS))
    elif cmd == "body":
        print(body(sys.argv[2]))
    elif cmd == "rank":
        rank(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
