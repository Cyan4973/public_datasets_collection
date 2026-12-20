#!/usr/bin/env python3
"""Independent verification of usgs_nwis_annual_peak_streamflow_cfs_f32.

Re-derives every sample from the downloaded state RDB files with a separate
parser (csv module + Decimal), using the same missing-value policy as build:
keep agency_cd == USGS rows, skip blank peak_va, fail on any other
non-numeric value. Compares bytes, index fields, stored-f32 min/max, manifest
totals and acceptance floors, and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "usgs_nwis_annual_peak_streamflow_cfs_f32"
SERIES_ID = "peak_va_cfs_f32"
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def rederive(raw: bytes) -> tuple[list[float], int, int, int]:
    text = raw.decode("utf-8", errors="strict") if raw.isascii() else raw.decode("latin-1")
    if "<html" in text[:4096].lower():
        fail("RDB file is HTML")
    body = "".join(line for line in io.StringIO(text, newline=None) if line.strip() and not line.startswith("#"))
    reader = csv.reader(io.StringIO(body), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = [h.strip() for h in next(reader)]
    width_row = next(reader)
    if len(width_row) != len(header):
        fail("width row length mismatch")
    col_agency, col_site, col_va = header.index("agency_cd"), header.index("site_no"), header.index("peak_va")
    values: list[float] = []
    blank = non_usgs = rows = 0
    sites: set[str] = set()
    for record in reader:
        rows += 1
        if len(record) != len(header):
            fail(f"ragged row {record}")
        if record[col_agency].strip() != "USGS":
            non_usgs += 1
            continue
        token = record[col_va].strip()
        if not token:
            blank += 1
            continue
        try:
            number = Decimal(token)
        except InvalidOperation:
            fail(f"non-numeric peak_va {token!r}")
        if not number.is_finite() or number < 0 or token.startswith(("+", "-")) or "e" in token.lower():
            fail(f"unexpected peak_va token {token!r}")
        values.append(struct.unpack("<f", struct.pack("<f", float(number)))[0])
        sites.add(record[col_site].strip())
    return values, blank, non_usgs, len(sites)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--states", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    download_dir = data_dir / "downloads" / DATASET_ID
    states = [line.split("\t")[0] for line in Path(args.states).read_text(encoding="utf-8").splitlines()[1:] if line]
    if len(states) != 52:
        fail("expected 52 jurisdictions in states.tsv")
    inventory = {e["state_cd"]: e for e in json.loads((download_dir / "download_inventory.json").read_text())["states"]}
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("state_cd") for r in rows] != states:
        fail("index rows do not follow states.tsv order one-to-one")
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{s}.bin" for s in states):
        fail(f"unexpected sample files: {on_disk}")
    total_values = total_bytes = 0
    counts = []
    for row, code in zip(rows, states):
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"{code}: index lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "float_format": "ieee754",
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{code}.bin"}
        for key, value in expect.items():
            if row[key] != value:
                fail(f"{code}: index {key}={row[key]!r}, expected {value!r}")
        raw = (download_dir / f"{code}.rdb").read_bytes()
        if hashlib.sha256(raw).hexdigest() != inventory[code]["sha256"] or row["source_sha256"] != inventory[code]["sha256"]:
            fail(f"{code}: source sha256 mismatch with inventory")
        values, blank, non_usgs, sites = rederive(raw)
        payload = struct.pack(f"<{len(values)}f", *values)
        sample = (data_dir / row["sample_path"]).read_bytes()
        if sample != payload:
            fail(f"{code}: sample bytes differ from independent re-derivation")
        if len(sample) != row["sample_size_bytes"] or len(values) != row["value_count"]:
            fail(f"{code}: size/count mismatch")
        if blank != row["blank_peak_va_skipped"] or non_usgs != row["non_usgs_rows_skipped"] or sites != row["usgs_sites_with_values"]:
            fail(f"{code}: missing-value accounting differs (blank {blank}, non-USGS {non_usgs}, sites {sites})")
        if hashlib.sha256(sample).hexdigest() != row["sha256"]:
            fail(f"{code}: sample sha256 mismatch")
        stored = struct.unpack(f"<{len(sample) // 4}f", sample)
        if not all(math.isfinite(v) and v >= 0 for v in stored):
            fail(f"{code}: non-finite or negative value")
        if min(stored) != row["min"] or max(stored) != row["max"]:
            fail(f"{code}: min/max differ from stored float32 values")
        distinct = len(set(stored))
        if distinct < 20 or max(stored) <= min(stored):
            fail(f"{code}: degenerate sample ({distinct} distinct values)")
        if sites < 2:
            fail(f"{code}: fewer than two gages")
        counts.append(len(values))
        total_values += len(values)
        total_bytes += len(sample)
        print(f"{code}: ok values={len(values)} distinct={distinct} blank={blank} non_usgs={non_usgs} sites={sites}")
    median = statistics.median(counts)
    if total_values < 10_000 and total_bytes < 100_000:
        fail("below aggregate floor")
    if median < 1000:
        fail(f"median sample {median} values is below 1,000")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one peak_va_cfs_f32 series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes ({series[0]['sample_count']}/{series[0]['total_size_bytes']}) "
             f"!= realized ({len(rows)}/{total_bytes})")
    print(f"verify summary samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
          f"min_sample={min(counts)} max_sample={max(counts)}")


if __name__ == "__main__":
    main()
