#!/usr/bin/env python3
"""Build per-origin-airport-month TaxiOut uint8 timelines from BTS PREZIP zips.

Usage:
  build_taxi_out.py --resources resources.tsv --downloads DIR --data-root DIR
  build_taxi_out.py --self-test

Policy (mirrored independently by verify_taxi_out.py):
  * rows with Cancelled = 1 are dropped;
  * rows with blank TaxiOut are dropped (diverted flights with a TaxiOut are KEPT);
  * TaxiOut must be a non-negative integer-valued decimal ("16.00"), else fatal;
  * TaxiOut > 255 cannot be stored in uint8: the row is dropped and counted
    per sample (index field `over_255_dropped`);
  * departures are grouped by Origin within one monthly file and ordered by the
    actual local departure minute
        key = date_ordinal(FlightDate) * 1440 + minutes(CRSDepTime) + DepDelay
    which equals FlightDate + DepTime but correctly places departures delayed
    past midnight (DepTime wrapping to 00xx) and DepTime '2400' after the
    scheduled day's late departures. Ties break on the 0-based data-row index in
    the source CSV. If DepDelay is blank (not expected) the key falls back to
    FlightDate + minutes(DepTime) and the row is counted;
  * only airport-months with >= 1000 kept departures are emitted.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

DATASET_ID = "bts_ontime_airport_month_taxi_out_minutes_u8"
SERIES_ID = "taxi_out_minutes_u8"
PREFIX = "On_Time_Reporting_Carrier_On_Time_Performance_1987_present"
MIN_DEPARTURES = 1000
NATURAL_RECORD_KIND = "origin_airport_calendar_month_departure_taxi_out_timeline"


def read_resources(path: Path) -> list[tuple[int, int, int, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        month = parts[0]
        y, m = month.split("_")
        sha = parts[3].strip().replace("-", "") if len(parts) > 3 else ""
        out.append((int(y), int(m), int(parts[1]), sha))
    return out


def csv_member(year: int, month: int) -> str:
    return f"On_Time_Reporting_Carrier_On_Time_Performance_(1987_present)_{year}_{month}.csv"


def hhmm_minutes(text: str, context: str) -> int:
    if len(text) != 4 or not text.isdigit():
        raise ValueError(f"{context}: bad hhmm {text!r}")
    h, m = int(text[:2]), int(text[2:])
    if h > 24 or m > 59 or (h == 24 and m != 0):
        raise ValueError(f"{context}: bad hhmm {text!r}")
    return h * 60 + m


def int_valued(text: str, context: str) -> int:
    value = float(text)
    if value != int(value):
        raise ValueError(f"{context}: non-integer value {text!r}")
    return int(value)


def flag(text: str, context: str) -> int:
    if text in ("0.00", "0", "0.0"):
        return 0
    if text in ("1.00", "1", "1.0"):
        return 1
    raise ValueError(f"{context}: bad 0/1 flag {text!r}")


def process_month(csv_stream, year: int, month: int) -> tuple[dict, dict, dict]:
    """Return ({origin: [(key, row_index, taxi_out)]}, per-origin counters, month counters)."""
    reader = csv.reader(csv_stream)
    header = next(reader)
    ix = {}
    for name in ("Year", "Month", "FlightDate", "Origin", "CRSDepTime", "DepTime",
                 "DepDelay", "TaxiOut", "Cancelled", "Diverted"):
        if header.count(name) != 1:
            raise ValueError(f"{year}_{month}: header lacks unique column {name}")
        ix[name] = header.index(name)
    i_year, i_month, i_date, i_org = ix["Year"], ix["Month"], ix["FlightDate"], ix["Origin"]
    i_crs, i_dep, i_dd, i_tx = ix["CRSDepTime"], ix["DepTime"], ix["DepDelay"], ix["TaxiOut"]
    i_can, i_div = ix["Cancelled"], ix["Diverted"]
    ncol = len(header)
    groups: dict[str, list] = {}
    counts: dict[str, dict] = {}
    month_stats = {"rows": 0, "cancelled": 0, "blank_taxi_out": 0, "kept_diverted": 0,
                   "over_255": 0, "depdelay_fallback": 0, "deptime_mismatch": 0}
    ord_cache: dict[str, int] = {}
    for row_index, row in enumerate(reader):
        ctx = f"{year}_{month} row {row_index}"
        if len(row) != ncol:
            raise ValueError(f"{ctx}: {len(row)} fields != {ncol}")
        month_stats["rows"] += 1
        if int(row[i_year]) != year or int(row[i_month]) != month:
            raise ValueError(f"{ctx}: Year/Month mismatch")
        if flag(row[i_can], ctx) == 1:
            month_stats["cancelled"] += 1
            continue
        tx = row[i_tx]
        if tx == "":
            month_stats["blank_taxi_out"] += 1
            continue
        value = int_valued(tx, ctx)
        if value < 0:
            raise ValueError(f"{ctx}: negative TaxiOut {tx!r}")
        origin = row[i_org]
        if len(origin) != 3 or not origin.isalnum():
            raise ValueError(f"{ctx}: bad Origin {origin!r}")
        c = counts.get(origin)
        if c is None:
            c = counts[origin] = {"over_255_dropped": 0, "diverted_kept": 0}
        if value > 255:
            c["over_255_dropped"] += 1
            month_stats["over_255"] += 1
            continue
        date_text = row[i_date]
        day = ord_cache.get(date_text)
        if day is None:
            d = dt.date.fromisoformat(date_text)
            if d.year != year or d.month != month:
                raise ValueError(f"{ctx}: FlightDate outside month")
            day = ord_cache[date_text] = d.toordinal()
        dep_text = row[i_dep]
        dep_min = hhmm_minutes(dep_text, ctx) if dep_text else None
        dd = row[i_dd]
        if dd != "":
            crs_min = hhmm_minutes(row[i_crs], ctx)
            local = crs_min + int_valued(dd, ctx)
            if dep_min is not None and local % 1440 != dep_min % 1440:
                month_stats["deptime_mismatch"] += 1
        elif dep_min is not None:
            local = dep_min
            month_stats["depdelay_fallback"] += 1
        else:
            raise ValueError(f"{ctx}: TaxiOut present but DepTime and DepDelay blank")
        if flag(row[i_div], ctx) == 1:
            c["diverted_kept"] += 1
            month_stats["kept_diverted"] += 1
        groups.setdefault(origin, []).append((day * 1440 + local, row_index, value))
    return groups, counts, month_stats


def iter_month_streams(downloads: Path, resources):
    for year, month, size, _sha in resources:
        path = downloads / f"{PREFIX}_{year}_{month}.zip"
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size download {path}")
        with zipfile.ZipFile(path) as zf:
            with zf.open(csv_member(year, month)) as raw:
                text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
                yield year, month, path.name, text


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    resources = read_resources(Path(args.resources))
    if len(resources) != 24:
        raise SystemExit(f"expected 24 resources, got {len(resources)}")
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (series_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()
    rows_out = []
    per_month = {}
    for year, month, zip_name, stream in iter_month_streams(Path(args.downloads), resources):
        groups, counts, mstats = process_month(stream, year, month)
        emitted = 0
        skipped_small = 0
        for origin in sorted(groups):
            items = groups[origin]
            if len(items) < MIN_DEPARTURES:
                skipped_small += 1
                continue
            items.sort()
            payload = bytes(v for _k, _i, v in items)
            name = f"{year:04d}-{month:02d}_{origin}.bin"
            path = series_dir / name
            path.write_bytes(payload)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(payload),
                "role": "primary",
                "natural_record_kind": NATURAL_RECORD_KIND,
                "source_zip": zip_name,
                "flight_month": f"{year:04d}-{month:02d}",
                "origin": origin,
                "over_255_dropped": counts[origin]["over_255_dropped"],
                "diverted_kept": counts[origin]["diverted_kept"],
                "min": min(payload),
                "max": max(payload),
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
            })
            emitted += 1
        mstats["airports_with_taxi_out"] = len(groups)
        mstats["airport_months_emitted"] = emitted
        mstats["airport_months_below_1000"] = skipped_small
        per_month[f"{year:04d}-{month:02d}"] = mstats
        print(f"month={year:04d}-{month:02d} rows={mstats['rows']} emitted={emitted} "
              f"below_floor={skipped_small} cancelled={mstats['cancelled']} "
              f"blank_taxi_out={mstats['blank_taxi_out']} over_255={mstats['over_255']} "
              f"diverted_kept={mstats['kept_diverted']} depdelay_fallback={mstats['depdelay_fallback']} "
              f"deptime_mismatch={mstats['deptime_mismatch']}", flush=True)
    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    values = sum(r["value_count"] for r in rows_out)
    counts_sorted = sorted(r["value_count"] for r in rows_out)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows_out),
        "values": values,
        "bytes": values,
        "median_values": counts_sorted[len(counts_sorted) // 2] if counts_sorted else 0,
        "distinct_origins": len({r["origin"] for r in rows_out}),
        "over_255_dropped": sum(r["over_255_dropped"] for r in rows_out),
        "per_month": per_month,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={summary['samples']} values={values} median={summary['median_values']} "
          f"origins={summary['distinct_origins']} over_255_dropped_in_emitted={summary['over_255_dropped']}")


def self_test() -> None:
    header = ('"Year","Month","FlightDate","Origin","CRSDepTime","DepTime","DepDelay",'
              '"TaxiOut","Cancelled","Diverted",\n')
    rows = [
        '2023,1,2023-01-02,"AAA","2350","0010",20.00,30.00,0.00,0.00,',   # wraps past midnight
        '2023,1,2023-01-02,"AAA","0800","0757",-3.00,11.00,0.00,0.00,',
        '2023,1,2023-01-02,"AAA","2355","2400",5.00,12.00,0.00,1.00,',   # 2400, diverted kept
        '2023,1,2023-01-02,"AAA","0800","0757",-3.00,13.00,0.00,0.00,',  # tie -> row order
        '2023,1,2023-01-02,"AAA","0900","",,"",1.00,0.00,',              # cancelled
        '2023,1,2023-01-03,"AAA","0005","0001",-4.00,300.00,0.00,0.00,', # >255 dropped
        '2023,1,2023-01-01,"AAA","0600","0601",1.00,,0.00,1.00,',        # blank taxi dropped
        '2023,1,2023-01-01,"BBB","0600","0601",1.00,9.00,0.00,0.00,',
    ]
    stream = io.StringIO(header + "\n".join(rows) + "\n")
    groups, counts, mstats = process_month(stream, 2023, 1)
    aaa = [v for _k, _i, v in sorted(groups["AAA"])]
    assert aaa == [11, 13, 12, 30], aaa
    assert counts["AAA"] == {"over_255_dropped": 1, "diverted_kept": 1}, counts
    assert mstats["cancelled"] == 1 and mstats["blank_taxi_out"] == 1, mstats
    assert mstats["deptime_mismatch"] == 0, mstats
    assert [v for _k, _i, v in groups["BBB"]] == [9]
    try:
        process_month(io.StringIO(header + '2023,1,2023-01-02,"AAA","0800","0757",-3.00,11.50,0.00,0.00,\n'), 2023, 1)
    except ValueError:
        pass
    else:
        raise AssertionError("non-integer TaxiOut accepted")
    # zip round trip through the real member-opening path
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / f"{PREFIX}_2023_1.zip"
        body = (header + "\n".join(rows) + "\n").encode("latin-1")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(csv_member(2023, 1), body)
            zf.writestr("readme.html", "<html></html>")
        streams = list((y, m, n) for y, m, n, s in iter_month_streams(Path(tmp), [(2023, 1, zpath.stat().st_size, "")]))
        assert streams == [(2023, 1, zpath.name)]
    print("self_test_ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources")
    ap.add_argument("--downloads")
    ap.add_argument("--data-root")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not (args.resources and args.downloads and args.data_root):
        ap.error("--resources, --downloads and --data-root are required")
    build(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
