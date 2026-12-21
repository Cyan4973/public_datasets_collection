#!/usr/bin/env python3
"""Independently re-derive file_offset_u32 from the local shards and check
sample bytes, index rows, per-sample degeneracy, stray files and directories
(a leftover disk_time_ns_u32 directory fails), repository floors and manifest
totals.

Independent path: raw bytes split on b',' (no csv module), column positions
taken from the fixed expected header, packing with struct '<I'.
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import statistics
import struct
import tomllib

HEADER = (
    b"filename,file_offset,application,c_time,io_zone,redundancy_type,op_type,service_class,"
    b"from_flash_cache,cache_hit,request_io_size_bytes,disk_io_size_bytes,response_io_size_bytes,"
    b"start_time,disk_time,simulated_disk_start_time,simulated_latency"
)
U32_MAX = 0xFFFFFFFF
SERIES = ("file_offset_u32",)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def derive(path: str) -> tuple[list[int], int]:
    fo = []
    rows = 0
    with open(path, "rb") as fh:
        if fh.readline().rstrip(b"\r\n") != HEADER:
            fail(f"header mismatch in {path}")
        for line in fh:
            f = line.rstrip(b"\r\n").split(b",")
            rows += 1
            if len(f) != 17:
                fail(f"{path}: row {rows} field count {len(f)}")
            if not f[1].isdigit() or int(f[1]) > U32_MAX:
                fail(f"{path}: row {rows} file_offset {f[1]!r} invalid or out of u32 range")
            o = int(f[1])
            fo.append(o)
    return fo, rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--shards-tsv", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--max-mode-share", type=float, default=0.5)
    ap.add_argument("--min-distinct", type=int, default=256)
    a = ap.parse_args()
    root = a.data_root

    with open(a.shards_tsv, newline="") as fh:
        shards = list(csv.DictReader(fh, delimiter="\t"))
    if len(shards) != 62 or {s["cluster"] for s in shards} != {"cluster1_16TB", "cluster2_16TB"}:
        fail("shards.tsv must list 62 shards from cluster1_16TB and cluster2_16TB only")

    index_path = os.path.join(root, "index", a.dataset_id, "samples.jsonl")
    with open(index_path) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index) or len(index) != len(shards):
        fail(f"index has {len(index)} rows (expected {len(shards)}, unique paths)")

    expected_paths = set()
    totals = {s: [0, 0, []] for s in SERIES}  # values, bytes, per-sample counts
    for sh in shards:
        name = f"{sh['cluster']}_{sh['day']}_{sh['shard']}"
        src = os.path.join(root, "downloads", a.dataset_id, "shards", name + ".csv")
        fo, rows = derive(src)
        for series, vals in (("file_offset_u32", fo),):
            rel = os.path.join("samples", a.dataset_id, series, name + ".u32")
            expected_paths.add(rel)
            raw = struct.pack(f"<{len(vals)}I", *vals)
            with open(os.path.join(root, rel), "rb") as fh:
                got = fh.read()
            if got != raw:
                fail(f"{rel}: bytes differ from independent re-derivation")
            r = by_path.get(rel)
            if r is None:
                fail(f"{rel}: missing from index")
            c = collections.Counter(vals)
            mode_value, mode_count = c.most_common(1)[0]
            want = {
                "dataset_id": a.dataset_id, "series_id": series, "numeric_kind": "uint", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(raw),
                "value_count": len(vals), "min": min(vals), "max": max(vals), "distinct": len(c),
                "mode_value": mode_value, "zero_count": c.get(0, 0), "source_rows": rows,
                "sha256": hashlib.sha256(raw).hexdigest(), "source_object": sh["object"],
            }
            for k, v in want.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
            if len(vals) < 1000:
                fail(f"{rel}: only {len(vals)} values")
            if len(c) < a.min_distinct:
                fail(f"{rel}: only {len(c)} distinct values")
            if mode_count / len(vals) > a.max_mode_share:
                fail(f"{rel}: mode share {mode_count / len(vals):.3f} too high")
            if not any(v > 65535 for v in vals):
                fail(f"{rel}: never leaves the u16 range")
            totals[series][0] += len(vals)
            totals[series][1] += len(raw)
            totals[series][2].append(len(vals))
        print(f"ok {name} rows={rows} file_offset={len(fo)}")

    for series in SERIES:
        d = os.path.join(root, "samples", a.dataset_id, series)
        for f in os.listdir(d):
            if os.path.join("samples", a.dataset_id, series, f) not in expected_paths:
                fail(f"stray file {d}/{f}")
    stray_dirs = set(os.listdir(os.path.join(root, "samples", a.dataset_id))) - set(SERIES)
    if stray_dirs:
        fail(f"stray sample dirs {sorted(stray_dirs)}")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != set(SERIES):
        fail(f"manifest series {sorted(mseries)} != {sorted(SERIES)}")
    grand_bytes = 0
    for series in SERIES:
        values, nbytes, counts = totals[series]
        s = mseries[series]
        if s["sample_count"] != len(counts) or s["total_size_bytes"] != nbytes:
            fail(f"manifest {series}: sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} realized {len(counts)} / {nbytes}")
        med = statistics.median(counts)
        if med < 1000 or (values < 10000 and nbytes < 100000):
            fail(f"{series}: below floors (values={values} bytes={nbytes} median={med})")
        grand_bytes += nbytes
        print(f"series {series} samples={len(counts)} values={values} bytes={nbytes} median_values={med}")
    if grand_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"VERIFY OK total_primary_bytes={grand_bytes}")


if __name__ == "__main__":
    main()
