#!/usr/bin/env python3
"""Independent verifier for github_openkbp_hn_imrt_dose_gy_f64.

Re-derives every sample from the downloaded dose.csv files with a separate
code path (csv module + decimal.Decimal -> float) and checks the emitted
bytes, the sample index, and the manifest totals. Pure standard library.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import struct
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

GRID_VOXELS = 128 ** 3


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipe", required=True)
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    recipe = Path(args.recipe)
    data_root = Path(args.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    dataset_id = manifest["dataset_id"]
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1:
        raise SystemExit(f"expected exactly one primary series, found {len(primaries)}")
    series = primaries[0]
    sid = series["id"]
    downloads = data_root / "downloads" / dataset_id

    listing = list(csv.DictReader((recipe / "scripts" / "dose_files.tsv").open(encoding="utf-8"), delimiter="\t"))
    index_rows = [json.loads(line) for line in (data_root / "index" / dataset_id / "samples.jsonl").read_text(encoding="utf-8").splitlines() if line]
    if len(index_rows) != len(listing) or len(listing) != 340:
        raise SystemExit(f"index has {len(index_rows)} rows, listing {len(listing)}, expected 340")
    on_disk = sorted((data_root / series["output_path"]).glob("*.bin"))
    if len(on_disk) != len(index_rows):
        raise SystemExit(f"{len(on_disk)} sample files on disk != {len(index_rows)} index rows")

    total_bytes = 0
    total_values = 0
    global_min = float("inf")
    global_max = float("-inf")
    for item, row in zip(listing, index_rows):
        label = f"{item['split']}/{item['patient']}"
        if row["source_path"] != f"provided-data/{item['split']}/{item['patient']}/dose.csv":
            raise SystemExit(f"{label}: index order/source mismatch {row['source_path']}")
        for key, expected in (("dataset_id", dataset_id), ("series_id", sid), ("numeric_kind", "float"),
                              ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                              ("role", "primary"), ("float_format", "ieee754")):
            if row.get(key) != expected:
                raise SystemExit(f"{label}: index field {key}={row.get(key)!r} != {expected!r}")
        raw = (downloads / item["split"] / item["patient"] / "dose.csv").read_bytes()
        if len(raw) != int(item["size_bytes"]):
            raise SystemExit(f"{label}: source size mismatch")
        if hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\x00" + raw).hexdigest() != item["git_blob_sha1"]:
            raise SystemExit(f"{label}: source blob SHA-1 mismatch")
        reader = csv.reader(io.StringIO(raw.decode("ascii"), newline=""))
        header = next(reader)
        if header != ["", "data"]:
            raise SystemExit(f"{label}: header {header!r}")
        expected_values = []
        last_index = -1
        for rec in reader:
            if len(rec) != 2:
                raise SystemExit(f"{label}: bad record {rec!r}")
            voxel = int(rec[0])
            if not (last_index < voxel < GRID_VOXELS):
                raise SystemExit(f"{label}: voxel index order/range violation at {voxel}")
            last_index = voxel
            dec = Decimal(rec[1])
            if dec.is_nan() or dec < 0 or dec > 100 or dec.as_tuple().exponent < -3 or dec.as_tuple().exponent > -1:
                raise SystemExit(f"{label}: dose token {rec[1]!r} off the 1-3 decimal [0,100] Gy lattice")
            expected_values.append(float(dec))
        expected_bytes = struct.pack(f"<{len(expected_values)}d", *expected_values)
        sample_path = data_root / row["sample_path"]
        actual = sample_path.read_bytes()
        if actual != expected_bytes:
            raise SystemExit(f"{label}: sample bytes differ from independent re-derivation")
        if row["value_count"] != len(expected_values) or row["sample_size_bytes"] != len(actual):
            raise SystemExit(f"{label}: index value_count/sample_size_bytes mismatch")
        if row["sample_sha256"] != hashlib.sha256(actual).hexdigest():
            raise SystemExit(f"{label}: sample sha256 mismatch")
        stored = struct.unpack(f"<{len(actual) // 8}d", actual)
        lo, hi = min(stored), max(stored)
        if row["min"] != lo or row["max"] != hi:
            raise SystemExit(f"{label}: index min/max {row['min']}/{row['max']} != stored {lo}/{hi}")
        if lo == hi or len(set(stored[:5000])) < 50:
            raise SystemExit(f"{label}: constant or degenerate dose distribution")
        if len(stored) < 1000:
            raise SystemExit(f"{label}: fewer than 1000 values")
        global_min = min(global_min, lo)
        global_max = max(global_max, hi)
        total_bytes += len(actual)
        total_values += len(stored)

    if series["sample_count"] != len(index_rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != realized {len(index_rows)}")
    if series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    print(f"verify=ok samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"min={global_min} max={global_max}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(f"VERIFY FAILED: {exc.code}", file=sys.stderr)
        raise
