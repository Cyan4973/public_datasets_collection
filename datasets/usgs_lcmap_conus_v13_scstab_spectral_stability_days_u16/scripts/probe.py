#!/usr/bin/env python3
"""Pre-download screening probe for usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16.

Documents how the pinned tile set (sources.tsv) was resolved; it is NOT run
by download/build/verify.

Inputs (fetched with curl beforehand):
  SEARCH_JSON  STAC /search response for collection usgs-lcmap-conus-v13,
               datetime 2021 (422 items, one per ARD tile)
  SAS_JSON     anonymous token from /api/sas/v1/token/landcoverdata/lcmap
Network I/O is done with curl subprocesses (range GETs only):
  * bytes 0-65535 of each candidate SCSTAB COG (header; Content-Range gives
    the total size, x-ms-blob-content-md5 the Content-MD5);
  * three full-resolution 512x512 primary tiles (TIFF tile indices 23, 55,
    76 of the 10x10 grid), Deflate-inflated and histogrammed.
The COG overviews are average-resampled (checked on 018007: only 1% of the
312x312 overview values occur in the matching full-resolution block), so
they cannot estimate plateau shares; screening uses primary tiles only.

Usage: probe.py SEARCH_JSON SAS_JSON OUT_TSV region:tile[,tile...] ...
"""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import zlib
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lcmap_cog as cog  # noqa: E402

SCREEN_TILES = (23, 55, 76)


def curl_range(url: str, start: int, end: int) -> tuple[bytes, str]:
    res = subprocess.run(
        ["curl", "-sS", "-f", "--max-time", "120", "-D", "-", "-r", f"{start}-{end}", url],
        capture_output=True, check=True)
    head, _, body = res.stdout.partition(b"\r\n\r\n")
    # skip proxy CONNECT / 100-continue header blocks
    while body.startswith(b"HTTP/"):
        head, _, body = body.partition(b"\r\n\r\n")
    return body, head.decode("latin-1")


def main(argv: list[str]) -> int:
    search = json.loads(Path(argv[0]).read_text())
    token = str(json.loads(Path(argv[1]).read_text())["token"]).lstrip("?")
    out = Path(argv[2])
    plan = []
    for spec in argv[3:]:
        region, tiles = spec.split(":")
        plan += [(region, t) for t in tiles.split(",")]
    items = {f["id"].split("_")[2]: f for f in search["features"]}
    rows = []
    for region, tile in plan:
        it = items[tile]
        ring = it["geometry"]["coordinates"][0] if it["geometry"]["type"] == "Polygon" else []
        href = it["assets"]["scstab"]["href"]
        url = f"{href}?{token}"
        head, hdr = curl_range(url, 0, 65535)
        total = int(re.search(r"(?im)^content-range: bytes 0-\d+/(\d+)", hdr).group(1))
        md5_b64 = re.search(r"(?im)^x-ms-blob-content-md5: (\S+)", hdr).group(1)
        md5_hex = base64.b64decode(md5_b64).hex()
        ifds = cog.parse_ifds(head, allow_truncated=True)
        primary = cog.check_primary(ifds)
        hist: Counter = Counter()
        for k in SCREEN_TILES:
            off, cnt = primary[324][k], primary[325][k]
            blob, _ = curl_range(url, off, off + cnt - 1)
            raw = zlib.decompress(blob)
            vals = array("H")
            vals.frombytes(raw)
            if sys.byteorder != "little":
                vals.byteswap()
            hist.update(vals)
        n = sum(hist.values())
        mode_v, mode_c = hist.most_common(1)[0]
        short = sum(c for v, c in hist.items() if 0 < v < 3650)
        bbox = it["bbox"]
        rows.append({
            "region": region, "tile": tile, "footprint_vertices": len(ring),
            "lon_c": round((bbox[0] + bbox[2]) / 2, 3), "lat_c": round((bbox[1] + bbox[3]) / 2, 3),
            "size_bytes": total, "content_md5_hex": md5_hex,
            "screen_zero_share": round(hist[0] / n, 5), "screen_mode_value": mode_v,
            "screen_mode_share": round(mode_c / n, 4), "screen_distinct": len(hist),
            "screen_short_lt3650_share": round(short / n, 4),
            "screen_max": max(hist), "url": href,
        })
        r = rows[-1]
        print(f"{region:16s} {tile} size={total} zero={r['screen_zero_share']} "
              f"mode={mode_v}:{r['screen_mode_share']} distinct={len(hist)} short={r['screen_short_lt3650_share']} max={r['screen_max']}",
              flush=True)
    cols = list(rows[0])
    with out.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
