#!/usr/bin/env python3
"""Deterministic tile-day selection from the EODC Swift container listing.

Input: one or more JSON pages of the anonymous Swift listing
  https://objectstore.eodc.eu:2222/swift/v1/AUTH_68e13833a1624f43ba2cac01376a18af/cgls_ssm_1km/?format=json
(each page a JSON array of {"name", "hash" (MD5), "bytes", "last_modified"}).
Output: sources.tsv (tab separated, header line) on stdout.

Rules (fixed, documented in README.md and manifest.toml):
  1. keep only names matching
       <TILE>/c_gls_SSM1km_<YYYYMMDD>0000_CEURO_S1CSAR_V1.1.1_EU1K0M_<TILE>.tif
     (product version V1.1.1 only; V1.0.1 and V1.1.2 objects are dropped);
  2. size pre-filter: object size >= MIN_BYTES (160,000). Objects under this
     size are mostly nodata (255) or water (251): 19,678 bytes is the size of
     an all-255 tile, and probes showed objects of 140-170 KB carry only
     20-27 % retrieved SSM cells. This is only a download-side proxy; the
     exact content rule is applied by build.py on the decoded raster;
  3. tiles with fewer than MIN_PER_TILE (4) eligible objects are dropped;
  4. per tile, K (20) target dates are spaced evenly over 2019-04-01 ..
     2022-04-30 (the V1.1.1 span on EODC); for each target, in order, the
     not-yet-used eligible object with the nearest date is taken (ties ->
     lexicographically smaller name), unless it is more than one target
     spacing (55.8 days) away, in which case that target is skipped.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from collections import defaultdict

BASE = "https://objectstore.eodc.eu:2222/swift/v1/AUTH_68e13833a1624f43ba2cac01376a18af/cgls_ssm_1km/"
NAME_RE = re.compile(
    r"^(E\d{3}N\d{3}T6)/c_gls_SSM1km_(\d{8})0000_CEURO_S1CSAR_V1\.1\.1_EU1K0M_(E\d{3}N\d{3}T6)\.tif$")
MIN_BYTES = 160_000
MIN_PER_TILE = 4
K = 20
T0 = dt.date(2019, 4, 1)
T1 = dt.date(2022, 4, 30)


def main(paths: list[str]) -> int:
    objs = []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            objs.extend(json.load(fh))
    names = [o["name"] for o in objs]
    if len(names) != len(set(names)):
        raise SystemExit("duplicate names in listing pages")
    by_tile: dict[str, list[dict]] = defaultdict(list)
    for o in objs:
        m = NAME_RE.match(o["name"])
        if not m or m.group(1) != m.group(3):
            continue
        if int(o["bytes"]) < MIN_BYTES:
            continue
        d = m.group(2)
        o = dict(o, tile=m.group(1), date=dt.date(int(d[:4]), int(d[4:6]), int(d[6:8])))
        by_tile[o["tile"]].append(o)
    span = (T1 - T0).days
    step = span / K
    rows = []
    for tile in sorted(by_tile):
        xs = by_tile[tile]
        if len(xs) < MIN_PER_TILE:
            continue
        used: set[str] = set()
        for i in range(K):
            tgt = T0 + dt.timedelta(days=(i + 0.5) * step)
            cand = [x for x in xs if x["name"] not in used]
            if not cand:
                break
            best = min(cand, key=lambda x: (abs((x["date"] - tgt).days), x["name"]))
            if abs((best["date"] - tgt).days) > step:
                continue
            used.add(best["name"])
            rows.append(best)
    rows.sort(key=lambda x: (x["tile"], x["date"]))
    out = sys.stdout
    out.write("object_name\ttile\tdate\tsize_bytes\tmd5\tlast_modified\turl\n")
    for x in rows:
        out.write("\t".join([x["name"], x["tile"], x["date"].strftime("%Y%m%d"), str(int(x["bytes"])),
                             x["hash"], x["last_modified"], BASE + x["name"]]) + "\n")
    print(f"selected {len(rows)} objects, {sum(int(x['bytes']) for x in rows)} bytes, "
          f"{len({x['tile'] for x in rows})} tiles", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
