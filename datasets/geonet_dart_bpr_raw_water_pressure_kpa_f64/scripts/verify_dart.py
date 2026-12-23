#!/usr/bin/env python3
"""Independent verifier for geonet_dart_bpr_raw_water_pressure_kpa_f64.

Re-reads every pinned .csv.gz with the csv module and Decimal (a different code
path from scripts/dart_bpr.py), re-makes every keep/drop decision with the same
documented policy, and checks byte equality, the index rows, the manifest
totals and non-degeneracy of every kept sample.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation

DATASET_ID = "geonet_dart_bpr_raw_water_pressure_kpa_f64"
SERIES_ID = "water_pressure_raw_kpa_f64"
LO, HI = Decimal("15000"), Decimal("65000")
MAX_RANGE = Decimal("50")
MIN_VALUES = 20000


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_values(path, month):
    vals = []
    with gzip.open(path, "rb") as g:
        rdr = csv.reader(io.TextIOWrapper(g, encoding="ascii", newline=""))
        header = next(rdr)
        if header != ["timestamp", "value", "error", "qc_flags"]:
            fail("%s: header %r" % (path, header))
        for row in rdr:
            if len(row) != 4:
                fail("%s: row with %d fields" % (path, len(row)))
            if not row[0].startswith(month + "-") or not row[0].endswith("Z"):
                fail("%s: timestamp %s not in %s" % (path, row[0], month))
            if row[1] == "":
                continue
            try:
                d = Decimal(row[1])
            except InvalidOperation:
                fail("%s: value %r" % (path, row[1]))
            if not d.is_finite():
                fail("%s: non-finite value %r" % (path, row[1]))
            vals.append(d)
    return vals


def decide(vals):
    if len(vals) < MIN_VALUES:
        return "drop"
    if any(v < LO or v > HI for v in vals):
        return "drop"
    if max(vals) - min(vals) > MAX_RANGE:
        return "drop"
    return "keep"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    droot = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)

    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series %s" % SERIES_ID)
    ser = prim[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("float", 64, "little"):
        fail("manifest series type")

    srcs = []
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as f:
        rdr = csv.DictReader(f, delimiter="\t")
        for r in rdr:
            if r["sensorcode"] not in ("40", "41") or r["month"][5:] not in ("01", "07"):
                fail("sources.tsv row outside scope: %s" % r["key"])
            if "/name=water-pressure/" not in r["key"] or "/method=raw/" not in r["key"]:
                fail("sources.tsv row not water-pressure raw: %s" % r["key"])
            srcs.append(r)
    srcs.sort(key=lambda r: (r["station"], r["month"], r["sensorcode"]))

    idx_path = os.path.join(droot, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        index = [json.loads(line) for line in f if line.strip()]
    by_path = {}
    for row in index:
        for k, v in [("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8)]:
            if row.get(k) != v:
                fail("index %s: %s=%r" % (row.get("sample_path"), k, row.get(k)))
        if row["sample_path"] in by_path:
            fail("duplicate index path %s" % row["sample_path"])
        by_path[row["sample_path"]] = row

    sdir = os.path.join(droot, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    expected_paths = []
    kept = dropped = 0
    tot_vals = tot_bytes = 0
    stations = set()
    for r in srcs:
        path = os.path.join(droot, "downloads", DATASET_ID, "csv", os.path.basename(r["key"]))
        if os.path.getsize(path) != int(r["size_bytes"]):
            fail("%s: size differs from pinned" % path)
        vals = read_values(path, r["month"])
        name = "%s_%s_%s.bin" % (r["station"], r["sensorcode"], r["month"])
        rel = "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name)
        if decide(vals) == "drop":
            dropped += 1
            if rel in by_path or name in on_disk:
                fail("%s should have been dropped" % name)
            print("dropped %s values=%d" % (name, len(vals)))
            continue
        kept += 1
        expected_paths.append(rel)
        stations.add(r["station"])
        blob = b"".join(struct.pack("<d", float(v)) for v in vals)
        with open(os.path.join(droot, rel), "rb") as f:
            got = f.read()
        if got != blob:
            fail("%s: bytes differ from independent re-derivation" % rel)
        row = by_path.get(rel)
        if row is None:
            fail("%s missing from index" % rel)
        stored = [x for (x,) in struct.iter_unpack("<d", got)]
        if any(not math.isfinite(x) for x in stored):
            fail("%s: non-finite stored value" % rel)
        checks = {"value_count": len(vals), "sample_size_bytes": len(blob), "min": min(stored), "max": max(stored),
                  "sha256": hashlib.sha256(blob).hexdigest(), "station": r["station"],
                  "sensorcode": r["sensorcode"], "month": r["month"], "source_key": r["key"], "source_etag": r["etag"]}
        for k, v in checks.items():
            if row.get(k) != v:
                fail("%s: index %s=%r expected %r" % (rel, k, row.get(k), v))
        distinct = len(set(stored))
        rng = max(stored) - min(stored)
        if distinct < 1000 or rng < 1.0:
            fail("%s: degenerate (distinct=%d range=%.6f)" % (rel, distinct, rng))
        tot_vals += len(vals); tot_bytes += len(blob)
    if sorted(by_path) != sorted(expected_paths):
        fail("index paths differ from re-derived keep set")
    if on_disk != sorted(os.path.basename(p) for p in expected_paths):
        fail("sample directory holds unexpected files")
    if ser["sample_count"] != kept or ser["total_size_bytes"] != tot_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], kept, tot_bytes))
    if kept < 20 or len(stations) < 6:
        fail("thin scope: kept=%d stations=%d" % (kept, len(stations)))
    print("verify ok: sources=%d kept=%d dropped=%d stations=%d values=%d bytes=%d" % (
        len(srcs), kept, dropped, len(stations), tot_vals, tot_bytes))


if __name__ == "__main__":
    main()
