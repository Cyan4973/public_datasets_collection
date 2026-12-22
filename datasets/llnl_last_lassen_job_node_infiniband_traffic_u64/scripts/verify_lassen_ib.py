#!/usr/bin/env python3
"""Independently re-derive the Lassen ib_tx / ib_rx monthly uint64 samples
and check bytes, index fields, missing-value accounting, month retention,
degeneracy and manifest totals.

Different decoder from build_lassen_ib.py: allocation history via
csv.DictReader looked up by header *name*; node history via raw line
splitting (the table has no quoted fields); values packed with struct '<Q'.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
from collections import Counter, defaultdict

DATASET_ID = "llnl_last_lassen_job_node_infiniband_traffic_u64"
SERIES_COLUMNS = {"ib_tx_u64": "ib_tx", "ib_rx_u64": "ib_rx"}
STUB_FRACTION = 0.05
DEGENERATE_VALUES = {0, 720}
DEGENERATE_FRACTION = 0.5
MIN_VALUES = 1000
MAX_FILL_FRACTION = 0.8


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def begin_month(text: str):
    # 'YYYY-MM-DD HH:MM:SS[.ffffff]'
    if len(text) < 19 or text[4] != "-" or text[7] != "-" or text[10] != " " \
            or text[13] != ":" or text[16] != ":":
        return None
    date, _, clock = text.partition(" ")
    y, mo, d = date.split("-")
    if not (y.isdigit() and mo.isdigit() and d.isdigit() and len(y) == 4 and len(mo) == 2 and len(d) == 2):
        return None
    hms, _, frac = clock.partition(".")
    if len(hms) != 8 or not hms.replace(":", "").isdigit():
        return None
    if frac and not (frac.isdigit() and len(frac) <= 6):
        return None
    if "." in clock and not frac:
        return None
    return f"{y}-{mo}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--node-csv", required=True)
    ap.add_argument("--alloc-csv", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root

    # 1. allocation_id -> begin month.
    amap: dict[int, str] = {}
    a_missing = 0
    with open(args.alloc_csv, "r", encoding="utf-8", newline="") as fh:
        for rec in csv.DictReader(fh):
            if None in rec or None in rec.values():
                continue  # wrong field count (build counts these as malformed)
            try:
                aid = int(rec["allocation_id"])
            except ValueError:
                continue
            m = begin_month(rec["begin_time"])
            if m is None:
                a_missing += 1
                continue
            amap.setdefault(aid, m)
    print(f"verify allocations_with_month={len(amap)} begin_time_missing_or_invalid={a_missing}")

    # 2. node history by raw line splitting.
    packed = {s: defaultdict(bytearray) for s in SERIES_COLUMNS}
    skipped = {s: defaultdict(Counter) for s in SERIES_COLUMNS}
    month_rows: Counter = Counter()
    month_allocs = defaultdict(set)
    no_month = 0
    pack = struct.Struct("<Q").pack
    with open(args.node_csv, "r", encoding="utf-8", newline="") as fh:
        header = fh.readline().rstrip("\r\n").split(",")
        cols = {s: header.index(c) for s, c in SERIES_COLUMNS.items()}
        n_fields = len(header)
        for line in fh:
            parts = line.rstrip("\r\n").split(",")
            if len(parts) != n_fields:
                continue
            m = amap.get(int(parts[0]))
            if m is None:
                no_month += 1
                continue
            month_rows[m] += 1
            month_allocs[m].add(parts[0])
            for s, c in cols.items():
                t = parts[c]
                if t in ("", "NA"):
                    skipped[s][m]["missing"] += 1
                elif t.startswith("-"):
                    if int(t) >= 0:
                        fail(f"odd counter text {t!r}")
                    skipped[s][m]["negative_start_reading"] += 1
                elif int(t) >= 4611686018427387904:  # 2**62: int64 overflow artifacts
                    skipped[s][m]["int64_overflow_artifact"] += 1
                else:
                    packed[s][m] += pack(int(t))
    print(f"verify node rows without begin month={no_month}")

    # 3. Month retention.
    months = sorted(month_rows)
    med = statistics.median(month_rows[m] for m in months)
    kept = []
    for m in months:
        tx = packed["ib_tx_u64"][m]
        n = len(tx) // 8
        deg = sum(1 for (v,) in struct.iter_unpack("<Q", tx) if v in DEGENERATE_VALUES)
        if month_rows[m] < STUB_FRACTION * med:
            continue
        if n == 0 or deg / n > DEGENERATE_FRACTION:
            continue
        kept.append(m)

    stats_path = os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")
    with open(stats_path, encoding="utf-8") as fh:
        stats = json.load(fh)
    if stats["kept_months"] != kept:
        fail(f"kept months differ: build {stats['kept_months']} verify {kept}")
    if stats["node_history"].get("no_allocation_begin_month", 0) != no_month:
        fail("no_allocation_begin_month count differs")
    if stats["allocation_history"].get("begin_time_missing_or_invalid", 0) != a_missing:
        fail("begin_time_missing_or_invalid count differs")

    # 4. Index and bytes.
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_key = {(r["series_id"], r["begin_month"]): r for r in rows}
    if len(by_key) != len(rows) or len(rows) != len(kept) * len(SERIES_COLUMNS):
        fail(f"index has {len(rows)} rows, expected {len(kept) * len(SERIES_COLUMNS)}")

    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    mseries = {s["id"]: s for s in manifest["series"]}

    expected_files = set()
    total_primary = 0
    for s in SERIES_COLUMNS:
        n_bytes = 0
        sizes = []
        sample_hashes = []
        for m in kept:
            r = by_key.get((s, m))
            if r is None:
                fail(f"index lacks {s} {m}")
            payload = bytes(packed[s][m])
            rel = f"samples/{DATASET_ID}/{s}/{m}.u64"
            expected_files.add(rel)
            if r["sample_path"] != rel:
                fail(f"{s} {m}: sample_path {r['sample_path']}")
            with open(os.path.join(root, rel), "rb") as fh:
                disk = fh.read()
            if disk != payload:
                fail(f"{s} {m}: sample bytes differ from re-derivation")
            vals = [v for (v,) in struct.iter_unpack("<Q", payload)]
            n = len(vals)
            if n < MIN_VALUES:
                fail(f"{s} {m}: {n} values < {MIN_VALUES}")
            counts = Counter(vals)
            mode_v, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            if len(counts) < 2:
                fail(f"{s} {m}: constant sample")
            if mode_n / n >= MAX_FILL_FRACTION:
                fail(f"{s} {m}: degenerate, value {mode_v} fills {mode_n / n:.3f}")
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(payload), "value_count": n,
                "source_node_rows_in_month": month_rows[m],
                "allocations_in_month": len(month_allocs[m]),
                "skipped": dict(sorted(skipped[s][m].items())),
                "min": min(vals), "max": max(vals), "distinct": len(counts),
                "mode_fraction": round(mode_n / n, 6),
                "zero_fraction": round(counts.get(0, 0) / n, 6),
                "values_above_u32": sum(1 for v in vals if v >= 1 << 32),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail(f"{s} {m}: index {k}={r.get(k)!r} expected {v!r}")
            if counts[r["mode_value"]] != mode_n:
                fail(f"{s} {m}: mode_value {r['mode_value']} not a mode")
            if r["sha256"] in sample_hashes:
                fail(f"{s} {m}: duplicate sample payload")
            sample_hashes.append(r["sha256"])
            n_bytes += len(payload)
            sizes.append(n)
        ms = mseries.get(s)
        if ms is None:
            fail(f"manifest lacks series {s}")
        if ms["sample_count"] != len(kept) or ms["total_size_bytes"] != n_bytes:
            fail(f"manifest {s}: sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                 f"!= realized {len(kept)}/{n_bytes}")
        if statistics.median(sizes) < MIN_VALUES:
            fail(f"{s}: median sample size {statistics.median(sizes)} < {MIN_VALUES}")
        total_primary += n_bytes
        print(f"verify series={s} samples={len(kept)} bytes={n_bytes} median_values={statistics.median(sizes)} "
              f"skipped={dict(sum((skipped[s][m] for m in kept), Counter()))}")

    if total_primary > 1_000_000_000:
        fail(f"primary bytes {total_primary} > 1e9")
    if stats["primary_bytes"] != total_primary:
        fail("ingest_stats primary_bytes differs")

    # 5. No stray files.
    sdir = os.path.join(root, "samples", DATASET_ID)
    found = set()
    for dirpath, _, files in os.walk(sdir):
        for f in files:
            found.add(os.path.relpath(os.path.join(dirpath, f), root))
    if found != expected_files:
        fail(f"stray or missing sample files: {sorted(found ^ expected_files)[:10]}")

    # 6. Sibling sanity: ib_tx and ib_rx must not be byte-identical.
    for m in kept:
        if packed["ib_tx_u64"][m] == packed["ib_rx_u64"][m]:
            fail(f"{m}: ib_tx and ib_rx samples identical")
    print(f"verify ok months={len(kept)} first={kept[0]} last={kept[-1]} primary_bytes={total_primary}")


if __name__ == "__main__":
    main()
