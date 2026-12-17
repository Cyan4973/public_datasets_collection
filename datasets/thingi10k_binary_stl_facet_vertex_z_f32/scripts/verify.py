#!/usr/bin/env python3
"""Independently re-derive and check Thingi10K facet-vertex Z samples.

Uses a different decode path from build.py: struct '<12fH' records, Python
float values, math.isfinite, then re-pack with '<f' and compare bytes.

Usage: python3 -I verify.py <recipe_dir> <data_root>
"""
import csv
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "thingi10k_binary_stl_facet_vertex_z_f32"
SERIES_ID = "thingi10k_stl_facet_vertex_z_f32"
PERMISSIVE = {
    "Creative Commons - Attribution - Share Alike",
    "Creative Commons - Attribution",
    "Creative Commons - Public Domain Dedication",
    "Public Domain",
    "BSD License",
}
REC = struct.Struct("<12fH")


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID} or series[SERIES_ID]["role"] != "primary":
        fail("manifest must declare exactly the one primary series")
    summary = {r["ID"]: r for r in csv.DictReader(open(os.path.join(dl, "metadata", "input_summary.csv"), newline=""))}
    ctx = {r["Thing ID"]: r for r in csv.DictReader(open(os.path.join(dl, "metadata", "contextual_data.csv"), newline=""))}
    sources = list(csv.DictReader(open(os.path.join(recipe_dir, "sources.tsv"), newline=""), delimiter="\t"))
    index = [json.loads(l) for l in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) if l.strip()]
    by_fid = {}
    for r in index:
        if r["file_id"] in by_fid:
            fail(f"duplicate index row for file {r['file_id']}")
        by_fid[r["file_id"]] = r

    expected_fids = []
    total_vals = total_bytes = 0
    counts = []
    sample_hashes = set()
    global_top = {}
    nonfinite_files = constant_files = 0
    for src in sources:
        fid = int(src["file_id"])
        s, c = summary[src["file_id"]], ctx[src["thing_id"]]
        if s["License"] not in PERMISSIVE or c["License"] != s["License"]:
            fail(f"file {fid}: non-permissive license {s['License']!r}")
        data = open(os.path.join(dl, "raw_meshes", f"{fid}.stl"), "rb").read()
        if hashlib.sha256(data).hexdigest() != src["sha256"]:
            fail(f"file {fid}: source sha256 changed")
        n = int.from_bytes(data[80:84], "little")
        if len(data) != 84 + REC.size * n:
            fail(f"file {fid}: not a binary STL")
        zs = []
        for rec in REC.iter_unpack(data[84:]):
            zs.extend((rec[5], rec[8], rec[11]))
        if not all(math.isfinite(z) for z in zs):
            nonfinite_files += 1
            if fid in by_fid:
                fail(f"file {fid}: has non-finite Z but was emitted")
            continue
        if min(zs) == max(zs) and len({struct.pack('<f', z) for z in zs}) < 2:
            constant_files += 1
            if fid in by_fid:
                fail(f"file {fid}: constant Z but was emitted")
            continue
        row = by_fid.get(fid)
        if row is None:
            fail(f"file {fid}: valid source missing from index")
        expected_fids.append(fid)
        want = struct.pack(f"<{len(zs)}f", *zs)
        path = os.path.join(data_root, row["sample_path"])
        got = open(path, "rb").read()
        if got != want:
            fail(f"file {fid}: sample bytes differ from independent decode")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{fid}.bin":
            fail(f"file {fid}: unexpected sample path")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "float_format": "ieee754", "value_count": 3 * n, "sample_size_bytes": 12 * n,
            "thing_id": int(src["thing_id"]), "license": s["License"], "author": c["Author"],
            "n_facets": n, "min": min(zs), "max": max(zs),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"file {fid}: index {k}={row.get(k)!r} expected {v!r}")
        h = hashlib.sha256(got).hexdigest()
        if h != row["sha256"] or h in sample_hashes:
            fail(f"file {fid}: sample hash mismatch or duplicate sample")
        sample_hashes.add(h)
        if n < 1000:
            fail(f"file {fid}: below 1,000 facets")
        cnt = {}
        for z in zs:
            cnt[z] = cnt.get(z, 0) + 1
        top_z, top_n = max(cnt.items(), key=lambda kv: kv[1])
        global_top[top_z] = global_top.get(top_z, 0) + top_n
        total_vals += len(zs)
        total_bytes += len(got)
        counts.append(len(zs))
    if set(by_fid) != set(expected_fids):
        fail("index contains rows not derived from sources.tsv")
    m = series[SERIES_ID]
    if m["sample_count"] != len(expected_fids) or m["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {m['sample_count']}/{m['total_size_bytes']} != realized {len(expected_fids)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_vals < 10_000 or median < 1000 or total_bytes > 1_000_000_000:
        fail(f"floor/cap: values={total_vals} median={median} bytes={total_bytes}")
    on_disk = set(os.listdir(os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)))
    if on_disk != {f"{fid}.bin" for fid in expected_fids}:
        fail("sample directory has stray or missing files")
    high_fill = sum(1 for r in index if r["top_value_share"] >= 0.8)
    print(f"verify ok samples={len(expected_fids)} values={total_vals} bytes={total_bytes} "
          f"median_values={median} excluded_nonfinite={nonfinite_files} excluded_constant={constant_files} "
          f"high_fill_samples={high_fill} most_common_per_file_mode={sorted(global_top.items(), key=lambda kv: -kv[1])[:3]}")


if __name__ == "__main__":
    main()
