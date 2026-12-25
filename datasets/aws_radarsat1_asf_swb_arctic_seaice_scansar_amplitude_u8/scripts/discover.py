#!/usr/bin/env python3
"""Resolve the pinned scene list (sources.tsv) from the public bucket
radarsat-r1-l1-cog. Metadata-only: S3 ListObjectsV2 pages, HEAD requests (the
bucket's x-amz-meta-* scene fields) and a 64 KiB range GET of each chosen
scene's COG header. Network I/O is done by curl subprocesses.

Rule (mechanical, per target month):
  1. list <year>/<month>/RS1_ keys; keep names
     RS1_<orbit>_SWB_F<frame>_<yyyymmdd>_<hhmmss>_HH_GRF.tif (ASF naming;
     other beams, the R1_* naming and non-HH products are out by construction)
     with frame in the high-latitude band 185..262;
  2. HEAD every kept key; require sensor RADARSAT-1, position SCWB, beam
     'ScanSAR Wide B ...', polarization HH, product-type GRF, 11000 x 11000
     image lines/pixels, and a footprint (x-amz-meta-corner-coordinates)
     entirely inside the Pacific-side Arctic Ocean sector
     (lat >= 76.5 N and lon >= 160 E or lon <= 125 W: Canada Basin, Chukchi
     Borderland, northern East Siberian and Makarov basin pack ice, with no
     land in the sector north of 76.5 N);
  3. rank candidates by |day - 15|, then higher scene-centre latitude, then
     key; walk the ranking and take the first whose COG header passes
     rs1_cog.scene_info (ASF facility, 50 m, HH, uint8, LZW, predictor 1,
     IFD0 full resolution) and whose canvas GCP corners also lie in the sector.

Usage: discover.py <out_sources.tsv> [cache_dir]
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rs1_cog  # noqa: E402

BUCKET = "https://radarsat-r1-l1-cog.s3.amazonaws.com"
NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
KEY_RE = re.compile(r"^(\d{4})/(\d{1,2})/RS1_(\d{5})_SWB_F(\d{3})_(\d{8})_(\d{6})_HH_GRF\.tif$")
# Two target months per season, spread over 1998-2007.
TARGETS = [(1998, 10), (1999, 1), (2000, 4), (2001, 7), (2002, 10), (2004, 1), (2006, 4), (2007, 7)]
HEADER_BYTES = 65536
LAT_MIN = 76.5
# ASF frame band that reaches the far north: a full HEAD census of 1998-10
# (485 SWB scenes, all descending) put every scene centred north of 76.5 N in
# frames 190..258; frames outside 185..262 are not HEAD-probed.
FRAME_MIN, FRAME_MAX = 185, 262


def curl(args: list[str]) -> bytes:
    for _ in range(4):
        r = subprocess.run(["curl", "-sS", "--fail", "--max-time", "60", "--retry", "3", *args],
                           capture_output=True)
        if r.returncode == 0:
            return r.stdout
    raise RuntimeError(f"curl failed: {args} {r.stderr[-300:]!r}")


def in_sector(lon: float, lat: float) -> bool:
    return lat >= LAT_MIN and (lon >= 160.0 or lon <= -125.0)


def list_keys(year: int, month: int) -> list[dict]:
    out, token = [], None
    while True:
        q = f"{BUCKET}/?list-type=2&prefix={year}/{month}/RS1_"
        if token:
            q += "&continuation-token=" + urllib.parse.quote(token, safe="")
        root = ET.fromstring(curl([q]))
        for c in root.findall("s:Contents", NS):
            out.append({"key": c.find("s:Key", NS).text, "size": int(c.find("s:Size", NS).text),
                        "etag": c.find("s:ETag", NS).text.strip('"'),
                        "last_modified": c.find("s:LastModified", NS).text})
        if root.find("s:IsTruncated", NS).text != "true":
            return out
        token = root.find("s:NextContinuationToken", NS).text


def head(key: str, cache: Path) -> dict:
    f = cache / ("head_" + hashlib.sha1(key.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text())
    raw = curl(["-I", f"{BUCKET}/{key}"]).decode("latin-1")
    h = {}
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    f.write_text(json.dumps(h))
    return h


def polygon(wkt: str) -> list[tuple[float, float]]:
    m = re.fullmatch(r"POLYGON\(\((.*)\)\)", wkt.strip())
    if not m:
        raise ValueError(wkt)
    return [tuple(map(float, p.split())) for p in m.group(1).split(",")]


def meta_ok(h: dict) -> tuple[bool, float]:
    try:
        if (h.get("x-amz-meta-sensor"), h.get("x-amz-meta-position"), h.get("x-amz-meta-polarization"),
                h.get("x-amz-meta-product-type")) != ("RADARSAT-1", "SCWB", "HH", "GRF"):
            return False, 0.0
        if not h.get("x-amz-meta-beam", "").startswith("ScanSAR Wide B"):
            return False, 0.0
        if (h.get("x-amz-meta-image-lines"), h.get("x-amz-meta-image-pixels")) != ("11000", "11000"):
            return False, 0.0
        poly = polygon(h["x-amz-meta-corner-coordinates"])
        lon_c, lat_c = map(float, re.fullmatch(r"POINT\((\S+) (\S+)\)", h["x-amz-meta-scene-centre"]).groups())
    except (KeyError, ValueError, AttributeError):
        return False, 0.0
    return all(in_sector(lon, lat) for lon, lat in poly) and in_sector(lon_c, lat_c), lat_c


def main() -> int:
    out_path = Path(sys.argv[1])
    cache = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/autocollect/rs1_discover_cache")
    cache.mkdir(parents=True, exist_ok=True)
    rows = []
    for year, month in TARGETS:
        objs = [o for o in list_keys(year, month) if KEY_RE.match(o["key"])
                and FRAME_MIN <= int(KEY_RE.match(o["key"]).group(4)) <= FRAME_MAX]
        with cf.ThreadPoolExecutor(8) as ex:
            heads = list(ex.map(lambda o: head(o["key"], cache), objs))
        cands = []
        for o, h in zip(objs, heads):
            ok, lat_c = meta_ok(h)
            if ok and 60_000_000 <= o["size"] <= 140_000_000:
                day = int(KEY_RE.match(o["key"]).group(5)[6:8])
                cands.append((abs(day - 15), -lat_c, o["key"], o, h))
        cands.sort(key=lambda c: c[:3])
        print(f"{year}-{month:02d}: {len(objs)} SWB HH GRF keys, {len(cands)} in sector", file=sys.stderr)
        chosen = None
        for _, _, key, o, h in cands:
            hdr = curl(["-r", f"0-{HEADER_BYTES - 1}", f"{BUCKET}/{key}"])
            try:
                info = rs1_cog.scene_info(hdr, partial=True)
            except rs1_cog.TiffError as exc:
                print(f"  reject {key}: {exc}", file=sys.stderr)
                continue
            if not all(in_sector(lon, lat) for _, _, lon, lat in info["gcps"]):
                print(f"  reject {key}: canvas GCP corner outside sector", file=sys.stderr)
                continue
            if (info["width"], info["height"]) != (11000, 11000):
                continue
            if h.get("etag", "").strip('"') != o["etag"] or int(h.get("content-length", -1)) != o["size"]:
                raise SystemExit(f"listing/HEAD mismatch for {key}")
            chosen = (o, h, info, hashlib.sha256(hdr).hexdigest())
            break
        if chosen is None:
            raise SystemExit(f"no qualifying scene in {year}-{month:02d}")
        o, h, info, hsha = chosen
        m = KEY_RE.match(o["key"])
        md = info["metadata"]
        rows.append({
            "scene_id": f"rs1_{m.group(5)}_{m.group(6)}_o{m.group(3)}_f{m.group(4)}",
            "key": o["key"], "size_bytes": o["size"], "etag": o["etag"], "last_modified": o["last_modified"],
            "header_sha256_64k": hsha, "orbit": m.group(3), "frame": m.group(4),
            "acq_date": m.group(5), "acq_time": m.group(6),
            "orbit_direction": h.get("x-amz-meta-orbit-direction", ""),
            "scene_centre": h["x-amz-meta-scene-centre"],
            "gcp_centre_lat": f"{info['gcp_centre_lat']:.4f}",
            "gcp_lat_min": f"{info['gcp_lat_min']:.4f}", "gcp_lat_max": f"{info['gcp_lat_max']:.4f}",
            "width": info["width"], "height": info["height"],
            "ifd0_data_start": info["data_start"], "ifd0_data_end": info["data_end"],
            "processor_version": h.get("x-amz-meta-processor-version", ""),
            "ceos_acquisition_time": md.get("CEOS_ACQUISITION_TIME", ""),
            "candidates_in_sector": len(cands),
        })
        print(f"  chose {o['key']} size={o['size']} centre={h['x-amz-meta-scene-centre']}", file=sys.stderr)
    cols = list(rows[0])
    with out_path.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    print(f"wrote {out_path} scenes={len(rows)} bytes={sum(r['size_bytes'] for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
