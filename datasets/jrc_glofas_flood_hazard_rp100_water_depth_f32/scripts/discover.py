#!/usr/bin/env python3
"""One-time plan resolution for the GloFAS RP100 depth recipe (author tool).

Writes sources.tsv. Network access goes through the curl CLI (the
environment's ~/.curlrc proxy applies); only small requests are made:
  1. the RP100 directory listing (HTML),
  2. one HEAD per *_RP100_depth.tif (exact size, ETag, Last-Modified),
  3. a 24,576-byte header range GET per tile in the size band,
  4. six Deflate blocks per band tile (probability-proportional-to-size
     systematic sample over the tile's stored blocks) to estimate the valid
     pixel count and the share of the exact value 1.000 m, which the
     publisher uses to patch permanent water bodies (whole lake blocks hold
     a constant 1.000).

Rule (pinned 2026-12-20):
  band      = depth tiles with 5,000,000 <= size < 12,000,000 bytes (46 tiles)
  eligible  = band tiles whose estimated 1.000 m share is <= 0.25
              (drops lake/Arctic tiles dominated by the water-body patch)
  selection = eligible sorted by numeric tile ID (west->east, north->south
              inside each 10-degree longitude column);
              pick index floor((2j+1)*n/(2*K)) for j = 0..K-1, K = 30

Usage: discover.py --work /tmp/autocollect/<id> --out sources.tsv
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import glofas_depth as g  # noqa: E402

BASE = "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/flood_hazard/RP100/"
BAND = (5_000_000, 12_000_000)
ONE_MAX = 0.25
K = 30
NS = 6
ONE_U32 = 0x3F800000


def curl(*args: str) -> bytes:
    return subprocess.run(["curl", "-fsS", "--retry", "3", "--max-time", "120", *args],
                          capture_output=True, check=True).stdout


def head(url: str) -> dict:
    out = curl("-I", url).decode("latin1")
    h = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    return h


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    (work / "hdr").mkdir(parents=True, exist_ok=True)
    (work / "blocks").mkdir(parents=True, exist_ok=True)
    listing = curl(BASE).decode("utf-8", "replace")
    names = sorted(set(re.findall(r'href="(ID\d+_[NS]\d+_[EW]\d+_RP100_depth\.tif)"', listing)),
                   key=lambda s: int(re.match(r"ID(\d+)", s).group(1)))
    if len(names) != 271:
        raise SystemExit(f"listing has {len(names)} depth tiles, expected 271")
    heads_cache = work / "heads_v2.tsv"
    heads = {}
    if heads_cache.is_file():
        for line in heads_cache.read_text().splitlines():
            n, s, e, lm = line.split("\t")
            heads[n] = (int(s), e, lm)
    for n in names:
        if n not in heads:
            h = head(BASE + n)
            heads[n] = (int(h["content-length"]), h.get("etag", ""), h.get("last-modified", ""))
    heads_cache.write_text("".join(f"{n}\t{s}\t{e}\t{lm}\n" for n, (s, e, lm) in heads.items()))
    band = [n for n in names if BAND[0] <= heads[n][0] < BAND[1]]
    print(f"listing={len(names)} total_bytes={sum(v[0] for v in heads.values())} band={len(band)}", file=sys.stderr)
    cand = []
    for n in band:
        hp = work / "hdr" / n
        if not hp.is_file() or hp.stat().st_size != g.HEADER_BYTES:
            hp.write_bytes(curl("-r", f"0-{g.HEADER_BYTES - 1}", BASE + n))
        hbuf = hp.read_bytes()
        lay = g.parse_header(hbuf)
        cnts, offs = lay["counts"], lay["offsets"]
        ks = [k for k, c in enumerate(cnts) if c > 400]
        S = sum(cnts[k] for k in ks)
        targets = [(i + 0.5) * S / NS for i in range(NS)]
        picks, cum, ti = [], 0, 0
        for k in ks:
            c = cnts[k]
            while ti < NS and cum + c > targets[ti]:
                picks.append(k)
                ti += 1
            cum += c
        V = Bc = ones = 0
        for k in picks:
            bp = work / "blocks" / f"{n}.{k}"
            if not bp.is_file() or bp.stat().st_size != cnts[k]:
                bp.write_bytes(curl("-r", f"{offs[k]}-{offs[k] + cnts[k] - 1}", BASE + n))
            arr = array("I")
            arr.frombytes(zlib.decompress(bp.read_bytes()))
            br, bc = divmod(k, g.BLOCKS_PER_SIDE)
            rows = min(g.BLOCK, g.HEIGHT - br * g.BLOCK)
            cols = min(g.BLOCK, g.WIDTH - bc * g.BLOCK)
            v = [arr[r * g.BLOCK + c] for r in range(rows) for c in range(cols) if arr[r * g.BLOCK + c] != g.ND_U32]
            V += len(v)
            Bc += cnts[k]
            ones += sum(1 for x in v if x == ONE_U32)
        est = int(V / Bc * S) if Bc else 0
        one_frac = ones / V if V else 1.0
        tid = n.replace("_RP100_depth.tif", "")
        cand.append({"tile_id": tid, "file": n, "url": BASE + n, "size_bytes": heads[n][0],
                     "etag": heads[n][1], "last_modified": heads[n][2],
                     "nonempty_blocks": sum(1 for c in cnts if c), "block_bytes": sum(cnts),
                     "header_sha256": hashlib.sha256(hbuf).hexdigest(),
                     "est_valid_values": est, "est_one_fraction": round(one_frac, 3)})
        print(f"{tid} size={heads[n][0]} est_valid={est} est_one_frac={one_frac:.3f}", file=sys.stderr)
    elig = [c for c in cand if c["est_one_fraction"] <= ONE_MAX]
    n = len(elig)
    sel = [elig[((2 * j + 1) * n) // (2 * K)] for j in range(K)]
    cols = ["order", "tile_id", "file", "url", "size_bytes", "etag", "last_modified", "nonempty_blocks",
            "block_bytes", "header_sha256", "est_valid_values", "est_one_fraction", "sha256"]
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for i, c in enumerate(sel):
            c = dict(c, order=i, sha256="-")
            fh.write("\t".join(str(c[k]) for k in cols) + "\n")
    print(f"band={len(band)} eligible={n} selected={len(sel)} "
          f"download_bytes={sum(c['size_bytes'] for c in sel)} "
          f"est_values={sum(c['est_valid_values'] for c in sel)} "
          f"excluded={[c['tile_id'] for c in cand if c['est_one_fraction'] > ONE_MAX]}", file=sys.stderr)


if __name__ == "__main__":
    main()
