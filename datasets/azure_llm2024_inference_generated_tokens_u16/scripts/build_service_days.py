#!/usr/bin/env python3
"""Build per-(service, UTC day) uint16 token-count samples from the local
Azure LLM Inference Trace 2024 CSVs.

Input: AzureLLMInferenceTrace_{code,conv}_1week.csv, header
TIMESTAMP,ContextTokens,GeneratedTokens, CRLF line endings.
Output: four primary series (GeneratedTokens and ContextTokens, each split by
service), one raw little-endian uint16 file per UTC day, values in file order
(the publisher's invocation-timestamp order).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

HEADER = ["TIMESTAMP", "ContextTokens", "GeneratedTokens"]
SERVICES = {
    # service: (file name, first UTC day, number of days)
    "code": ("AzureLLMInferenceTrace_code_1week.csv", datetime.date(2024, 5, 10), 7),
    "conv": ("AzureLLMInferenceTrace_conv_1week.csv", datetime.date(2024, 5, 12), 7),
}
QUANTITIES = {
    # quantity: (CSV column index, series id prefix)
    "generated": (2, "generated_tokens"),
    "context": (1, "context_tokens"),
}
UTC = datetime.timezone.utc
MIN_VALUES = 1000
MIN_DISTINCT = 16
MAX_MODE_SHARE_PERCENT = 99


def series_id(quantity: str, service: str) -> str:
    return f"{QUANTITIES[quantity][1]}_{service}_u16"


def parse_count(token: str, where: str) -> int:
    if not token.isascii() or not token.isdigit():
        raise SystemExit(f"FATAL: {where}: token count is not a non-negative integer: {token!r}")
    value = int(token)
    if value > 65535:
        raise SystemExit(f"FATAL: {where}: token count {value} exceeds uint16")
    return value


def ingest(path: Path, service: str) -> tuple[dict, dict]:
    _, first_day, ndays = SERVICES[service]
    expected_days = {first_day + datetime.timedelta(days=i) for i in range(ndays)}
    per_day: dict[datetime.date, dict[str, array.array]] = {}
    day_span: dict[datetime.date, list[str]] = {}
    rows = 0
    decreases = 0
    prev = None
    with open(path, "r", encoding="ascii", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != HEADER:
            raise SystemExit(f"FATAL: {path.name}: unexpected header {header!r}")
        for line_no, row in enumerate(reader, 2):
            where = f"{path.name}:{line_no}"
            if len(row) != 3:
                raise SystemExit(f"FATAL: {where}: expected 3 fields, got {row!r}")
            try:
                ts = datetime.datetime.fromisoformat(row[0])
            except ValueError:
                raise SystemExit(f"FATAL: {where}: bad timestamp {row[0]!r}") from None
            if ts.utcoffset() is None:
                raise SystemExit(f"FATAL: {where}: timestamp without UTC offset {row[0]!r}")
            ts = ts.astimezone(UTC)
            day = ts.date()
            if day not in expected_days:
                raise SystemExit(f"FATAL: {where}: UTC day {day} outside the expected {service} window")
            context = parse_count(row[1], where)
            generated = parse_count(row[2], where)
            if prev is not None and ts < prev:
                decreases += 1
            prev = ts
            bucket = per_day.get(day)
            if bucket is None:
                bucket = per_day[day] = {"generated": array.array("H"), "context": array.array("H")}
                day_span[day] = [ts.isoformat(), ts.isoformat()]
            bucket["generated"].append(generated)
            bucket["context"].append(context)
            day_span[day][1] = ts.isoformat()
            rows += 1
    if set(per_day) != expected_days:
        missing = sorted(str(d) for d in expected_days - set(per_day))
        raise SystemExit(f"FATAL: {service}: missing UTC days {missing}")
    stats = {
        "file": path.name,
        "rows": rows,
        "timestamp_decreases": decreases,
        "days": {str(d): {"rows": len(per_day[d]["generated"]),
                          "first_timestamp_utc": day_span[d][0],
                          "last_timestamp_utc": day_span[d][1]} for d in sorted(per_day)},
    }
    return per_day, stats


def describe(values: array.array) -> dict:
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": min(values),
        "max": max(values),
        "distinct": len(counts),
        "zero_count": counts.get(0, 0),
        "mode_value": mode_value,
        "mode_count": mode_count,
        "mode_share": round(mode_count / len(values), 6),
        "sum": sum(values),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    root = args.data_root
    did = args.dataset_id
    downloads = root / "downloads" / did
    samples_root = root / "samples" / did
    index_dir = root / "index" / did
    filtered_dir = root / "filtered" / did
    for d in (index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    if samples_root.exists():
        for p in sorted(samples_root.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()

    index_rows = []
    ingest_stats = {"dataset_id": did, "services": {}, "series": {}}
    for service, (fname, _, _) in SERVICES.items():
        per_day, stats = ingest(downloads / fname, service)
        ingest_stats["services"][service] = stats
        print(f"{service}: rows={stats['rows']} days={len(per_day)} timestamp_decreases={stats['timestamp_decreases']}", flush=True)
        for quantity in QUANTITIES:
            sid = series_id(quantity, service)
            out_dir = samples_root / sid
            out_dir.mkdir(parents=True, exist_ok=True)
            totals = {"samples": 0, "values": 0, "bytes": 0, "zero_count": 0}
            for day in sorted(per_day):
                values = per_day[day][quantity]
                if len(values) < MIN_VALUES:
                    raise SystemExit(f"FATAL: {sid} {day}: only {len(values)} values")
                info = describe(values)
                if info["distinct"] < MIN_DISTINCT or info["mode_count"] * 100 >= MAX_MODE_SHARE_PERCENT * len(values):
                    raise SystemExit(f"FATAL: {sid} {day}: degenerate sample {info}")
                stored = array.array("H", values)
                if sys.byteorder != "little":
                    stored.byteswap()
                payload = stored.tobytes()
                out = out_dir / f"{day.strftime('%Y%m%d')}.u16"
                tmp = out.with_suffix(".u16.tmp")
                tmp.write_bytes(payload)
                os.replace(tmp, out)
                row = {
                    "dataset_id": did,
                    "series_id": sid,
                    "sample_path": str(out.relative_to(root)),
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "service": service,
                    "quantity": quantity,
                    "utc_date": str(day),
                    "first_timestamp_utc": stats["days"][str(day)]["first_timestamp_utc"],
                    "last_timestamp_utc": stats["days"][str(day)]["last_timestamp_utc"],
                    **info,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                index_rows.append(row)
                totals["samples"] += 1
                totals["values"] += len(values)
                totals["bytes"] += len(payload)
                totals["zero_count"] += info["zero_count"]
                print(f"  {sid} {day} n={len(values)} max={info['max']} distinct={info['distinct']} "
                      f"zeros={info['zero_count']} mode={info['mode_value']}x{info['mode_count']}", flush=True)
            ingest_stats["series"][sid] = totals
        del per_day

    index_path = index_dir / "samples.jsonl"
    tmp = index_path.with_suffix(".jsonl.tmp")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    os.replace(tmp, index_path)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(ingest_stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_values = sum(r["value_count"] for r in index_rows)
    print(f"done samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    for sid, t in ingest_stats["series"].items():
        print(f"series {sid}: sample_count={t['samples']} total_size_bytes={t['bytes']} values={t['values']} zeros={t['zero_count']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
