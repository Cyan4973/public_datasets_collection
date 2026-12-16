#!/usr/bin/env python3
"""Build int16 GHI site-year samples from the local range cache only.

Usage: build.py <data_root>
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import nsrdb_ghi as N  # noqa: E402

DATASET_ID = "nrel_nsrdb_vietnam_2016_hourly_ghi_i16"
SERIES_ID = "ghi_i16"
CHUNK_LIST_SHA256 = "e77c81226aca0d696409ac63018d638539165cc7b0299d79eefc30f8c223c232"


def main():
    root = Path(sys.argv[1])
    cfg = N.REAL
    store_dir = root / "downloads" / DATASET_ID / "ranges"
    store = H.RangeStore(store_dir, cfg["size"])
    try:
        plan = N.resolve(store, cfg)
    except H.Need as need:
        raise SystemExit(f"download incomplete: {len(need.ranges)} ranges missing; run download.sh")
    if plan["chunk_list_sha256"] != CHUNK_LIST_SHA256:
        raise SystemExit(f"chunk list sha256 {plan['chunk_list_sha256']} != pinned")
    tail = N.check_fill_tail(store, cfg, plan)
    coords = plan["coordinates"]

    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    rows, excluded = [], []
    sites = ["gid\tlatitude\tlongitude\tsite_chunk_column\toffset_in_chunk\tstatus"]
    tot_vals = tot_zero = 0
    for gid, c, s, vals in N.extract_sites(store, cfg, plan):
        lat, lon = coords[2 * gid], coords[2 * gid + 1]
        lo, hi = min(vals), max(vals)
        if lo < N.VALID_MIN or hi > N.VALID_MAX or hi == lo:
            excluded.append({"gid": gid, "min": lo, "max": hi})
            sites.append(f"{gid}\t{lat:.2f}\t{lon:.2f}\t{c}\t{s}\texcluded")
            continue
        zeros = vals.count(0)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/gid_{gid:05d}.bin"
        data = vals.tobytes()
        (root / rel).write_bytes(data)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "nsrdb_gid": gid,
            "latitude": round(lat, 2),
            "longitude": round(lon, 2),
            "site_chunk_column": c,
            "offset_in_chunk": s,
            "min": lo,
            "max": hi,
            "zero_fraction": round(zeros / len(vals), 6),
        })
        sites.append(f"{gid}\t{lat:.2f}\t{lon:.2f}\t{c}\t{s}\tkept")
        tot_vals += len(vals)
        tot_zero += zeros
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "sites.tsv").write_text("\n".join(sites) + "\n")
    stats = {
        "samples": len(rows),
        "excluded_sites": excluded,
        "values": tot_vals,
        "bytes": 2 * tot_vals,
        "zero_fraction": round(tot_zero / max(1, tot_vals), 6),
        "min": min((r["min"] for r in rows), default=None),
        "max": max((r["max"] for r in rows), default=None),
        "fill_tail_chunks": len(tail),
        "chunk_count": plan["chunk_count"],
        "chunk_list_sha256": plan["chunk_list_sha256"],
        "btree_leaf_count": plan["btree_leaf_count"],
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_sites"}),
          f"excluded={len(excluded)}")
    if not rows:
        raise SystemExit("no samples built")


if __name__ == "__main__":
    main()
