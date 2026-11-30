#!/usr/bin/env python3
"""GMN monthly trajectory-summary parser (pure standard library).

Subcommands:
  validate  structural validation of one downloaded monthly file (download.sh)
  build     emit one little-endian float64 sample per kept column per month
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

DATASET_ID = "gmn_meteor_trajectory_orbit_summary_f64"
N_FIELDS = 86

# Header row 1 / row 2 column names after stripping (identical in the frozen
# 2019-01..09 files generated 2023-06-16 and the regenerated 2026-10-30 files).
EXPECTED_HEADER_1 = [
    "Unique trajectory", "Beginning", "Beginning", "IAU", "IAU", "Sol lon", "App LST",
    "RAgeo", "+/-", "DECgeo", "+/-", "LAMgeo", "+/-", "BETgeo", "+/-", "Vgeo", "+/-",
    "LAMhel", "+/-", "BEThel", "+/-", "Vhel", "+/-", "a", "+/-", "e", "+/-", "i", "+/-",
    "peri", "+/-", "node", "+/-", "Pi", "+/-", "b", "+/-", "q", "+/-", "f", "+/-",
    "M", "+/-", "Q", "+/-", "n", "+/-", "T", "+/-", "TisserandJ", "+/-", "RAapp", "+/-",
    "DECapp", "+/-", "Azim +E", "+/-", "Elev", "+/-", "Vinit", "+/-", "Vavg", "+/-",
    "LatBeg", "+/-", "LonBeg", "+/-", "HtBeg", "+/-", "LatEnd", "+/-", "LonEnd", "+/-",
    "HtEnd", "+/-", "Duration", "Peak", "Peak Ht", "F", "Mass kg", "Qc", "MedianFitErr",
    "Beg in", "End in", "Num", "Participating",
]
EXPECTED_HEADER_2 = [
    "identifier", "Julian date", "UTC Time", "No", "code", "deg", "deg", "deg", "sigma",
    "deg", "sigma", "deg", "sigma", "deg", "sigma", "km/s", "sigma", "deg", "sigma", "deg",
    "sigma", "km/s", "sigma", "AU", "sigma", "", "sigma", "deg", "sigma", "deg", "sigma",
    "deg", "sigma", "deg", "sigma", "deg", "sigma", "AU", "sigma", "deg", "sigma", "deg",
    "sigma", "AU", "sigma", "deg/day", "sigma", "years", "sigma", "", "sigma", "deg",
    "sigma", "deg", "sigma", "of N  deg", "sigma", "deg", "sigma", "km/s", "sigma", "km/s",
    "sigma", "+N deg", "sigma", "+E deg", "sigma", "km", "sigma", "+N deg", "sigma",
    "+E deg", "sigma", "km", "sigma", "sec", "AbsMag", "km", "param", "tau=0.7%", "deg",
    "arcsec", "FOV", "FOV", "stat", "stations",
]
assert len(EXPECTED_HEADER_1) == N_FIELDS and len(EXPECTED_HEADER_2) == N_FIELDS

# (series_id, 0-based column, header name, unit, lo, hi); lo/hi None = unbounded.
# Julian-date bounds are per month and applied separately.
SERIES = [
    ("beg_julian_date_tdt_f64", 1, "Beginning Julian date", "day (TDT)", None, None),
    ("ra_geo_deg_f64", 7, "RAgeo", "deg", 0.0, 360.0),
    ("lam_geo_deg_f64", 11, "LAMgeo", "deg", 0.0, 360.0),
    ("lam_hel_deg_f64", 17, "LAMhel", "deg", 0.0, 360.0),
    ("semi_major_axis_au_f64", 23, "a", "AU", -1.0e9, 1.0e9),
    ("inclination_deg_f64", 27, "i", "deg", 0.0, 180.0),
    ("arg_perihelion_deg_f64", 29, "peri", "deg", 0.0, 360.0),
    ("asc_node_deg_f64", 31, "node", "deg", 0.0, 360.0),
    ("ra_app_deg_f64", 51, "RAapp", "deg", 0.0, 360.0),
    ("radiant_azimuth_deg_f64", 55, "Azim +E", "deg", 0.0, 360.0),
    ("lat_beg_deg_f64", 63, "LatBeg", "deg", -90.0, 90.0),
    ("lon_beg_deg_f64", 65, "LonBeg", "deg", -180.0, 180.0),
    ("lat_end_deg_f64", 69, "LatEnd", "deg", -90.0, 90.0),
    ("lon_end_deg_f64", 71, "LonEnd", "deg", -180.0, 180.0),
]
MISSING_TOKENS = {"", "None", "none", "nan", "NaN", "inf", "-inf"}
MAX_DROP_FRACTION = 0.05


def month_jd_bounds(month: str) -> tuple[float, float]:
    """Julian-date window [first day 00:00 - 1 d, next month 00:00 + 1 d]."""
    year, mon = int(month[:4]), int(month[4:])
    start = dt.datetime(year, mon, 1)
    end = dt.datetime(year + (mon == 12), mon % 12 + 1, 1)
    epoch = dt.datetime(2000, 1, 1, 12)  # JD 2451545.0
    to_jd = lambda t: 2451545.0 + (t - epoch).total_seconds() / 86400.0
    return to_jd(start) - 1.0, to_jd(end) + 1.0


def read_table(path: Path) -> tuple[list[list[str]], list[list[str]]]:
    """Return (header_rows, data_rows) with stripped fields. Lines end with
    '\\n' followed by a stray '\\r' upstream; strip() handles both."""
    headers: list[list[str]] = []
    rows: list[list[str]] = []
    text = path.read_bytes().decode("utf-8", errors="strict")
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            headers.append([x.strip() for x in line[1:].split(";")])
            continue
        fields = [x.strip() for x in line.split(";")]
        if len(fields) != N_FIELDS:
            raise ValueError(f"{path.name}:{lineno}: {len(fields)} fields, expected {N_FIELDS}")
        rows.append(fields)
    return headers, rows


def check_header(headers: list[list[str]], name: str) -> None:
    if len(headers) < 4:
        raise ValueError(f"{name}: expected >= 4 '#' header lines, got {len(headers)}")
    if not headers[0] or not headers[0][0].startswith("Summary generated on"):
        raise ValueError(f"{name}: first header line is not 'Summary generated on ...'")
    if headers[1] != EXPECTED_HEADER_1:
        raise ValueError(f"{name}: header line 2 column names differ from the pinned 86-column schema")
    if headers[2] != EXPECTED_HEADER_2:
        raise ValueError(f"{name}: header line 3 unit names differ from the pinned 86-column schema")


def parse_value(token: str) -> float | None:
    if token in MISSING_TOKENS:
        return None
    try:
        value = float(token)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def extract(rows: list[list[str]], month: str) -> tuple[list[list[float]], dict]:
    """Row-level missing policy: a row is dropped from every series when any
    kept token is missing/unparseable/non-finite. Range violations are fatal."""
    jd_lo, jd_hi = month_jd_bounds(month)
    columns: list[list[float]] = [[] for _ in SERIES]
    dropped = 0
    for fields in rows:
        values = [parse_value(fields[col]) for (_, col, *_rest) in SERIES]
        if any(v is None for v in values):
            dropped += 1
            continue
        for k, ((sid, col, _hn, _u, lo, hi), v) in enumerate(zip(SERIES, values)):
            if col == 1:
                if not (jd_lo <= v <= jd_hi):
                    raise ValueError(f"{month}: JD {v} outside month window [{jd_lo}, {jd_hi}]")
            elif not (lo <= v <= hi):
                raise ValueError(f"{month}: {sid} value {v} outside [{lo}, {hi}]")
            columns[k].append(v)
    stats = {"month": month, "rows": len(rows), "rows_dropped_missing": dropped, "rows_kept": len(rows) - dropped}
    if rows and dropped / len(rows) > MAX_DROP_FRACTION:
        raise ValueError(f"{month}: {dropped}/{len(rows)} rows have missing kept values (> {MAX_DROP_FRACTION:.0%})")
    return columns, stats


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.file)
    month = args.month
    headers, rows = read_table(path)
    check_header(headers, path.name)
    if len(rows) < args.min_rows:
        raise SystemExit(f"{path.name}: only {len(rows)} data rows (< {args.min_rows})")
    ym = f"{month[:4]}-{month[4:]}"
    mismatched = sum(1 for r in rows if not r[2].startswith(ym))
    if mismatched > max(1, len(rows) // 1000):
        raise SystemExit(f"{path.name}: {mismatched}/{len(rows)} rows have a UTC time outside {ym}")
    _columns, stats = extract(rows, month)
    print(f"validate_ok file={path.name} rows={len(rows)} kept={stats['rows_kept']} "
          f"dropped_missing={stats['rows_dropped_missing']} generated='{headers[0][0]}'")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    months = [line.split("\t")[0] for line in Path(args.resources).read_text().splitlines()[1:] if line.strip()]
    kept_ids = {sid for sid, *_ in SERIES}
    if samples_dir.exists():
        # Remove generated samples of series that are no longer emitted.
        for stale in samples_dir.iterdir():
            if stale.is_dir() and stale.name not in kept_ids:
                for old in stale.glob("*.bin"):
                    old.unlink()
                if not any(stale.iterdir()):
                    stale.rmdir()
    for sid, *_ in SERIES:
        d = samples_dir / sid
        if d.exists():
            for old in d.glob("*.bin"):
                old.unlink()
        d.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows: list[dict] = []
    all_stats: list[dict] = []
    for month in months:
        src = downloads / f"traj_summary_monthly_{month}.txt"
        headers, rows = read_table(src)
        check_header(headers, src.name)
        columns, stats = extract(rows, month)
        stats["generated"] = headers[0][0]
        stats["source_sha256"] = hashlib.sha256(src.read_bytes()).hexdigest()
        all_stats.append(stats)
        for (sid, col, hname, unit, _lo, _hi), values in zip(SERIES, columns):
            out = samples_dir / sid / f"{month}.bin"
            payload = struct.pack(f"<{len(values)}d", *values)
            out.write_bytes(payload)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "month": month,
                "source_file": src.name,
                "source_column_index": col,
                "source_column": hname,
                "unit": unit,
                "min": min(values),
                "max": max(values),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        print(f"month={month} rows={stats['rows']} kept={stats['rows_kept']} dropped_missing={stats['rows_dropped_missing']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals: dict[str, dict] = {}
    for row in index_rows:
        t = totals.setdefault(row["series_id"], {"samples": 0, "values": 0, "bytes": 0})
        t["samples"] += 1
        t["values"] += row["value_count"]
        t["bytes"] += row["sample_size_bytes"]
    stats_path.write_text(json.dumps({"months": all_stats, "series_totals": totals}, indent=2, sort_keys=True) + "\n")
    for sid, t in totals.items():
        print(f"series={sid} samples={t['samples']} values={t['values']} bytes={t['bytes']}")
    print(f"total_samples={len(index_rows)} total_bytes={sum(r['sample_size_bytes'] for r in index_rows)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--month", required=True)
    v.add_argument("--min-rows", type=int, default=300)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--resources", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        return cmd_validate(args) if args.cmd == "validate" else cmd_build(args)
    except ValueError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
