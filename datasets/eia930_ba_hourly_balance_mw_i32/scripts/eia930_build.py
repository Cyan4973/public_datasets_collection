#!/usr/bin/env python3
"""Build EIA-930 BA-hourly Demand / Net Generation int32 samples.

Total Interchange is deliberately not emitted (see README: it duplicates Net
Generation for generation-only BAs, equals NG - D, and is hollow as int32).

One sample = one balancing authority x one six-month BALANCE file x one raw
reported quantity, values in UTC hour order. Policy (mirrored independently in
eia930_verify.py):

* Rows: keyed by (BA, UTC hour end). Rows whose BA is empty or whose UTC time is
  unparseable or not on an exact hour are malformed and skipped. If one BA
  repeats a UTC hour inside a file, the first row in file order is kept.
* Cells: thousands separators are stripped; an integer literal (optionally with
  a ".0..." fraction) with |value| <= 300,000 MW is a value; empty,
  non-integral or implausible (|value| > 300,000 MW) cells are missing.
* Per BA-half-quantity: leading and trailing missing hours are trimmed (BAs that
  start, stop, or are not reporting a quantity). Within the remaining span
  [first valid hour, last valid hour] every hour lacking a valid value (empty
  cell or absent row) is missing. The sample is kept only if
  valid >= 1000, missing / span <= 0.05, the most common value covers <= 50%
  of values, there are >= 32 distinct values, and no run of identical
  consecutive values is longer than 168 (one week). Missing hours inside kept
  samples are omitted (not imputed); the count is recorded in the index.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "eia930_ba_hourly_balance_mw_i32"
COL_BA = "Balancing Authority"
COL_UTC = "UTC Time at End of Hour"
QUANTITIES = [
    ("eia930_ba_demand_mw_i32", "Demand (MW)"),
    ("eia930_ba_net_generation_mw_i32", "Net Generation (MW)"),
]
MIN_VALUES = 1000
MAX_MISSING_FRACTION = 0.05
MAX_DOMINANT_SHARE = 0.50
MIN_DISTINCT = 32
MAX_CONSTANT_RUN = 168
# Physical plausibility bound: no single U.S. BA comes near 300 GW (the largest,
# PJM, peaks around 165 GW). Larger magnitudes in the raw columns are telemetry
# glitches/sentinels (e.g. 2147480000, 4294975xx-style wraps) and count as missing.
MAX_ABS_MW = 300_000

US_TIME = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2}):(\d{2}) ([AaPp][Mm])$")
ISO_TIME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$")
INT_CELL = re.compile(r"^([+-]?\d+)(?:\.0*)?$")


def days_from_civil(y: int, m: int, d: int) -> int:
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def utc_hour(text: str) -> int | None:
    """Return hours since 1970-01-01T00Z for an exact-hour UTC timestamp."""
    text = text.strip()
    m = US_TIME.match(text)
    if m:
        mo, d, y, h, mi, s, ap = m.groups()
        mo, d, y, h, mi, s = int(mo), int(d), int(y), int(h), int(mi), int(s)
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap.upper() == "PM" else 0)
    else:
        m = ISO_TIME.match(text)
        if not m:
            return None
        y, mo, d, h, mi, s = (int(g) for g in m.groups())
        if h > 23:
            return None
    if mi or s or not 1 <= mo <= 12 or not 1 <= d <= DAYS_IN_MONTH[mo - 1]:
        return None
    if mo == 2 and d == 29 and not (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)):
        return None
    return days_from_civil(y, mo, d) * 24 + h


def cell_value(text: str) -> int | None:
    m = INT_CELL.match(text.strip().replace(",", ""))
    if not m:
        return None
    v = int(m.group(1))
    return v if -MAX_ABS_MW <= v <= MAX_ABS_MW else None


def longest_run(values: list[int]) -> int:
    best = run = 1
    for a, b in zip(values, values[1:]):
        run = run + 1 if a == b else 1
        best = max(best, run)
    return best


def judge(hour_values: dict[int, int | None]) -> tuple[str, list[int], dict]:
    valid_hours = sorted(h for h, v in hour_values.items() if v is not None)
    if not valid_hours:
        return "empty", [], {}
    first, last = valid_hours[0], valid_hours[-1]
    span = last - first + 1
    values = [hour_values[h] for h in valid_hours]
    missing = span - len(values)
    info = {"first_utc_hour": first, "last_utc_hour": last, "span_hours": span, "missing_hours": missing}
    if len(values) < MIN_VALUES:
        return "short", values, info
    if missing > MAX_MISSING_FRACTION * span:
        return "missing", values, info
    top = collections.Counter(values).most_common(1)[0][1]
    if top > MAX_DOMINANT_SHARE * len(values):
        return "dominant_value", values, info
    if len(set(values)) < MIN_DISTINCT:
        return "few_distinct", values, info
    if longest_run(values) > MAX_CONSTANT_RUN:
        return "constant_run", values, info
    return "ok", values, info


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def parse_file(path: Path) -> tuple[dict[str, dict[int, tuple[str, str, str]]], dict]:
    stats = collections.Counter()
    per_ba: dict[str, dict[int, tuple[str, str, str]]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = [h.strip() for h in next(reader)]
        i_ba = header.index(COL_BA)
        i_utc = header.index(COL_UTC)
        i_q = [header.index(col) for _, col in QUANTITIES]
        need = max([i_ba, i_utc, *i_q])
        for row in reader:
            if not row:
                continue
            stats["rows"] += 1
            if len(row) <= need:
                stats["malformed_rows"] += 1
                continue
            ba = row[i_ba].strip()
            hour = utc_hour(row[i_utc])
            if not ba or hour is None:
                stats["malformed_rows"] += 1
                continue
            rows = per_ba.setdefault(ba, {})
            if hour in rows:
                stats["duplicate_rows"] += 1
                continue
            rows[hour] = tuple(row[i] for i in i_q)
    return per_ba, dict(stats)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--sources", required=True, type=Path)
    args = ap.parse_args()

    root = args.data_root
    downloads = root / "downloads" / DATASET_ID
    samples_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (samples_root, index_dir):
        if d.exists():
            shutil.rmtree(d)
    index_dir.mkdir(parents=True)
    filtered.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict] = []
    summary: dict = {"periods": {}, "drops": collections.Counter()}
    for src in read_sources(args.sources):
        period = src["period_id"]
        path = downloads / Path(src["url"]).name
        if not path.is_file():
            raise SystemExit(f"missing local download {path}; run download.sh first")
        per_ba, stats = parse_file(path)
        kept = collections.Counter()
        for ba in sorted(per_ba):
            rows = per_ba[ba]
            for qi, (series_id, column) in enumerate(QUANTITIES):
                hour_values = {}
                non_integral = 0
                implausible = 0
                for hour, cells in rows.items():
                    v = cell_value(cells[qi])
                    if v is None and cells[qi].strip():
                        if INT_CELL.match(cells[qi].strip().replace(",", "")):
                            implausible += 1
                        else:
                            non_integral += 1
                    hour_values[hour] = v
                verdict, values, info = judge(hour_values)
                if verdict != "ok":
                    summary["drops"][f"{series_id}:{verdict}"] += 1
                    continue
                safe_ba = re.sub(r"[^A-Za-z0-9_-]", "_", ba)
                rel = Path("samples") / DATASET_ID / series_id / f"{safe_ba}_{period}.bin"
                out = root / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                payload = struct.pack(f"<{len(values)}i", *values)
                out.write_bytes(payload)
                kept[series_id] += 1
                index_rows.append(
                    {
                        "dataset_id": DATASET_ID,
                        "series_id": series_id,
                        "sample_path": rel.as_posix(),
                        "numeric_kind": "int",
                        "bit_width": 32,
                        "endianness": "little",
                        "element_size_bytes": 4,
                        "sample_size_bytes": len(payload),
                        "value_count": len(values),
                        "balancing_authority": ba,
                        "period_id": period,
                        "source_column": column,
                        "source_file": path.name,
                        **info,
                        "unparseable_cells": non_integral,
                        "implausible_cells": implausible,
                        "min": min(values),
                        "max": max(values),
                    }
                )
        summary["periods"][period] = {"bas": len(per_ba), **stats, "kept": dict(kept)}
        print(f"period={period} bas={len(per_ba)} {stats} kept={dict(kept)}", flush=True)

    index_rows.sort(key=lambda r: (r["series_id"], r["period_id"], r["balancing_authority"]))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")

    per_series = collections.defaultdict(lambda: {"sample_count": 0, "total_size_bytes": 0, "value_count": 0, "bas": set()})
    for row in index_rows:
        s = per_series[row["series_id"]]
        s["sample_count"] += 1
        s["total_size_bytes"] += row["sample_size_bytes"]
        s["value_count"] += row["value_count"]
        s["bas"].add(row["balancing_authority"])
    summary["series"] = {
        k: {**{kk: vv for kk, vv in v.items() if kk != "bas"}, "distinct_bas": len(v["bas"])}
        for k, v in sorted(per_series.items())
    }
    summary["distinct_bas_kept"] = len({r["balancing_authority"] for r in index_rows})
    summary["drops"] = dict(sorted(summary["drops"].items()))
    (filtered / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    for k, v in summary["series"].items():
        print(f"series={k} {v}")
    print(f"distinct_bas_kept={summary['distinct_bas_kept']} drops={summary['drops']}")
    if not index_rows:
        raise SystemExit("no samples produced")


if __name__ == "__main__":
    main()
