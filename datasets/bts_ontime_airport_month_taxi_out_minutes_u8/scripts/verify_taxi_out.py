#!/usr/bin/env python3
"""Independent re-derivation and checks for the BTS TaxiOut uint8 recipe.

Re-reads every pinned monthly zip with its own parser (datetime-based ordering
rather than the build's integer minute key), recomputes each expected
airport-month sample, and checks the on-disk samples, the index, the manifest
totals, and degeneracy rules. Same missing-value policy as the build:
drop Cancelled = 1, drop blank TaxiOut, keep diverted flights, drop and count
TaxiOut > 255, keep airport-months with >= 1000 departures.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "bts_ontime_airport_month_taxi_out_minutes_u8"
SERIES_ID = "taxi_out_minutes_u8"
PREFIX = "On_Time_Reporting_Carrier_On_Time_Performance_1987_present"
MIN_DEPARTURES = 1000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def hhmm(text: str) -> dt.timedelta:
    h, m = divmod(int(text), 100)
    if not (len(text) == 4 and 0 <= m < 60 and (h < 24 or (h == 24 and m == 0))):
        fail(f"bad hhmm {text!r}")
    return dt.timedelta(hours=h, minutes=m)


def expected_samples(zip_path: Path, year: int, month: int) -> dict[str, tuple[bytes, int, int]]:
    member = f"On_Time_Reporting_Carrier_On_Time_Performance_(1987_present)_{year}_{month}.csv"
    per_origin: dict[str, list] = collections.defaultdict(list)
    over = collections.Counter()
    diverted = collections.Counter()
    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="latin-1", newline=""))
        header = next(reader)
        col = {name: header.index(name) for name in
               ("FlightDate", "Origin", "CRSDepTime", "DepTime", "DepDelay", "TaxiOut", "Cancelled", "Diverted")}
        for n, row in enumerate(reader):
            if float(row[col["Cancelled"]]) == 1.0:
                continue
            tx = row[col["TaxiOut"]]
            if not tx:
                continue
            minutes = float(tx)
            if minutes < 0 or not minutes.is_integer():
                fail(f"{zip_path.name} row {n}: invalid TaxiOut {tx!r}")
            origin = row[col["Origin"]]
            if minutes > 255:
                over[origin] += 1
                continue
            base = dt.datetime.combine(dt.date.fromisoformat(row[col["FlightDate"]]), dt.time())
            delay = row[col["DepDelay"]]
            if delay:
                when = base + hhmm(row[col["CRSDepTime"]]) + dt.timedelta(minutes=float(delay))
            else:
                when = base + hhmm(row[col["DepTime"]])
            if float(row[col["Diverted"]]) == 1.0:
                diverted[origin] += 1
            per_origin[origin].append((when, n, int(minutes)))
    out = {}
    for origin, items in per_origin.items():
        if len(items) >= MIN_DEPARTURES:
            items.sort()
            out[origin] = (bytes(v for _w, _n, v in items), over[origin], diverted[origin])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root).resolve()
    downloads = Path(args.downloads)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(key) != want:
                fail(f"index row {r.get('sample_path')}: {key}={r.get(key)!r} != {want!r}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    on_disk = {str(p.relative_to(data_root)) for p in series_dir.iterdir()}
    if on_disk != set(by_path):
        fail(f"samples dir and index disagree: extra={sorted(on_disk - set(by_path))[:5]} "
             f"missing={sorted(set(by_path) - on_disk)[:5]}")

    seen = set()
    resources = []
    for line in Path(args.resources).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            parts = line.split("\t")
            resources.append((parts[0], int(parts[1]), parts[3].strip().replace("-", "") if len(parts) > 3 else ""))
    if len(resources) != 24:
        fail("resources.tsv must list 24 months")
    global_hist = collections.Counter()
    for month_key, size, sha in resources:
        year, month = (int(x) for x in month_key.split("_"))
        zpath = downloads / f"{PREFIX}_{month_key}.zip"
        if zpath.stat().st_size != size:
            fail(f"{zpath.name}: size != pinned {size}")
        if sha:
            h = hashlib.sha256()
            with zpath.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 22), b""):
                    h.update(chunk)
            if h.hexdigest() != sha:
                fail(f"{zpath.name}: sha256 != pinned")
        expected = expected_samples(zpath, year, month)
        if not expected:
            fail(f"{month_key}: no airport-month reaches {MIN_DEPARTURES} departures")
        for origin, (payload, over, diverted) in expected.items():
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{year:04d}-{month:02d}_{origin}.bin"
            r = by_path.get(rel)
            if r is None:
                fail(f"expected sample {rel} not indexed")
            actual = (data_root / rel).read_bytes()
            if actual != payload:
                fail(f"{rel}: bytes differ from independent re-derivation")
            if (r["value_count"], r["sample_size_bytes"]) != (len(payload), len(payload)):
                fail(f"{rel}: index counts wrong")
            if r["sample_sha256"] != hashlib.sha256(payload).hexdigest():
                fail(f"{rel}: index sha256 wrong")
            if (r["over_255_dropped"], r["diverted_kept"], r["origin"]) != (over, diverted, origin):
                fail(f"{rel}: index over_255/diverted/origin wrong")
            if (r["min"], r["max"]) != (min(payload), max(payload)):
                fail(f"{rel}: index min/max wrong")
            hist = collections.Counter(payload)
            if len(hist) < 10:
                fail(f"{rel}: degenerate, only {len(hist)} distinct values")
            if hist.most_common(1)[0][1] > 0.5 * len(payload):
                fail(f"{rel}: degenerate, one value fills > 50%")
            global_hist.update(hist)
            seen.add(rel)
        print(f"verified month={month_key} samples={len(expected)}", flush=True)
    if seen != set(by_path):
        fail(f"indexed samples not re-derived: {sorted(set(by_path) - seen)[:5]}")

    counts = sorted(r["value_count"] for r in rows)
    total = sum(counts)
    median = counts[len(counts) // 2]
    if total < 10_000 or median < 1000:
        fail(f"below floor: total={total} median={median}")
    if total > 1_000_000_000:
        fail("over the 1 GB primary cap")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one taxi_out_minutes_u8 series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    months = {r["flight_month"] for r in rows}
    if len(months) != 24:
        fail(f"realized months {len(months)} != 24")
    print(f"verify_ok samples={len(rows)} values={total} median={median} months={len(months)} "
          f"origins={len({r['origin'] for r in rows})} distinct_values={len(global_hist)} "
          f"top={global_hist.most_common(5)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
