#!/usr/bin/env python3
"""EPA TRI Basic Data Files: payload validation (download) and sample build.

Subcommands:
  years                         print the pinned reporting years, one per line
  validate --year Y --csv PATH --report PATH
                                structural validation of one national year CSV;
                                writes a JSON report (rows, counts, size, sha256)
  build --downloads D --samples-dir S --index I --stats J --data-root R
                                emit one little-endian float64 sample per year of
                                '53. 5.2 - STACK AIR' for FORM TYPE 'R' rows whose
                                '51. UNIT OF MEASURE' is 'Pounds'

Pure standard library. Columns are located by header name, never by index.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "epa_tri_basic_stack_air_release_lbs_f64"
SERIES_ID = "stack_air_lbs_f64"
FIRST_YEAR = 1987
LAST_YEAR = 2024
YEARS = list(range(FIRST_YEAR, LAST_YEAR + 1))
HEADER_PATH = Path(__file__).resolve().parent / "header.txt"
COL_YEAR = "1. YEAR"
COL_FORM = "50. FORM TYPE"
COL_UNIT = "51. UNIT OF MEASURE"
COL_STACK = "53. 5.2 - STACK AIR"
FORM_TYPES = {"R", "A"}
UNITS = {"Pounds", "Grams"}
MIN_DATA_ROWS = 40_000
MIN_KEPT_VALUES = 25_000
LATTICE = re.compile(r"(0|[1-9][0-9]*)\.[0-9]{3}")

csv.field_size_limit(1 << 24)


def pinned_header() -> list[str]:
    line = HEADER_PATH.read_text(encoding="latin-1").rstrip("\n")
    cols = next(csv.reader([line]))
    if len(cols) != 127:
        raise SystemExit(f"FATAL: pinned header has {len(cols)} columns, expected 127")
    return cols


def csv_path(downloads: Path, year: int) -> Path:
    return downloads / f"tri_basic_{year}_US.csv"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_years(_args) -> int:
    for y in YEARS:
        print(y)
    return 0


def cmd_validate(args) -> int:
    year = int(args.year)
    path = Path(args.csv)
    size = path.stat().st_size
    if size < 1_000_000:
        print(f"FATAL: {path.name}: only {size} bytes", file=sys.stderr)
        return 1
    with path.open("rb") as fh:
        head = fh.read(4096)
        fh.seek(-2, os.SEEK_END)
        tail = fh.read(2)
    stripped = head.lstrip()
    if stripped[:1] in (b"{", b"[", b"<") or b"<html" in head.lower():
        print(f"FATAL: {path.name}: payload looks like JSON/HTML, not CSV: {head[:200]!r}", file=sys.stderr)
        return 1
    if tail != b"\r\n" and not tail.endswith(b"\n"):
        print(f"FATAL: {path.name}: file does not end with a newline (truncated?) tail={tail!r}", file=sys.stderr)
        return 1
    expected = pinned_header()
    counts = {"rows": 0, "form": {}, "unit": {}, "form_r_pounds": 0, "form_r_pounds_stack_blank": 0}
    with path.open("r", encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != expected:
            diff = [(i, a, b) for i, (a, b) in enumerate(zip(header, expected)) if a != b][:5]
            print(f"FATAL: {path.name}: header differs from pinned 127-column header "
                  f"(got {len(header)} columns; first diffs {diff})", file=sys.stderr)
            return 1
        iy, ifm, iu, isa = (header.index(c) for c in (COL_YEAR, COL_FORM, COL_UNIT, COL_STACK))
        for lineno, row in enumerate(reader, 2):
            if len(row) != 127:
                print(f"FATAL: {path.name}: record {lineno} has {len(row)} fields, expected 127", file=sys.stderr)
                return 1
            if row[iy] != str(year):
                print(f"FATAL: {path.name}: record {lineno} YEAR={row[iy]!r}, expected {year}", file=sys.stderr)
                return 1
            form, unit = row[ifm], row[iu]
            if form not in FORM_TYPES or unit not in UNITS:
                print(f"FATAL: {path.name}: record {lineno} unexpected FORM TYPE={form!r} UNIT={unit!r}", file=sys.stderr)
                return 1
            counts["rows"] += 1
            counts["form"][form] = counts["form"].get(form, 0) + 1
            counts["unit"][unit] = counts["unit"].get(unit, 0) + 1
            if form == "R" and unit == "Pounds":
                counts["form_r_pounds"] += 1
                if row[isa] == "":
                    counts["form_r_pounds_stack_blank"] += 1
    if counts["rows"] < MIN_DATA_ROWS:
        print(f"FATAL: {path.name}: {counts['rows']} data rows < minimum {MIN_DATA_ROWS}", file=sys.stderr)
        return 1
    if counts["form_r_pounds"] - counts["form_r_pounds_stack_blank"] < MIN_KEPT_VALUES:
        print(f"FATAL: {path.name}: only {counts['form_r_pounds']} Form R pound rows", file=sys.stderr)
        return 1
    report = {"year": year, "file": path.name, "size_bytes": size, "sha256": sha256_file(path), **counts}
    Path(args.report).write_text(json.dumps(report, sort_keys=True) + "\n", encoding="utf-8")
    print(f"  {year}: ok size={size} rows={counts['rows']} form={counts['form']} unit={counts['unit']} "
          f"kept_candidates={counts['form_r_pounds']} sha256={report['sha256']}")
    return 0


def cmd_build(args) -> int:
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    expected = pinned_header()
    rows_out = []
    stats = {"years": {}}
    for year in YEARS:
        path = csv_path(downloads, year)
        if not path.is_file():
            raise SystemExit(f"FATAL: missing local file {path}")
        values: list[float] = []
        c = {"rows": 0, "form_a": 0, "grams": 0, "form_r_pounds": 0, "blank": 0, "zero": 0}
        with path.open("r", encoding="latin-1", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            if header != expected:
                raise SystemExit(f"FATAL: {year}: header differs from pinned header")
            iy, ifm, iu, isa = (header.index(col) for col in (COL_YEAR, COL_FORM, COL_UNIT, COL_STACK))
            for lineno, row in enumerate(reader, 2):
                if len(row) != 127 or row[iy] != str(year):
                    raise SystemExit(f"FATAL: {year}: record {lineno} malformed ({len(row)} fields, YEAR={row[iy] if len(row) > iy else None!r})")
                c["rows"] += 1
                form, unit = row[ifm], row[iu]
                if form not in FORM_TYPES or unit not in UNITS:
                    raise SystemExit(f"FATAL: {year}: record {lineno} FORM TYPE={form!r} UNIT={unit!r}")
                if form != "R":
                    c["form_a"] += 1
                    continue
                if unit != "Pounds":
                    c["grams"] += 1
                    continue
                c["form_r_pounds"] += 1
                s = row[isa]
                if s == "":
                    c["blank"] += 1
                    continue
                if not LATTICE.fullmatch(s):
                    raise SystemExit(f"FATAL: {year}: record {lineno} STACK AIR {s!r} is not a non-negative 3-decimal value")
                v = float(s)
                if v == 0.0:
                    c["zero"] += 1
                values.append(v)
        if len(values) < MIN_KEPT_VALUES:
            raise SystemExit(f"FATAL: {year}: only {len(values)} kept values")
        raw = struct.pack(f"<{len(values)}d", *values)
        out = samples_dir / f"tri_{year}_us_stack_air_lbs.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(raw)
        tmp.replace(out)
        stored = struct.unpack(f"<{len(values)}d", raw)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "reporting_year": year,
            "source_file": path.name,
            "source_rows": c["rows"],
            "form_a_rows_excluded": c["form_a"],
            "form_r_grams_rows_excluded": c["grams"],
            "form_r_pounds_blank_skipped": c["blank"],
            "zero_values": c["zero"],
            "min": min(stored),
            "max": max(stored),
        }
        rows_out.append(row)
        stats["years"][str(year)] = {**c, "kept": len(values), "distinct": len(set(values))}
        print(f"  {year}: rows={c['rows']} formA={c['form_a']} grams={c['grams']} blank={c['blank']} "
              f"kept={len(values)} zero={c['zero'] / len(values):.3f} max={row['max']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows_out)
    stats["total_values"] = sum(r["value_count"] for r in rows_out)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows_out)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={stats['sample_count']} values={stats['total_values']} bytes={stats['total_size_bytes']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("years")
    v = sub.add_parser("validate")
    v.add_argument("--year", required=True)
    v.add_argument("--csv", required=True)
    v.add_argument("--report", required=True)
    b = sub.add_parser("build")
    for name in ("--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(name, required=True)
    args = ap.parse_args()
    return {"years": cmd_years, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
