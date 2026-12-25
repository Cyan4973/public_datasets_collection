#!/usr/bin/env python3
"""Emit one little-endian float64 sample per downloaded EDB day.

Local files only: downloads/<id>/download_plan.tsv and downloads/<id>/days/.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edb_day  # noqa: E402

DATASET_ID = "mast_jwst_edb_eps_bus_voltage_avg_f64"
SERIES_ID = "se_zbusvlt_bus_voltage_avg_f64"
MNEMONIC = "SE_ZBUSVLT"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe)
    data = Path(args.data_dir)
    dl = data / "downloads" / DATASET_ID
    plan = list(csv.DictReader(open(dl / "download_plan.tsv"), delimiter="\t"))
    days = list(csv.DictReader(open(recipe / "days.tsv"), delimiter="\t"))
    if [r["nominal_day"] for r in plan] != [r["nominal_day"] for r in days]:
        sys.exit("FATAL: download_plan.tsv does not cover days.tsv in order")
    pins = {r["nominal_day"]: r for r in days}

    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir = data / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = data / "filtered" / DATASET_ID
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows_out = []
    seen_hash: dict[str, str] = {}
    total_bytes = 0
    total_values = 0
    all_levels: set[float] = set()
    for p in plan:
        day = p["source_day"]
        pin = pins[p["nominal_day"]]
        if pin["source_day"] != "-":
            for k in ("source_day", "rows_kept", "csv_bytes", "csv_sha256"):
                if pin[k] != p[k]:
                    sys.exit(f"FATAL: {p['nominal_day']}: plan {k}={p[k]} != pinned {pin[k]}")
        src = dl / "days" / f"{MNEMONIC}_{day}.csv"
        raw = src.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != p["csv_sha256"] or len(raw) != int(p["csv_bytes"]):
            sys.exit(f"FATAL: {src.name} differs from download_plan.tsv")
        info = edb_day.parse_day(raw, day)  # raises on any deviation
        values = info["values"]
        if len(values) != int(p["rows_kept"]):
            sys.exit(f"FATAL: {day}: {len(values)} kept rows != plan {p['rows_kept']}")
        blob = edb_day.pack(values)
        stored = struct.unpack(f"<{len(values)}d", blob)
        h = hashlib.sha256(blob).hexdigest()
        if h in seen_hash:
            sys.exit(f"FATAL: {day} duplicates {seen_hash[h]}")
        seen_hash[h] = day
        name = day.replace("-", "") + ".f64"
        (out_dir / name).write_bytes(blob)
        repeats = sum(1 for a, b in zip(stored, stored[1:]) if a == b)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(values),
            "nominal_day": p["nominal_day"],
            "source_day": day,
            "source_url": f"https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/{MNEMONIC}-{day.replace('-', '')}T000000-{day.replace('-', '')}T235959.csv",
            "source_csv_sha256": sha,
            "rows_dropped_before": info["rows_dropped_before"],
            "rows_dropped_after": info["rows_dropped_after"],
            "first_time": info["first_time"],
            "last_time": info["last_time"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "lattice_step_v": edb_day.LATTICE_STEP_V,
            "lattice_code_min": info["lattice_code_min"],
            "lattice_code_max": info["lattice_code_max"],
            "float32_exact_values": sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v),
            "mode_fraction": info["mode_fraction"],
            "cadence_fraction": info["cadence_fraction"],
            "adjacent_repeat_fraction": round(repeats / (len(stored) - 1), 6),
            "sample_sha256": h,
        })
        all_levels.update(stored)
        total_bytes += len(blob)
        total_values += len(values)

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "samples": len(rows_out),
        "total_size_bytes": total_bytes,
        "total_values": total_values,
        "replaced_days": sum(1 for p in plan if p["source_day"] != p["nominal_day"]),
        "min_values_per_sample": min(r["value_count"] for r in rows_out),
        "max_values_per_sample": max(r["value_count"] for r in rows_out),
        "max_mode_fraction": max(r["mode_fraction"] for r in rows_out),
        "min_mode_fraction": min(r["mode_fraction"] for r in rows_out),
        "distinct_values_per_sample": sorted(collections.Counter(r["distinct_values"] for r in rows_out).items()),
        "distinct_values_all_samples": len(all_levels),
        "lattice_code_range": [min(r["lattice_code_min"] for r in rows_out), max(r["lattice_code_max"] for r in rows_out)],
        "float32_exact_values": sum(r["float32_exact_values"] for r in rows_out),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
