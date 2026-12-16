#!/usr/bin/env python3
"""Independently re-derive every region-day BlobBytes sample and check it.

Independent of the builder: raw bz2.BZ2Decompressor fed in 1 MiB chunks,
byte-level line and field splitting (fields taken from the left for
Timestamp/AnonRegion and from the right for BlobBytes/Read/Write, so an
unquoted comma inside BlobType cannot shift them; lines containing a double
quote fall back to csv), each group re-ordered by sorting (ms-within-day,
file-sequence index) tuples, modal share recomputed from a plain dict and
compared with the >= 99% skip rule, distinct-value count recomputed from the
same dict and compared with the < 16 low-alphabet skip rule, struct packing, then byte equality with
every sample file. Also checks the missing-value policy counters, index
statistics, the skipped small, degenerate and low-alphabet group lists, stray files,
manifest totals and degenerate output.
"""
from __future__ import annotations

import argparse
import bz2
import csv
import hashlib
import json
import struct
import sys
import tomllib
from array import array
from datetime import date, timedelta
from pathlib import Path

HEADER = (b"Timestamp,AnonRegion,AnonUserId,AnonAppName,AnonFunctionInvocationId,"
          b"AnonBlobName,BlobType,AnonBlobETag,BlobBytes,Read,Write")
DAY_MS = 86_400_000
SERIES_ID = "blob_bytes_u32"
FLAGS = {b"True": 1, b"False": 0}
REGION_OK = set(b"0123456789abcdefghijklmnopqrstuvwxyz")


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    raise SystemExit(1)


def iter_lines(path: str):
    dec = bz2.BZ2Decompressor()
    tail = b""
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            if dec.eof:
                fail("data after end of the bzip2 stream (not single-stream)")
            data = tail + dec.decompress(chunk)
            parts = data.split(b"\n")
            tail = parts.pop()
            yield from parts
    if not dec.eof:
        fail("truncated bzip2 stream")
    if dec.unused_data:
        fail("trailing bytes after the bzip2 stream")
    if tail.strip(b"\r"):
        yield tail


def classify_value(tok: bytes):
    if not tok:
        return "blank_blob_bytes"
    whole, dot, frac = tok.partition(b".")
    if whole.isdigit() and (not dot or (frac and frac.strip(b"0") == b"")):
        return int(whole)
    try:
        f = float(tok)
    except ValueError:
        return "non_numeric_blob_bytes"
    if f != f or f in (float("inf"), float("-inf")):
        return "non_finite_blob_bytes"
    if f < 0:
        return "negative_blob_bytes"
    if f != int(f):
        return "non_integral_blob_bytes"
    return int(f)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--first-day", type=int, required=True)
    ap.add_argument("--days", type=int, required=True)
    ap.add_argument("--min-accesses", type=int, required=True)
    ap.add_argument("--max-dropped-fraction", type=float, required=True)
    ap.add_argument("--max-over-u32", type=int, required=True)
    ap.add_argument("--max-mode-share-percent", type=int, required=True)
    ap.add_argument("--min-distinct-values", type=int, required=True)
    ap.add_argument("--skip-manifest-totals", action="store_true")
    args = ap.parse_args()

    root = Path(args.data_root)
    samples_dir = root / "samples" / args.dataset_id / SERIES_ID
    index_path = root / "index" / args.dataset_id / "samples.jsonl"
    stats_path = root / "filtered" / args.dataset_id / "ingest_stats.json"
    day_lo, day_hi = args.first_day, args.first_day + args.days

    val_by: dict[tuple[bytes, int], array] = {}
    ms_by: dict[tuple[bytes, int], array] = {}
    dropped: dict[str, int] = {}
    rows = 0
    lines = iter_lines(args.source)
    first = next(lines, None)
    if first is None or first.rstrip(b"\r") != HEADER:
        fail(f"bad header {first[:200] if first else first!r}")
    for line in lines:
        line = line.rstrip(b"\r")
        rows += 1
        if b'"' in line:
            fields = [f.encode() for f in next(csv.reader([line.decode("utf-8")]))]
        else:
            fields = line.split(b",")
        if len(fields) < 11 or fields[-2] not in FLAGS or fields[-1] not in FLAGS:
            reason = "malformed_field_count" if len(fields) != 11 else "malformed_read_write_flag"
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        ts_tok, region, tok = fields[0], fields[1], fields[-3]
        if not ts_tok.isdigit():
            dropped["malformed_timestamp"] = dropped.get("malformed_timestamp", 0) + 1
            continue
        if not region or len(region) > 16 or not set(region) <= REGION_OK:
            dropped["malformed_region"] = dropped.get("malformed_region", 0) + 1
            continue
        ts = int(ts_tok)
        day = ts // DAY_MS
        if not day_lo <= day < day_hi:
            dropped["timestamp_outside_window"] = dropped.get("timestamp_outside_window", 0) + 1
            continue
        value = classify_value(tok)
        if isinstance(value, str):
            dropped[value] = dropped.get(value, 0) + 1
            continue
        if value > 0xFFFFFFFF:
            dropped["blob_bytes_ge_2^32"] = dropped.get("blob_bytes_ge_2^32", 0) + 1
            continue
        key = (region, day)
        if key not in val_by:
            val_by[key] = array("L")
            ms_by[key] = array("I")
        val_by[key].append(value)
        ms_by[key].append(ts % DAY_MS)
    kept = sum(len(v) for v in val_by.values())
    print(f"re-derived rows={rows:,} kept={kept:,} dropped={dropped} groups={len(val_by)}")
    if dropped.get("blob_bytes_ge_2^32", 0) > args.max_over_u32:
        fail("too many BlobBytes >= 2^32")
    if sum(dropped.values()) > args.max_dropped_fraction * rows:
        fail("too many dropped rows")

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats["counters"]["rows_read"] != rows or stats["counters"]["rows_kept"] != kept:
        fail(f"stats row accounting differs: {stats['counters']} vs rows={rows} kept={kept}")
    if stats["dropped"] != dropped:
        fail(f"stats drop counters differ: {stats['dropped']} vs {dropped}")

    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected_names = set()
    total_values = total_bytes = constant = 0
    all_distinct: set[int] = set()
    over_65535 = 0
    skipped_rows = 0
    degenerate_expected = []
    low_alphabet_expected = []
    for key in sorted(val_by):
        region, day = key
        vals = val_by[key]
        n = len(vals)
        if n < args.min_accesses:
            skipped_rows += n
            continue
        d = (date(1970, 1, 1) + timedelta(days=day)).strftime("%Y%m%d")
        tally: dict[int, int] = {}
        for v in vals:
            tally[v] = tally.get(v, 0) + 1
        best_value, best_count = min(tally.items(), key=lambda kv: (-kv[1], kv[0]))
        share = best_count / n
        if best_count * 100 >= args.max_mode_share_percent * n:
            degenerate_expected.append({"region": region.decode(), "utc_date": d, "accesses": n,
                                        "mode_value": best_value, "mode_count": best_count,
                                        "mode_share": round(share, 6)})
            val_by[key] = ms_by[key] = array("I")
            continue
        if share >= args.max_mode_share_percent / 100:
            fail(f"emitted group {region!r} {d} has mode share {share}")
        if len(tally) < args.min_distinct_values:
            low_alphabet_expected.append({"region": region.decode(), "utc_date": d, "accesses": n,
                                          "distinct_values": len(tally),
                                          "mode_value": best_value, "mode_count": best_count,
                                          "mode_share": round(share, 6)})
            val_by[key] = ms_by[key] = array("I")
            continue
        # Chronological order: sort by (ms within day, file sequence index).
        vals = [v for _, _, v in sorted(zip(ms_by[key], range(n), vals))]
        name = f"{region.decode()}_{d}.u32"
        expected_names.add(name)
        payload = struct.pack(f"<{n}I", *vals)
        rel = f"samples/{args.dataset_id}/{SERIES_ID}/{name}"
        path = root / rel
        if not path.is_file():
            fail(f"missing sample {rel}")
        if path.read_bytes() != payload:
            fail(f"sample bytes differ from re-derivation: {rel}")
        row = by_path.get(rel)
        if row is None:
            fail(f"index lacks {rel}")
        ordered = list(vals)
        distinct = len(set(ordered))
        checks = {
            "dataset_id": args.dataset_id, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": 4 * n, "value_count": n, "region": region.decode(), "utc_date": d,
            "min": min(ordered), "max": max(ordered), "distinct_values": distinct,
            "zero_values": ordered.count(0), "values_over_65535": sum(1 for v in ordered if v > 65535),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "mode_value": best_value, "mode_count": best_count, "mode_share": round(share, 6),
        }
        for field, want in checks.items():
            if row.get(field) != want:
                fail(f"index {rel} field {field}: {row.get(field)!r} != {want!r}")
        if row["read_accesses"] + row["write_accesses"] > n:
            fail(f"index {rel}: read+write accesses exceed value count")
        total_values += n
        total_bytes += 4 * n
        constant += distinct == 1
        over_65535 += checks["values_over_65535"]
        if len(all_distinct) < 1_000_000:
            all_distinct.update(ordered)
        val_by[key] = ms_by[key] = array("I")  # release memory

    actual = {p.name for p in samples_dir.iterdir()} if samples_dir.is_dir() else set()
    if actual != expected_names:
        fail(f"sample files differ from expectation: stray={sorted(actual - expected_names)[:5]} "
             f"missing={sorted(expected_names - actual)[:5]}")
    if set(by_path) != {f"samples/{args.dataset_id}/{SERIES_ID}/{n}" for n in expected_names}:
        fail("index rows do not match the expected sample set")
    if stats["skipped_small_group_rows"] != skipped_rows:
        fail("skipped small-group row count differs")
    if stats.get("skipped_degenerate_groups") != degenerate_expected:
        fail(f"skipped degenerate group list differs: {stats.get('skipped_degenerate_groups')} "
             f"vs {degenerate_expected}")
    degenerate_rows = sum(g["accesses"] for g in degenerate_expected)
    if stats.get("skipped_degenerate_group_rows") != degenerate_rows:
        fail("skipped degenerate-group row count differs")
    if stats.get("skipped_low_alphabet_groups") != low_alphabet_expected:
        fail(f"skipped low-alphabet group list differs: {stats.get('skipped_low_alphabet_groups')} "
             f"vs {low_alphabet_expected}")
    low_alphabet_rows = sum(g["accesses"] for g in low_alphabet_expected)
    if stats.get("skipped_low_alphabet_group_rows") != low_alphabet_rows:
        fail("skipped low-alphabet-group row count differs")
    for row in index:
        if row["distinct_values"] < args.min_distinct_values:
            fail(f"index {row['sample_path']}: distinct_values {row['distinct_values']} below floor")
        if row["mode_count"] * 100 >= args.max_mode_share_percent * row["value_count"]:
            fail(f"index {row['sample_path']}: mode share {row['mode_share']} >= threshold")
    if stats["emitted_values"] != total_values or stats["emitted_bytes"] != total_bytes:
        fail("stats emitted totals differ")

    counts = sorted(r["value_count"] for r in index)
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    if total_values < 10_000 or median < 1_000:
        fail(f"below floor: values={total_values} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1e9 bytes")
    if constant == len(index):
        fail("every sample is constant")
    if len(all_distinct) < 100:
        fail(f"degenerate series: only {len(all_distinct)} distinct values")
    if over_65535 == 0:
        fail("no value above 65535: the uint32 width would be hollow")

    if not args.skip_manifest_totals:
        manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest must declare exactly one blob_bytes_u32 series")
        if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                 f"!= realized {len(index)}/{total_bytes}")

    print(f"verify ok: samples={len(index)} values={total_values:,} bytes={total_bytes:,} median={median} "
          f"constant_samples={constant} values_over_65535={over_65535:,} skipped_small_group_rows={skipped_rows:,} "
          f"degenerate_groups={len(degenerate_expected)} degenerate_rows={degenerate_rows:,} "
          f"low_alphabet_groups={len(low_alphabet_expected)} low_alphabet_rows={low_alphabet_rows:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
