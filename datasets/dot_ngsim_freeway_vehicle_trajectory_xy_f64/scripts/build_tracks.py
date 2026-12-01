#!/usr/bin/env python3
"""Build interleaved Global_X/Global_Y float64 passage tracks from local pages.

Pages are already sorted by (vehicle_id, global_time, :id). A passage is a
maximal run of rows with one vehicle_id in which global_time advances by
exactly 100 ms and frame_id by exactly 1. Exact duplicate rows (same
vehicle_id, frame_id, global_time, global_x, global_y) are dropped; a
duplicated (vehicle_id, global_time) key with different content is fatal.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import statistics
import struct
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "dot_ngsim_freeway_vehicle_trajectory_xy_f64"
SERIES_ID = "ngsim_freeway_global_xy_f64"
HEADER = [":id", "vehicle_id", "frame_id", "global_time", "global_x", "global_y"]
LOCATIONS = [("us-101", "us101"), ("i-80", "i80")]
EXPECTED_ROWS = {"us-101": 4802933, "i-80": 4566387}
EXPECTED_EXACT_DUPLICATES = {"us-101": 704000, "i-80": 0}
MIN_FRAMES = 100


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def iter_rows(page_dir: Path):
    pages = sorted(page_dir.glob("page_*.csv"))
    if not pages:
        fail(f"no pages under {page_dir}")
    for page in pages:
        with page.open(newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            if next(reader, None) != HEADER:
                fail(f"{page}: unexpected header")
            for row in reader:
                if len(row) != 6:
                    fail(f"{page}: malformed row {row!r}")
                yield int(row[1]), int(row[2]), int(row[3]), row[4], row[5]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if (data_root / "samples" / DATASET_ID).exists():
        shutil.rmtree(data_root / "samples" / DATASET_ID)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict] = []
    stats: dict = {"min_frames": MIN_FRAMES, "locations": {}}

    for location, tag in LOCATIONS:
        st = {
            "rows": 0,
            "exact_duplicate_rows_dropped": 0,
            "passages_total": 0,
            "passages_kept": 0,
            "passages_dropped_short": 0,
            "rows_in_short_passages": 0,
            "passages_dropped_constant_axis": 0,
            "split_reasons": Counter(),
            "kept_frames": [],
        }
        seg: list[tuple[int, int, int, str, str]] = []

        def close() -> None:
            if not seg:
                return
            st["passages_total"] += 1
            n = len(seg)
            if n < MIN_FRAMES:
                st["passages_dropped_short"] += 1
                st["rows_in_short_passages"] += n
                return
            xs = [float(r[3]) for r in seg]
            ys = [float(r[4]) for r in seg]
            if min(xs) == max(xs) or min(ys) == max(ys):
                st["passages_dropped_constant_axis"] += 1
                return
            v, f0, t0 = seg[0][0], seg[0][1], seg[0][2]
            values: list[float] = []
            for x, y in zip(xs, ys):
                values.append(x)
                values.append(y)
            payload = struct.pack(f"<{len(values)}d", *values)
            name = f"{tag}_veh{v:04d}_t{t0}.bin"
            path = out_dir / name
            if path.exists():
                fail(f"duplicate sample name {name}")
            path.write_bytes(payload)
            stored = struct.unpack(f"<{len(values)}d", payload)
            sx, sy = stored[0::2], stored[1::2]
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "role": "primary",
                    "natural_record_kind": "ngsim_vehicle_passage",
                    "sample_axes": ["frame_10hz", "global_x_global_y"],
                    "location": location,
                    "vehicle_id": v,
                    "frame_id_start": f0,
                    "global_time_start_ms": t0,
                    "frame_count": n,
                    "min_value": min(stored),
                    "max_value": max(stored),
                    "global_x_min": min(sx),
                    "global_x_max": max(sx),
                    "global_y_min": min(sy),
                    "global_y_max": max(sy),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
            st["passages_kept"] += 1
            st["kept_frames"].append(n)

        prev = None
        for row in iter_rows(dl / "pages" / location):
            st["rows"] += 1
            v, f, t, xs, ys = row
            if prev is not None and prev[0] == v and prev[2] == t:
                if prev == row:
                    st["exact_duplicate_rows_dropped"] += 1
                    continue
                fail(f"{location}: conflicting rows for vehicle {v} time {t}: {prev} vs {row}")
            if prev is not None and prev[0] == v and t - prev[2] == 100 and f - prev[1] == 1:
                seg.append(row)
            else:
                if prev is not None:
                    if prev[0] != v:
                        st["split_reasons"]["new_vehicle_id"] += 1
                    elif t - prev[2] == 100:
                        st["split_reasons"]["frame_step_not_1"] += 1
                    elif f - prev[1] == 1:
                        st["split_reasons"]["time_step_not_100ms"] += 1
                    else:
                        st["split_reasons"]["time_and_frame_jump"] += 1
                close()
                seg = [row]
            prev = row
        close()

        if st["rows"] != EXPECTED_ROWS[location]:
            fail(f"{location}: {st['rows']} rows != expected {EXPECTED_ROWS[location]}")
        if st["exact_duplicate_rows_dropped"] != EXPECTED_EXACT_DUPLICATES[location]:
            fail(
                f"{location}: {st['exact_duplicate_rows_dropped']} exact duplicates != expected "
                f"{EXPECTED_EXACT_DUPLICATES[location]}"
            )
        frames = st.pop("kept_frames")
        st["split_reasons"] = dict(st["split_reasons"])
        st["kept_frames_min"] = min(frames)
        st["kept_frames_median"] = statistics.median(frames)
        st["kept_frames_max"] = max(frames)
        st["kept_values"] = 2 * sum(frames)
        stats["locations"][location] = st
        print(f"location={location} " + " ".join(f"{k}={v}" for k, v in st.items()))

    index_rows.sort(key=lambda r: r["sample_path"])
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in index_rows]
    stats["sample_count"] = len(index_rows)
    stats["total_values"] = sum(counts)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    stats["median_values"] = statistics.median(counts)
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"samples={stats['sample_count']} values={stats['total_values']} "
        f"bytes={stats['total_size_bytes']} median_values={stats['median_values']}"
    )


if __name__ == "__main__":
    main()
