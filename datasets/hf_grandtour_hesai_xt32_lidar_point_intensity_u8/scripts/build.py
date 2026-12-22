#!/usr/bin/env python3
"""Build uint8 Hesai XT32 per-point intensity samples, one per 10 Hz sweep.

Usage: build.py <data_root> <recipe_dir>

For each pinned mission: decode the middle 512-sweep chunk of
hesai_points/intensity ('<f4'), trim each row to the sweep's valid point count
(hesai_points/valid, cross-checked against the non-zero span of
hesai_points/time), narrow the exactly-integral 0..255 values to uint8, and
write one file per sweep in the source point order. In-sweep zero intensities
are kept in place.
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from derive import decode_mission, iter_sweeps, load_targets  # noqa: E402

DATASET_ID = "hf_grandtour_hesai_xt32_lidar_point_intensity_u8"
SERIES_ID = "hesai_xt32_point_intensity_u8"
# Sample-level exclusion rules (verify.py re-applies the same constants):
MIN_VALUES = 1000            # natural-record floor (a real sweep has ~30k-60k points)
MAX_MODAL_FRACTION = 0.80    # one value covering >= 80% of a sweep = blocked / degenerate sweep
MIN_DISTINCT = 16            # structurally degenerate below this


def stats(u8: bytes) -> dict:
    cnt = Counter(u8)
    modal_val, modal_n = cnt.most_common(1)[0]
    n = len(u8)
    return {"value_count": n, "distinct": len(cnt), "modal_value": modal_val,
            "modal_fraction": modal_n / n, "zero_fraction": cnt.get(0, 0) / n,
            "min": min(cnt), "max": max(cnt)}


def exclusion_reason(n: int, st: dict | None) -> str | None:
    if n < MIN_VALUES:
        return "below_min_values"
    if st["modal_fraction"] >= MAX_MODAL_FRACTION:
        return "fill_like_modal_fraction"
    if st["distinct"] < MIN_DISTINCT:
        return "degenerate_low_cardinality"
    return None


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    ddir = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    missions, targets, skipped = load_targets(recipe / "missions.tsv", ddir)
    index, excluded, per_mission = [], [], {}
    for t in targets:
        dec = decode_mission(ddir, t)
        kept = 0
        for g, n, u8, ts in iter_sweeps(t, dec):
            tag = f"{t['mission']}_sweep{g:05d}"
            st = stats(u8) if n else None
            why = exclusion_reason(n, st)
            if why:
                excluded.append({"sample": tag, "reason": why, "value_count": n})
                print(f"EXCLUDED {tag} reason={why} n={n}", flush=True)
                continue
            path = out_dir / f"{tag}.bin"
            path.write_bytes(u8)
            kept += 1
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(u8),
                "value_count": n,
                "mission": t["mission"],
                "sweep_index": g,
                "source_member": f"{t['mission']}/data/hesai_points.tar:hesai_points/intensity/{t['intensity_chunk']}.0",
                "t_first": ts["t_first"],
                "t_last": ts["t_last"],
                "min": st["min"],
                "max": st["max"],
                "distinct": st["distinct"],
                "modal_value": st["modal_value"],
                "modal_fraction": round(st["modal_fraction"], 6),
                "zero_fraction": round(st["zero_fraction"], 6),
                "sha256": hashlib.sha256(u8).hexdigest(),
            })
        rows = [r for r in index if r["mission"] == t["mission"]]
        per_mission[t["mission"]] = {
            "chunk": t["intensity_chunk"], "rows": t["rows"], "n_sweeps_in_mission": t["n_sweeps"],
            "kept": kept, "values": sum(r["value_count"] for r in rows),
            "mean_zero_fraction": round(sum(r["zero_fraction"] for r in rows) / max(1, len(rows)), 4),
        }
        print(f"{t['mission']} chunk={t['intensity_chunk']} rows={t['rows']} kept={kept} "
              f"values={per_mission[t['mission']]['values']} "
              f"zero_frac={per_mission[t['mission']]['mean_zero_fraction']}", flush=True)
    with (idx_dir / "samples.jsonl").open("w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(x["sample_size_bytes"] for x in index)
    vals = sorted(x["value_count"] for x in index)
    summary = {
        "missions_pinned": len(missions),
        "missions_skipped_by_walk": skipped,
        "missions_realized": len({x["mission"] for x in index}),
        "samples": len(index),
        "excluded": excluded,
        "total_size_bytes": total,
        "total_values": sum(vals),
        "value_count_min": vals[0] if vals else 0,
        "value_count_median": vals[len(vals) // 2] if vals else 0,
        "value_count_max": vals[-1] if vals else 0,
        "per_mission": per_mission,
    }
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(index)} excluded={len(excluded)} missions={summary['missions_realized']} "
          f"total_values={summary['total_values']} total_size_bytes={total}")
    if not index:
        raise SystemExit("FATAL: no samples built")


if __name__ == "__main__":
    main()
