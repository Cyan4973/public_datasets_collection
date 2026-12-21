#!/usr/bin/env python3
"""Document how the candidate scenes behind sources.tsv were resolved.

Not run by download.sh or build.sh. For each fixed climate-zone site in
SITES it runs one Earth Search STAC search (collection sentinel-2-c1-l2a
only, never the v1 sentinel-2-l2a collection whose 10 m WVP is a 2x2
nearest-neighbour copy of the same 20 m field), using curl for network I/O,
and writes every returned item as one TSV row:

    python3 -I discover.py OUT.tsv

Query per site (fixed): intersects the site point, datetime
2024-08-01..2025-05-31, s2:processing_baseline == "05.11",
eo:cloud_cover < 10, s2:nodata_pixel_percentage == 0, sorted by cloud cover
ascending, first 50 items. select_plan.py then picks one scene per site.
"""
from __future__ import annotations

import json
import subprocess
import sys

SEARCH = "https://earth-search.aws.element84.com/v1/search"
DATETIME = "2024-08-01T00:00:00Z/2025-05-31T23:59:59Z"

# (site key, Koppen-type climate label, lat, lon). One MGRS tile per site.
SITES = [
    ("amazon_rondonia", "Am tropical monsoon forest/pasture", -10.9, -62.0),
    ("cerrado_goias", "Aw tropical savanna", -15.6, -49.5),
    ("sahel_niger", "BSh hot semi-arid", 13.6, 2.5),
    ("sahara_algeria", "BWh hot desert", 26.5, 6.5),
    ("deccan_india", "Aw/BSh monsoon plateau", 17.5, 77.0),
    ("thailand_isan", "Aw tropical savanna", 16.0, 103.5),
    ("australia_red_centre", "BWh hot desert", -23.5, 132.0),
    ("australia_top_end", "Aw tropical savanna", -15.0, 132.0),
    ("kalahari_botswana", "BSh hot semi-arid", -21.5, 24.5),
    ("iberia_meseta", "Csa Mediterranean", 39.5, -3.5),
    ("central_europe", "Cfb temperate oceanic", 51.0, 10.5),
    ("russia_komi_taiga", "Dfc subarctic boreal", 61.5, 52.0),
    ("canada_saskatchewan", "Dfb/Dfc boreal plains", 52.5, -106.5),
    ("us_great_plains", "BSk/Cfa continental plains", 38.4, -99.5),
    ("kazakh_steppe", "BSk cold semi-arid", 48.5, 70.0),
    ("patagonia_steppe", "BSk cold steppe", -45.5, -69.0),
]

COLS = [
    "site", "climate", "site_lat", "site_lon", "item_id", "grid_code", "datetime", "platform",
    "processing_baseline", "centroid_lat", "centroid_lon", "cloud_cover", "water_percentage",
    "nodata_pixel_percentage", "size_bytes", "sha256", "url",
]


def post(body: dict) -> dict:
    out = subprocess.run(
        ["curl", "-fsS", "--max-time", "120", "--retry", "5", "--retry-delay", "5", "-X", "POST", SEARCH,
         "-H", "Content-Type: application/json", "-d", json.dumps(body)],
        check=True, capture_output=True,
    ).stdout
    return json.loads(out)


def main() -> None:
    out_path = sys.argv[1]
    rows = []
    for site, climate, lat, lon in SITES:
        body = {
            "collections": ["sentinel-2-c1-l2a"],
            "datetime": DATETIME,
            "intersects": {"type": "Point", "coordinates": [lon, lat]},
            "limit": 50,
            "query": {
                "s2:processing_baseline": {"eq": "05.11"},
                "eo:cloud_cover": {"lt": 10},
                "s2:nodata_pixel_percentage": {"eq": 0},
            },
            "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
            "fields": {"include": ["id", "properties", "assets.wvp"], "exclude": ["geometry", "links"]},
        }
        page = post(body)
        for f in page["features"]:
            p = f["properties"]
            wvp = f["assets"]["wvp"]
            mh = wvp["file:checksum"]
            assert mh.startswith("1220") and len(mh) == 68, mh
            assert wvp["proj:shape"] == [5490, 5490], f["id"]
            band = wvp["raster:bands"][0]
            assert band["data_type"] == "uint16" and band["nodata"] == 0 and abs(band["scale"] - 0.001) < 1e-12, band
            rows.append({
                "site": site, "climate": climate, "site_lat": lat, "site_lon": lon,
                "item_id": f["id"], "grid_code": p["grid:code"], "datetime": p["datetime"],
                "platform": p["platform"], "processing_baseline": p["s2:processing_baseline"],
                "centroid_lat": p["proj:centroid"]["lat"], "centroid_lon": p["proj:centroid"]["lon"],
                "cloud_cover": p["eo:cloud_cover"], "water_percentage": p["s2:water_percentage"],
                "nodata_pixel_percentage": p["s2:nodata_pixel_percentage"],
                "size_bytes": wvp["file:size"], "sha256": mh[4:], "url": wvp["href"],
            })
        print(f"site={site} items={len(page['features'])}", file=sys.stderr)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in COLS) + "\n")
    print(f"wrote {len(rows)} rows to {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
