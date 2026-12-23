#!/usr/bin/env python3
"""Independent verification of nz_emi_energy_offer_tranche_megawatts_kw_u32.

Re-derives every sample from the local daily Offers CSVs with a separate code
path (csv.DictReader by column name, decimal.Decimal for the kW conversion,
zoneinfo Pacific/Auckland for the trading-period count, a dict-of-lists
grouping instead of a tuple sort) and compares it byte-for-byte with the
built samples. Also checks the sample index, manifest totals, floors,
missing-value policy and non-degeneracy.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import decimal
import hashlib
import json
import struct
import sys
import tomllib
import zoneinfo
from pathlib import Path

DATASET_ID = "nz_emi_energy_offer_tranche_megawatts_kw_u32"
SERIES_ID = "energy_offer_tranche_megawatts_kw_u32"
HEADER = ("TradingDate,TradingPeriod,ParticipantCode,PointOfConnection,Unit,ProductType,"
          "ProductClass,ReserveType,ProductDescription,UTCSubmissionDate,UTCSubmissionTime,"
          "SubmissionOrder,IsLatestYesNo,Tranche,MaximumRampUpMegawattsPerHour,"
          "MaximumRampDownMegawattsPerHour,PartiallyLoadedSpinningReservePercent,"
          "MaximumOutputMegawatts,ForecastOfGenerationPotentialMegawatts,Megawatts,"
          "DollarsPerMegawattHour").split(",")
NZ = zoneinfo.ZoneInfo("Pacific/Auckland")
MIN_DISTINCT = 50
FATAL_MODE_SHARE = 0.95
WARN_MODE_SHARE = 0.80


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def day_periods(day: dt.date) -> int:
    start = dt.datetime(day.year, day.month, day.day, tzinfo=NZ)
    nxt = day + dt.timedelta(days=1)
    end = dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=NZ)
    secs = (end.astimezone(dt.timezone.utc) - start.astimezone(dt.timezone.utc)).total_seconds()
    if secs % 1800:
        fail(f"non half-hour day length on {day}")
    return int(secs // 1800)


def to_kw(text: str) -> int:
    try:
        d = decimal.Decimal(text)
    except decimal.InvalidOperation:
        fail(f"non-decimal Megawatts {text!r}")
    tup = d.as_tuple()
    if tup.exponent != -3 or tup.sign or not text[:1].isdigit() or "e" in text.lower():
        fail(f"Megawatts not a non-negative 3-decimal literal: {text!r}")
    kw = d * 1000
    if kw != kw.to_integral_value():
        fail(f"inexact kW {text!r}")
    kw = int(kw)
    if not 0 <= kw <= 0xFFFFFFFF:
        fail(f"kW out of uint32 range {text!r}")
    return kw


def rederive(path: Path, day: dt.date) -> tuple[list[int], dict]:
    n_per = day_periods(day)
    groups: dict = collections.defaultdict(list)
    latest = collections.Counter()
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        if rd.fieldnames != HEADER:
            fail(f"{path.name}: header {rd.fieldnames}")
        for row in rd:
            if None in row or any(v is None for v in row.values()):
                fail(f"{path.name}: ragged row at line {rd.line_num}")
            if row["TradingDate"] != day.isoformat():
                fail(f"{path.name}: TradingDate {row['TradingDate']}")
            if row["ProductType"] not in ("Energy", "Reserve") or row["ProductClass"] not in ("Injection", "Offtake"):
                fail(f"{path.name}: product {row['ProductType']}/{row['ProductClass']}")
            per = int(row["TradingPeriod"])
            if not 1 <= per <= n_per:
                fail(f"{path.name}: TradingPeriod {per} outside 1..{n_per}")
            if (row["ProductType"], row["ProductClass"]) != ("Energy", "Injection"):
                continue
            tr = int(row["Tranche"])
            sub = int(row["SubmissionOrder"])
            if not 1 <= tr <= 5 or sub < 1 or row["IsLatestYesNo"] not in "YN" or len(row["IsLatestYesNo"]) != 1:
                fail(f"{path.name}: bad tranche/submission/latest at line {rd.line_num}")
            if not (row["ParticipantCode"] and row["PointOfConnection"] and row["Unit"]):
                fail(f"{path.name}: blank offer identity at line {rd.line_num}")
            latest[row["IsLatestYesNo"]] += 1
            unit_key = (row["ParticipantCode"], row["PointOfConnection"], row["Unit"])
            groups[(per, unit_key)].append((tr, sub, to_kw(row["Megawatts"])))
    periods = {p for p, _ in groups}
    if periods != set(range(1, n_per + 1)):
        fail(f"{path.name}: energy periods {sorted(periods)[:3]}..{sorted(periods)[-3:]} != 1..{n_per}")
    out: list[int] = []
    for per in range(1, n_per + 1):
        for unit_key in sorted(u for p, u in groups if p == per):
            items = sorted(groups[(per, unit_key)])
            keys = [(t, s) for t, s, _ in items]
            if len(set(keys)) != len(keys):
                fail(f"{path.name}: duplicate (tranche, submission) for {per} {unit_key}")
            out.extend(v for _, _, v in items)
    return out, {"latest_y_count": latest["Y"], "latest_n_count": latest["N"], "trading_periods": n_per}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series " + SERIES_ID)
    ser = series[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser["role"]) != ("uint", 32, "little", "primary"):
        fail("manifest series type fields")

    src_rows = []
    with open(recipe / "sources.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            src_rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(src_rows) != 118:
        fail(f"sources.tsv has {len(src_rows)} rows, want 118")
    want_dates = []
    y, m = 2013, 1
    while (y, m) <= (2022, 10):
        want_dates.append(f"{y:04d}{m:02d}01")
        y, m = (y + (m == 12), m % 12 + 1)
    if [r["trading_date"] for r in src_rows] != want_dates:
        fail("sources.tsv dates are not exactly the 1st of each month 2013-01..2022-10")

    plan = {}
    plan_path = root / "downloads" / DATASET_ID / "download_plan.tsv"
    if not plan_path.exists():
        fail("download_plan.tsv missing (download.sh did not complete)")
    with open(plan_path, encoding="utf-8") as fh:
        phdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rec = dict(zip(phdr, line.rstrip("\n").split("\t")))
            plan[rec["filename"]] = rec

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_date = {r["trading_date"]: r for r in rows}
    if len(rows) != len(src_rows) or set(by_date) != set(want_dates):
        fail(f"index has {len(rows)} rows / dates mismatch")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{d}.bin" for d in want_dates):
        fail("sample directory contents differ from the 118 expected files")

    tot_vals = tot_bytes = tot_gt = 0
    sizes = []
    warns = []
    for src in src_rows:
        d = src["trading_date"]
        day = dt.date(int(d[:4]), int(d[4:6]), int(d[6:]))
        csv_path = root / "downloads" / DATASET_ID / "csv" / src["filename"]
        if csv_path.stat().st_size != int(src["size_bytes"]):
            fail(f"{src['filename']}: size differs from sources.tsv")
        h = hashlib.sha256()
        with open(csv_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        row = by_date[d]
        if sha != row["source_sha256"] or sha != plan.get(src["filename"], {}).get("sha256"):
            fail(f"{src['filename']}: sha256 differs between file, index and download_plan.tsv")
        values, info = rederive(csv_path, day)
        expect = struct.pack(f"<{len(values)}I", *values)
        sample = root / row["sample_path"]
        got = sample.read_bytes()
        if got != expect:
            fail(f"{sample.name}: bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(got),
            "value_count": len(values), "energy_row_count": len(values),
            "latest_y_count": info["latest_y_count"], "latest_n_count": info["latest_n_count"],
            "trading_periods": info["trading_periods"], "min": min(values), "max": max(values),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{sample.name}: index {k}={row.get(k)!r} expected {v!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{d}.bin":
            fail(f"{sample.name}: sample_path {row['sample_path']}")
        cnt = collections.Counter(values)
        mode_share = cnt.most_common(1)[0][1] / len(values)
        gt = sum(c for v, c in cnt.items() if v > 65535)
        if len(cnt) < MIN_DISTINCT:
            fail(f"{sample.name}: only {len(cnt)} distinct values")
        if mode_share >= FATAL_MODE_SHARE:
            fail(f"{sample.name}: mode share {mode_share:.3f}")
        if mode_share >= WARN_MODE_SHARE:
            warns.append(f"{sample.name}: mode share {mode_share:.3f}")
        if gt == 0:
            fail(f"{sample.name}: no value above 65535 kW (hollow 32-bit sample)")
        if abs(row["share_gt_65535"] - round(gt / len(values), 6)) > 1e-9:
            fail(f"{sample.name}: share_gt_65535 mismatch")
        if info["latest_y_count"] == 0 or info["latest_n_count"] == 0:
            warns.append(f"{sample.name}: Y={info['latest_y_count']} N={info['latest_n_count']}")
        tot_vals += len(values)
        tot_bytes += len(got)
        tot_gt += gt
        sizes.append(len(values))
        print(f"ok {sample.name} values={len(values)} distinct={len(cnt)} mode_share={mode_share:.3f} gt65535={gt / len(values):.4f}", flush=True)

    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if tot_vals < 10000 or median < 1000:
        fail(f"floor: total {tot_vals}, median {median}")
    if tot_bytes > 1_000_000_000:
        fail(f"cap: {tot_bytes} bytes")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != tot_bytes:
        fail(f"manifest totals sample_count={ser['sample_count']} total_size_bytes={ser['total_size_bytes']} "
             f"realized {len(rows)} / {tot_bytes}")
    for w in warns:
        print("WARN", w)
    print(f"verify ok samples={len(rows)} values={tot_vals} bytes={tot_bytes} median={median} "
          f"share_gt_65535={tot_gt / tot_vals:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
