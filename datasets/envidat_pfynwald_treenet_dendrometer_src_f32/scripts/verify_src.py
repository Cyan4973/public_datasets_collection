#!/usr/bin/env python3
"""Independently re-derive every stem-radius-change sample and check it.

A separate code path from build_src.py: csv.reader row parsing,
datetime.fromisoformat timestamps, struct '<f' packing. Applies the same
missing-value policy (drop NA/empty/non-finite messval, keep every other
published value including QC-corrected and filled rows; tree-years with
fewer than 1008 values are skipped) and compares the
re-derived bytes with each emitted sample. Also checks the index fields,
the manifest totals, the repository floors, and rejects constant samples
or samples dominated (>50%) by a single value.

Usage: verify_src.py <data_root> <recipe_dir>
"""
import csv
import datetime
import hashlib
import io
import json
import math
import os
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "envidat_pfynwald_treenet_dendrometer_src_f32"
SERIES_ID = "stem_radius_change_f32"
VARNAME = "Stem dendrometer signal, point automatic"
YEARS = ("2024", "2025")
DOMINANT_FAIL = 0.5
MIN_VALUES = 1008  # same short-stub rule as build_src.py
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    sys.exit(f"VERIFY FAIL: {msg}")


def main() -> int:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_path = {}
    for row in index:
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index row missing {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index row has wrong type fields: {row['sample_path']}")
        if row["sample_size_bytes"] != 4 * row["value_count"]:
            fail(f"size/value_count mismatch: {row['sample_path']}")
        if row["sample_path"] in by_path:
            fail(f"duplicate sample_path {row['sample_path']}")
        by_path[row["sample_path"]] = row
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, f) for f in os.listdir(out_dir)}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: extra={sorted(on_disk - set(by_path))[:5]} "
             f"missing={sorted(set(by_path) - on_disk)[:5]}")

    checked = set()
    for year in YEARS:
        zpath = os.path.join(dl, f"pfynwald_vpdrought_dendrometer_{year}.zip")
        prefix = f"pfynwald_vpdrought_dendrometer_{year}/pfynwald_vpdrought_dendrometer_"
        with zipfile.ZipFile(zpath) as zf:
            with zf.open(prefix + f"metadata_{year}.txt") as raw:
                meta = [r for r in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8"))
                        if r["varname_name"] == VARNAME]
            sel = {r["messvar_id"]: r for r in meta}
            if len(sel) != len(meta):
                fail(f"duplicate selected messvar ids in {year} metadata")
            for r in meta:
                if r["varunit_symbol"] != "µm":
                    fail(f"messvar {r['messvar_id']} unit {r['varunit_symbol']!r}")
            series = {m: [] for m in sel}
            with zf.open(prefix + f"10Minutes_{year}.txt") as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                header = next(reader)
                col = {name: i for i, name in enumerate(header)}
                for rec in reader:
                    mid = rec[col["messvar_id"]]
                    if mid not in sel:
                        continue
                    if rec[col["unit"]] != "um" or rec[col["aggregation"]] != "10min":
                        fail(f"unexpected unit/aggregation for {mid}: {rec}")
                    text = rec[col["messval"]].strip()
                    if text in ("", "NA", "NaN", "nan"):
                        continue
                    value = float(text)
                    if not math.isfinite(value):
                        continue
                    ts = datetime.datetime.fromisoformat(rec[col["messtime"]])
                    if ts.year != int(year) or ts.second or ts.minute % 10:
                        fail(f"bad messtime {rec}")
                    series[mid].append((ts, value))
        for mid in sorted(sel, key=int):
            pts = sorted(series.pop(mid), key=lambda p: p[0])
            rel = os.path.join("samples", DATASET_ID, SERIES_ID,
                               f"{year}_mv{mid}_tree{sel[mid]['tree_id']}.bin")
            if len(pts) < MIN_VALUES:
                if rel in by_path:
                    fail(f"{rel} has {len(pts)} values < {MIN_VALUES} but was emitted")
                print(f"skip {year} messvar {mid}: {len(pts)} values < {MIN_VALUES}")
                continue
            for a, b in zip(pts, pts[1:]):
                if a[0] == b[0]:
                    fail(f"duplicate messtime {a[0]} for messvar {mid}")
            row = by_path.get(rel)
            if row is None:
                fail(f"no sample emitted for {year} messvar {mid}")
            expected = struct.pack(f"<{len(pts)}f", *(p[1] for p in pts))
            with open(os.path.join(data_root, rel), "rb") as fh:
                actual = fh.read()
            if actual != expected:
                fail(f"re-derived bytes differ for {rel}")
            if row["value_count"] != len(pts) or row["sample_size_bytes"] != len(actual):
                fail(f"index counts wrong for {rel}")
            if row.get("sha256") != hashlib.sha256(actual).hexdigest():
                fail(f"index sha256 wrong for {rel}")
            stored = struct.unpack(f"<{len(pts)}f", actual)
            lo, hi = min(stored), max(stored)
            if lo == hi:
                fail(f"constant sample {rel}")
            if row["min"] != lo or row["max"] != hi:
                fail(f"index min/max wrong for {rel}: {row['min']},{row['max']} vs {lo},{hi}")
            counts = {}
            for x in stored:
                counts[x] = counts.get(x, 0) + 1
            dom = max(counts.values()) / len(stored)
            if dom > DOMINANT_FAIL:
                fail(f"sample {rel} dominated by one value ({dom:.3f})")
            if len(counts) < 100:
                fail(f"sample {rel} has only {len(counts)} distinct values")
            checked.add(rel)
            print(f"ok {rel} values={len(stored)} distinct={len(counts)} dominant={dom:.4f}")
    if checked != set(by_path):
        fail(f"index rows not re-derived: {sorted(set(by_path) - checked)[:5]}")

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    values = sorted(r["value_count"] for r in index)
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if primary[0]["sample_count"] != len(index) or primary[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    median = values[len(values) // 2]
    if not (sum(values) >= 10_000 or total_bytes >= 100_000) or median < 1000:
        fail(f"below floor: values={sum(values)} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        fail(f"over 1 GB cap: {total_bytes}")
    print(f"verify ok samples={len(index)} values={sum(values)} bytes={total_bytes} median={median}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
