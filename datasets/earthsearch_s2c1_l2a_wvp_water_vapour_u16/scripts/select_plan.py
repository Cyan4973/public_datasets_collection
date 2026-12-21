#!/usr/bin/env python3
"""Deterministic scene selection that produced sources.tsv (documentation).

Not run by download.sh or build.sh.

    python3 -I select_plan.py ALL.tsv PROBE_DIR OUT_sources.tsv

ALL.tsv is discover.py output (16 climate-zone sites). Rule:
  1. Keep sentinel-2-c1-l2a items with processing baseline 05.11 whose URL is
     the WVP.tif asset of the C1 bucket, s2:nodata_pixel_percentage == 0,
     eo:cloud_cover < 10 and s2:water_percentage < 5 (water and dark pixels
     get the Sen2Cor retrieval default, so land-dominated tiles are preferred).
  2. Per site take the item with the lowest cloud cover (ties: lower water
     percentage, then earlier datetime).
  3. Probe the COG header (range bytes 0-4095; IFD0 holds the GDAL statistics
     written with nodata=0) and require STATISTICS_VALID_PERCENT == 100 and
     STATISTICS_MEAN >= 100 (0.1 cm: rejects retrieval-floor scenes).
  4. Require one scene per MGRS tile, then sort by item ID.
build.sh / verify.sh enforce the full-grid policy (mode share <= 0.50, zero
share <= 0.001, exact agreement with the header statistics).
"""
from __future__ import annotations

import csv
import os
import re
import struct
import subprocess
import sys

URL_RE = re.compile(
    r"https://e84-earth-search-sentinel-data\.s3\.us-west-2\.amazonaws\.com/sentinel-2-c1-l2a/"
    r"\d{1,2}/[A-Z]/[A-Z]{2}/20(24|25)/\d{1,2}/S2[ABC]_T\d{2}[A-Z]{3}_20\d{6}T\d{6}_L2A/WVP\.tif"
)


def header_stats(path: str) -> dict:
    d = open(path, "rb").read()
    assert d[:4] == b"II*\x00", path
    off = struct.unpack_from("<I", d, 4)[0]
    n = struct.unpack_from("<H", d, off)[0]
    meta = ""
    for i in range(n):
        t, ty, c, v = struct.unpack_from("<HHII", d, off + 2 + i * 12)
        if t == 42112:
            meta = d[v:v + c].decode("latin1")
    stats = dict(re.findall(r'<Item name="STATISTICS_(\w+)" sample="0">([^<]+)</Item>', meta))
    return {k: float(x) for k, x in stats.items()}


def main() -> None:
    all_tsv, probe_dir, out_path = sys.argv[1:4]
    os.makedirs(probe_dir, exist_ok=True)
    rows = list(csv.DictReader(open(all_tsv, encoding="utf-8"), delimiter="\t"))
    rows = [r for r in rows if r["processing_baseline"] == "05.11" and URL_RE.fullmatch(r["url"])
            and float(r["nodata_pixel_percentage"]) == 0 and float(r["cloud_cover"]) < 10
            and float(r["water_percentage"]) < 5]
    sites: dict[str, list[dict]] = {}
    for r in rows:
        sites.setdefault(r["site"], []).append(r)
    chosen = []
    for site, cand in sites.items():
        cand.sort(key=lambda r: (float(r["cloud_cover"]), float(r["water_percentage"]), r["datetime"]))
        r = cand[0]
        hp = os.path.join(probe_dir, r["item_id"])
        if not os.path.exists(hp):
            subprocess.run(["curl", "-fsS", "--max-time", "60", "--retry", "3", "-r", "0-4095", "-o", hp, r["url"]], check=True)
        st = header_stats(hp)
        print(f"site={site} {r['item_id']} mean={st['MEAN']:.1f} valid={st['VALID_PERCENT']}", file=sys.stderr)
        if st["VALID_PERCENT"] != 100 or st["MEAN"] < 100:
            print(f"  rejected {r['item_id']}", file=sys.stderr)
            continue
        chosen.append(dict(r, hdr_min=int(st["MINIMUM"]), hdr_max=int(st["MAXIMUM"]),
                           hdr_mean=repr(st["MEAN"]), hdr_stddev=repr(st["STDDEV"])))
    assert len({r["grid_code"] for r in chosen}) == len(chosen), "duplicate MGRS tile"
    chosen.sort(key=lambda r: r["item_id"])
    cols = ["item_id", "site", "climate", "grid_code", "datetime", "platform", "processing_baseline",
            "centroid_lat", "centroid_lon", "cloud_cover", "water_percentage",
            "hdr_min", "hdr_max", "hdr_mean", "hdr_stddev", "size_bytes", "sha256", "url"]
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in chosen:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    print(f"selected {len(chosen)} scenes bytes={sum(int(r['size_bytes']) for r in chosen)}", file=sys.stderr)


if __name__ == "__main__":
    main()
