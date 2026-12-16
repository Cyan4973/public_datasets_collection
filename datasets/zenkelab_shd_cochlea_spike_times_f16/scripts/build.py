#!/usr/bin/env python3
"""Build the SHD spike-time samples from the local downloads only.

1. Re-validate the pinned .gz files, then gunzip each with the gzip module,
   streaming to extracted/<id>/shd_<split>.h5 (size must equal the pinned
   ISIZE; the gzip CRC-32 is checked by the module at end of stream).
2. Decode spikes/times (VLArray of IEEE binary16) with the stdlib reader in
   shd_h5.py; labels and extra/speaker are read as uint16 index metadata.
3. Emit one sample per utterance row: the row's binary16 words exactly as
   stored (the upstream datatype is little-endian), in source order.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import operator
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shd_h5  # noqa: E402
from common import (  # noqa: E402
    DATASET_ID, LABELS_PATH, MAX_TIME_SECONDS, MIN_ROW_VALUES, SERIES_ID,
    SPEAKER_PATH, SPLITS, SPLIT_ORDER, TIMES_PATH,
)
from validate_download import check_gz  # noqa: E402


def gunzip(source: Path, target: Path, expected_size: int) -> str:
    digest = hashlib.sha256()
    part = target.with_suffix(target.suffix + ".part")
    size = 0
    with gzip.open(source, "rb") as src, part.open("wb") as dst:
        for block in iter(lambda: src.read(1 << 20), b""):
            digest.update(block)
            dst.write(block)
            size += len(block)
    if size != expected_size:
        part.unlink()
        raise SystemExit(f"FATAL: {source.name} decompressed to {size} != {expected_size}")
    part.replace(target)
    return digest.hexdigest()


def check_datasets(h5: shd_h5.H5File, split: str):
    rows = SPLITS[split]["rows"]
    times = h5.dataset(TIMES_PATH)
    pinned = shd_h5.DTYPE_VLEN_F16LE
    if times.dtype_raw[:len(pinned)] != pinned or any(times.dtype_raw[len(pinned):]):
        raise SystemExit(f"FATAL: {split} spikes/times datatype is not vlen<IEEE binary16 LE>: {times.dtype_raw.hex()}")
    if times.shape != (rows,):
        raise SystemExit(f"FATAL: {split} spikes/times has {times.shape} rows, pinned {rows}")
    meta = {}
    for path in (LABELS_PATH, SPEAKER_PATH):
        ds = h5.dataset(path)
        pinned = shd_h5.DTYPE_U16LE
        if ds.dtype_raw[:len(pinned)] != pinned or any(ds.dtype_raw[len(pinned):]):
            raise SystemExit(f"FATAL: {split} {path} datatype is not uint16 LE")
        if ds.shape != (rows,):
            raise SystemExit(f"FATAL: {split} {path} shape {ds.shape} != ({rows},)")
        raw = h5.read_elements(ds)
        meta[path] = struct.unpack(f"<{rows}H", raw)
    return times, meta[LABELS_PATH], meta[SPEAKER_PATH]


def profile_row(split: str, row: int, payload: bytes):
    """Apply the value policy; return (values or None if dropped, reason)."""
    count = len(payload) // 2
    if count < MIN_ROW_VALUES:
        return None, f"fewer than {MIN_ROW_VALUES} spikes ({count})"
    values = struct.unpack(f"<{count}e", payload)
    if max(payload[1::2]) & 0x80:
        raise SystemExit(f"FATAL: {split}[{row}] has a negative (sign-bit) firing time")
    for value in (min(values), max(values)):
        if not math.isfinite(value):
            raise SystemExit(f"FATAL: {split}[{row}] has non-finite firing times")
    if any(math.isnan(v) or math.isinf(v) for v in values):
        raise SystemExit(f"FATAL: {split}[{row}] has non-finite firing times")
    if values[-1] > MAX_TIME_SECONDS:
        raise SystemExit(f"FATAL: {split}[{row}] firing time {values[-1]} exceeds {MAX_TIME_SECONDS} s")
    if not all(map(operator.le, values, values[1:])):
        raise SystemExit(f"FATAL: {split}[{row}] firing times are not non-decreasing")
    distinct = len(set(values))
    if distinct < 2:
        return None, "single distinct firing time"
    return values, distinct


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_dir.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    extracted_dir = data_root / "extracted" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    for path in (download_dir / "README.md", download_dir / "md5sums.txt"):
        if not path.is_file():
            raise SystemExit(f"FATAL: missing {path}; run download.sh")
    extracted_dir.mkdir(parents=True, exist_ok=True)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "splits": {}, "dropped_rows": []}

    if samples_root.exists():
        shutil.rmtree(samples_root)
    series_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    global_min = math.inf
    global_max = -math.inf
    repeat_pairs = 0
    pair_count = 0

    for split in SPLIT_ORDER:
        info = SPLITS[split]
        gz_path = download_dir / info["gz_name"]
        check_gz(split, gz_path)
        h5_path = extracted_dir / f"shd_{split}.h5"
        print(f"gunzip {gz_path.name} -> {h5_path.name}", flush=True)
        h5_sha = gunzip(gz_path, h5_path, info["isize"])
        split_stats = {
            "source_gz": info["gz_name"], "gz_md5": info["gz_md5"],
            "h5_size": info["isize"], "h5_sha256": h5_sha,
            "source_rows": info["rows"], "emitted_rows": 0, "values": 0,
        }
        with shd_h5.H5File(h5_path) as h5:
            times, labels, speakers = check_datasets(h5, split)
            split_stats["filters"] = [fid for fid, _ in times.filters]
            split_stats["chunk_rows"] = times.chunk_dims[0]
            for row, payload in h5.iter_vlen(times, 2):
                values, detail = profile_row(split, row, payload)
                if values is None:
                    stats["dropped_rows"].append({"split": split, "row": row, "reason": detail})
                    continue
                name = f"{split}_{row:05d}.bin"
                out = series_dir / name
                out.write_bytes(payload)
                count = len(values)
                repeats = sum(map(operator.eq, values, values[1:]))
                repeat_pairs += repeats
                pair_count += count - 1
                global_min = min(global_min, values[0])
                global_max = max(global_max, values[-1])
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "role": "primary",
                    "sample_path": out.relative_to(data_root).as_posix(),
                    "numeric_kind": "float",
                    "bit_width": 16,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(payload),
                    "value_count": count,
                    "sample_format": "raw little-endian IEEE binary16 spike firing times (seconds), source order",
                    "natural_record_kind": "shd_spoken_digit_utterance_spike_train",
                    "source_file": info["gz_name"],
                    "source_field": TIMES_PATH,
                    "split": split,
                    "source_row": row,
                    "label": labels[row],
                    "speaker": speakers[row],
                    "minimum": min(values),
                    "maximum": max(values),
                    "distinct_value_count": detail,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
                split_stats["emitted_rows"] += 1
                split_stats["values"] += count
        stats["splits"][split] = split_stats
        print(f"split={split} rows={info['rows']} emitted={split_stats['emitted_rows']} values={split_stats['values']}", flush=True)

    with index_path.open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    stats.update({
        "sample_count": len(index_rows),
        "value_count": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
        "minimum": global_min,
        "maximum": global_max,
        "consecutive_equal_fraction": repeat_pairs / pair_count if pair_count else 0.0,
    })
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"built samples={stats['sample_count']} values={stats['value_count']} "
        f"bytes={stats['total_size_bytes']} median={median} min={global_min} max={global_max} "
        f"dropped={len(stats['dropped_rows'])}"
    )


if __name__ == "__main__":
    main()
