#!/usr/bin/env python3
"""Discovery only (not run by download/build/verify): resolve the 12 pinned
DMSP F18 2013 vis segments and write sources.tsv.

Network I/O is done with curl (subprocess); Python only parses.

Rule (deterministic, no hand picking):
  1. List every key under s3://globalnightlight/F182013/ (ListObjectsV2,
     anonymous) and keep the 5,145 '<F18YYYYMMDDhhmm>.night.OIS.vis.co.tif'
     objects.
  2. For month m = 1..12 take the segments whose start time (from the file
     name, UTC) falls on 2013-m-15 at or after hour 2*(m-1) (00h for
     January, 02h for February, ..., 22h for December), in start-time order.
     Rotating the start hour by 2 h per month spreads the 12 segments over
     all longitudes (each orbit's night segment covers a ~100-degree band
     that moves ~25 degrees west per orbit), while the 15th gives a lunar
     phase that drifts from crescent (January) to near full (December).
  3. Probe the candidate with one 256 KiB range GET (the IDL/GDAL COG puts
     IFD 0's tags and the overview IFDs 1-6 and their tile data first) and
     decode overview IFD 5 (1/32 resolution, nearest-neighbour: only values
     0..63 and 255 occur) to estimate the valid-pixel count and the share of
     the most common DN.  Accept the first candidate whose estimated mode
     share is <= 0.30 (the per-sample single-value limit is 0.35, enforced
     exactly by build/verify) and whose estimated valid-pixel count is
     between 40M and 95M; otherwise move to the next segment of that day
     (and then the 16th, 17th, ... if needed).
  4. Pin key, size, ETag (single-part = MD5), LastModified, IFD 0 width and
     height and the grid's north-west corner.

Usage: python3 select_segments.py OUT_DIR   (writes OUT_DIR/sources.tsv and
OUT_DIR/selection_log.tsv; copy sources.tsv into the recipe)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dmsp_cog  # noqa: E402

BUCKET = "https://globalnightlight.s3.amazonaws.com"
PREFIX = "F182013/"
RANGE_BYTES = 262144
MAX_MODE = 0.30
VALID_BAND = (40_000_000, 95_000_000)
PROBE_IFD = 5


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-sS", "--fail", "--max-time", "120", "--retry", "5",
                           "--retry-delay", "5"] + args, check=True, capture_output=True).stdout


def list_vis() -> list[dict]:
    rows = []
    token = None
    while True:
        url = f"{BUCKET}/?list-type=2&prefix={PREFIX}"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token, safe="")
        xml = curl([url]).decode()
        for m in re.finditer(r"<Contents><Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>"
                             r"<ETag>&quot;([^&]*)&quot;</ETag><Size>(\d+)</Size>", xml):
            key, lm, etag, size = m.groups()
            if key.endswith(".night.OIS.vis.co.tif"):
                rows.append({"key": key, "last_modified": lm, "etag": etag, "size": int(size)})
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", xml)
        if not m:
            break
        token = m.group(1)
    return rows


def probe(key: str, tmp: Path) -> dict:
    hdr = tmp / "probe_header.bin"
    hdr.write_bytes(curl(["-r", f"0-{RANGE_BYTES - 1}", f"{BUCKET}/{key}"]))
    data = hdr.read_bytes()
    ifds = dmsp_cog.parse_tiff(data)
    full = dmsp_cog.ifd_geometry(ifds[0], "IFD0")
    tie = ifds[0][33922]
    ov = dmsp_cog.ifd_geometry(ifds[PROBE_IFD], f"IFD{PROBE_IFD}")
    hist = [0] * 256
    for idx in range(ov["across"] * ov["down"]):
        ty, tx = divmod(idx, ov["across"])
        tile = dmsp_cog.decode_tile(data, ov, idx)
        rows = min(ov["th"], ov["height"] - ty * ov["th"])
        cols = min(ov["tw"], ov["width"] - tx * ov["tw"])
        for r in range(rows):
            for v in tile[r * ov["tw"]:r * ov["tw"] + cols]:
                hist[v] += 1
    n = sum(hist)
    valid = n - hist[255]
    off = [v for v in range(64, 255) if hist[v]]
    if off:
        raise RuntimeError(f"{key}: overview holds off-lattice values {off}")
    mode_v = max(range(64), key=lambda v: hist[v])
    return {"width": full["width"], "height": full["height"], "west": tie[3], "north": tie[4],
            "est_valid_px": round(valid / n * full["width"] * full["height"]),
            "est_mode_value": mode_v, "est_mode_fraction": hist[mode_v] / valid if valid else 1.0}


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    vis = list_vis()
    print(f"listed {len(vis)} vis.co.tif objects under {PREFIX}", file=sys.stderr)
    by_start = sorted(vis, key=lambda r: r["key"])
    log = ["month\tkey\tsize\test_valid_px\test_mode_value\test_mode_fraction\tdecision"]
    picked = []
    for m in range(1, 13):
        hour0 = 2 * (m - 1)
        chosen = None
        for day in range(15, 29):
            for r in by_start:
                name = r["key"][len(PREFIX):]
                stamp = name[3:15]  # YYYYMMDDhhmm
                if stamp[:8] != f"2013{m:02d}{day:02d}":
                    continue
                if day == 15 and int(stamp[8:10]) < hour0:
                    continue
                p = probe(r["key"], out)
                ok = p["est_mode_fraction"] <= MAX_MODE and VALID_BAND[0] <= p["est_valid_px"] <= VALID_BAND[1]
                log.append(f"{m}\t{r['key']}\t{r['size']}\t{p['est_valid_px']}\t{p['est_mode_value']}\t"
                           f"{p['est_mode_fraction']:.4f}\t{'accept' if ok else 'skip'}")
                print(log[-1], file=sys.stderr)
                if ok:
                    chosen = (r, p)
                    break
            if chosen:
                break
        if not chosen:
            raise SystemExit(f"no acceptable segment for month {m}")
        picked.append(chosen)
    with open(out / "sources.tsv", "w") as f:
        f.write("filename\tstart_utc\tsize_bytes\tetag\tlast_modified\twidth\theight\twest\tnorth\t"
                "est_valid_px\test_mode_fraction\turl\n")
        for r, p in picked:
            name = r["key"][len(PREFIX):]
            s = name[3:15]
            start = f"{s[:4]}-{s[4:6]}-{s[6:8]}T{s[8:10]}:{s[10:12]}:00Z"
            f.write(f"{name}\t{start}\t{r['size']}\t{r['etag']}\t{r['last_modified']}\t{p['width']}\t"
                    f"{p['height']}\t{p['west']:.9f}\t{p['north']:.9f}\t{p['est_valid_px']}\t"
                    f"{p['est_mode_fraction']:.4f}\t{BUCKET}/{r['key']}\n")
    (out / "selection_log.tsv").write_text("\n".join(log) + "\n")
    print(json.dumps({"segments": len(picked), "download_bytes": sum(r["size"] for r, _ in picked),
                      "est_valid_px": sum(p["est_valid_px"] for _, p in picked)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
