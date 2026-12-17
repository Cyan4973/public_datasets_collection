#!/usr/bin/env python3
"""Build EPA CAMPD 2023 per-unit hourly gross-load uint16 samples.

One sample = one generating unit (Facility ID, Unit ID) x calendar year 2023,
hourly values in (Date, Hour) order, little-endian uint16 integer MW.

Policy (mirrored independently in campd_verify.py; fixed before any build):

Cell classification of column "Gross Load (MW)" (selected by header name):
  * ASCII digits only and <= 65535      -> that integer MW
  * blank and Operating Time blank/0    -> 0 MW (unit not operating)
  * blank and Operating Time > 0        -> MISSING (unit operated but did not
                                           report gross load, e.g. steam-only
                                           units that report Steam Load)
  * anything else (decimal point, sign,
    > 65535, other text)                 -> INVALID
Duplicate (unit, Date, Hour) rows (e.g. a unit listed under several stacks):
  identical classified value -> one hour, counted; differing -> conflict.
Per unit-year, checked in this order, a unit-year is dropped (reason counted
in build_summary.json) if
  1. any INVALID cell                         (invalid_gross_load_cell)
  2. any conflicting duplicate hour           (conflicting_duplicate_hour)
  3. not all 8,760 hours of 2023 present      (incomplete_year)
  4. MISSING hours > 1% of operating hours    (gross_load_not_reported)
  otherwise MISSING hours are omitted (not imputed; count kept in the index),
  5. fewer than 1,000 values                  (too_short)
  6. most common value > 75% of values        (dominant_value)  -- this is the
     pre-declared activity filter: it drops units that operated < ~25% of
     hours (pure standby peakers) and flat-lined series
  7. fewer than 16 distinct values            (few_distinct)
  8. byte-identical to an earlier kept sample (duplicate_payload), sample order
     = (state, numeric Facility ID, Unit ID).
Gross load reported while Operating Time is 0 is kept as reported (counted).
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import json
import shutil
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "epa_campd_hourly_unit_gross_load_mw_u16"
SERIES_ID = "epa_campd_unit_gross_load_mw_u16"
YEAR = 2023
HOURS_IN_YEAR = 8760
COL = {
    "state": "State", "facility_name": "Facility Name", "facility_id": "Facility ID",
    "unit_id": "Unit ID", "date": "Date", "hour": "Hour", "op": "Operating Time",
    "load": "Gross Load (MW)", "fuel": "Primary Fuel Type", "unit_type": "Unit Type",
}
MISSING = -1
INVALID = -2
MAX_MISSING_OF_OPERATING = 0.01
MIN_VALUES = 1000
MAX_MODE_SHARE = 0.75
MIN_DISTINCT = 16

JAN1 = datetime.date(YEAR, 1, 1).toordinal()


def safe_unit(unit_id: str) -> str:
    """Injective filename encoding: keep [A-Za-z0-9-], escape everything else as _XX."""
    out = []
    for ch in unit_id:
        if ch.isascii() and (ch.isalnum() or ch == "-"):
            out.append(ch)
        else:
            out.extend("_%02X" % b for b in ch.encode("utf-8"))
    return "".join(out)


def classify(load: str, op: str) -> int:
    if load == "":
        if op == "" or float(op) <= 0.0:
            return 0
        return MISSING
    if load.isascii() and load.isdigit():
        v = int(load)
        return v if v <= 65535 else INVALID
    return INVALID


class Unit:
    __slots__ = ("state", "facility_id", "unit_id", "facility_name", "unit_type", "fuel",
                 "vals", "present", "operating", "invalid", "conflict", "dup_identical",
                 "load_not_operating", "rows")

    def __init__(self, state, facility_id, unit_id, facility_name, unit_type, fuel):
        self.state, self.facility_id, self.unit_id = state, facility_id, unit_id
        self.facility_name, self.unit_type, self.fuel = facility_name, unit_type, fuel
        self.vals = array("i", [0]) * HOURS_IN_YEAR
        self.present = bytearray(HOURS_IN_YEAR)
        self.operating = 0
        self.invalid = 0
        self.conflict = 0
        self.dup_identical = 0
        self.load_not_operating = 0
        self.rows = 0


def parse_state(path: Path, state: str) -> dict:
    units: dict[tuple[int, str], Unit] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        ix = {k: header.index(v) for k, v in COL.items()}
        i_st, i_fid, i_uid, i_date, i_hour, i_op, i_load = (
            ix["state"], ix["facility_id"], ix["unit_id"], ix["date"], ix["hour"], ix["op"], ix["load"])
        date_cache: dict[str, int] = {}
        for row in reader:
            if row[i_st] != state:
                raise SystemExit(f"{path}: unexpected State {row[i_st]!r}")
            key = (int(row[i_fid]), row[i_uid])
            u = units.get(key)
            if u is None:
                u = Unit(state, key[0], key[1], row[ix["facility_name"]], row[ix["unit_type"]], row[ix["fuel"]])
                units[key] = u
            d = row[i_date]
            doy = date_cache.get(d)
            if doy is None:
                dd = datetime.date.fromisoformat(d)
                if dd.year != YEAR:
                    raise SystemExit(f"{path}: Date {d!r} outside {YEAR}")
                doy = dd.toordinal() - JAN1
                date_cache[d] = doy
            h = int(row[i_hour])
            if not 0 <= h <= 23:
                raise SystemExit(f"{path}: Hour {h}")
            t = doy * 24 + h
            op, load = row[i_op], row[i_load]
            v = classify(load, op)
            u.rows += 1
            if u.present[t]:
                if u.vals[t] == v:
                    u.dup_identical += 1
                else:
                    u.conflict += 1
                continue
            u.present[t] = 1
            u.vals[t] = v
            operating = op != "" and float(op) > 0.0
            if operating:
                u.operating += 1
            elif load != "":
                u.load_not_operating += 1
            if v == INVALID:
                u.invalid += 1
    return units


def evaluate(u: Unit) -> tuple[str | None, list[int], int]:
    """Return (drop_reason or None, kept values, omitted missing hours)."""
    if u.invalid:
        return "invalid_gross_load_cell", [], 0
    if u.conflict:
        return "conflicting_duplicate_hour", [], 0
    if sum(u.present) != HOURS_IN_YEAR:
        return "incomplete_year", [], 0
    missing = sum(1 for v in u.vals if v == MISSING)
    if missing > MAX_MISSING_OF_OPERATING * u.operating:
        return "gross_load_not_reported", [], missing
    values = [v for v in u.vals if v != MISSING]
    if len(values) < MIN_VALUES:
        return "too_short", [], missing
    counts = collections.Counter(values)
    if counts.most_common(1)[0][1] > MAX_MODE_SHARE * len(values):
        return "dominant_value", [], missing
    if len(counts) < MIN_DISTINCT:
        return "few_distinct", [], missing
    return None, values, missing


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--sources", required=True, type=Path)
    args = ap.parse_args()
    root: Path = args.data_root

    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (root / "samples" / DATASET_ID, index_dir):
        if d.exists():
            shutil.rmtree(d)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    states = []
    with args.sources.open(newline="") as fh:
        for rec in csv.DictReader(fh, delimiter="\t"):
            states.append((rec["state"], Path(rec["url"]).name))

    index_rows = []
    summary = {"dataset_id": DATASET_ID, "year": YEAR, "states": {}, "drop_reasons": collections.Counter(),
               "unit_years_total": 0, "unit_years_kept": 0, "dropped_unit_years": []}
    seen_payload: dict[str, str] = {}
    totals = collections.Counter()
    for state, fname in states:
        path = dl / fname
        if not path.is_file():
            raise SystemExit(f"missing download {path}; run download.sh")
        print(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] parsing {state} {path.name}", flush=True)
        units = parse_state(path, state)
        st = collections.Counter()
        for key in sorted(units):
            u = units[key]
            st["unit_years"] += 1
            totals["invalid_cells"] += u.invalid
            totals["conflicting_duplicate_hours"] += u.conflict
            totals["identical_duplicate_rows"] += u.dup_identical
            totals["load_while_not_operating_hours"] += u.load_not_operating
            reason, values, missing = evaluate(u)
            payload = b""
            if reason is None:
                payload = array("H", values).tobytes() if sys.byteorder == "little" else struct.pack("<%dH" % len(values), *values)
                digest = hashlib.sha256(payload).hexdigest()
                if digest in seen_payload:
                    reason = "duplicate_payload"
                else:
                    seen_payload[digest] = f"{state}/{u.facility_id}/{u.unit_id}"
            totals["missing_hours_all_units"] += sum(1 for t, v in enumerate(u.vals) if v == MISSING and u.present[t])
            if reason is not None:
                st["dropped"] += 1
                st["drop_" + reason] += 1
                summary["drop_reasons"][reason] += 1
                summary["dropped_unit_years"].append({
                    "state": state, "facility_id": u.facility_id, "unit_id": u.unit_id,
                    "unit_type": u.unit_type, "reason": reason, "operating_hours": u.operating,
                    "missing_hours": missing, "invalid_cells": u.invalid, "conflicts": u.conflict,
                    "hours_present": sum(u.present)})
                continue
            name = f"{state}_{u.facility_id}_{safe_unit(u.unit_id)}.bin"
            target = out_dir / name
            if target.exists():
                raise SystemExit(f"sample name collision {name}")
            target.write_bytes(payload)
            counts = collections.Counter(values)
            st["kept"] += 1
            st["values"] += len(values)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(target.relative_to(root)),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "state": state,
                "facility_id": u.facility_id,
                "facility_name": u.facility_name,
                "unit_id": u.unit_id,
                "unit_type": u.unit_type,
                "primary_fuel_type": u.fuel,
                "operating_hours": u.operating,
                "omitted_missing_hours": missing,
                "zero_mw_hours": counts.get(0, 0),
                "mode_share": round(counts.most_common(1)[0][1] / len(values), 6),
                "distinct_values": len(counts),
                "min": min(values),
                "max": max(values),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        summary["states"][state] = dict(st)
        print(f"  {state}: unit_years={st['unit_years']} kept={st['kept']} dropped={st['dropped']} values={st['values']}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    summary["unit_years_total"] = sum(s.get("unit_years", 0) for s in summary["states"].values())
    summary["unit_years_kept"] = len(index_rows)
    summary["sample_count"] = len(index_rows)
    summary["value_count"] = sum(r["value_count"] for r in index_rows)
    summary["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    summary["omitted_missing_hours_in_kept"] = sum(r["omitted_missing_hours"] for r in index_rows)
    summary["zero_mw_share_in_kept"] = round(sum(r["zero_mw_hours"] for r in index_rows) / max(1, summary["value_count"]), 6)
    summary["max_mode_share_in_kept"] = max((r["mode_share"] for r in index_rows), default=0)
    summary["max_mw_in_kept"] = max((r["max"] for r in index_rows), default=0)
    summary["unit_type_counts_kept"] = collections.Counter(r["unit_type"] for r in index_rows)
    summary["totals"] = dict(totals)
    summary["drop_reasons"] = dict(summary["drop_reasons"])
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, default=dict) + "\n")
    print(json.dumps({k: summary[k] for k in ("unit_years_total", "unit_years_kept", "sample_count", "value_count",
                                               "total_size_bytes", "drop_reasons", "totals", "zero_mw_share_in_kept",
                                               "max_mode_share_in_kept", "max_mw_in_kept", "unit_type_counts_kept")},
                     default=dict))
    if not index_rows:
        raise SystemExit("no samples kept")


if __name__ == "__main__":
    main()
