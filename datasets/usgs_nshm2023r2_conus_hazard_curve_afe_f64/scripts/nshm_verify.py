#!/usr/bin/env python3
"""Independent verification of the NSHM hazard-curve AFE float64 samples.

Re-inflates each pinned curves.csv member range with its own local-header
parser, re-parses it with the csv module, and compares every stored float64
against the re-derived value bit-for-bit.  Applies the same missing-value policy
as the build (empty / non-finite / negative AFE fields and non-monotone curves
are fatal) and rejects constant or degenerate samples.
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
import zlib
from pathlib import Path

DATASET_ID = "usgs_nshm2023r2_conus_hazard_curve_afe_f64"
SERIES_ID = "nshm_conus_hazard_curve_afe_f64"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_members(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def inflate_member(path: Path, m: dict) -> bytes:
    raw = path.read_bytes()
    if raw[:4] != b"PK\x03\x04":
        fail(f"{path}: not a ZIP local header")
    name_len, extra_len = struct.unpack_from("<HH", raw, 26)
    name = raw[30:30 + name_len].decode("utf-8")
    if name != m["member_name"]:
        fail(f"{path}: member name {name!r}")
    data = raw[30 + name_len + extra_len:]
    if len(data) != int(m["compressed_size"]):
        fail(f"{path}: compressed size {len(data)}")
    text = zlib.decompress(data, -15)
    if len(text) != int(m["uncompressed_size"]) or zlib.crc32(text) != int(m["crc32"], 16):
        fail(f"{path}: inflated size/CRC mismatch")
    return text


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--members", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    members = read_members(Path(args.members))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(members):
        fail(f"index has {len(rows)} rows, expected {len(members)}")
    by_path = {r["sample_path"]: r for r in rows}
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(f"{m['key']}.f64" for m in members)
    if on_disk != expected_names:
        fail(f"sample directory contents differ: {on_disk}")
    site_hashes = set()
    total_bytes = 0
    counts = []
    for m in members:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{m['key']}.f64"
        row = by_path.get(rel)
        if row is None:
            fail(f"index row missing for {rel}")
        for k in REQUIRED:
            if k not in row:
                fail(f"{rel}: index lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8):
            fail(f"{rel}: wrong index typing")
        blob = (data_root / rel).read_bytes()
        if len(blob) != row["sample_size_bytes"] or len(blob) != 8 * row["value_count"]:
            fail(f"{rel}: size mismatch")
        if hashlib.sha256(blob).hexdigest() != row["sha256"]:
            fail(f"{rel}: sha256 mismatch")
        text = inflate_member(Path(args.downloads) / "members" / f"{m['key']}.zipmember", m)
        reader = csv.reader(io.StringIO(text.decode("ascii"), newline=""))
        header = next(reader)
        if header[:2] != ["lon", "lat"] or len(header) != 22 or header[2:] != row["iml_header_g"]:
            fail(f"{rel}: header mismatch")
        stored = struct.iter_unpack("<20d", blob)
        n_rows = 0
        zeros = 0
        vmin = math.inf
        vmax = -math.inf
        site_digest = hashlib.sha256()
        distinct = set()
        for rec in reader:
            if len(rec) != 22:
                fail(f"{rel}: row {n_rows + 2} has {len(rec)} fields")
            if any(f.strip() == "" for f in rec):
                fail(f"{rel}: empty field in row {n_rows + 2} (missing values are fatal)")
            site_digest.update(f"{rec[0]},{rec[1]}\n".encode())
            curve = tuple(float(f) for f in rec[2:])
            try:
                got = next(stored)
            except StopIteration:
                fail(f"{rel}: stored sample shorter than source")
            if struct.pack("<20d", *curve) != struct.pack("<20d", *got):
                fail(f"{rel}: stored values differ from source at row {n_rows + 2}")
            for i, v in enumerate(curve):
                if not math.isfinite(v) or v < 0:
                    fail(f"{rel}: invalid AFE at row {n_rows + 2}")
                if i and v > curve[i - 1]:
                    fail(f"{rel}: non-monotone curve at row {n_rows + 2}")
            zeros += curve.count(0.0)
            vmin = min(vmin, min(curve))
            vmax = max(vmax, max(curve))
            if len(distinct) < 200_000:
                distinct.update(curve)
            n_rows += 1
        if next(stored, None) is not None:
            fail(f"{rel}: stored sample longer than source")
        if n_rows * 20 != row["value_count"] or n_rows != row["site_count"]:
            fail(f"{rel}: row count mismatch")
        if vmin != row["min_value"] or vmax != row["max_value"] or zeros != row["zero_count"]:
            fail(f"{rel}: min/max/zero_count mismatch")
        if vmin == vmax or len(distinct) < 10_000:
            fail(f"{rel}: degenerate sample (distinct={len(distinct)})")
        if zeros > 0.05 * row["value_count"]:
            fail(f"{rel}: zero fraction too high ({zeros})")
        site_hashes.add(site_digest.hexdigest())
        total_bytes += len(blob)
        counts.append(row["value_count"])
        print(f"verified {m['key']}: sites={n_rows} values={row['value_count']} min={vmin!r} max={vmax!r} "
              f"zeros={zeros}", flush=True)
    if len(site_hashes) != 1:
        fail(f"site sequences differ between samples ({len(site_hashes)} variants)")
    if statistics.median(counts) < 1000 or sum(counts) < 10_000:
        fail("acceptance floor not met")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest scope mismatch: realized samples={len(rows)} bytes={total_bytes}")
    print(f"verify_summary samples={len(rows)} total_bytes={total_bytes} total_values={sum(counts)} "
          f"median_values={statistics.median(counts)} site_grid=identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
