#!/usr/bin/env python3
"""Independently re-derive and check Boreas Aeva reflectivity float32 samples.

This verifier does not import the build code. For every pinned frame it
re-checks the source file's size and MD5 (sources.tsv); decodes every 40-byte
point with struct.iter_unpack('<8f8x'); re-applies the same policy as the
build (all eight float32 fields finite, |x|,|y|,|z| <= 1000 m,
|radial_velocity| <= 300 m/s, 0 <= time <= 1e9, reflectivity >= 0;
violations are fatal, never clamped or dropped); rebuilds the expected sample
from field 6 in point order and compares it byte-for-byte with the sample
file. It rejects constant or degenerate samples (fewer than 100 distinct
values, or one value covering more than half the points), checks index fields
(min/max recomputed from the stored float32 values), SHA-256, the sample
directory inventory, the 29-sequence x 6-frame scope, the license copy, and
the manifest's sample_count and total_size_bytes.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "boreas_aeva_fmcw_lidar_reflectivity_f32"
SERIES_ID = "boreas_aeva_frame_reflectivity_f32"
SEQUENCES = 29
PER_SEQUENCE = 6
MAX_MODE_FRACTION = 0.50
MIN_DISTINCT = 100
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}
ERA = re.compile(r"^boreas-2024-12-\d{2}-\d{2}-\d{2}$")
REC = struct.Struct("<8f8x")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = {e["id"]: e for e in manifest.get("series", [])}
    if set(series) != {SERIES_ID}:
        fail(f"manifest series {sorted(series)} != [{SERIES_ID}]")
    decl = series[SERIES_ID]
    if (decl.get("role"), decl.get("numeric_kind"), decl.get("bit_width"), decl.get("endianness")) != (
            "primary", "float", 32, "little"):
        fail("manifest series must be primary little-endian float32")

    lic = (download_dir / "meta" / "DATA_LICENSE.md").read_text(encoding="utf-8")
    if "Creative Commons Attribution 4.0 International Public License" not in lic:
        fail("downloaded DATA_LICENSE.md does not state CC BY 4.0")

    with args.sources.open(encoding="utf-8", newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    per_seq = collections.Counter(r["sequence"] for r in sources)
    if len(per_seq) != SEQUENCES or set(per_seq.values()) != {PER_SEQUENCE}:
        fail(f"sources.tsv must pin {PER_SEQUENCE} frames for each of {SEQUENCES} sequences")
    for seq in per_seq:
        if not ERA.match(seq):
            fail(f"sequence {seq} outside the December 2024 drive sequences")
    if len({r["key"] for r in sources}) != len(sources):
        fail("duplicate key in sources.tsv")
    for r in sources:
        if r["key"] != f"{r['sequence']}/aeva/{r['timestamp_us']}.bin":
            fail(f"inconsistent key {r['key']}")

    index_rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {}
    for row in index_rows:
        missing = INDEX_KEYS - set(row)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if row["source_key"] in by_key:
            fail(f"duplicate index row for {row['source_key']}")
        by_key[row["source_key"]] = row
    if set(by_key) != {r["key"] for r in sources}:
        fail("index rows do not correspond one-to-one with pinned sources")

    expected_files = set()
    total_bytes = 0
    counts = []
    overall_max = 0.0
    for src in sources:
        key = src["key"]
        path = download_dir / src["sequence"] / f"{src['timestamp_us']}.bin"
        payload = path.read_bytes()
        if len(payload) != int(src["size_bytes"]) or len(payload) % 40 or not payload:
            fail(f"{key}: payload size {len(payload)}")
        if hashlib.md5(payload).hexdigest() != src["md5"]:
            fail(f"{key}: MD5 mismatch")
        refl = []
        for i, rec in enumerate(REC.iter_unpack(payload)):
            x, y, z, rv, _inten, _sq, rf, t = rec
            if not all(math.isfinite(v) for v in rec):
                fail(f"{key}: non-finite field at point {i}")
            if abs(x) > 1000.0 or abs(y) > 1000.0 or abs(z) > 1000.0:
                fail(f"{key}: point {i} coordinate out of bounds")
            if abs(rv) > 300.0:
                fail(f"{key}: point {i} radial velocity {rv} out of bounds")
            if not (0.0 <= t <= 1.0e9):
                fail(f"{key}: point {i} time {t} out of bounds")
            if rf < 0.0:
                fail(f"{key}: point {i} negative reflectivity {rf}")
            refl.append(rf)
        n = len(refl)
        if n != int(src["point_count"]) or n < 10_000:
            fail(f"{key}: point count {n} mismatch or below 10000")

        row = by_key[key]
        sample_path = data_root / row["sample_path"]
        if sample_path.parent != series_dir:
            fail(f"{key}: sample outside series directory")
        if sample_path.name != f"{src['sequence']}__{src['timestamp_us']}.f32":
            fail(f"{key}: unexpected sample name {sample_path.name}")
        expected_files.add(sample_path.name)
        actual = sample_path.read_bytes()
        if actual != struct.pack(f"<{n}f", *refl):
            fail(f"{key}: sample bytes differ from source reflectivity field")
        freq = collections.Counter(refl)
        if len(freq) < MIN_DISTINCT:
            fail(f"{key}: degenerate sample ({len(freq)} distinct values)")
        mode_frac = max(freq.values()) / n
        if mode_frac > MAX_MODE_FRACTION:
            fail(f"{key}: single value dominates ({mode_frac:.3f})")
        zf = freq.get(0.0, 0) / n
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": 4 * n, "value_count": n,
            "sha256": hashlib.sha256(actual).hexdigest(), "min": min(refl), "max": max(refl),
            "source_md5": src["md5"], "source_sha256": hashlib.sha256(payload).hexdigest(),
            "sequence": src["sequence"], "timestamp_us": src["timestamp_us"],
            "distinct_values": len(freq),
        }
        for field, want in checks.items():
            if row.get(field) != want:
                fail(f"{key}: index {field}={row.get(field)!r} expected {want!r}")
        if abs(row["zero_fraction"] - zf) > 1e-6:
            fail(f"{key}: index zero_fraction mismatch")
        total_bytes += 4 * n
        counts.append(n)
        overall_max = max(overall_max, max(refl))

    actual_files = {p.name for p in series_dir.iterdir()}
    if actual_files != expected_files:
        fail(f"sample directory inventory mismatch: extra={sorted(actual_files - expected_files)[:5]} "
             f"missing={sorted(expected_files - actual_files)[:5]}")
    if decl.get("sample_count") != len(sources):
        fail(f"manifest sample_count {decl.get('sample_count')} != {len(sources)}")
    if decl.get("total_size_bytes") != total_bytes:
        fail(f"manifest total_size_bytes {decl.get('total_size_bytes')} != {total_bytes}")
    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    if sum(counts) < 10_000 or median < 1000:
        fail("below acceptance floor")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: samples={m} total_values={sum(counts)} total_bytes={total_bytes} "
          f"median_values={median} overall_max={overall_max:.6g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
