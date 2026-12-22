#!/usr/bin/env python3
"""Build leeds_molecular_crystal_4dstem_merlin_counts_u8 from local prefixes only.

For every scan in sources.tsv: inflate the downloaded zip-member prefix,
locate /Experiments/__unnamed__/data, walk the chunk B-tree leaf chain to the
64 chunks of chunk-row nav_y=32, inflate them (shuffle is the identity for
1-byte elements) and write every diffraction pattern of the two complete
raster lines nav_y = 32, 33 (all 255 nav_x probe positions each) as its own
raw uint8 sample of 257 x 257 detector pixels (det_y slow, det_x fast), named
<scan_id>_y<nav_y>_x<nav_x>.u8.  Missing-value policy: none exist in the
source (uint8 counts, no fill value used: every target chunk must be
allocated); any decode problem, a constant pattern or a count above 252 is
fatal; nothing is dropped.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import l4d  # noqa: E402
import prefix as pfx  # noqa: E402

DATASET_ID = "leeds_molecular_crystal_4dstem_merlin_counts_u8"
SERIES_ID = "diffraction_counts_u8"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    data = Path(a.data_dir)
    rows = pfx.load_sources(str(recipe / "sources.tsv"))
    pdir = data / "downloads" / DATASET_ID / "prefixes"
    sdir = data / "samples" / DATASET_ID / SERIES_ID
    idir = data / "index" / DATASET_ID
    fdir = data / "filtered" / DATASET_ID
    sdir.mkdir(parents=True, exist_ok=True)
    idir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)
    names = []
    for r in rows:
        for y in range(l4d.ROWS_KEPT):
            for x in range(l4d.NAV_X):
                names.append(f"{r['scan_id']}_y{l4d.TARGET_NAV_Y + y:03d}_x{x:03d}.u8")
    keep = set(names)
    for p in sdir.iterdir():
        if p.name not in keep:
            print(f"removing stray sample {p.name}")
            p.unlink()
    index = []
    stats = []
    F = l4d.FRAME
    for r in rows:
        sid = r["scan_id"]
        zpath = pdir / f"{sid}.zprefix"
        meta = json.load(open(pdir / f"{sid}.json", encoding="utf-8"))
        if meta["prefix_bytes"] != zpath.stat().st_size:
            raise SystemExit(f"{sid}: prefix size differs from sidecar")
        z = zpath.read_bytes()
        if hashlib.sha256(z).hexdigest() != meta["prefix_sha256"]:
            raise SystemExit(f"{sid}: prefix sha256 differs from sidecar")
        info, chunks, f = pfx.analyse(z, r)
        if {str(x): list(v) for x, v in chunks.items()} != meta["chunks"]:
            raise SystemExit(f"{sid}: chunk table differs from the download sidecar")
        block = l4d.assemble_row(f, chunks, info["filters"])
        zeros = n252 = 0
        for k in range(l4d.ROWS_KEPT * l4d.NAV_X):
            y, x = l4d.TARGET_NAV_Y + k // l4d.NAV_X, k % l4d.NAV_X
            fr = block[k * F:(k + 1) * F]
            lo = next(v for v in range(256) if fr.find(bytes([v])) >= 0)
            hi = next(v for v in range(255, -1, -1) if fr.find(bytes([v])) >= 0)
            if hi > l4d.MAX_COUNT:
                raise SystemExit(f"{sid} y={y} x={x}: count {hi} > {l4d.MAX_COUNT}")
            if lo == hi:
                raise SystemExit(f"{sid} y={y} x={x}: constant pattern")
            out = sdir / f"{sid}_y{y:03d}_x{x:03d}.u8"
            tmp = out.with_suffix(".tmp")
            tmp.write_bytes(fr)
            os.replace(tmp, out)
            z0 = fr.count(0)
            s252 = fr.count(b"\xfc")
            zeros += z0
            n252 += s252
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": F,
                "value_count": F,
                "shape": [l4d.DET_Y, l4d.DET_X],
                "axes": ["det_y", "det_x"],
                "scan_id": sid,
                "specimen": r["specimen"],
                "session": r["session"],
                "nav_y": y,
                "nav_x": x,
                "source_member": r["member_name"],
                "min": lo,
                "max": hi,
                "zero_count": z0,
                "saturated_252_count": s252,
                "sha256": hashlib.sha256(fr).hexdigest(),
            })
        st = {"scan_id": sid, "specimen": r["specimen"], "patterns": l4d.ROWS_KEPT * l4d.NAV_X,
              "zero_fraction": round(zeros / len(block), 6), "saturated_252_count": n252,
              "prefix_bytes": meta["prefix_bytes"], "member_compressed_size": int(r["compressed_size"])}
        stats.append(st)
        print(f"{sid}: {st['patterns']} patterns zero_fraction={st['zero_fraction']} n252={n252} prefix={meta['prefix_bytes']}")
    with open(idir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idir / "samples.jsonl.tmp", idir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in index)
    json.dump({"samples": len(index), "total_bytes": total, "per_scan": stats},
              open(fdir / "build_stats.json", "w", encoding="utf-8"), indent=1)
    print(f"build: {len(index)} samples, {total} bytes")


if __name__ == "__main__":
    main()
