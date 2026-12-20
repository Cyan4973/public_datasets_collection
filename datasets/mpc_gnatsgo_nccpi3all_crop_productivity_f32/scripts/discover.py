#!/usr/bin/env python3
"""Resolve the pinned tile plan (sources.tsv) from the STAC listing.

Usage: discover.py SEARCH_JSON OUT_TSV WORK_DIR [K]
Environment: MPC_SAS_QUERY (signed query from the Planetary Computer SAS
endpoint; discover.sh fetches it). Range GETs use curl, not urllib.

Selection rule (deterministic given the upstream files):
  1. candidates = STAC items whose id starts with "conus_", that carry the
     nccpi3all asset, and whose proj:shape is [16384, 16384] (348 of 357);
  2. sort north-to-south, west-to-east: key (-proj:bbox ymax, proj:bbox xmin);
  3. for k = 0..K-1 start at index floor(k*N/K) and walk forward to the first
     unused candidate whose IFD 3 passes the structure checks and whose IFD 5
     (the single 512x512 overview tile) has nodata fraction <= 0.40 and only
     0.001-lattice values.
For each kept item the first header_bytes of the COG are hashed and the IFD 3
tile offsets/bytecounts are pinned.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gnatsgo_cog as cog  # noqa: E402

MAX_IFD5_FILL = 0.40


def rng(url: str, a: int, b: int, out: str) -> bytes:
    q = os.environ["MPC_SAS_QUERY"]
    subprocess.run(["curl", "-sS", "-f", "--retry", "5", "--retry-all-errors", "--max-time", "120",
                    "-r", f"{a}-{b}", "-o", out, f"{url}?{q}"], check=True)
    with open(out, "rb") as fh:
        data = fh.read()
    if len(data) != b - a + 1:
        raise SystemExit(f"short range read {url} {a}-{b}: {len(data)}")
    return data


def fetch_header(url: str, out: str) -> bytes:
    n = cog.HEADER_BYTES
    while True:
        hdr = rng(url, 0, n - 1, out)
        try:
            cog.parse_ifds(hdr)
            return hdr
        except cog.NeedMore as e:
            n = -(-e.needed // 65536) * 65536


def main() -> None:
    search, out_tsv, work = sys.argv[1:4]
    k_target = int(sys.argv[4]) if len(sys.argv) > 4 else 48
    os.makedirs(work, exist_ok=True)
    with open(search, encoding="utf-8") as fh:
        feats = json.load(fh)["features"]
    cands = [f for f in feats if f["id"].startswith("conus_") and "nccpi3all" in f.get("assets", {})
             and f["properties"].get("proj:shape") == [16384, 16384]]
    cands.sort(key=lambda f: (-f["properties"]["proj:bbox"][3], f["properties"]["proj:bbox"][0]))
    n = len(cands)
    print(f"candidates={n}", file=sys.stderr)
    used, rows = set(), []
    for k in range(k_target):
        i = (k * n) // k_target
        while True:
            while i in used:
                i += 1
            if i >= n:
                break
            used.add(i)
            f = cands[i]
            a = f["assets"]["nccpi3all"]
            hdr = fetch_header(a["href"], os.path.join(work, "hdr.bin"))
            ifds = cog.parse_ifds(hdr)
            try:
                info = cog.level_info(ifds, cog.LEVEL)
                i5 = cog.level_info(ifds, 5)
            except ValueError as e:
                print(f"skip {f['id']}: {e}", file=sys.stderr)
                i += 1
                continue
            o, c = i5["offsets"][0], i5["bytecounts"][0]
            raw = zlib.decompress(rng(a["href"], o, o + c - 1, os.path.join(work, "t5.bin")))
            st = cog.raster_stats(raw, 512, 512)
            ok = st["fill_fraction"] <= MAX_IFD5_FILL and st["off_lattice_pixels"] == 0
            print(f"{'keep' if ok else 'skip'} idx={i} {f['id']} ifd5_fill={st['fill_fraction']:.4f} "
                  f"distinct={st['distinct_valid']} off_lattice={st['off_lattice_pixels']}", file=sys.stderr)
            if ok:
                rows.append([i, f["id"], a["href"], a["file:size"],
                             ",".join("%.1f" % v for v in f["properties"]["proj:bbox"]), len(hdr),
                             hashlib.sha256(hdr).hexdigest(), info["level0_width"], info["level0_height"],
                             info["width"], info["height"], info["span_start"], info["span_end"],
                             ",".join(map(str, info["offsets"])), ",".join(map(str, info["bytecounts"])),
                             "%.6f" % st["fill_fraction"]])
                break
            i += 1
    with open(out_tsv, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cog.PLAN_HEADER) + "\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"pinned={len(rows)} span_bytes={sum(r[12] - r[11] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
