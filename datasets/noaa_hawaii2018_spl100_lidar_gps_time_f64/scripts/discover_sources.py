#!/usr/bin/env python3
"""Resolve sources.tsv for Digital Coast project 9635 (2018-2020 NOAA/USGS
Hawaii Island Leica SPL100 lidar) from metadata only.

Inputs (fetched by discover.sh): every ListObjectsV2 page of
laz/geoid12b/9635/, the publisher's per-tile extent table
minmax_2018_big_island_m9635.csv, and the per-tile STAC items of the tiles
that pass the extent/size filters.

Selection rule (deterministic, documented in README.md):
  1. key laz/geoid12b/9635/201803*.copc.laz (first acquisition window,
     March 2018 date prefix only; the stray 20110913_* tile and the
     Nov 2019 - Jan 2020 deployment are excluded),
  2. whole 1 km footprint: x and y extents both > 1000 m in the minmax table
     (no partial project-edge or shoreline tiles),
  3. inland: minimum Z > 100 m (no water surface or shoreline in the tile),
  4. object size < 30,000,000 bytes (keeps ~26 whole tiles and the primary
     output near 600 MB instead of the multi-GB full-size tiles),
  5. STAC start_time and end_time both in 2018-03 (no tile that mixes in a
     later deployment).

Usage: discover_sources.py <pages_dir> <minmax.csv> <stac_dir> <out.tsv> [--candidates <file>]
With --candidates, only steps 1-4 run and the candidate filenames whose STAC
item must be fetched are written to <file>.
"""
import json
import re
import sys
from pathlib import Path

PREFIX = "laz/geoid12b/9635/"
MAX_SIZE = 30_000_000
MIN_EXTENT_M = 1000.0
MIN_Z_M = 100.0


def listing(pages_dir: Path) -> dict:
    objects = {}
    pages = sorted(pages_dir.glob("page*.xml"), key=lambda p: int(re.sub(r"\D", "", p.stem)))
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            def field(name):
                return re.search(f"<{name}>(.*?)</{name}>", block).group(1)
            key = field("Key")
            objects[key] = {
                "key": key,
                "size": int(field("Size")),
                "etag": field("ETag").replace("&quot;", "").strip('"'),
                "modified": field("LastModified"),
            }
    return objects


def minmax(path: Path) -> dict:
    out = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:
        if not line.strip():
            continue
        name = line.split(",", 1)[0].strip()
        vals = [float(v) for v in re.findall(r"(?<![A-Za-z\d.])-?\d+\.\d+(?:[eE]-?\d+)?", line)]
        if len(vals) != 6:
            raise SystemExit(f"cannot parse minmax row: {line[:120]}")
        out[name] = vals
    return out


def main() -> int:
    args = sys.argv[1:]
    cand_out = None
    if "--candidates" in args:
        i = args.index("--candidates")
        cand_out = Path(args[i + 1])
        del args[i:i + 2]
    pages_dir, mm_path, stac_dir, out_path = map(Path, args)
    objects = listing(pages_dir)
    tiles = {k.rsplit("/", 1)[1]: v for k, v in objects.items()
             if k.startswith(PREFIX) and "/stac/" not in k and k.endswith(".copc.laz")}
    mm = minmax(mm_path)
    cands = []
    for name, obj in sorted(tiles.items()):
        if not name.startswith("201803") or name not in mm:
            continue
        x0, x1, y0, y1, z0, _z1 = mm[name]
        if x1 - x0 > MIN_EXTENT_M and y1 - y0 > MIN_EXTENT_M and z0 > MIN_Z_M and obj["size"] < MAX_SIZE:
            cands.append(name)
    print(f"listed tiles={len(tiles)} march2018_whole_inland_under_30MB={len(cands)}")
    if cand_out:
        cand_out.write_text("".join(n + "\n" for n in cands), encoding="utf-8")
        return 0
    rows = []
    for name in cands:
        item = json.loads((stac_dir / f"{name}.json").read_text(encoding="utf-8"))
        props = item["properties"]
        stats = {s["name"]: s for s in props["pc:statistics"]}
        if not (props["start_time"].startswith("2018-03") and props["end_time"].startswith("2018-03")):
            print(f"skip {name}: STAC time span {props['start_time']}..{props['end_time']} leaves March 2018")
            continue
        obj = tiles[name]
        rows.append([obj["key"], name, str(obj["size"]), obj["etag"], obj["modified"], str(props["pc:count"]),
                     repr(stats["GpsTime"]["minimum"]), repr(stats["GpsTime"]["maximum"]),
                     repr(stats["GpsTime"]["average"]), props["start_time"], props["end_time"], "-"])
    header = ["key", "filename", "size_bytes", "s3_etag", "last_modified", "point_count", "stac_gps_min",
              "stac_gps_max", "stac_gps_avg", "stac_start_time", "stac_end_time", "sha256"]
    with out_path.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(header) + "\n")
        for row in rows:
            fh.write("\t".join(row) + "\n")
    print(f"wrote {len(rows)} tiles bytes={sum(int(r[2]) for r in rows)} "
          f"points={sum(int(r[5]) for r in rows)} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
