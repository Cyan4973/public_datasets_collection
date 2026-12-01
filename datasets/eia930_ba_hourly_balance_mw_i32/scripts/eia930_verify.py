#!/usr/bin/env python3
"""Independent verification of the EIA-930 int32 samples.

Re-reads every local BALANCE CSV with a separate parser (csv.DictReader,
datetime.strptime, Decimal), re-applies the same missing-value and degeneracy
policy as eia930_build.py, and byte-compares every sample. Also checks the
sample index, that no stray files exist, that all sample payloads are
pairwise distinct (sha256), the manifest counts and sizes, and the
repository floors.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import csv
import hashlib
import json
import re
import statistics
import struct
import sys
import tomllib
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "eia930_ba_hourly_balance_mw_i32"
SERIES = {
    "Demand (MW)": "eia930_ba_demand_mw_i32",
    "Net Generation (MW)": "eia930_ba_net_generation_mw_i32",
}
POLICY = {
    "min_values": 1000,
    "max_missing_fraction": 0.05,
    "max_dominant_share": 0.50,
    "min_distinct": 32,
    "max_constant_run": 168,
    "max_abs_mw": 300_000,
}
TIME_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
NUMBER = re.compile(r"[+-]?\d+(\.\d*)?")
INDEX_KEYS = [
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
]


def die(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def to_hour(text: str) -> int | None:
    text = text.strip()
    if not re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2}:\d{2} [AaPp][Mm]|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}", text):
        return None
    for fmt in TIME_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if dt.minute or dt.second:
            return None
        return calendar.timegm(dt.timetuple()) // 3600
    return None


def to_int(text: str) -> int | None:
    s = text.strip().replace(",", "")
    if not NUMBER.fullmatch(s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if d != d.to_integral_value():
        return None
    v = int(d)
    return v if abs(v) <= POLICY["max_abs_mw"] else None


def degenerate(values: list[int]) -> str | None:
    if len(values) < POLICY["min_values"]:
        return "short"
    if collections.Counter(values).most_common(1)[0][1] > POLICY["max_dominant_share"] * len(values):
        return "dominant_value"
    if len(set(values)) < POLICY["min_distinct"]:
        return "few_distinct"
    run = best = 1
    for i in range(1, len(values)):
        run = run + 1 if values[i] == values[i - 1] else 1
        if run > best:
            best = run
    if best > POLICY["max_constant_run"]:
        return "constant_run"
    return None


def derive(path: Path, period: str) -> dict[str, dict]:
    table: dict[str, dict[int, dict[str, str]]] = collections.defaultdict(dict)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        reader.fieldnames = [f.strip() for f in reader.fieldnames]
        for rec in reader:
            ba = (rec.get("Balancing Authority") or "").strip()
            utc = rec.get("UTC Time at End of Hour")
            if any(rec.get(c) is None for c in SERIES):
                continue
            hour = to_hour(utc) if utc is not None else None
            if not ba or hour is None:
                continue
            if hour not in table[ba]:
                table[ba][hour] = {c: rec[c] for c in SERIES}
    out = {}
    for ba, rows in table.items():
        for column, series_id in SERIES.items():
            pairs = sorted((h, to_int(cells[column])) for h, cells in rows.items())
            pairs = [(h, v) for h, v in pairs if v is not None]
            if not pairs:
                continue
            span = pairs[-1][0] - pairs[0][0] + 1
            values = [v for _, v in pairs]
            if span - len(values) > POLICY["max_missing_fraction"] * span:
                continue
            if degenerate(values):
                continue
            safe_ba = re.sub(r"[^A-Za-z0-9_-]", "_", ba)
            rel = f"samples/{DATASET_ID}/{series_id}/{safe_ba}_{period}.bin"
            out[rel] = {"series_id": series_id, "ba": ba, "values": values, "missing": span - len(values)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--sources", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        die(f"missing index {index_path}")
    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for k in INDEX_KEYS:
            if k not in row:
                die(f"index row lacks {k}: {row.get('sample_path')}")
        if row["sample_path"] in index:
            die(f"duplicate index row {row['sample_path']}")
        index[row["sample_path"]] = row

    with args.sources.open(encoding="utf-8") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    expected: dict[str, dict] = {}
    for src in sources:
        period = src["period_id"]
        path = root / "downloads" / DATASET_ID / src["url"].rsplit("/", 1)[1]
        if not path.is_file():
            die(f"missing download {path}")
        derived = derive(path, period)
        for rel, item in derived.items():
            item["period"] = period
        expected.update(derived)
        print(f"rederived period={period} samples={len(derived)}", flush=True)

    if set(expected) != set(index):
        missing = sorted(set(expected) - set(index))[:5]
        extra = sorted(set(index) - set(expected))[:5]
        die(f"index/rederivation mismatch: missing={missing} extra={extra} "
            f"n_expected={len(expected)} n_index={len(index)}")

    on_disk = {p.relative_to(root).as_posix() for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != set(index):
        die(f"stray or missing sample files: {sorted(on_disk ^ set(index))[:5]}")

    per_series = collections.defaultdict(lambda: [0, 0, []])
    digests: dict[str, str] = {}
    for rel, item in expected.items():
        row = index[rel]
        payload = (root / rel).read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            die(f"byte-identical samples {digests[digest]} and {rel} (sha256 {digest})")
        digests[digest] = rel
        want = struct.pack(f"<{len(item['values'])}i", *item["values"])
        if payload != want:
            die(f"byte mismatch {rel}")
        stored = list(struct.unpack(f"<{len(payload) // 4}i", payload))
        reason = degenerate(stored)
        if reason:
            die(f"degenerate stored sample {rel}: {reason}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": item["series_id"], "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(stored),
            "balancing_authority": item["ba"], "period_id": item["period"],
            "missing_hours": item["missing"], "min": min(stored), "max": max(stored),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                die(f"index field {k} for {rel}: {row.get(k)!r} != {v!r}")
        s = per_series[item["series_id"]]
        s[0] += 1
        s[1] += len(payload)
        s[2].append(len(stored))

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(declared) != set(SERIES.values()):
        die(f"manifest primary series {sorted(declared)} != {sorted(SERIES.values())}")
    all_counts = []
    for sid, entry in declared.items():
        n, size, counts = per_series.get(sid, [0, 0, []])
        if entry["sample_count"] != n or entry["total_size_bytes"] != size:
            die(f"manifest {sid}: declared {entry['sample_count']} samples/{entry['total_size_bytes']} B, "
                f"realized {n}/{size}")
        all_counts += counts
        print(f"series={sid} samples={n} bytes={size} median_values={statistics.median(counts) if counts else 0}")
    if sum(all_counts) < 10_000 or statistics.median(all_counts) < 1000:
        die("primary floors not met")
    bas = {r["balancing_authority"] for r in index.values()}
    print(f"uniqueness ok: {len(digests)} sample payloads pairwise distinct by sha256")
    print(f"verify ok samples={len(index)} values={sum(all_counts)} distinct_bas={len(bas)} "
          f"median_values={statistics.median(all_counts)}")


if __name__ == "__main__":
    main()
