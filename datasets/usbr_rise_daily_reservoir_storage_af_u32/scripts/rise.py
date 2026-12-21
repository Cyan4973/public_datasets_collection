#!/usr/bin/env python3
"""Validation helpers for download.sh (pure standard library).

validate-catalog <items.tsv> <item_id> <catalog.json>
    Check the RISE catalog-item JSON: id, parameter 'Lake/Reservoir Storage'
    (parameterId 3), unit 'af', timestep 'daily', transformation 'instant',
    not modeled, source system as pinned.

validate-csv <items.tsv> <item_id> <result.csv> <before YYYY-MM-DD>
    Check a RISE result CSV download semantically: preamble with
    '#SERIES DATA#', exact header (7 columns, or 9 with timeStep,resultType),
    every row for the pinned location and parameter in af/daily/instant,
    Result empty or a plain decimal, strictly increasing timestamps not after
    the pinned 'before' date, at least 1,000 rows. Prints a JSON summary with
    the series_sha256 (SHA-256 of the bytes after the '#SERIES DATA#' line,
    i.e. header + rows; the preamble carries the download date and changes
    daily). Exit status 2 = invalid payload, 3 = pin mismatch.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
import sys
from pathlib import Path

HEADER7 = ["Location", "Parameter", "Result", "Units", "Timestep", "Aggregation", "Datetime (UTC)"]
HEADER9 = HEADER7 + ["timeStep", "resultType"]
DECIMAL_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
SERIES_MARK = b'"#SERIES DATA#"'


def load_items(path: str) -> dict[str, dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return {row["item_id"]: row for row in csv.DictReader(fh, delimiter="\t")}


def fail(msg: str, code: int = 2) -> None:
    print(f"INVALID: {msg}", file=sys.stderr)
    raise SystemExit(code)


def validate_catalog(items_path: str, item_id: str, path: str) -> None:
    item = load_items(items_path)[item_id]
    attrs = json.loads(Path(path).read_text(encoding="utf-8"))["data"]["attributes"]
    expect = {
        "_id": int(item_id),
        "parameterId": 3,
        "parameterName": "Lake/Reservoir Storage",
        "parameterUnit": "af",
        "parameterTimestep": "daily",
        "parameterTransformation": "instant",
        "isModeled": False,
        "sourceCode": item["source_code"],
        "locationSourceCode": item["location_source_code"],
    }
    for key, value in expect.items():
        got = attrs.get(key)
        if str(got) != str(value):
            fail(f"catalog item {item_id}: {key}={got!r}, expected {value!r}")
    print(json.dumps({"item_id": int(item_id), "catalog": "ok",
                      "temporalStartDate": attrs.get("temporalStartDate"),
                      "updateDate": attrs.get("updateDate")}))


def validate_csv(items_path: str, item_id: str, path: str, before: str) -> None:
    item = load_items(items_path)[item_id]
    raw = Path(path).read_bytes()
    pos = raw.find(SERIES_MARK)
    if pos < 0:
        fail(f"{path}: no '#SERIES DATA#' marker (not a RISE result CSV)")
    eol = raw.find(b"\n", pos)
    if eol < 0:
        fail(f"{path}: truncated after series marker")
    series = raw[eol + 1:]
    try:
        text = series.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(f"{path}: not UTF-8 ({exc})")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if header not in (HEADER7, HEADER9):
        fail(f"{path}: unexpected series header {header!r}")
    width = len(header)
    limit = dt.datetime.strptime(before, "%Y-%m-%d") + dt.timedelta(days=1)
    prev = None
    rows = empty = 0
    result_types: dict[str, int] = {}
    first = last = None
    for row in reader:
        if not row:
            continue
        if len(row) != width:
            fail(f"{path}: row {rows + 1} has {len(row)} columns, expected {width}")
        loc, param, result, units, step, agg, stamp = row[:7]
        if loc != item["location_name"]:
            fail(f"{path}: location {loc!r} != pinned {item['location_name']!r}")
        if param != "Lake/Reservoir Storage":
            fail(f"{path}: parameter {param!r}")
        if (units, step, agg) != ("af", "daily", "instant"):
            fail(f"{path}: unexpected units/timestep/aggregation {(units, step, agg)!r}")
        if width == 9:
            if row[7] != "day":
                fail(f"{path}: timeStep {row[7]!r}")
            result_types[row[8]] = result_types.get(row[8], 0) + 1
        if result == "":
            empty += 1
        elif not DECIMAL_RE.match(result):
            fail(f"{path}: non-numeric Result {result!r} at {stamp}")
        try:
            when = dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            fail(f"{path}: bad timestamp {stamp!r}")
        if prev is not None and when <= prev:
            fail(f"{path}: timestamps not strictly increasing at {stamp}")
        if when >= limit:
            fail(f"{path}: timestamp {stamp} after pinned before={before}")
        prev = when
        first = first or stamp
        last = stamp
        rows += 1
    if rows < 1000:
        fail(f"{path}: only {rows} rows")
    digest = hashlib.sha256(series).hexdigest()
    summary = {"item_id": int(item_id), "rows": rows, "empty_results": empty,
               "columns": width, "result_types": result_types, "first": first, "last": last,
               "file_bytes": len(raw), "file_sha256": hashlib.sha256(raw).hexdigest(),
               "series_sha256": digest}
    pin_rows, pin_sha = item.get("series_rows", "-"), item.get("series_sha256", "-")
    pin_rows = "" if pin_rows == "-" else pin_rows
    pin_sha = "" if pin_sha == "-" else pin_sha
    if pin_sha:
        if pin_sha != digest or (pin_rows and int(pin_rows) != rows):
            print(json.dumps(summary))
            fail(f"{path}: series pin mismatch (rows {rows} vs {pin_rows}, sha {digest} vs {pin_sha}); "
                 "upstream provisional data were revised", code=3)
        summary["pin"] = "match"
    else:
        summary["pin"] = "unpinned"
    print(json.dumps(summary))


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "validate-catalog" and len(sys.argv) == 5:
        validate_catalog(*sys.argv[2:5])
    elif cmd == "validate-csv" and len(sys.argv) == 6:
        validate_csv(*sys.argv[2:6])
    else:
        print(__doc__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
