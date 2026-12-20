#!/usr/bin/env python3
"""Independent verifier: re-derive every sample from the CSVs with a separate
parser (csv module + decimal.Decimal) and byte-compare; check index, manifest
totals, the same no-missing-value policy, and degeneracy."""
import argparse
import calendar
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation

DATASET_ID = "energinet_eds_private_consumption_heating_hourly_wh_u32"
SERIES_ID = "eds_private_household_consumption_wh_u32"
HEADER = ["TimeUTC", "MunicipalityCode", "HousingCategory", "HeatingCategory", "ConsumptionkWh"]
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_tsv(path):
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def derive(path, year, month):
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:3] != b"\xef\xbb\xbf":
        fail(f"{path}: no BOM")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=";")
    header = next(reader)
    if header != HEADER:
        fail(f"{path}: header {header}")
    ndays = calendar.monthrange(year, month)[1]
    prefix = f"{year:04d}-{month:02d}-"
    out = bytearray()
    hours = {}
    keys = set()
    last = None
    for row in reader:
        if len(row) != 5:
            fail(f"{path}: row with {len(row)} fields: {row}")
        t = row[0]
        if not (len(t) == 19 and t.startswith(prefix) and t.endswith(":00:00")):
            fail(f"{path}: bad TimeUTC {t}")
        day, hour = int(t[8:10]), int(t[11:13])
        if not (1 <= day <= ndays and 0 <= hour <= 23):
            fail(f"{path}: bad TimeUTC {t}")
        muni = int(row[1])
        k2 = (t, muni)
        if last is not None and k2 < last:
            fail(f"{path}: order broken at {row}")
        last = k2
        k4 = (t, muni, row[2], row[3])
        if k4 in keys:
            fail(f"{path}: duplicate key {k4}")
        keys.add(k4)
        try:
            kwh = Decimal(row[4].replace(",", "."))
        except InvalidOperation:
            fail(f"{path}: unparseable value {row[4]!r}")
        if not kwh.is_finite():
            fail(f"{path}: non-finite value {row[4]!r}")
        wh = kwh * 1000
        if wh != wh.to_integral_value():
            fail(f"{path}: value {row[4]!r} off the 0.001 kWh lattice")
        wh = int(wh)
        if not (0 <= wh < 2**32):
            fail(f"{path}: value {row[4]!r} out of range")
        out += struct.pack("<I", wh)
        hours[t] = hours.get(t, 0) + 1
    if len(hours) != ndays * 24:
        fail(f"{path}: {len(hours)} hours, expected {ndays * 24}")
    c = sorted(hours.values())
    hfloor = max(500, 0.95 * c[len(c) // 2])
    last_key = max(hours)  # 'YYYY-MM-DD HH:00:00' sorts chronologically
    if hours[last_key] < hfloor:
        fail(f"{path}: truncated last hour ({hours[last_key]} rows, median {c[len(c) // 2]})")
    if c[0] < 250:
        fail(f"{path}: hour with only {c[0]} rows")
    if sum(1 for x in c if x < hfloor) > 0.25 * ndays * 24:
        fail(f"{path}: too many reduced-cell hours")
    return bytes(out), hashlib.sha256(raw).hexdigest(), c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--months", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root

    months = load_tsv(args.months)
    pins = {m["month"]: m.get("sha256", "") for m in months}
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if len(index) != len(months):
        fail(f"index has {len(index)} rows, months.tsv has {len(months)}")
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    seen_hashes = {}
    total_bytes = 0
    total_values = 0
    sizes = []
    for m in months:
        mid = m["month"]
        year, month = int(mid[:4]), int(mid[5:7])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{mid}.bin"
        r = by_path.get(rel)
        if r is None:
            fail(f"index missing {rel}")
        for k in REQUIRED:
            if k not in r:
                fail(f"{rel}: index lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"{rel}: wrong type fields in index")
        expected, src_sha, cells = derive(os.path.join(root, "downloads", DATASET_ID, f"{mid}.csv"), year, month)
        if pins.get(mid) and pins[mid] != src_sha:
            fail(f"{mid}: source sha256 {src_sha} != pinned {pins[mid]}")
        if r.get("source_sha256") != src_sha:
            fail(f"{mid}: index source_sha256 mismatch")
        with open(os.path.join(root, rel), "rb") as fh:
            actual = fh.read()
        if actual != expected:
            fail(f"{rel}: bytes differ from independent re-derivation")
        n = len(actual) // 4
        if r["sample_size_bytes"] != len(actual) or r["value_count"] != n:
            fail(f"{rel}: index size/count mismatch")
        vals = struct.unpack(f"<{n}I", actual)
        lo, hi = min(vals), max(vals)
        if (r.get("min"), r.get("max")) != (lo, hi):
            fail(f"{rel}: index min/max mismatch")
        distinct = len(set(vals))
        upper = sum(1 for v in vals if v > 0xFFFF) / n
        if lo == hi or distinct < 1000 or n < 1000:
            fail(f"{rel}: degenerate (n={n}, distinct={distinct})")
        if upper < 0.10:
            fail(f"{rel}: only {upper:.3f} of values exceed 65535 Wh (hollow 32-bit)")
        h = hashlib.sha256(actual).hexdigest()
        if h in seen_hashes:
            fail(f"{rel}: byte-identical to {seen_hashes[h]}")
        seen_hashes[h] = rel
        total_bytes += len(actual)
        total_values += n
        sizes.append(n)
        print(f"ok {mid} n={n} distinct={distinct} wh={lo}..{hi} >65535={upper:.3f} "
              f"cells/h={cells[0]}/{cells[len(cells) // 2]}/{cells[-1]}")

    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(months) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(months)}/{total_bytes}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    print(f"verify ok samples={len(months)} values={total_values} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
