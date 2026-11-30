#!/usr/bin/env python3
"""Build mendeley_milling_toolwear_dynamometer_force_f32 from local files only.

For every run in runs.tsv (297 runs, pinned), decode /signals_sensor/
force_sensor_x, _y and _z (chunked deflate float32, shape (1, n)) and write each
axis unchanged as one raw little-endian float32 sample of n values:

    samples/<id>/force_sensor_<axis>_f32/<run stem>.bin

time_sensor and the 500 Hz /signals_machine group are not emitted.  NaN or
infinite values, constant series, or label mismatches are fatal (none expected).
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mill_h5  # noqa: E402

DATASET_ID = "mendeley_milling_toolwear_dynamometer_force_f32"
AXES = ("x", "y", "z")


def decode_run(path: Path, row: dict) -> tuple[dict[str, bytes], int]:
    f = mill_h5.H5File(path.read_bytes())
    for label in ("machine", "tool", "run", "wear"):
        if f.read_int_scalar(f"/labels/{label}") != int(row[label]):
            raise SystemExit(f"{path.name}: /labels/{label} disagrees with runs.tsv")
    out = {}
    lengths = set()
    for axis in AXES:
        shape, esize, data = f.read_dataset(f"/signals_sensor/force_sensor_{axis}")
        if esize != 4 or len(shape) != 2 or shape[0] != 1:
            raise SystemExit(f"{path.name}: force_sensor_{axis} shape {shape} esize {esize}")
        lengths.add(shape[1])
        out[axis] = data
    if len(lengths) != 1:
        raise SystemExit(f"{path.name}: axis lengths differ {lengths}")
    return out, lengths.pop()


def stats(data: bytes) -> dict:
    values = array.array("f")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    total = math.fsum(values)  # NaN in -> NaN out; +-inf in -> inf/ValueError
    if not math.isfinite(total):
        raise ValueError("non-finite value")
    lo, hi = min(values), max(values)
    if lo == hi:
        raise ValueError("constant series")
    return {"min": lo, "max": hi, "mean": total / len(values), "unique_values": len(set(values))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = Path(args.repo_root) / data_root
    recipe = Path(args.recipe_dir)
    downloads = data_root / "downloads" / DATASET_ID / "runs"
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    with open(recipe / "runs.tsv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 297:
        raise SystemExit(f"runs.tsv has {len(rows)} rows, expected 297")
    for axis in AXES:
        series_dir = samples_root / f"force_sensor_{axis}_f32"
        series_dir.mkdir(parents=True, exist_ok=True)
        for stale in series_dir.glob("*.bin"):
            stale.unlink()
    index_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    lengths = []
    for i, row in enumerate(rows, 1):
        src = downloads / row["filename"]
        if not src.is_file() or src.stat().st_size != int(row["size"]):
            raise SystemExit(f"missing or wrong-size download {src}")
        decoded, n = decode_run(src, row)
        lengths.append(n)
        stem = row["filename"][:-3]
        for axis in AXES:
            data = decoded[axis]
            try:
                st = stats(data)
            except ValueError as exc:
                raise SystemExit(f"{row['filename']} force_sensor_{axis}: {exc}")
            series_id = f"force_sensor_{axis}_f32"
            out = samples_root / series_id / f"{stem}.bin"
            out.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": n,
                "source_file": row["filename"],
                "source_field": f"/signals_sensor/force_sensor_{axis}",
                "source_sha256": row["sha256"],
                "machine": int(row["machine"]),
                "tool": int(row["tool"]),
                "run": int(row["run"]),
                "contact_time_s": int(row["contact_time"]),
                "wear_vb_um": int(row["wear"]),
                "sample_rate_hz": 25000,
                "unit": "N",
                "min": st["min"],
                "max": st["max"],
                "mean": st["mean"],
                "unique_values": st["unique_values"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        if i % 25 == 0:
            print(f"decoded {i}/{len(rows)} runs", flush=True)
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {"runs": len(rows), "run_length_min": min(lengths), "run_length_max": max(lengths),
               "run_length_counts": {}, "series": {}}
    for n in sorted(set(lengths)):
        summary["run_length_counts"][str(n)] = lengths.count(n)
    for axis in AXES:
        sid = f"force_sensor_{axis}_f32"
        recs = [r for r in index_rows if r["series_id"] == sid]
        summary["series"][sid] = {
            "sample_count": len(recs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in recs),
            "value_count": sum(r["value_count"] for r in recs),
            "min": min(r["min"] for r in recs),
            "max": max(r["max"] for r in recs),
        }
    (index_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    total = sum(s["total_size_bytes"] for s in summary["series"].values())
    print(f"build ok samples={len(index_rows)} primary_bytes={total}")


if __name__ == "__main__":
    main()
