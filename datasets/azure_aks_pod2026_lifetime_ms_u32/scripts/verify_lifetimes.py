#!/usr/bin/env python3
"""Independently re-derive and check the pod-lifetime samples.

Uses a separate decode path from build: raw zlib streaming of the gzip
archive, a hand-written ustar header parser (no tarfile), byte-level line
and comma splitting (no csv module) and struct packing (no array). Every
sample file must match the re-derived bytes exactly; the index statistics,
missing-value accounting, manifest totals and directory contents are
re-checked. Pure standard library.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "azure_aks_pod2026_lifetime_ms_u32"
SERIES_ID = "pod_lifetime_ms_u32"
HEADER = (b"invocation_id,customer_id,container_group_id,created_time,deleted_time,"
          b"requested_cpu,requested_memory_mib,limit_cpu,limit_memory_mib,"
          b"num_containers,has_all_cpu_limits,has_all_mem_limits")
MAX_DROP_FRACTION = 1e-4


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def tar_members(path: str):
    """Yield (name, payload) from a gzip-compressed ustar stream."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    buf = bytearray()
    with open(path, "rb") as fh:
        def fill(n: int) -> bool:
            while len(buf) < n:
                chunk = fh.read(1 << 22)
                if not chunk:
                    tail = dec.flush()
                    if tail:
                        buf.extend(tail)
                        continue
                    return False
                buf.extend(dec.decompress(chunk))
            return True

        while True:
            if not fill(512):
                fail("truncated tar stream (no end-of-archive block)")
            header = bytes(buf[:512])
            del buf[:512]
            if header == b"\0" * 512:
                return
            stored = int(header[148:156].rstrip(b"\0 ").strip() or b"0", 8)
            check = sum(header[:148]) + 8 * 32 + sum(header[156:])
            if stored != check:
                fail("tar header checksum mismatch")
            name = header[:100].rstrip(b"\0").decode("utf-8")
            prefix = header[345:500].rstrip(b"\0").decode("utf-8")
            if prefix:
                name = prefix + "/" + name
            size = int(header[124:136].rstrip(b"\0 ").strip() or b"0", 8)
            typeflag = header[156:157]
            padded = (size + 511) // 512 * 512
            if not fill(padded):
                fail(f"truncated member {name}")
            payload = bytes(buf[:size])
            del buf[:padded]
            if typeflag in (b"x", b"g"):
                fail(f"unexpected pax header member before {name}")
            if typeflag not in (b"0", b"\0"):
                fail(f"unexpected tar member type {typeflag!r} for {name}")
            yield name, payload


def derive(name: str, payload: bytes, spec: dict, window_ms: int, shard_no: int):
    lines = payload.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    if lines[0].rstrip(b"\r") != HEADER:
        fail(f"{name}: header mismatch")
    lo, hi = shard_no * window_ms, (shard_no + 1) * window_ms
    first_id = int(spec["first_invocation_id"])
    values = []
    missing = negative = overflow = 0
    prev = lo
    for i, line in enumerate(lines[1:]):
        parts = line.rstrip(b"\r").split(b",")
        if len(parts) != 12:
            fail(f"{name}: line {i + 2} has {len(parts)} fields")
        if int(parts[0]) != first_id + i:
            fail(f"{name}: invocation_id discontinuity at line {i + 2}")
        c = int(parts[3])
        if c < prev or not lo <= c < hi:
            fail(f"{name}: created_time order/window violation at line {i + 2}")
        prev = c
        d = parts[4]
        if not d:
            missing += 1
            continue
        v = int(d) - c
        if v < 0:
            negative += 1
        elif v > 0xFFFFFFFF:
            overflow += 1
        else:
            values.append(v)
    rows = len(lines) - 1
    if rows != int(spec["rows"]) or first_id + rows - 1 != int(spec["last_invocation_id"]):
        fail(f"{name}: row count / invocation range differs from manifest.json")
    return values, rows, missing, negative, overflow


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--expect-shards", type=int, required=True)
    ap.add_argument("--expect-rows", type=int, required=True)
    ap.add_argument("--expect-missing", type=int, required=True)
    ap.add_argument("--max-drop-fraction", type=float, default=MAX_DROP_FRACTION)
    args = ap.parse_args()
    data_root = os.path.abspath(args.data_root)

    with open(args.manifest, "rb") as fh:
        recipe = tomllib.load(fh)
    series = [s for s in recipe["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series pod_lifetime_ms_u32")
    mseries = series[0]

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_member = {}
    for row in index:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if row.get(key) != want:
                fail(f"index row {row.get('sample_path')}: {key}={row.get(key)!r}")
        by_member[row["source_member"]] = row
    if len(by_member) != len(index):
        fail("duplicate source_member in index")

    samples_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(samples_dir))
    expected_files = {os.path.basename(r["sample_path"]) for r in index}
    if on_disk != expected_files:
        fail(f"stray or missing sample files: extra={sorted(on_disk - expected_files)[:5]} missing={sorted(expected_files - on_disk)[:5]}")
    if set(os.listdir(os.path.join(data_root, "samples", DATASET_ID))) != {SERIES_ID}:
        fail("unexpected series directories under samples/")

    manifest = None
    order: list[str] = []
    files = {}
    window_ms = 0
    tot_rows = tot_missing = tot_neg = tot_over = tot_vals = 0
    checked = 0
    for name, payload in tar_members(args.archive):
        if name == "README.md":
            continue
        if name == "manifest.json":
            manifest = json.loads(payload)
            window_ms = int(manifest["window_duration_ms"])
            for spec in manifest["files"]:
                files[spec["name"]] = spec
                order.append(spec["name"])
            continue
        if manifest is None or checked >= len(order) or order[checked] != name:
            fail(f"unexpected member order at {name}")
        spec = files[name]
        if len(payload) != int(spec["bytes"]) or hashlib.sha256(payload).hexdigest() != spec["sha256"]:
            fail(f"{name}: member sha256 mismatch")
        values, rows, missing, neg, over = derive(name, payload, spec, window_ms, checked)
        del payload
        row = by_member.get(name)
        if row is None:
            fail(f"{name}: no index row")
        blob = struct.pack(f"<{len(values)}I", *values)
        with open(os.path.join(data_root, row["sample_path"]), "rb") as fh:
            disk = fh.read()
        if disk != blob:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        if (row["value_count"], row["sample_size_bytes"], row["source_rows"], row["missing_deletion_rows"],
                row["negative_rows_dropped"], row["overflow_rows_dropped"]) != (
                len(values), len(blob), rows, missing, neg, over):
            fail(f"{name}: index counters disagree")
        if row["min"] != min(values) or row["max"] != max(values) or row["distinct_values"] != len(set(values)):
            fail(f"{name}: index min/max/distinct disagree")
        if row["sha256"] != hashlib.sha256(blob).hexdigest():
            fail(f"{name}: index sha256 disagrees")
        if row["distinct_values"] < 2 or row["max"] == row["min"]:
            fail(f"{name}: degenerate sample")
        tot_rows += rows
        tot_missing += missing
        tot_neg += neg
        tot_over += over
        tot_vals += len(values)
        checked += 1
        if checked % 96 == 0:
            print(f"verified {checked}/{len(order)}", flush=True)

    if checked != args.expect_shards or len(index) != args.expect_shards:
        fail(f"verified {checked} shards, index has {len(index)}, expected {args.expect_shards}")
    if tot_rows != args.expect_rows or tot_missing != args.expect_missing:
        fail(f"row accounting: rows={tot_rows} missing={tot_missing}")
    if tot_neg + tot_over > args.max_drop_fraction * (tot_rows - tot_missing):
        fail("too many negative/overflow rows")
    if tot_rows != tot_vals + tot_missing + tot_neg + tot_over:
        fail("row accounting does not close")
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    if mseries["sample_count"] != len(index) or mseries["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {mseries['sample_count']}/{mseries['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in index)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if median < 1000 or total_bytes > 1_000_000_000:
        fail(f"floor/cap violated: median={median} bytes={total_bytes}")
    print(json.dumps({"verified_samples": checked, "values": tot_vals, "bytes": total_bytes,
                      "rows": tot_rows, "missing_deletion": tot_missing, "negative": tot_neg,
                      "overflow": tot_over, "median_values": median}, sort_keys=True))
    print("verify=ok")


if __name__ == "__main__":
    sys.exit(main())
