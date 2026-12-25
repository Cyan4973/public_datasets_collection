#!/usr/bin/env python3
"""Independent verification of epa_tri_basic_stack_air_release_lbs_f64.

Re-derives every sample from the local national year CSVs with a different code
path than build (csv.DictReader keyed by column name, decimal.Decimal parsing on
the 0.001-lb lattice, integer milli-pound round trip), compares the sample bytes
exactly, checks index rows and manifest totals, and rejects degenerate series.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "epa_tri_basic_stack_air_release_lbs_f64"
SERIES_ID = "stack_air_lbs_f64"
YEARS = list(range(1987, 2025))
THOUSANDTH = Decimal("0.001")

csv.field_size_limit(1 << 24)


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def derive(path: Path, year: int, header_cols: list[str]) -> tuple[list[float], int]:
    values: list[float] = []
    blanks = 0
    with path.open("r", encoding="latin-1", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != header_cols:
            fail(f"{year}: header differs from pinned scripts/header.txt")
        for n, rec in enumerate(reader, 2):
            if None in rec or any(v is None for v in rec.values()):
                fail(f"{year}: record {n} has a wrong field count")
            if rec["1. YEAR"] != str(year):
                fail(f"{year}: record {n} YEAR {rec['1. YEAR']!r}")
            if rec["50. FORM TYPE"] != "R" or rec["51. UNIT OF MEASURE"] != "Pounds":
                if rec["50. FORM TYPE"] not in ("R", "A") or rec["51. UNIT OF MEASURE"] not in ("Pounds", "Grams"):
                    fail(f"{year}: record {n} unexpected form/unit {rec['50. FORM TYPE']!r}/{rec['51. UNIT OF MEASURE']!r}")
                continue
            text = rec["53. 5.2 - STACK AIR"]
            if text == "":
                blanks += 1
                continue
            try:
                d = Decimal(text)
            except InvalidOperation:
                fail(f"{year}: record {n} STACK AIR {text!r} is not a decimal")
            if d.as_tuple().exponent != -3 or d.is_signed() or not d.is_finite():
                fail(f"{year}: record {n} STACK AIR {text!r} is off the non-negative 3-decimal lattice")
            milli = int(d / THOUSANDTH)
            if Decimal(milli) * THOUSANDTH != d:
                fail(f"{year}: record {n} STACK AIR {text!r} milli-pound round trip failed")
            x = float(d)
            if f"{x:.3f}" != text:
                fail(f"{year}: record {n} float64 {x!r} does not print back to {text!r}")
            values.append(x)
    return values, blanks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--header", required=True)
    args = ap.parse_args()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    header_line = Path(args.header).read_text(encoding="latin-1").rstrip("\n")
    header_cols = next(csv.reader([header_line]))
    if len(header_cols) != 127:
        fail("pinned header does not have 127 columns")

    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_year = {}
    for r in rows:
        if r.get("dataset_id") != DATASET_ID or r.get("series_id") != SERIES_ID:
            fail(f"unexpected index row ids {r.get('dataset_id')}/{r.get('series_id')}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r.get("float_format")) != ("float", 64, "little", 8, "ieee754"):
            fail(f"index row {r['sample_path']}: wrong type fields")
        by_year[r["reporting_year"]] = r
    if sorted(by_year) != YEARS or len(rows) != len(YEARS):
        fail(f"index covers years {sorted(by_year)}, expected {YEARS[0]}..{YEARS[-1]} once each")

    total_bytes = total_values = 0
    non_f32_total = 0
    for year in YEARS:
        r = by_year[year]
        src = downloads / f"tri_basic_{year}_US.csv"
        if r["source_file"] != src.name:
            fail(f"{year}: index source_file {r['source_file']!r}")
        values, blanks = derive(src, year, header_cols)
        expected = struct.pack(f"<{len(values)}d", *values)
        sample = data_root / r["sample_path"]
        actual = sample.read_bytes()
        if actual != expected:
            fail(f"{year}: sample bytes differ from independent re-derivation ({len(actual)} vs {len(expected)} bytes)")
        if r["value_count"] != len(values) or r["sample_size_bytes"] != len(actual):
            fail(f"{year}: index value_count/sample_size_bytes mismatch")
        if r["form_r_pounds_blank_skipped"] != blanks:
            fail(f"{year}: blank count {blanks} != index {r['form_r_pounds_blank_skipped']}")
        stored = struct.unpack(f"<{len(values)}d", actual)
        if r["min"] != min(stored) or r["max"] != max(stored):
            fail(f"{year}: index min/max differ from stored float64")
        if not all(math.isfinite(v) and v >= 0.0 for v in stored):
            fail(f"{year}: non-finite or negative value")
        counts: dict[float, int] = {}
        for v in stored:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values()) / len(stored)
        if len(stored) < 25_000:
            fail(f"{year}: only {len(stored)} values")
        if len(counts) < 1_000:
            fail(f"{year}: only {len(counts)} distinct values (degenerate)")
        if top >= 0.80:
            fail(f"{year}: one value fills {top:.1%} of the sample")
        if r["zero_values"] != counts.get(0.0, 0):
            fail(f"{year}: zero_values mismatch")
        non_f32 = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] != v)
        non_f32_total += non_f32
        total_bytes += len(actual)
        total_values += len(stored)
        print(f"  {year}: ok values={len(stored)} blanks={blanks} distinct={len(counts)} top_fill={top:.3f} "
              f"non_f32_exact={non_f32 / len(stored):.3f} max={max(stored)}")
    if non_f32_total / total_values < 0.05:
        fail(f"only {non_f32_total / total_values:.1%} of values need float64; width not justified")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one stack_air_lbs_f64 series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"non_f32_exact={non_f32_total / total_values:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
