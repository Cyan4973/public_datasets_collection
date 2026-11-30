#!/usr/bin/env python3
"""Independent verifier for gmn_meteor_trajectory_orbit_summary_f64.

Does not import the build parser. Columns are located by their (name, unit)
header pair rather than by fixed index; rows are split with a regex; the same
row-level missing-value policy is re-implemented and every sample is
re-derived byte for byte.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

DATASET_ID = "gmn_meteor_trajectory_orbit_summary_f64"
SPLIT = re.compile(r"\s*;\s*")
# series_id -> (header name, header unit, lo, hi); JD bounds are per month.
SPEC = {
    "beg_julian_date_tdt_f64": ("Beginning", "Julian date", None, None),
    "ra_geo_deg_f64": ("RAgeo", "deg", 0.0, 360.0),
    "lam_geo_deg_f64": ("LAMgeo", "deg", 0.0, 360.0),
    "lam_hel_deg_f64": ("LAMhel", "deg", 0.0, 360.0),
    "semi_major_axis_au_f64": ("a", "AU", -1.0e9, 1.0e9),
    "inclination_deg_f64": ("i", "deg", 0.0, 180.0),
    "arg_perihelion_deg_f64": ("peri", "deg", 0.0, 360.0),
    "asc_node_deg_f64": ("node", "deg", 0.0, 360.0),
    "ra_app_deg_f64": ("RAapp", "deg", 0.0, 360.0),
    "radiant_azimuth_deg_f64": ("Azim +E", "of N  deg", 0.0, 360.0),
    "lat_beg_deg_f64": ("LatBeg", "+N deg", -90.0, 90.0),
    "lon_beg_deg_f64": ("LonBeg", "+E deg", -180.0, 180.0),
    "lat_end_deg_f64": ("LatEnd", "+N deg", -90.0, 90.0),
    "lon_end_deg_f64": ("LonEnd", "+E deg", -180.0, 180.0),
}
ORDER = list(SPEC)


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def jd_of(year: int, month: int, day: int) -> float:
    # Days since 1970-01-01 plus JD of the Unix epoch.
    return calendar.timegm((year, month, day, 0, 0, 0, 0, 0, 0)) / 86400.0 + 2440587.5


def missing(token: str) -> float | None:
    if token == "" or token.lower() in {"none", "nan", "inf", "-inf"}:
        return None
    try:
        v = float(token)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def derive(path: Path, month: str) -> tuple[dict[str, list[float]], int, int]:
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]
    lines = [ln for ln in lines if ln]
    head = [ln for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if not ln.startswith("#")]
    names = SPLIT.split(head[1].lstrip("#").strip())
    units = SPLIT.split(head[2].lstrip("#").strip())
    if len(names) != 86 or len(units) != 86:
        fail(f"{path.name}: header has {len(names)}/{len(units)} columns")
    pairs = list(zip(names, units))
    cols = {}
    for sid, (name, unit, _lo, _hi) in SPEC.items():
        hits = [k for k, p in enumerate(pairs) if p == (name, unit)]
        if len(hits) != 1:
            fail(f"{path.name}: header pair {(name, unit)!r} matched {len(hits)} columns")
        cols[sid] = hits[0]
    y, m = int(month[:4]), int(month[4:])
    jd_lo = jd_of(y, m, 1) - 1.0
    jd_hi = jd_of(y + (m == 12), m % 12 + 1, 1) + 1.0
    out: dict[str, list[float]] = {sid: [] for sid in ORDER}
    dropped = 0
    for ln in body:
        f = SPLIT.split(ln)
        if len(f) != 86:
            fail(f"{path.name}: data row with {len(f)} fields")
        vals = {sid: missing(f[cols[sid]]) for sid in ORDER}
        if any(v is None for v in vals.values()):
            dropped += 1
            continue
        for sid, v in vals.items():
            lo, hi = (jd_lo, jd_hi) if sid == "beg_julian_date_tdt_f64" else SPEC[sid][2:]
            if not (lo <= v <= hi):
                fail(f"{path.name}: {sid}={v} outside [{lo}, {hi}]")
            out[sid].append(v)
    if body and dropped / len(body) > 0.05:
        fail(f"{path.name}: {dropped}/{len(body)} rows dropped for missing values (> 5%)")
    return out, len(body), dropped


def float32_recoverable(v: float) -> bool:
    """True when the decimal value survives storage as float32: some decimal
    rounding of the nearest float32 (1..9 significant digits) parses back to
    exactly the same float64 that the source text produced."""
    try:
        f = struct.unpack("<f", struct.pack("<f", v))[0]
    except OverflowError:
        return False
    return any(float(f"{f:.{d}g}") == v for d in range(1, 10))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--resources", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    if set(mseries) != set(SPEC):
        fail(f"manifest series {sorted(mseries)} != expected {sorted(SPEC)}")
    months = [ln.split("\t")[0] for ln in Path(args.resources).read_text().splitlines()[1:] if ln.strip()]
    if len(months) != 48 or months[0] != "201901" or months[-1] != "202212":
        fail("resources.tsv does not list 201901..202212")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {}
    for row in index:
        key = (row["series_id"], row["month"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row
        for k, want in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 64),
                        ("endianness", "little"), ("element_size_bytes", 8), ("float_format", "ieee754")):
            if row.get(k) != want:
                fail(f"index {key}: {k}={row.get(k)!r}")
    if len(by_key) != len(SPEC) * len(months):
        fail(f"index has {len(by_key)} rows, expected {len(SPEC) * len(months)}")

    totals = defaultdict(lambda: [0, 0, 0])  # samples, values, bytes
    distinct = defaultdict(set)
    not_f32 = defaultdict(int)
    total_rows = total_dropped = 0
    for month in months:
        src = root / "downloads" / DATASET_ID / f"traj_summary_monthly_{month}.txt"
        if not src.is_file():
            fail(f"missing source {src}")
        cols, nrows, dropped = derive(src, month)
        total_rows += nrows
        total_dropped += dropped
        counts = {len(v) for v in cols.values()}
        if len(counts) != 1:
            fail(f"{month}: series lengths differ {counts}")
        for sid in ORDER:
            vals = cols[sid]
            row = by_key.get((sid, month))
            if row is None:
                fail(f"index missing {sid} {month}")
            payload = struct.pack(f"<{len(vals)}d", *vals)
            sample = root / row["sample_path"]
            data = sample.read_bytes()
            if data != payload:
                fail(f"{sid} {month}: sample bytes differ from re-derived values")
            if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(data):
                fail(f"{sid} {month}: index counts disagree")
            if row.get("sha256") != hashlib.sha256(data).hexdigest():
                fail(f"{sid} {month}: index sha256 disagrees")
            if len(vals) < 2 or min(vals) == max(vals):
                fail(f"{sid} {month}: constant or degenerate sample ({len(vals)} values)")
            if row.get("min") != min(vals) or row.get("max") != max(vals):
                fail(f"{sid} {month}: index min/max disagree")
            t = totals[sid]
            t[0] += 1
            t[1] += len(vals)
            t[2] += len(data)
            if len(distinct[sid]) < 100000:
                distinct[sid].update(vals)
            not_f32[sid] += sum(1 for v in vals if not float32_recoverable(v))
        print(f"month={month} rows={nrows} dropped_missing={dropped} kept={counts.pop()}")

    grand_samples = grand_bytes = 0
    for sid in ORDER:
        s, v, b = totals[sid]
        ms = mseries[sid]
        if ms.get("sample_count") != s or ms.get("total_size_bytes") != b:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} != realized {s}/{b}")
        if len(distinct[sid]) < 1000:
            fail(f"{sid}: only {len(distinct[sid])} distinct values")
        frac = not_f32[sid] / v
        if frac < 0.02:
            fail(f"{sid}: only {frac:.4f} of values need float64 (float32-widening)")
        print(f"series={sid} samples={s} values={v} bytes={b} distinct>={len(distinct[sid])} not_float32_exact={frac:.4f}")
        grand_samples += s
        grand_bytes += b
    print(f"rows_total={total_rows} rows_dropped_missing={total_dropped}")
    print(f"verify_ok samples={grand_samples} bytes={grand_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
