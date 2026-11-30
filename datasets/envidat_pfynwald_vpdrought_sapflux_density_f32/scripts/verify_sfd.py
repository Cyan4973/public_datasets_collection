#!/usr/bin/env python3
"""Independently re-derive every sap-flux-density sample and check it.

A separate code path from build_sfd.py: csv.reader row parsing,
datetime.fromisoformat timestamps, struct '<f' packing. Applies the same
missing-value policy (drop quality_flag 'removed' and NA/empty/non-finite
messval; keep 'corrected/good' and 'interpolated/interpolated'; any other
flag pair is fatal; skip channels with fewer than 144 kept values) and
compares the re-derived bytes with each emitted sample. Also checks the index
fields, stored-float32 min/max, the manifest totals, the repository floors,
and rejects constant samples, samples dominated (>50%) by one value, or
samples with fewer than 50 distinct values.

Usage: verify_sfd.py <data_root> <recipe_dir>
"""
import array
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

DATASET_ID = "envidat_pfynwald_vpdrought_sapflux_density_f32"
SERIES_ID = "sap_flux_density_f32"
YEARS = ("2024", "2025")
MIN_VALUES = 144
DOMINANT_FAIL = 0.5
MIN_DISTINCT = 50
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
        zpath = os.path.join(dl, f"pfynwald_vpdrought_sapflow_10Minutes_{year}.zip")
        epoch = datetime.datetime(int(year), 1, 1)
        with zipfile.ZipFile(zpath) as zf:
            listing = [i.filename for i in zf.infolist() if not i.filename.startswith("__MACOSX")]
            meta_name = [n for n in listing if n.endswith(f"_metadata_{year}.txt")]
            data_name = [n for n in listing if n.endswith(f"_10Minutes_{year}.txt")]
            if len(meta_name) != 1 or len(data_name) != 1:
                fail(f"member lookup failed for {year}: {meta_name} {data_name}")
            with zf.open(meta_name[0]) as raw:
                meta = [r for r in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8"))
                        if r["varname_name"] == "Stem sapflow detail"]
            sel = {}
            for r in meta:
                imp = r["imp_name"]
                if r["varunit_symbol"] != "cm3/cm2/h" or not (imp.startswith("SFD_Inner_") or imp.startswith("SFD_Outer_")):
                    fail(f"messvar {r['messvar_id']} unit/imp {r['varunit_symbol']!r} {imp!r}")
                if r["messvar_id"] in sel:
                    fail(f"duplicate messvar id {r['messvar_id']} in {year} metadata")
                sel[r["messvar_id"]] = r
            minutes = {m: array.array("q") for m in sel}
            values = {m: array.array("d") for m in sel}
            with zf.open(data_name[0]) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                header = next(reader)
                col = {name: i for i, name in enumerate(header)}
                for rec in reader:
                    mid = rec[col["messvar_id"]]
                    if mid not in sel:
                        continue
                    if rec[col["aggregation"]] != "10 Minutes":
                        fail(f"unexpected aggregation for {mid}: {rec}")
                    vt, qf = rec[col["valtype"]], rec[col["quality_flag"]]
                    if qf == "removed" and vt == "corrected":
                        continue
                    if (vt, qf) not in (("corrected", "good"), ("interpolated", "interpolated")):
                        fail(f"unexpected flag pair {(vt, qf)}: {rec}")
                    text = rec[col["messval"]].strip()
                    if text in ("", "NA", "NaN", "nan"):
                        continue
                    value = float(text)
                    if not math.isfinite(value):
                        continue
                    ts = datetime.datetime.fromisoformat(rec[col["messtime"]])
                    if ts.year != int(year) or ts.second or ts.minute % 10:
                        fail(f"bad messtime {rec}")
                    minutes[mid].append(int((ts - epoch).total_seconds()) // 60)
                    values[mid].append(value)
        for mid in sorted(sel, key=int):
            mins, vals = minutes.pop(mid), values.pop(mid)
            if len(vals) < MIN_VALUES:
                continue
            order = sorted(range(len(mins)), key=mins.__getitem__)
            for a, b in zip(order, order[1:]):
                if mins[a] == mins[b]:
                    fail(f"duplicate messtime minute {mins[a]} for messvar {mid}")
            depth = "inner" if sel[mid]["imp_name"].startswith("SFD_Inner_") else "outer"
            rel = os.path.join("samples", DATASET_ID, SERIES_ID,
                               f"{year}_mv{mid}_tree{sel[mid]['tree_id']}_{depth}.bin")
            row = by_path.get(rel)
            if row is None:
                fail(f"no sample emitted for {year} messvar {mid}")
            expected = struct.pack(f"<{len(order)}f", *(vals[i] for i in order))
            with open(os.path.join(data_root, rel), "rb") as fh:
                actual = fh.read()
            if actual != expected:
                fail(f"re-derived bytes differ for {rel}")
            if row["value_count"] != len(order) or row["sample_size_bytes"] != len(actual):
                fail(f"index counts wrong for {rel}")
            if row.get("sha256") != hashlib.sha256(actual).hexdigest():
                fail(f"index sha256 wrong for {rel}")
            stored = struct.unpack(f"<{len(order)}f", actual)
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
            if len(counts) < MIN_DISTINCT:
                fail(f"sample {rel} has only {len(counts)} distinct values")
            checked.add(rel)
            print(f"ok {rel} values={len(stored)} distinct={len(counts)} dominant={dom:.4f}")
    if checked != set(by_path):
        fail(f"index rows not re-derived: {sorted(set(by_path) - checked)[:5]}")

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    counts_sorted = sorted(r["value_count"] for r in index)
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if primary[0]["sample_count"] != len(index) or primary[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    median = counts_sorted[len(counts_sorted) // 2]
    if not (sum(counts_sorted) >= 10_000 or total_bytes >= 100_000) or median < 1000:
        fail(f"below floor: values={sum(counts_sorted)} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        fail(f"over 1 GB cap: {total_bytes}")
    print(f"verify ok samples={len(index)} values={sum(counts_sorted)} bytes={total_bytes} median={median}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
