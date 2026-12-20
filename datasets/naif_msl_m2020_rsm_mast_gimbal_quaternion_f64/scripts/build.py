#!/usr/bin/env python3
"""Local build: pinned RSM tlmenc CK kernels -> little-endian float64 q0 samples.

Uses only files under $DATA_DIR/downloads/<id>/ written by download.sh.
Per kernel and gimbal it concatenates the scalar quaternion component q0 of
every pointing record of that gimbal's type-3 segments, in SCLK order, into
one sample:

  msl_rsm_azimuth_qw_f64      MSL   -76202 rel. -76201   (rotation about Z)
  msl_rsm_elevation_qw_f64    MSL   -76204 rel. -76203   (rotation about Y)
  m2020_rsm_azimuth_qw_f64    M2020 -168202 rel. -168201 (rotation about Z)
  m2020_rsm_elevation_qw_f64  M2020 -168204 rel. -168203 (rotation about Y)

Words are copied bit-exactly (byte swap only for BIG-IEEE kernels).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ck_rsm as ck  # noqa: E402
from download_check import load_tsv, validate_kernel  # noqa: E402

DATASET_ID = "naif_msl_m2020_rsm_mast_gimbal_quaternion_f64"
SERIES = {(r, g): f"{r}_rsm_{g}_qw_f64" for r in ("msl", "m2020") for g in ("azimuth", "elevation")}
MAX_PRIMARY_BYTES = 1_000_000_000
FILL_WARN_FRACTION = 0.8


def describe(values) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    repeats = sum(1 for i in range(1, n) if values[i] == values[i - 1])
    return {
        "distinct_count": len(counts),
        "top_value": top_value,
        "top_value_fraction": top_count / n,
        "repeat_previous_fraction": repeats / (n - 1) if n > 1 else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipe", required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    recipe = Path(args.recipe)
    data_dir = Path(args.data_dir).resolve()
    downloads = data_dir / "downloads" / DATASET_ID
    samples_root = data_dir / "samples" / DATASET_ID
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_dir / "filtered" / DATASET_ID / "kernel_stats.json"

    sources = load_tsv(str(recipe / "sources.tsv"))
    segments = load_tsv(str(recipe / "segments.tsv"))
    checksum_file = downloads / "checksums.sha256"
    if not checksum_file.is_file():
        raise SystemExit(f"missing {checksum_file}; run download.sh first")
    recorded = {}
    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(None, 1)
        recorded[name.strip()] = digest

    if samples_root.exists():
        shutil.rmtree(samples_root)
    for series in SERIES.values():
        (samples_root / series).mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    kernel_stats = []
    warnings = []
    for row in sources:
        name = row["file_name"]
        rover = row["rover"]
        blob = (downloads / "kernels" / name).read_bytes()
        facts = validate_kernel(row, [r for r in segments if r["file_name"] == name], blob)
        if recorded.get(f"kernels/{name}") != facts["sha256"]:
            raise SystemExit(f"{name}: sha256 differs from the download record")
        stem = name[:-3]
        kinfo = {
            "file_name": name, "rover": rover, "sol_start": row["sol_start"], "sol_end": row["sol_end"],
            "version": int(row["version"]), "binary_format": facts["header"]["binary_format"],
            "sha256": facts["sha256"], "sparse_snapshot": int(row["sparse_snapshot"]), "gimbals": {},
        }
        for gimbal in ("azimuth", "elevation"):
            g = facts["gimbals"][gimbal]
            series = SERIES[(rover, gimbal)]
            payload = b"".join(result["q0_le"] for _, result in g["parts"])
            values = ck.le_doubles(payload)
            if len(values) != g["n"]:
                raise SystemExit(f"{name} {gimbal}: value count mismatch")
            if any(not math.isfinite(v) for v in values):
                raise SystemExit(f"{name} {gimbal}: non-finite q0")
            lo, hi = min(values), max(values)
            if lo == hi:
                raise SystemExit(f"{name} {gimbal}: constant q0 sample")
            if lo < 0.0 or hi > 1.0:
                raise SystemExit(f"{name} {gimbal}: q0 outside [0, 1] ({lo}, {hi})")
            desc = describe(values)
            if desc["top_value_fraction"] >= FILL_WARN_FRACTION:
                warnings.append(f"{name} {gimbal}: one value covers {desc['top_value_fraction']:.1%} of records")
            path = samples_root / series / f"{stem}.bin"
            path.write_bytes(payload)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series,
                "role": "primary",
                "sample_path": path.relative_to(data_dir).as_posix(),
                "numeric_kind": "float",
                "float_format": "ieee754",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "shape": [len(values)],
                "min": lo,
                "max": hi,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_file": name,
                "rover": rover,
                "gimbal": gimbal,
                "sol_start": row["sol_start"],
                "sol_end": row["sol_end"],
                "segment_ordinals": [ordinal for ordinal, _ in g["parts"]],
                "nints": g["nints"],
                "sparse_snapshot": int(row["sparse_snapshot"]),
                "repeat_previous_fraction": desc["repeat_previous_fraction"],
                "top_value_fraction": desc["top_value_fraction"],
                "distinct_count": desc["distinct_count"],
            })
            kinfo["gimbals"][gimbal] = {
                "series_id": series, "value_count": len(values), "nints": g["nints"], "segments": len(g["parts"]),
                "min": lo, "max": hi, "max_quaternion_norm_deviation": g["max_norm_dev"], **desc,
            }
            print(f"{name} {gimbal}: N={len(values)} segs={len(g['parts'])} NINTS={g['nints']} q0=[{lo:.6f},{hi:.6f}] "
                  f"distinct={desc['distinct_count']} repeat_prev={desc['repeat_previous_fraction']:.3f} "
                  f"top={desc['top_value_fraction']:.3f}{' SPARSE' if int(row['sparse_snapshot']) else ''}", flush=True)
        kernel_stats.append(kinfo)

    primary_values = sum(r["value_count"] for r in index_rows)
    primary_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    median_values = statistics.median(r["value_count"] for r in index_rows)
    if primary_values < 10_000 and primary_bytes < 102_400:
        raise SystemExit("primary output below the aggregate floor")
    if median_values < 1_000:
        raise SystemExit("median primary sample below 1,000 values")
    if primary_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB")

    index_rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with index_path.open("w", encoding="utf-8") as handle:
        for record in index_rows:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    per_series = {}
    for series in SERIES.values():
        chosen = [r for r in index_rows if r["series_id"] == series]
        per_series[series] = {
            "sample_count": len(chosen),
            "value_count": sum(r["value_count"] for r in chosen),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in chosen),
            "median_sample_values": statistics.median(r["value_count"] for r in chosen),
            "sparse_snapshot_samples": sum(r["sparse_snapshot"] for r in chosen),
        }
    stats = {
        "dataset_id": DATASET_ID,
        "kernels": kernel_stats,
        "series": per_series,
        "primary_sample_count": len(index_rows),
        "primary_value_count": primary_values,
        "primary_sample_bytes": primary_bytes,
        "median_primary_sample_values": median_values,
        "fill_warnings": warnings,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for series, info in per_series.items():
        print(f"series {series}: samples={info['sample_count']} values={info['value_count']} bytes={info['total_size_bytes']} "
              f"median={info['median_sample_values']} sparse_snapshot_samples={info['sparse_snapshot_samples']}")
    for warning in warnings:
        print(f"WARNING fill: {warning}")
    print(f"built primary samples={len(index_rows)} values={primary_values} bytes={primary_bytes} median_values={median_values}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ck.CKError as error:
        raise SystemExit(f"invalid CK payload: {error}") from error
