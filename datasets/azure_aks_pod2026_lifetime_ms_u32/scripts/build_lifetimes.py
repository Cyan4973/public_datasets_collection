#!/usr/bin/env python3
"""Build per-shard pod-lifetime samples from the Azure Pod Trace 2026 archive.

Streams AzurePodDataset2026.tar.gz with tarfile mode 'r|gz' (sequential,
never extracted to disk). For every part_NNNN.csv shard (one 15-minute
creation window) it emits deleted_time - created_time in milliseconds for
every row whose deleted_time is present, as raw little-endian uint32, in
invocation_id order. Pure standard library.
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import io
import json
import os
import sys
import tarfile

DATASET_ID = "azure_aks_pod2026_lifetime_ms_u32"
SERIES_ID = "pod_lifetime_ms_u32"
HEADER = [
    "invocation_id", "customer_id", "container_group_id", "created_time",
    "deleted_time", "requested_cpu", "requested_memory_mib", "limit_cpu",
    "limit_memory_mib", "num_containers", "has_all_cpu_limits",
    "has_all_mem_limits",
]
U32_LIMIT = 1 << 32
# Gross-corruption guard: dropped negative/overflow rows may not exceed this
# fraction of all rows with a deletion time.
MAX_DROP_FRACTION = 1e-4


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def parse_shard(name: str, payload: bytes, spec: dict, window_ms: int, shard_no: int):
    text = io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8", newline="")
    reader = csv.reader(text)
    header = next(reader, None)
    if header != HEADER:
        fail(f"{name}: unexpected header {header!r}")
    lo = shard_no * window_ms
    hi = lo + window_ms
    out = array.array("I")
    if out.itemsize != 4:
        fail("array('I') is not 4 bytes on this platform")
    rows = missing = negative = overflow = 0
    expect_id = int(spec["first_invocation_id"])
    prev_created = lo
    for rec in reader:
        if len(rec) != 12:
            fail(f"{name}: row {rows + 1} has {len(rec)} fields")
        inv = int(rec[0])
        if inv != expect_id:
            fail(f"{name}: invocation_id {inv} != expected {expect_id}")
        expect_id += 1
        created = int(rec[3])
        if not lo <= created < hi:
            fail(f"{name}: created_time {created} outside window [{lo},{hi})")
        if created < prev_created:
            fail(f"{name}: created_time decreases at invocation_id {inv}")
        prev_created = created
        rows += 1
        tok = rec[4]
        if tok == "":
            missing += 1
            continue
        value = int(tok) - created
        if value < 0:
            negative += 1
            continue
        if value >= U32_LIMIT:
            overflow += 1
            continue
        out.append(value)
    if rows != int(spec["rows"]):
        fail(f"{name}: {rows} rows, manifest.json says {spec['rows']}")
    if expect_id - 1 != int(spec["last_invocation_id"]):
        fail(f"{name}: last invocation_id {expect_id - 1} != {spec['last_invocation_id']}")
    return out, rows, missing, negative, overflow


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--expect-shards", type=int, required=True)
    ap.add_argument("--expect-rows", type=int, required=True)
    ap.add_argument("--expect-missing", type=int, required=True)
    ap.add_argument("--max-drop-fraction", type=float, default=MAX_DROP_FRACTION)
    args = ap.parse_args()

    data_root = os.path.abspath(args.data_root)
    samples_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (samples_dir, os.path.dirname(index_path), filtered_dir):
        os.makedirs(d, exist_ok=True)
    for old in os.listdir(samples_dir):
        os.remove(os.path.join(samples_dir, old))

    manifest = None
    files: dict[str, dict] = {}
    order: list[str] = []
    index_rows = []
    totals = {"rows": 0, "missing_deletion": 0, "negative": 0, "overflow": 0, "emitted": 0}
    seen_readme = False
    window_ms = None

    with tarfile.open(args.archive, mode="r|gz") as tar:
        for member in tar:
            if not member.isfile():
                fail(f"unexpected non-file member {member.name!r}")
            fh = tar.extractfile(member)
            payload = fh.read()
            if len(payload) != member.size:
                fail(f"short read of {member.name}")
            if member.name == "README.md":
                seen_readme = True
                with open(os.path.join(filtered_dir, "archive_README.md"), "wb") as w:
                    w.write(payload)
                continue
            if member.name == "manifest.json":
                manifest = json.loads(payload)
                with open(os.path.join(filtered_dir, "archive_manifest.json"), "wb") as w:
                    w.write(payload)
                if manifest.get("columns") != HEADER:
                    fail("manifest.json columns differ from the expected schema")
                window_ms = int(manifest["window_duration_ms"])
                if window_ms != 900000:
                    fail(f"window_duration_ms {window_ms} != 900000")
                for spec in manifest["files"]:
                    files[spec["name"]] = spec
                    order.append(spec["name"])
                if len(order) != args.expect_shards or int(manifest["window_count"]) != args.expect_shards:
                    fail(f"manifest.json lists {len(order)} shards, expected {args.expect_shards}")
                stats = manifest["row_statistics"]
                if int(stats["rows"]) != args.expect_rows or int(stats["missing_deletion"]) != args.expect_missing:
                    fail(f"manifest.json row_statistics changed: {stats}")
                continue
            if manifest is None:
                fail(f"{member.name} precedes manifest.json")
            name = member.name
            pos = len(index_rows)
            if pos >= len(order) or order[pos] != name:
                fail(f"member {name!r} out of manifest order (expected {order[pos] if pos < len(order) else None!r})")
            spec = files[name]
            if len(payload) != int(spec["bytes"]) or hashlib.sha256(payload).hexdigest() != spec["sha256"]:
                fail(f"{name}: size/sha256 differ from manifest.json")
            shard_no = int(name[len("part_"):-len(".csv")])
            if shard_no != pos:
                fail(f"{name}: shard number {shard_no} != position {pos}")
            values, rows, missing, negative, overflow = parse_shard(name, payload, spec, window_ms, shard_no)
            del payload
            if len(values) == 0:
                fail(f"{name}: no rows with a deletion time")
            vmin, vmax = min(values), max(values)
            distinct = len(set(values))
            if distinct < 2:
                fail(f"{name}: constant sample")
            whole_seconds = sum(1 for v in values if v % 1000 == 0)
            if sys.byteorder != "little":
                values.byteswap()
            blob = values.tobytes()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name[:-4]}.u32"
            with open(os.path.join(data_root, rel), "wb") as w:
                w.write(blob)
            totals["rows"] += rows
            totals["missing_deletion"] += missing
            totals["negative"] += negative
            totals["overflow"] += overflow
            totals["emitted"] += len(values)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(blob),
                "value_count": len(values),
                "source_member": name,
                "creation_window_ms": [shard_no * window_ms, (shard_no + 1) * window_ms],
                "first_invocation_id": int(spec["first_invocation_id"]),
                "last_invocation_id": int(spec["last_invocation_id"]),
                "source_rows": rows,
                "missing_deletion_rows": missing,
                "negative_rows_dropped": negative,
                "overflow_rows_dropped": overflow,
                "min": vmin,
                "max": vmax,
                "distinct_values": distinct,
                "whole_second_values": whole_seconds,
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
            if (pos + 1) % 48 == 0:
                print(f"shard {pos + 1}/{len(order)} emitted_total={totals['emitted']}", flush=True)

    if not seen_readme or manifest is None:
        fail("archive lacks README.md or manifest.json")
    if len(index_rows) != args.expect_shards:
        fail(f"emitted {len(index_rows)} shards, expected {args.expect_shards}")
    if totals["rows"] != args.expect_rows:
        fail(f"read {totals['rows']} rows, expected {args.expect_rows}")
    if totals["missing_deletion"] != args.expect_missing:
        fail(f"{totals['missing_deletion']} blank deleted_time, expected {args.expect_missing}")
    with_deletion = totals["rows"] - totals["missing_deletion"]
    dropped = totals["negative"] + totals["overflow"]
    if dropped > args.max_drop_fraction * with_deletion:
        fail(f"too many negative/overflow rows: {dropped} of {with_deletion}")
    counts = sorted(r["value_count"] for r in index_rows)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if median < 1000:
        fail(f"median sample {median} values < 1000")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    if total_bytes > 1_000_000_000:
        fail(f"primary bytes {total_bytes} exceed 1e9")

    with open(index_path, "w", encoding="utf-8") as w:
        for r in index_rows:
            w.write(json.dumps(r, sort_keys=True) + "\n")
    summary = dict(totals)
    summary.update({
        "samples": n,
        "total_size_bytes": total_bytes,
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "whole_second_values": sum(r["whole_second_values"] for r in index_rows),
    })
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as w:
        json.dump(summary, w, indent=2, sort_keys=True)
        w.write("\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
