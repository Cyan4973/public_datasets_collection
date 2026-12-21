#!/usr/bin/env python3
"""Resolve the pinned tile plan (sources.tsv) from the STAC listing.

Usage: discover.py SEARCH_JSON OUT_TSV PROBE_TSV WORK_DIR [K]
Environment: MPC_SAS_QUERY (signed query from the Planetary Computer SAS
endpoint; discover.sh fetches it). Range GETs use curl, not urllib.

Selection rule (deterministic given the upstream files):
  1. candidates = STAC items whose id starts with "conus_", that carry the
     rootznaws asset, and whose proj:shape is [16384, 16384];
  2. probe every candidate: header (IFD chain) + the single 512x512 tile of
     IFD 5 (1/32 overview); record nodata fraction, the share of valid values
     above 255 mm, distinct count (all rows go to PROBE_TSV);
  3. eligible = IFD 3 and IFD 0 pass the structure checks, IFD 5 nodata
     fraction <= 0.40 and share of valid values > 255 >= MIN_GT255;
  4. sort eligible north-to-south, west-to-east: key (-proj:bbox ymax,
     proj:bbox xmin) and keep indices floor(k*N/K), k = 0..K-1 (all of them
     when N <= K);
  5. per kept item pick the IFD 0 check tile: the 512x512 native tile whose
     16x16 IFD-5 footprint has >= 192 valid pixels and the most distinct
     values (then most valid, then lowest index).
For each kept item the first header_bytes of the COG are hashed and the IFD 3
tile offsets/bytecounts and the IFD 0 check tile pointer are pinned.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gnatsgo_cog as cog  # noqa: E402

MAX_IFD5_FILL = 0.40
MIN_GT255 = 0.30


def rng(url: str, a: int, b: int) -> bytes:
    q = os.environ["MPC_SAS_QUERY"]
    out = subprocess.run(["curl", "-sS", "-f", "--retry", "5", "--retry-all-errors", "--max-time", "120",
                          "-r", f"{a}-{b}", f"{url}?{q}"], check=True, capture_output=True).stdout
    if len(out) != b - a + 1:
        raise RuntimeError(f"short range read {url} {a}-{b}: {len(out)}")
    return out


def fetch_header(url: str) -> bytes:
    n = cog.HEADER_BYTES
    while True:
        hdr = rng(url, 0, n - 1)
        try:
            cog.parse_ifds(hdr)
            return hdr
        except cog.NeedMore as e:
            n = -(-e.needed // 16384) * 16384


def probe(f: dict) -> dict:
    a = f["assets"][cog.ASSET]
    res = {"item_id": f["id"], "href": a["href"], "file_size": a["file:size"],
           "bbox": f["properties"]["proj:bbox"], "ok": False}
    try:
        hdr = fetch_header(a["href"])
        ifds = cog.parse_ifds(hdr)
        info = cog.level_info(ifds, cog.LEVEL)
        i0 = cog.level_info(ifds, 0)
        i5 = cog.level_info(ifds, 5)
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as e:
        res["error"] = str(e)[:200]
        return res
    o, c = i5["offsets"][0], i5["bytecounts"][0]
    raw5 = cog.inflate_tile(rng(a["href"], o, o + c - 1))
    st = cog.raster_stats(raw5, 512, 512)
    v = cog.as_i16(raw5)
    best = None
    for ty in range(32):
        for tx in range(32):
            blk = [v[(16 * ty + y) * 512 + 16 * tx + x] for y in range(16) for x in range(16)]
            valid = [b for b in blk if b != cog.NODATA]
            key = (len(valid) >= 192, len(set(valid)), len(valid), -(ty * 32 + tx))
            if best is None or key > best[0]:
                best = (key, ty * 32 + tx)
    k0 = best[1]
    res.update({"ok": True, "hdr": hdr, "info": info, "fill": st["fill_fraction"],
                "gt255": st["gt255_share_of_valid"], "distinct": st["distinct_valid"],
                "min": st["min"], "max": st["max"], "k0": k0, "k0_off": i0["offsets"][k0],
                "k0_cnt": i0["bytecounts"][k0], "k0_valid_ifd5": best[0][2]})
    return res


def main() -> None:
    search, out_tsv, probe_tsv, work = sys.argv[1:5]
    k_target = int(sys.argv[5]) if len(sys.argv) > 5 else 96
    os.makedirs(work, exist_ok=True)
    with open(search, encoding="utf-8") as fh:
        feats = json.load(fh)["features"]
    cands = [f for f in feats if f["id"].startswith("conus_") and cog.ASSET in f.get("assets", {})
             and f["properties"].get("proj:shape") == [16384, 16384]]
    cands.sort(key=lambda f: (-f["properties"]["proj:bbox"][3], f["properties"]["proj:bbox"][0]))
    print(f"candidates={len(cands)}", file=sys.stderr)
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        probes = list(ex.map(probe, cands))
    with open(probe_tsv, "w", encoding="utf-8") as fh:
        fh.write("sort_index\titem_id\tproj_bbox\tifd5_fill\tifd5_gt255_share\tifd5_distinct\tifd5_min\tifd5_max\teligible\tnote\n")
        for i, p in enumerate(probes):
            bb = ",".join("%.1f" % x for x in p["bbox"])
            if not p["ok"]:
                fh.write(f"{i}\t{p['item_id']}\t{bb}\t\t\t\t\t\t0\t{p['error']}\n")
                continue
            p["eligible"] = p["fill"] <= MAX_IFD5_FILL and p["gt255"] >= MIN_GT255
            fh.write(f"{i}\t{p['item_id']}\t{bb}\t{p['fill']:.6f}\t{p['gt255']:.6f}\t{p['distinct']}\t"
                     f"{p['min']}\t{p['max']}\t{int(p['eligible'])}\t-\n")
    elig = [(i, p) for i, p in enumerate(probes) if p["ok"] and p["eligible"]]
    n = len(elig)
    picks = elig if n <= k_target else [elig[(k * n) // k_target] for k in range(k_target)]
    print(f"probed={len(probes)} ok={sum(p['ok'] for p in probes)} eligible={n} kept={len(picks)}", file=sys.stderr)
    rows = []
    for i, p in picks:
        info = p["info"]
        rows.append([i, p["item_id"], p["href"], p["file_size"], ",".join("%.1f" % x for x in p["bbox"]),
                     len(p["hdr"]), hashlib.sha256(p["hdr"]).hexdigest(), info["level0_width"],
                     info["level0_height"], info["width"], info["height"], info["span_start"], info["span_end"],
                     ",".join(map(str, info["offsets"])), ",".join(map(str, info["bytecounts"])),
                     p["k0"], p["k0_off"], p["k0_cnt"], "%.6f" % p["fill"], "%.6f" % p["gt255"]])
    with open(out_tsv, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cog.PLAN_HEADER) + "\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"pinned={len(rows)} span_bytes={sum(r[12] - r[11] for r in rows)} "
          f"header_bytes={sum(r[5] for r in rows)} ifd0_check_bytes={sum(r[17] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
