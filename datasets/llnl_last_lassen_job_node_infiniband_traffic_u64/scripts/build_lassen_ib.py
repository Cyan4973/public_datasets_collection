#!/usr/bin/env python3
"""Build per-calendar-month uint64 samples of the IBM CSM per-job-node
InfiniBand traffic counters (ib_tx, ib_rx) of the LLNL Lassen supercomputer.

Inputs (LLNL LAST, Lassen-Supercomputer-Job-Dataset):
  final_csm_allocation_history_hashed.csv  -> allocation_id -> begin_time month
  final_csm_allocation_node_history.csv    -> ib_tx / ib_rx per (allocation, node)

Decoder: csv.reader on both tables. The independent re-derivation lives in
verify_lassen_ib.py (csv.DictReader by header name + raw line splitting +
struct packing).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import statistics
import sys
from array import array
from collections import Counter, defaultdict

DATASET_ID = "llnl_last_lassen_job_node_infiniband_traffic_u64"
NODE_HEADER = [
    "allocation_id", "node_name", "shared", "energy", "gpfs_read", "gpfs_write",
    "ib_tx", "ib_rx", "power_cap", "power_shifting_ratio", "power_cap_hit",
    "gpu_usage", "gpu_energy", "cpu_usage", "memory_usage_max",
]
ALLOC_HEADER = [
    "", "allocation_id", "primary_job_id", "launch_node_name", "isolated_cores",
    "user_flags", "system_flags", "ssd_min", "ssd_max", "num_nodes",
    "num_processors", "num_gpus", "projected_memory", "type", "job_type",
    "hashed_user_id", "hashed_user_group_id", "begin_time", "end_time",
    "exit_status", "job_submit_time", "queue", "requeue", "time_limit",
    "smt_mode", "core_blink",
]
A_ID, A_BEGIN = 1, 17
N_ID = 0
# series id -> node_history column index. Keep in sync with verify and manifest.
SERIES = {"ib_tx_u64": 6, "ib_rx_u64": 7}
BEGIN_RE = re.compile(r"^(\d{4}-\d{2})-\d{2} \d{2}:\d{2}:\d{2}(\.\d{1,6})?$")
INT_RE = re.compile(r"^-?\d+$")
U64_MAX = (1 << 64) - 1
# Values >= 2^62 are int64-overflow artifacts of the CSM end-minus-start delta
# (observed: 80 rows per series in 2018-10/2018-12, all within 5e14 of
# 2^63-1, i.e. ~9.22e18 counter units; the largest kept value is ~5.75e14
# (ib_rx; ~1.50e14 for ib_tx) and nothing lies between 1e15 and 9.2e18). Dropped and counted as
# 'int64_overflow_artifact'. Keep in sync with verify.
OVERFLOW_THRESHOLD = 1 << 62
# Month retention (applied to all series together):
#  (a) stub rule: drop a month whose node-row count (rows joined to a
#      begin_time month) is below STUB_FRACTION x the median month row count;
#  (b) degenerate rule: drop a month where more than DEGENERATE_FRACTION of
#      the valid ib_tx values are 0 or 720 (the placeholder readings of the
#      first test allocations in 2018-08).
STUB_FRACTION = 0.05
DEGENERATE_VALUES = (0, 720)
DEGENERATE_FRACTION = 0.5
MIN_VALUES_PER_SAMPLE = 1000
MAX_MALFORMED_FRACTION = 1e-5


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def classify(text: str):
    """Return (category, value). Categories: ok / missing (blank or NA) /
    negative_start_reading (CSM: 'Negative values represent the start
    reading, indicating the end was never written to the database') /
    int64_overflow_artifact (>= 2^62).
    Non-integer text or > 2^64-1 is fatal."""
    if text == "" or text == "NA":
        return "missing", None
    if not INT_RE.match(text):
        raise ValueError(f"non-integer counter text {text!r}")
    v = int(text)
    if v < 0:
        return "negative_start_reading", None
    if v > U64_MAX:
        raise ValueError(f"counter {v} exceeds uint64")
    if v >= OVERFLOW_THRESHOLD:
        return "int64_overflow_artifact", None
    return "ok", v


def load_alloc_months(path: str):
    months: dict[int, str] = {}
    stats = Counter()
    with open(path, "r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != ALLOC_HEADER:
            fail(f"unexpected allocation history header {header}")
        for row in reader:
            stats["rows"] += 1
            if len(row) != len(ALLOC_HEADER):
                stats["malformed"] += 1
                continue
            try:
                aid = int(row[A_ID])
            except ValueError:
                stats["bad_allocation_id"] += 1
                continue
            m = BEGIN_RE.match(row[A_BEGIN])
            if not m:
                stats["begin_time_missing_or_invalid"] += 1
                continue
            month = m.group(1)
            prev = months.get(aid)
            if prev is not None:
                stats["duplicate_allocation_id"] += 1
                if prev != month:
                    fail(f"allocation_id {aid} has begin months {prev} and {month}")
                continue
            months[aid] = month
    if stats["malformed"] > MAX_MALFORMED_FRACTION * stats["rows"]:
        fail(f"allocation history malformed rows {dict(stats)}")
    return months, stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--node-csv", required=True)
    ap.add_argument("--alloc-csv", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    root = args.data_root
    samples_dir = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (samples_dir, index_dir, filtered_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)

    alloc_month, alloc_stats = load_alloc_months(args.alloc_csv)
    print(f"allocation_history={dict(alloc_stats)} allocations_with_month={len(alloc_month)}")

    month_rows: Counter = Counter()
    month_allocs: dict[str, set] = defaultdict(set)
    data = {s: defaultdict(lambda: array("Q")) for s in SERIES}
    skips = {s: defaultdict(Counter) for s in SERIES}
    node_stats = Counter()

    with open(args.node_csv, "r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != NODE_HEADER:
            fail(f"unexpected node history header {header}")
        for row in reader:
            node_stats["rows"] += 1
            if len(row) != len(NODE_HEADER):
                node_stats["malformed"] += 1
                continue
            try:
                aid = int(row[N_ID])
            except ValueError:
                node_stats["bad_allocation_id"] += 1
                continue
            month = alloc_month.get(aid)
            if month is None:
                node_stats["no_allocation_begin_month"] += 1
                continue
            month_rows[month] += 1
            month_allocs[month].add(aid)
            for s, col in SERIES.items():
                try:
                    cat, v = classify(row[col])
                except ValueError as exc:
                    fail(f"node history row {node_stats['rows']}: {exc}")
                if cat == "ok":
                    data[s][month].append(v)
                else:
                    skips[s][month][cat] += 1

    total = node_stats["rows"]
    if total == 0:
        fail("no node history rows")
    if node_stats["malformed"] + node_stats["bad_allocation_id"] > MAX_MALFORMED_FRACTION * total:
        fail(f"node history malformed rows {dict(node_stats)}")
    print(f"node_history={dict(node_stats)}")

    months_all = sorted(month_rows)
    median_rows = statistics.median(month_rows[m] for m in months_all)
    stub_threshold = STUB_FRACTION * median_rows
    degenerate_share = {}
    dropped = {}
    kept_months = []
    for m in months_all:
        tx = data["ib_tx_u64"][m]
        share = (sum(1 for x in tx if x in DEGENERATE_VALUES) / len(tx)) if len(tx) else 1.0
        degenerate_share[m] = round(share, 6)
        if month_rows[m] < stub_threshold:
            dropped[m] = f"stub: {month_rows[m]} node rows < {stub_threshold:.1f}"
        elif share > DEGENERATE_FRACTION:
            dropped[m] = f"degenerate: ib_tx share of 0/720 = {share:.4f} > {DEGENERATE_FRACTION}"
        else:
            kept_months.append(m)
    print(f"months={len(months_all)} median_month_rows={median_rows} kept={len(kept_months)} dropped={dropped}")

    index_rows = []
    totals = {}
    for s in SERIES:
        os.makedirs(os.path.join(samples_dir, s))
        n_values = n_bytes = 0
        sizes = []
        for m in kept_months:
            arr = data[s][m]
            if len(arr) < MIN_VALUES_PER_SAMPLE:
                fail(f"{s} {m}: only {len(arr)} values")
            lo, hi = min(arr), max(arr)
            if lo == hi:
                fail(f"{s} {m}: constant sample")
            if arr.itemsize != 8:
                fail("array('Q') itemsize is not 8")
            out = arr
            if sys.byteorder != "little":
                out = array("Q", arr)
                out.byteswap()
            payload = out.tobytes()
            rel = f"samples/{DATASET_ID}/{s}/{m}.u64"
            with open(os.path.join(root, rel), "wb") as w:
                w.write(payload)
            counts = Counter(arr)
            mode_v, mode_n = counts.most_common(1)[0]
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": s,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(arr),
                "begin_month": m,
                "source_node_rows_in_month": month_rows[m],
                "allocations_in_month": len(month_allocs[m]),
                "skipped": dict(sorted(skips[s][m].items())),
                "min": lo,
                "max": hi,
                "distinct": len(counts),
                "mode_value": mode_v,
                "mode_fraction": round(mode_n / len(arr), 6),
                "zero_fraction": round(counts.get(0, 0) / len(arr), 6),
                "values_above_u32": sum(1 for x in arr if x > 0xFFFFFFFF),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            n_values += len(arr)
            n_bytes += len(payload)
            sizes.append(len(arr))
        totals[s] = {
            "sample_count": len(kept_months),
            "value_count": n_values,
            "total_size_bytes": n_bytes,
            "median_values": statistics.median(sizes),
            "min_values": min(sizes),
            "max_values": max(sizes),
            "skipped_in_kept_months": dict(sum((skips[s][m] for m in kept_months), Counter())),
            "skipped_in_dropped_months": dict(sum((skips[s][m] for m in dropped), Counter())),
        }
        print(f"series={s} samples={len(kept_months)} values={n_values} bytes={n_bytes} "
              f"median={statistics.median(sizes)} min={min(sizes)} max={max(sizes)} "
              f"skipped={totals[s]['skipped_in_kept_months']}")

    primary_bytes = sum(t["total_size_bytes"] for t in totals.values())
    if primary_bytes > 1_000_000_000:
        fail(f"primary bytes {primary_bytes} exceed 1e9")

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as w:
        for r in index_rows:
            w.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_columns": SERIES,
        "allocation_history": dict(alloc_stats),
        "allocations_with_month": len(alloc_month),
        "node_history": dict(node_stats),
        "month_node_rows": dict(sorted(month_rows.items())),
        "month_ib_tx_degenerate_share": degenerate_share,
        "median_month_node_rows": median_rows,
        "stub_fraction": STUB_FRACTION,
        "degenerate_values": list(DEGENERATE_VALUES),
        "degenerate_fraction": DEGENERATE_FRACTION,
        "kept_months": kept_months,
        "dropped_months": dropped,
        "series": totals,
        "primary_bytes": primary_bytes,
    }
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as w:
        json.dump(stats, w, indent=1, sort_keys=True)
    print(f"index_rows={len(index_rows)} primary_bytes={primary_bytes}")


if __name__ == "__main__":
    main()
