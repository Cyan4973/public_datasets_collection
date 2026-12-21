#!/usr/bin/env python3
"""Build per-submit-month uint32 samples of Slurm wallclock_req and run_time
(integer seconds) from the NREL Eagle job trace (eagle_data.csv.bz2).

Decoder: stdlib bz2 stream + csv.reader + decimal.Decimal parsing.
The independent re-derivation lives in verify_eagle.py.
"""
from __future__ import annotations

import argparse
import bz2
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
from decimal import Decimal, InvalidOperation

DATASET_ID = "nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32"
HEADER = [
    "job_id", "user", "account", "partition", "qos", "wallclock_req", "nodes_req",
    "processors_req", "gpus_req", "mem_req", "submit_time", "start_time", "end_time",
    "run_time", "state", "name", "work_dir", "submit_line",
]
COL_WALL, COL_SUBMIT, COL_END, COL_RUN, COL_STATE = 5, 10, 12, 13, 14
# Slurm states that are final: run_time is the measured elapsed time.
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY",
            "NODE_FAIL", "PREEMPTED", "BOOT_FAIL", "DEADLINE"}
SERIES = ("wallclock_req_s_u32", "run_time_s_u32")
MONTH_RE = re.compile(r"^(\d{4}-\d{2})-\d{2} \d{2}:\d{2}:\d{2}$")
U32_MAX = 0xFFFFFFFF
# A month is kept when its row count is at least this fraction of the
# median month row count (drops tiny partial stubs at the trace edges).
MONTH_KEEP_FRACTION = 0.05
MIN_VALUES_PER_SAMPLE = 1000
MAX_MALFORMED_FRACTION = 1e-5


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def classify(text: str):
    """Return (category, value). category in ok/blank/nonfinite/negative/
    nonintegral/overflow. Unparseable text raises ValueError."""
    if text == "":
        return "blank", None
    try:
        d = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"unparseable numeric {text!r}")
    if d.is_nan() or d.is_infinite():
        return "nonfinite", None
    if d < 0:
        return "negative", None
    if d != d.to_integral_value():
        return "nonintegral", None
    v = int(d)
    if v > U32_MAX:
        return "overflow", None
    return "ok", v


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv-bz2", required=True)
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

    month_rows: Counter = Counter()
    data = {s: defaultdict(lambda: array("I")) for s in SERIES}
    skips = {s: defaultdict(Counter) for s in SERIES}  # series -> month -> category
    state_counts: Counter = Counter()
    run_state_excluded: Counter = Counter()
    malformed = 0
    bad_submit = 0
    total = 0

    with bz2.open(args.csv_bz2, "rt", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != HEADER:
            fail(f"unexpected header {header}")
        for row in reader:
            total += 1
            if len(row) != len(HEADER):
                malformed += 1
                continue
            m = MONTH_RE.match(row[COL_SUBMIT])
            if not m:
                bad_submit += 1
                continue
            month = m.group(1)
            month_rows[month] += 1
            state_raw = row[COL_STATE]
            state = state_raw.split()[0] if state_raw.strip() else ""
            state_counts[state] += 1

            cat, v = classify(row[COL_WALL])
            if cat == "ok":
                data["wallclock_req_s_u32"][month].append(v)
            else:
                skips["wallclock_req_s_u32"][month][cat] += 1

            if state not in TERMINAL:
                run_state_excluded[state] += 1
                skips["run_time_s_u32"][month]["state_" + (state or "BLANK")] += 1
            elif not row[COL_END].strip():
                # Final state but no end_time: run_time is not a measured
                # completion (2 FAILED rows in 2018-12 carry ~639-day values).
                skips["run_time_s_u32"][month]["no_end_time"] += 1
            else:
                cat, v = classify(row[COL_RUN])
                if cat == "ok":
                    data["run_time_s_u32"][month].append(v)
                else:
                    skips["run_time_s_u32"][month][cat] += 1

    if total == 0:
        fail("no data rows")
    if malformed > MAX_MALFORMED_FRACTION * total:
        fail(f"{malformed} malformed rows of {total}")
    if bad_submit > MAX_MALFORMED_FRACTION * total:
        fail(f"{bad_submit} rows with unparseable submit_time of {total}")

    months_all = sorted(month_rows)
    median_rows = statistics.median(month_rows[m] for m in months_all)
    keep_threshold = MONTH_KEEP_FRACTION * median_rows
    kept_months = [m for m in months_all if month_rows[m] >= keep_threshold]
    dropped_months = {m: month_rows[m] for m in months_all if m not in kept_months}
    print(f"rows={total} malformed={malformed} bad_submit={bad_submit} months={len(months_all)} "
          f"median_month_rows={median_rows} keep_threshold={keep_threshold:.1f} "
          f"kept={len(kept_months)} dropped={dropped_months}")
    print(f"states={dict(state_counts.most_common())}")

    index_rows = []
    totals = {}
    for s in SERIES:
        sdir = os.path.join(samples_dir, s)
        os.makedirs(sdir)
        n_values = 0
        n_bytes = 0
        sizes = []
        for month in kept_months:
            arr = data[s][month]
            if len(arr) < MIN_VALUES_PER_SAMPLE:
                fail(f"{s} {month}: only {len(arr)} values")
            lo, hi = min(arr), max(arr)
            if lo == hi:
                fail(f"{s} {month}: constant sample")
            if sys.byteorder != "little":
                arr = array("I", arr)
                arr.byteswap()
            payload = arr.tobytes()
            if arr.itemsize != 4:
                fail("array('I') itemsize is not 4")
            rel = f"samples/{DATASET_ID}/{s}/{month}.u32"
            with open(os.path.join(root, rel), "wb") as w:
                w.write(payload)
            counts = Counter(data[s][month])
            mode_v, mode_n = counts.most_common(1)[0]
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": s,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(arr),
                "submit_month": month,
                "source_rows_in_month": month_rows[month],
                "skipped": dict(sorted(skips[s][month].items())),
                "min": lo,
                "max": hi,
                "distinct": len(counts),
                "mode_value": mode_v,
                "mode_fraction": round(mode_n / len(arr), 6),
                "values_above_u16": sum(1 for x in data[s][month] if x > 0xFFFF),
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
        "source_rows": total,
        "malformed_rows": malformed,
        "bad_submit_rows": bad_submit,
        "month_rows": dict(sorted(month_rows.items())),
        "median_month_rows": median_rows,
        "month_keep_fraction": MONTH_KEEP_FRACTION,
        "kept_months": kept_months,
        "dropped_months": dropped_months,
        "state_counts": dict(state_counts.most_common()),
        "run_time_state_excluded": dict(run_state_excluded.most_common()),
        "series": totals,
        "primary_bytes": primary_bytes,
    }
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as w:
        json.dump(stats, w, indent=1, sort_keys=True)
    print(f"index_rows={len(index_rows)} primary_bytes={primary_bytes}")


if __name__ == "__main__":
    main()
