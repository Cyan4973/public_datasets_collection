#!/usr/bin/env python3
"""Independent verification of the ds004973 CW-fNIRS amplitude samples.

For every pinned run: re-check the local SNIRF (size, MD5 = pinned ETag, HDF5
EOF), re-resolve /nirs/data1/dataTimeSeries by path through the HDF5 reader,
re-derive the channel-major sample with a different transposition (row-wise
unpacking instead of strided slicing), byte-compare it with the emitted
sample, re-apply the run-level drop rule with its own code, recompute every
index statistic, reject constant or degenerate output, and check the manifest
sample_count / total_size_bytes against the realized output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ds004973_fnirs as S  # noqa: E402

INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(message: str) -> None:
    raise SystemExit(f"verify FAILED: {message}")


def transpose_rowwise(matrix: bytes, t_points: int) -> bytes:
    channels = [bytearray() for _ in range(S.CHANNELS)]
    row_bytes = S.CHANNELS * 8
    for r in range(t_points):
        row = matrix[r * row_bytes : (r + 1) * row_bytes]
        for c in range(S.CHANNELS):
            channels[c] += row[c * 8 : c * 8 + 8]
    return b"".join(bytes(ch) for ch in channels)


def longest_run(ordered: list[int]) -> int:
    """Largest multiplicity in a sorted list (modal count, by run lengths)."""
    best = run = 0
    previous = None
    for item in ordered:
        run = run + 1 if item == previous else 1
        previous = item
        best = max(best, run)
    return best


def independent_stats(sample: bytes, t_points: int) -> tuple[dict[str, object], list[str]]:
    n = len(sample) // 8
    patterns = struct.unpack(f"<{n}Q", sample)
    values = struct.unpack(f"<{n}d", sample)
    reasons = []
    nonfinite = sum(1 for v in values if math.isnan(v) or math.isinf(v))
    if nonfinite:
        reasons.append("nonfinite")
    if t_points < S.MIN_TIME_POINTS:
        reasons.append("short")
    distinct_ch, modal_ch = [], []
    for c in range(S.CHANNELS):
        part = patterns[c * t_points : (c + 1) * t_points]
        uniq = set(part)
        top = longest_run(sorted(part))
        distinct_ch.append(len(uniq))
        modal_ch.append(round(top / t_points, 6))
        if len(uniq) < S.MIN_DISTINCT_PER_CHANNEL or top / t_points > S.MAX_MODAL_FRACTION:
            reasons.append(f"degenerate channel {c + 1}")
    finite = [v for v in values if math.isfinite(v)]
    f32 = sum(1 for v in finite if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    stats = {
        "value_count": n,
        "time_points": t_points,
        "nonfinite_count": nonfinite,
        "distinct_count": len(set(patterns)),
        "distinct_fraction": round(len(set(patterns)) / n, 6),
        "float32_exact_count": f32,
        "negative_count": sum(1 for v in finite if v < 0),
        "finite_min": min(finite) if finite else None,
        "finite_max": max(finite) if finite else None,
        "finite_mean": math.fsum(finite) / len(finite) if finite else None,
        "channel_distinct_counts": distinct_ch,
        "channel_modal_fractions": modal_ch,
    }
    return stats, reasons


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_root, recipe_dir = args.data_root, args.recipe_dir
    download_dir = data_root / "downloads" / S.DATASET_ID
    index_path = data_root / "index" / S.DATASET_ID / "samples.jsonl"
    sample_dir = data_root / "samples" / S.DATASET_ID / S.SERIES_ID
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in rows:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail(f"index row lacks {missing}")
        if row["sample_path"] in by_path:
            fail(f"duplicate sample_path {row['sample_path']}")
        by_path[row["sample_path"]] = row
    on_disk = {f"samples/{S.DATASET_ID}/{S.SERIES_ID}/{p.name}" for p in sample_dir.glob("*")}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: {sorted(on_disk ^ set(by_path))[:5]}")
    expected_paths = set()
    dropped = []
    total_bytes = 0
    all_hash = hashlib.sha256()
    for run in S.load_runs(recipe_dir):
        path = S.local_snirf(download_dir, run)
        S.check_file(path, int(run["size_bytes"]), run["etag_md5"])
        layout = S.read_layout(path.read_bytes(), int(run["size_bytes"]))
        t_points = int(layout["time_points"])
        derived = transpose_rowwise(layout["matrix"], t_points)
        stats, reasons = independent_stats(derived, t_points)
        rel = f"samples/{S.DATASET_ID}/{S.SERIES_ID}/{S.run_stem(run)}_dataTimeSeries_chmajor.bin"
        if reasons:
            dropped.append(S.run_stem(run))
            if rel in by_path:
                fail(f"{rel} should have been dropped by rule: {reasons}")
            continue
        expected_paths.add(rel)
        if rel not in by_path:
            fail(f"{rel} missing from index although it passes the drop rule")
        row = by_path[rel]
        sample = (data_root / rel).read_bytes()
        if sample != derived:
            fail(f"{rel} differs from the re-derived channel-major matrix")
        if len(set(sample[i : i + 8] for i in range(0, min(len(sample), 8 * 4096), 8))) <= 1:
            fail(f"{rel} is constant")
        fixed = {"dataset_id": S.DATASET_ID, "series_id": S.SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                 "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(sample),
                 "sample_shape": [S.CHANNELS, t_points], "subject": run["subject"], "task": int(run["task"]),
                 "source_key": run["s3_key"], "source_etag": run["etag_md5"],
                 "sha256": hashlib.sha256(sample).hexdigest()}
        for key, value in {**fixed, **stats}.items():
            got = row.get(key)
            if isinstance(value, float) and isinstance(got, float):
                if value != got:
                    fail(f"{rel} {key} index={got!r} recomputed={value!r}")
            elif got != value:
                fail(f"{rel} {key} index={got!r} recomputed={value!r}")
        if stats["finite_min"] == stats["finite_max"]:
            fail(f"{rel} constant")
        total_bytes += len(sample)
        all_hash.update(sample)
    if expected_paths != set(by_path):
        fail(f"index lists unexpected samples {sorted(set(by_path) - expected_paths)[:5]}")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == S.SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series")
    if series[0]["sample_count"] != len(expected_paths) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(expected_paths)}/{total_bytes}")
    print(f"verify ok samples={len(expected_paths)} bytes={total_bytes} dropped_by_rule={dropped} "
          f"content_sha256={all_hash.hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
