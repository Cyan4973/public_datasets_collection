#!/usr/bin/env python3
"""Build one uint32 sample of test_mileage values per MOT test day.

Streams test_result_YYYY.txt.gz with gzip.open line by line (memory stays
bounded by one day of values), checks the exact header, 14 pipe-separated
fields per row, that test_date never regresses and that no date occurs in two
separate runs, drops and counts empty test_mileage, keeps every integer value
(including 0 and 999999 placeholders) and writes raw little-endian uint32.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "dvsa_mot_test_odometer_mileage_u32"
SERIES_ID = "test_mileage_u32"
HEADER = (
    "test_id|vehicle_id|test_date|test_class_id|test_type|test_result|test_mileage|"
    "postcode_area|make|model|colour|fuel_type|cylinder_capacity|first_use_date"
)
DATE_RE = re.compile(rb"^(\d{4})-(\d\d)-(\d\d)$")
U32_MAX = 0xFFFFFFFF


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--year", required=True)
    ap.add_argument("--expect-rows", type=int, default=0)
    ap.add_argument("--expect-empty", type=int, default=0)
    ap.add_argument("--expect-days", type=int, default=0)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    year = args.year.encode("ascii")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    tmp_out = out_dir.with_name(SERIES_ID + ".tmp")
    if tmp_out.exists():
        shutil.rmtree(tmp_out)
    tmp_out.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows_total = empty_total = gt16_total = 0
    class_counts: collections.Counter = collections.Counter()
    type_counts: collections.Counter = collections.Counter()
    seen_dates: set[bytes] = set()
    index_rows: list[dict] = []

    cur_date: bytes | None = None
    cur_vals = array("I")
    cur_rows = cur_empty = 0

    def flush() -> None:
        nonlocal cur_vals, cur_rows, cur_empty
        if cur_date is None:
            return
        if not cur_vals:
            raise SystemExit(f"FATAL: test day {cur_date!r} has no non-empty mileage")
        vals = cur_vals
        if sys.byteorder != "little":
            vals = array("I", vals)
            vals.byteswap()
        if vals.itemsize != 4:
            raise SystemExit("FATAL: array('I') is not 4 bytes on this platform")
        payload = vals.tobytes()
        name = cur_date.decode("ascii") + ".u32"
        (tmp_out / name).write_bytes(payload)
        lo, hi = min(cur_vals), max(cur_vals)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(cur_vals),
            "test_date": cur_date.decode("ascii"),
            "source_rows": cur_rows,
            "empty_mileage_rows": cur_empty,
            "zero_values": cur_vals.count(0),
            "value_999999": cur_vals.count(999999),
            "min": lo,
            "max": hi,
            "distinct": len(set(cur_vals)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        cur_vals = array("I")
        cur_rows = cur_empty = 0

    with gzip.open(args.input, "rb") as fh:
        header = fh.readline().rstrip(b"\r\n").decode("ascii")
        if header != HEADER:
            raise SystemExit(f"FATAL: unexpected header {header!r}")
        for lineno, line in enumerate(fh, 2):
            f = line.rstrip(b"\r\n").split(b"|")
            if len(f) != 14:
                raise SystemExit(f"FATAL: line {lineno}: {len(f)} fields: {line[:200]!r}")
            d = f[2]
            if d != cur_date:
                m = DATE_RE.match(d)
                if not m or m.group(1) != year:
                    raise SystemExit(f"FATAL: line {lineno}: test_date {d!r} outside {args.year}")
                if cur_date is not None and d < cur_date:
                    raise SystemExit(f"FATAL: line {lineno}: test_date regresses {cur_date!r} -> {d!r}")
                if d in seen_dates:
                    raise SystemExit(f"FATAL: line {lineno}: test_date {d!r} occurs in two separate runs")
                flush()
                seen_dates.add(d)
                cur_date = d
            rows_total += 1
            cur_rows += 1
            class_counts[f[3].decode("ascii", "replace")] += 1
            type_counts[f[4].decode("ascii", "replace")] += 1
            raw = f[6]
            if raw == b"":
                empty_total += 1
                cur_empty += 1
                continue
            if not raw.isdigit():
                raise SystemExit(f"FATAL: line {lineno}: non-integer test_mileage {raw!r}")
            v = int(raw)
            if v > U32_MAX:
                raise SystemExit(f"FATAL: line {lineno}: test_mileage {v} exceeds uint32")
            if v > 0xFFFF:
                gt16_total += 1
            cur_vals.append(v)
    flush()

    values_total = sum(r["value_count"] for r in index_rows)
    if values_total + empty_total != rows_total:
        raise SystemExit("FATAL: row accounting does not close")
    for name, want, got in (("rows", args.expect_rows, rows_total),
                            ("empty", args.expect_empty, empty_total),
                            ("days", args.expect_days, len(index_rows))):
        if want and want != got:
            raise SystemExit(f"FATAL: expected {name}={want}, got {got}")
    counts = sorted(r["value_count"] for r in index_rows)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if median < 1000:
        raise SystemExit(f"FATAL: median sample size {median} < 1000")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed 1e9")
    for r in index_rows:
        if r["value_count"] > 1 and r["distinct"] < 2:
            raise SystemExit(f"FATAL: constant sample {r['test_date']}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    os.replace(tmp_out, out_dir)
    with open(index_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as out:
        for r in index_rows:
            out.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")

    stats = {
        "input": os.path.basename(args.input),
        "year": args.year,
        "rows": rows_total,
        "empty_mileage_rows": empty_total,
        "values": values_total,
        "days": len(index_rows),
        "first_date": index_rows[0]["test_date"],
        "last_date": index_rows[-1]["test_date"],
        "median_values_per_day": median,
        "min_values_per_day": counts[0],
        "max_values_per_day": counts[-1],
        "zero_values": sum(r["zero_values"] for r in index_rows),
        "value_999999": sum(r["value_999999"] for r in index_rows),
        "values_gt_65535": gt16_total,
        "test_class_counts": dict(sorted(class_counts.items())),
        "test_type_counts": dict(sorted(type_counts.items())),
        "total_size_bytes": total_bytes,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
