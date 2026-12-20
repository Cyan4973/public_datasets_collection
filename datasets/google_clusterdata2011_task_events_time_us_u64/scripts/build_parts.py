#!/usr/bin/env python3
"""Build per-part uint64 event-time samples from Google clusterdata-2011-2 task_events.

Each task_events part file (part-NNNNN-of-00500.csv.gz, headerless CSV, 13
fields) is the publisher's fixed trace-time slice
[TRACE_START + k * SLICE, TRACE_START + (k + 1) * SLICE) of the task
state-transition event log (SUBMIT, SCHEDULE, EVICT, FAIL, FINISH, KILL,
LOST, UPDATE_*). For every pinned part this writes field 1 'time'
(microseconds; the trace starts at 600 s) as one raw little-endian uint64
sample, values in file order (never sorted or de-duplicated).

Missing-value policy:
  * time == 0 (event before the trace window) and time == 2**63 - 1 (event
    after the trace window) are trace sentinels: dropped and counted.
  * Any other value must be a decimal integer inside the part's slice and
    <= 2.6e12; otherwise the build fails. An empty or non-decimal time, or a
    row without exactly 13 fields, is fatal.
  * Kept values must be non-decreasing in file order (equal adjacent values
    are allowed and counted); a decrease is fatal.
Only column 1 is emitted. Job IDs, task indices, machine IDs, user hashes,
event types, priorities and resource requests are not emitted; the
event-type histogram goes to the stats file as documentation only.
Pure standard library (gzip + csv + array).
"""
from __future__ import annotations

import argparse
import array
import csv
import gzip
import hashlib
import io
import json
import re
import shutil
import statistics
import sys
from pathlib import Path

SERIES_ID = "task_event_time_us_u64"
SENTINEL_LOW = 0
SENTINEL_HIGH = (1 << 63) - 1
MAX_VALID_US = 2_600_000_000_000
N_FIELDS = 13
MIN_VALUES = 1000
MAX_PRIMARY_BYTES = 1_000_000_000
PART_RE = re.compile(r"^part-(\d{5})-of-00500\.csv\.gz$")


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def build_part(path: Path, k: int, t0: int, slice_us: int) -> tuple[array.array, dict]:
    lo_bound = t0 + k * slice_us
    hi_bound = t0 + (k + 1) * slice_us
    values = array.array("Q")
    rows = 0
    sent_lo = 0
    sent_hi = 0
    equal_adjacent = 0
    event_types: dict[str, int] = {}
    prev = -1
    with gzip.open(path, "rb") as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline=""))
        for line_number, row in enumerate(reader, 1):
            rows += 1
            if len(row) != N_FIELDS:
                fail(f"{path.name}:{line_number}: expected {N_FIELDS} fields, got {len(row)}")
            token = row[0]
            if not token.isdigit():
                fail(f"{path.name}:{line_number}: non-decimal time {token!r}")
            t = int(token)
            event_types[row[5]] = event_types.get(row[5], 0) + 1
            if t == SENTINEL_LOW:
                sent_lo += 1
                continue
            if t == SENTINEL_HIGH:
                sent_hi += 1
                continue
            if t > MAX_VALID_US:
                fail(f"{path.name}:{line_number}: time {t} above {MAX_VALID_US}")
            if not lo_bound <= t < hi_bound:
                fail(f"{path.name}:{line_number}: time {t} outside part slice [{lo_bound}, {hi_bound})")
            if t < prev:
                fail(f"{path.name}:{line_number}: time decreases ({prev} -> {t})")
            if t == prev:
                equal_adjacent += 1
            prev = t
            values.append(t)
    info = {
        "part_index": k,
        "source_file": path.name,
        "slice_start_us": lo_bound,
        "slice_end_us": hi_bound,
        "rows_read": rows,
        "sentinel_zero_dropped": sent_lo,
        "sentinel_max_dropped": sent_hi,
        "equal_adjacent_values": equal_adjacent,
        "event_type_counts": dict(sorted(event_types.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else -1)),
    }
    return values, info


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--trace-start-us", type=int, required=True)
    parser.add_argument("--slice-us", type=int, required=True)
    parser.add_argument("--samples-dir", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--stats", required=True)
    args = parser.parse_args()

    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir).resolve()
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    out_dir = samples_dir / SERIES_ID
    out_dir.mkdir(parents=True)

    index_rows: list[dict] = []
    parts_stats: list[dict] = []
    total_bytes = 0
    seen = set()
    for src in args.source:
        path = Path(src)
        m = PART_RE.match(path.name)
        if not m:
            fail(f"unexpected source name {path.name}")
        k = int(m.group(1))
        if k in seen:
            fail(f"duplicate part {k}")
        seen.add(k)
        values, info = build_part(path, k, args.trace_start_us, args.slice_us)
        n = len(values)
        if n < MIN_VALUES:
            fail(f"{path.name}: only {n} values")
        lo, hi = min(values), max(values)
        if not lo < hi:
            fail(f"{path.name}: constant sample ({lo})")
        if values[0] != lo or values[-1] != hi:
            fail(f"{path.name}: first/last value are not min/max of a non-decreasing stream")
        stored = array.array("Q", values)
        if sys.byteorder != "little":
            stored.byteswap()
        payload = stored.tobytes()
        out = out_dir / f"part-{k:05d}.u64"
        out.write_bytes(payload)
        total_bytes += len(payload)
        # min/max/distinct re-read from the stored uint64 payload
        check = array.array("Q")
        check.frombytes(payload)
        if sys.byteorder != "little":
            check.byteswap()
        distinct = n - info["equal_adjacent_values"]  # non-decreasing: distinct = n - equal adjacent
        gaps = [b - a for a, b in zip(check, check[1:])]
        row = {
            "dataset_id": args.dataset_id,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "part_index": k,
            "source_file": path.name,
            "slice_start_us": info["slice_start_us"],
            "slice_end_us": info["slice_end_us"],
            "rows_read": info["rows_read"],
            "sentinel_zero_dropped": info["sentinel_zero_dropped"],
            "sentinel_max_dropped": info["sentinel_max_dropped"],
            "equal_adjacent_values": info["equal_adjacent_values"],
            "min_value": min(check),
            "max_value": max(check),
            "distinct_values": distinct,
            "median_gap_us": statistics.median(gaps),
            "max_gap_us": max(gaps),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        parts_stats.append(info)
        print(
            f"part {k:03d}: rows={info['rows_read']} values={n} sentinels={info['sentinel_zero_dropped']}+{info['sentinel_max_dropped']} "
            f"equal_adjacent={info['equal_adjacent_values']} range=[{row['min_value']}, {row['max_value']}] "
            f"median_gap={row['median_gap_us']} max_gap={row['max_gap_us']}",
            flush=True,
        )

    if total_bytes > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total_bytes} exceed {MAX_PRIMARY_BYTES}")
    counts = [r["value_count"] for r in index_rows]
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=False) + "\n")
    stats = {
        "dataset_id": args.dataset_id,
        "series_id": SERIES_ID,
        "trace_start_us": args.trace_start_us,
        "slice_us": args.slice_us,
        "samples": len(index_rows),
        "total_values": sum(counts),
        "total_bytes": total_bytes,
        "median_values": statistics.median(counts),
        "rows_read": sum(p["rows_read"] for p in parts_stats),
        "sentinel_zero_dropped": sum(p["sentinel_zero_dropped"] for p in parts_stats),
        "sentinel_max_dropped": sum(p["sentinel_max_dropped"] for p in parts_stats),
        "equal_adjacent_values": sum(p["equal_adjacent_values"] for p in parts_stats),
        "parts": parts_stats,
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(
        f"samples={stats['samples']} values={stats['total_values']} bytes={total_bytes} median_values={stats['median_values']} "
        f"rows_read={stats['rows_read']} sentinels_dropped={stats['sentinel_zero_dropped']}+{stats['sentinel_max_dropped']} "
        f"equal_adjacent={stats['equal_adjacent_values']}"
    )


if __name__ == "__main__":
    main()
