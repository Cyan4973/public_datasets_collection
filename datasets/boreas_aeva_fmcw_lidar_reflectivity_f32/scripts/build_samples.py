#!/usr/bin/env python3
"""Build Boreas Aeva Aeries II per-point reflectivity float32 samples.

For every pinned frame (sources.tsv) the source `.bin` (N x 40 bytes:
x, y, z, radial_velocity, intensity, signal_quality, reflectivity, time as
little-endian float32, then an 8-byte point_flags word) is validated with the
shared policy in boreas_aeva.decode_frame (any violation is fatal, nothing is
clamped or dropped) and field 6 (reflectivity) is copied bit-for-bit as
little-endian float32 in native point order: one N-value sample per frame.

Outputs
  samples/<id>/<series>/<sequence>__<timestamp_us>.f32
  index/<id>/samples.jsonl
  filtered/<id>/build_stats.json   (per-sample min/max, distinct values, tail fraction, ...)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import boreas_aeva  # noqa: E402

DATASET_ID = "boreas_aeva_fmcw_lidar_reflectivity_f32"
SERIES_ID = "boreas_aeva_frame_reflectivity_f32"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (series_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*"):
        stale.unlink()

    rows = boreas_aeva.load_sources(args.sources)
    index_rows = []
    stats = []
    for row in rows:
        src = boreas_aeva.local_path(download_dir, row)
        problem = boreas_aeva.check_one(src, row, semantic=False)
        if problem:
            raise SystemExit(f"BUILD FAIL {row['key']}: {problem}")
        raw = src.read_bytes()
        try:
            res = boreas_aeva.decode_frame(raw, row["key"])
        except ValueError as exc:
            raise SystemExit(f"BUILD FAIL {exc}")
        data = res["reflectivity"]
        n = res["point_count"]
        if n != row["point_count"] or len(data) != 4 * n:
            raise SystemExit(f"BUILD FAIL {row['key']}: point count {n} != pinned {row['point_count']}")
        if res["distinct_values"] < 100:
            raise SystemExit(f"BUILD FAIL {row['key']}: degenerate reflectivity ({res['distinct_values']} distinct)")
        name = f"{row['sequence']}__{row['timestamp_us']}.f32"
        out = series_dir / name
        tmp = out.with_suffix(".f32.part")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        info = {
            "sequence": row["sequence"],
            "timestamp_us": row["timestamp_us"],
            "point_count": n,
            "min": res["min"],
            "max": res["max"],
            "zero_fraction": round(res["zero_count"] / n, 6),
            "retroreflective_fraction_gt100": round(res["retro_count"] / n, 6),
            "distinct_values": res["distinct_values"],
            "time_offset_min": res["time_min"],
            "time_offset_max": res["time_max"],
        }
        stats.append(info)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": n,
            "sample_shape": [n],
            "sequence": row["sequence"],
            "timestamp_us": row["timestamp_us"],
            "source_key": row["key"],
            "source_md5": row["md5"],
            "source_size_bytes": row["size_bytes"],
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "min": res["min"],
            "max": res["max"],
            "zero_fraction": info["zero_fraction"],
            "distinct_values": res["distinct_values"],
        })
        print(f"sample={name} points={n} min={res['min']:.6g} max={res['max']:.6g} "
              f"distinct={res['distinct_values']} retro_gt100={info['retroreflective_fraction_gt100']:.4f}")

    index_path = index_dir / "samples.jsonl"
    tmp = index_path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, index_path)

    counts = sorted(r["value_count"] for r in index_rows)
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    total_values = sum(counts)
    total_bytes = 4 * total_values
    maxima = sorted(s["max"] for s in stats)
    retro = sorted(s["retroreflective_fraction_gt100"] for s in stats)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": m,
        "sequence_count": len({s["sequence"] for s in stats}),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
        "overall_min": min(s["min"] for s in stats),
        "overall_max": maxima[-1],
        "sample_max_median": maxima[m // 2],
        "zero_count_total": sum(round(s["zero_fraction"] * s["point_count"]) for s in stats),
        "retroreflective_fraction_gt100_min": retro[0],
        "retroreflective_fraction_gt100_median": retro[m // 2],
        "retroreflective_fraction_gt100_max": retro[-1],
        "samples": stats,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"samples={m} total_values={total_values} total_bytes={total_bytes} median_values={median} "
          f"overall_min={summary['overall_min']:.6g} overall_max={summary['overall_max']:.6g} "
          f"sample_max_median={summary['sample_max_median']:.6g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
