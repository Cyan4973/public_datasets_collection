#!/usr/bin/env python3
"""Independently re-derive and check every ERA5 ptype uint8 sample.

Re-decodes each pinned chunk with the pure-Python LZ4 path (no liblz4), maps float
values to codes per value (not per bit pattern), and compares with the emitted bytes.
Also checks the index, manifest totals, scope (dates, UTC hours, months, ERA5 final
window), code-table conformance and non-degeneracy.

usage: verify_ptype.py DATA_ROOT MANIFEST CHUNK_PLAN
"""

from __future__ import annotations

import csv
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blosc1  # noqa: E402

DATASET_ID = "google_arco_era5_hourly_precipitation_type_code_u8"
SERIES_ID = "era5_ptype_code_u8"
ALLOWED = {0, 1, 3, 5, 6, 7, 8, 12}
NLAT, NLON = 721, 1440
NVAL = NLAT * NLON
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def main() -> None:
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"], ms["role"]) != ("uint", 8, "little", "primary"):
        fail("manifest series typing mismatch")

    plan = [r for r in csv.DictReader(plan_path.open(encoding="utf-8", newline=""), delimiter="\t")
            if r["kind"] == "precipitation_type"]
    dl = data_root / "downloads" / DATASET_ID
    meta = json.loads((dl / "zmetadata.json").read_text(encoding="utf-8"))["metadata"]
    stop = meta[".zattrs"]["valid_time_stop"]

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(plan) or len(rows) != ms["sample_count"]:
        fail(f"sample count index={len(rows)} plan={len(plan)} manifest={ms['sample_count']}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total != ms["total_size_bytes"]:
        fail(f"total bytes {total} != manifest {ms['total_size_bytes']}")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents do not match the index (stale or missing files)")

    years, hours, months = set(), Counter(), Counter()
    seen_hashes = set()
    agg = Counter()
    for r, p in zip(rows, plan):
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1, NVAL, NVAL):
            fail(f"index typing mismatch {r['sample_path']}")
        if r["valid_time_utc"] != p["valid_time_utc"] or r["source_md5"] != p["md5_hex"]:
            fail(f"index/plan mismatch {r['sample_path']}")
        vt = datetime.strptime(p["valid_time_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if vt.date().isoformat() > stop or vt.year < 1940:
            fail(f"{vt} outside the final ERA5 window ending {stop}")
        years.add(vt.year)
        hours[vt.hour] += 1
        months[vt.month] += 1

        src = (dl / "zarr" / "precipitation_type" / p["key"]).read_bytes()
        if hashlib.md5(src).hexdigest() != p["md5_hex"]:
            fail(f"source md5 mismatch {p['key']}")
        raw = blosc1.decompress(src, force_python=True)
        if len(raw) != NVAL * 4:
            fail(f"decoded length {len(raw)} != {NVAL * 4}")
        vals = struct.unpack(f"<{NVAL}f", raw)
        lut = {}
        for v in set(vals):
            if v != v:
                fail(f"NaN in {p['key']}")
            c = round(v)
            if abs(v - c) > 1e-3 or c not in ALLOWED:
                fail(f"value {v!r} in {p['key']} is not an allowed code")
            lut[v] = c
        if len(set(lut.values())) != len(lut):
            fail(f"non 1:1 float->code mapping in {p['key']}")
        expected = bytes(lut[v] for v in vals)
        got = (data_root / r["sample_path"]).read_bytes()
        if got != expected:
            fail(f"sample bytes differ from re-derived codes: {r['sample_path']}")
        h = hashlib.sha256(got).hexdigest()
        if h != r["sha256"]:
            fail(f"sha256 mismatch {r['sample_path']}")
        if h in seen_hashes:
            fail(f"duplicate sample {r['sample_path']}")
        seen_hashes.add(h)
        cnt = Counter(got)
        if len(cnt) < 3:
            fail(f"degenerate sample (fewer than 3 codes) {r['sample_path']}")
        if max(cnt.values()) / NVAL >= 0.8:
            fail(f"one code covers >= 80% of {r['sample_path']}")
        if sorted(cnt) != r["codes_observed"] or min(cnt) != r["min"] or max(cnt) != r["max"]:
            fail(f"index code summary mismatch {r['sample_path']}")
        agg.update(cnt)

    if min(years) != 1940 or max(years) != 2026:
        fail(f"year span {min(years)}..{max(years)} != 1940..2026")
    if len(hours) != 24 or len(months) != 12:
        fail(f"UTC hours {len(hours)} / months {len(months)} not fully cycled")
    n = NVAL * len(rows)
    print(f"verified samples={len(rows)} bytes={total} years={min(years)}..{max(years)} "
          f"distinct_years={len(years)} hours=24 months=12")
    print("aggregate code fractions: " + ", ".join(f"{k}:{agg[k] / n:.5f}" for k in sorted(agg)))


if __name__ == "__main__":
    main()
