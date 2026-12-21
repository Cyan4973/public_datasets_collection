#!/usr/bin/env python3
"""Build uint32 daily reservoir-storage samples from the local RISE CSVs.

One sample per pinned catalog item (items.tsv order): the item's daily
Lake/Reservoir Storage values in whole acre-feet, in ascending timestamp
order, packed as little-endian uint32.

Row policy (identical in verify.py):
  * Result empty                         -> row dropped (missing day)
  * resultType present and != 'observed' -> row dropped (not an observation)
  * a maximal run of zeros (over the retained sequence) with a non-zero
    value on both sides                  -> rows dropped (interior zero
    placeholder; e.g. Whiskeytown 1963 weekend zeros between 10,300 and
    13,800 af, Havasu 1994-10-08/09 between 557,050 and 555,030 af)
  * a single zero at a series edge whose only neighbour is non-zero
                                         -> row dropped (edge placeholder;
    e.g. Shasta 2026-11-30, outside the pinned window)
  * leading/trailing zero runs of length >= 2 (empty pool before first
    filling, e.g. Berryessa 1957-01-09/10) -> kept as published
Series policy (whole series rejected, never rounded or rescaled):
  * any non-integral Result, any negative value, any value >= 2**32
  * fewer than 1,000 retained values, fewer than 100 distinct values
  * maximum < 65,536 af (would be a hollow 32-bit sample)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import struct
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "usbr_rise_daily_reservoir_storage_af_u32"
SERIES_ID = "reservoir_storage_af_u32"
HEADER7 = ["Location", "Parameter", "Result", "Units", "Timestep", "Aggregation", "Datetime (UTC)"]
HEADER9 = HEADER7 + ["timeStep", "resultType"]
U16_LIMIT = 65536
U32_LIMIT = 1 << 32


class Reject(Exception):
    pass


def parse_item(path: Path, location: str):
    raw = path.read_bytes()
    pos = raw.find(b'"#SERIES DATA#"')
    if pos < 0:
        raise SystemExit(f"{path}: missing #SERIES DATA# marker")
    body = raw[raw.index(b"\n", pos) + 1:].decode("utf-8")
    reader = csv.reader(io.StringIO(body, newline=""))
    header = next(reader)
    if header not in (HEADER7, HEADER9):
        raise SystemExit(f"{path}: unexpected header {header}")
    stats = {"rows": 0, "empty_dropped": 0, "nonobserved_dropped": 0}
    kept: list[tuple[str, int]] = []
    fractional = None
    n_fractional = 0
    for row in reader:
        if not row:
            continue
        stats["rows"] += 1
        if len(row) != len(header) or row[0] != location or row[1] != "Lake/Reservoir Storage" \
                or tuple(row[3:6]) != ("af", "daily", "instant"):
            raise SystemExit(f"{path}: unexpected row {row}")
        if row[2] == "":
            stats["empty_dropped"] += 1
            continue
        if len(header) == 9 and row[8] != "observed":
            stats["nonobserved_dropped"] += 1
            continue
        try:
            value = Decimal(row[2])
        except InvalidOperation:
            raise SystemExit(f"{path}: bad Result {row[2]!r}")
        if value != value.to_integral_value():
            fractional = fractional or (row[6], row[2])
            n_fractional += 1
            continue
        kept.append((row[6], int(value)))
    stats["fractional_rows"] = n_fractional
    return kept, stats, fractional


def apply_policy(kept: list[tuple[str, int]]):
    values = [v for _, v in kept]
    n = len(values)
    drop = set()
    i = 0
    while i < n:
        if values[i] != 0:
            i += 1
            continue
        j = i
        while j + 1 < n and values[j + 1] == 0:
            j += 1
        interior = i > 0 and j < n - 1
        edge_single = i == j and n > 1 and (i == 0 or j == n - 1)
        if interior or edge_single:
            drop.update(range(i, j + 1))
        i = j + 1
    out = [(t, v) for i, (t, v) in enumerate(kept) if i not in drop]
    return out, [kept[i][0] for i in sorted(drop)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    downloads = data / "downloads" / DATASET_ID
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    index_dir = data / "index" / DATASET_ID
    filtered_dir = data / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()

    with open(recipe / "items.tsv", newline="", encoding="utf-8") as fh:
        items = list(csv.DictReader(fh, delimiter="\t"))

    index_rows, decisions = [], []
    for item in items:
        item_id = item["item_id"]
        path = downloads / f"rise_storage_af_{item_id}.csv"
        if not path.is_file():
            raise SystemExit(f"missing local download {path}; run download.sh")
        kept, stats, fractional = parse_item(path, item["location_name"])
        decision = {"item_id": item_id, "location_name": item["location_name"], **stats}
        try:
            if fractional:
                raise Reject(f"fractional_af {stats['fractional_rows']} rows, first at {fractional[0]} value {fractional[1]}")
            series, dropped_zero_times = apply_policy(kept)
            values = [v for _, v in series]
            if any(v < 0 for v in values):
                raise Reject("negative_value")
            if any(v >= U32_LIMIT for v in values):
                raise Reject("value_exceeds_uint32")
            if len(values) < 1000:
                raise Reject(f"too_few_values_{len(values)}")
            if len(set(values)) < 100:
                raise Reject(f"too_few_distinct_{len(set(values))}")
            if max(values) < U16_LIMIT:
                raise Reject(f"max_{max(values)}_within_uint16")
        except Reject as exc:
            decision.update({"decision": "rejected", "reason": str(exc)})
            decisions.append(decision)
            print(f"item {item_id} {item['location_name']}: REJECTED {exc}")
            continue
        name = f"{item_id}_{item['location_source_code']}.bin"
        blob = struct.pack(f"<{len(values)}I", *values)
        (sample_dir / name).write_bytes(blob)
        zeros_kept = sum(1 for v in values if v == 0)
        decision.update({"decision": "kept", "reason": "", "values": len(values),
                         "placeholder_zeros_dropped": len(dropped_zero_times),
                         "placeholder_zero_times": ";".join(dropped_zero_times),
                         "zeros_kept": zeros_kept})
        decisions.append(decision)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(values),
            "rise_item_id": int(item_id),
            "source_code": item["source_code"],
            "location_source_code": item["location_source_code"],
            "location_name": item["location_name"],
            "first_datetime_utc": series[0][0],
            "last_datetime_utc": series[-1][0],
            "min": min(values),
            "max": max(values),
            "distinct_values": len(set(values)),
            "source_rows": stats["rows"],
            "empty_dropped": stats["empty_dropped"],
            "nonobserved_dropped": stats["nonobserved_dropped"],
            "placeholder_zeros_dropped": len(dropped_zero_times),
            "zeros_kept": zeros_kept,
        })
        print(f"item {item_id} {item['location_name']}: kept {len(values)} values "
              f"{series[0][0][:10]}..{series[-1][0][:10]} min={min(values)} max={max(values)} "
              f"empty={stats['empty_dropped']} nonobs={stats['nonobserved_dropped']} "
              f"zero_placeholders={len(dropped_zero_times)} zeros_kept={zeros_kept}")

    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    cols = ["item_id", "location_name", "decision", "reason", "rows", "empty_dropped", "fractional_rows",
            "nonobserved_dropped", "values", "placeholder_zeros_dropped", "zeros_kept",
            "placeholder_zero_times"]
    with open(filtered_dir / "series_decisions.tsv", "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for d in decisions:
            fh.write("\t".join(str(d.get(c, "")) for c in cols) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"samples={len(index_rows)} rejected={len(decisions) - len(index_rows)} "
          f"values={total_values} bytes={total_bytes}")
    if not index_rows:
        raise SystemExit("no samples built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
