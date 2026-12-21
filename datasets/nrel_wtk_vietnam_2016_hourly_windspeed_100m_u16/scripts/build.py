#!/usr/bin/env python3
"""Build uint16 100 m wind-speed site-year samples from the local range cache only.

Usage: build.py <data_root>
"""
from __future__ import annotations

import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import wtk_ws as W  # noqa: E402

DATASET_ID = "nrel_wtk_vietnam_2016_hourly_windspeed_100m_u16"
SERIES_ID = "windspeed_100m_u16"
CHUNK_LIST_SHA256 = "3c653ce01b71f338774a1523a639340cc2dc733e18b7935644e3372ce43cbf2d"


def main():
    root = Path(sys.argv[1])
    cfg = W.REAL
    store_dir = root / "downloads" / DATASET_ID / "ranges"
    store = H.RangeStore(store_dir, cfg["size"])
    try:
        plan = W.resolve(store, cfg)
    except H.Need as need:
        raise SystemExit(f"download incomplete: {len(need.ranges)} ranges missing; run download.sh")
    if plan["chunk_list_sha256"] != CHUNK_LIST_SHA256:
        raise SystemExit(f"chunk list sha256 {plan['chunk_list_sha256']} != pinned")
    tail = W.check_fill_tail(store, cfg, plan)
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
    tot_vals = 0
    gmin, gmax = None, None
    for gid, c, s, vals in W.extract_sites(store, cfg, plan):
        lat, lon = coords[gid]
        lo, hi = min(vals), max(vals)
        if W.site_excluded(vals):
            excluded.append({"gid": gid, "min": lo, "max": hi, "fill_count": vals.count(W.FILL)})
            sites.append(f"{gid}\t{lat:.4f}\t{lon:.4f}\t{c}\t{s}\texcluded")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/gid_{gid:07d}.bin"
        data = vals.tobytes() if sys.byteorder == "little" else _le(vals)
        (root / rel).write_bytes(data)
        mode_frac = Counter(vals).most_common(1)[0][1] / len(vals)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "wtk_gid": gid,
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
            "site_chunk_column": c,
            "offset_in_chunk": s,
            "min": lo,
            "max": hi,
            "distinct_values": len(set(vals)),
            "mode_fraction": round(mode_frac, 6),
        })
        sites.append(f"{gid}\t{lat:.4f}\t{lon:.4f}\t{c}\t{s}\tkept")
        tot_vals += len(vals)
        gmin = lo if gmin is None else min(gmin, lo)
        gmax = hi if gmax is None else max(gmax, hi)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "sites.tsv").write_text("\n".join(sites) + "\n")
    stats = {
        "samples": len(rows),
        "excluded_sites": excluded,
        "values": tot_vals,
        "bytes": 2 * tot_vals,
        "min": gmin,
        "max": gmax,
        "fill_tail_chunks": len(tail),
        "chunk_count": plan["chunk_count"],
        "chunk_list_sha256": plan["chunk_list_sha256"],
        "btree_nodes_visited": plan["btree_nodes_visited"],
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_sites"}),
          f"excluded={len(excluded)}")
    if not rows:
        raise SystemExit("no samples built")


def _le(vals):
    from array import array
    v = array("H", vals)
    v.byteswap()
    return v.tobytes()


if __name__ == "__main__":
    main()
