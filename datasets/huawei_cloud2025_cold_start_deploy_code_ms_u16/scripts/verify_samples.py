#!/usr/bin/env python3
"""Independently re-derive and check the deployCodeCost uint16 samples.

Usage: verify_samples.py <data_root> <manifest.toml>

Re-parses every region-day member with a separate parser (raw byte lines
split on ',' and exact decimal.Decimal arithmetic instead of csv + float) and
checks, per sample: byte-exact SHA-256 of the re-derived uint16 payload, value
count, size, min/max, per-reason drop counts against build_stats.json, and
non-constancy. Globally: the same missing-value thresholds as the build, no
duplicate samples, no stray files, exactly 5 regions x 31 days, and the
manifest's sample_count and total_size_bytes.
"""
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "huawei_cloud2025_cold_start_deploy_code_ms_u16"
SERIES_ID = "deploy_code_cost_ms_u16"
REGIONS = ["R1", "R2", "R3", "R4", "R5"]
DAYS = list(range(31))
HEADER = (
    b"day,time,clusterName,funcName,userID,requestID,totalCost_cold_start,"
    b"podAllocationCost,deployCodeCost,deployDependencyCost,schedulingCost,podID"
)
MAX_DROP_FRACTION_TOTAL = 1e-3
MAX_DROP_FRACTION_FILE = 1e-2
INDEX_KEYS = {
    "dataset_id": str,
    "series_id": str,
    "sample_path": str,
    "numeric_kind": str,
    "bit_width": int,
    "endianness": str,
    "element_size_bytes": int,
    "sample_size_bytes": int,
    "value_count": int,
}
THOUSAND = Decimal(1000)


def fail(message: str) -> None:
    raise SystemExit(f"verify_samples: FAIL {message}")


def classify(token: bytes):
    text = token.decode("ascii").strip()
    if not text:
        return None, "blank"
    try:
        d = Decimal(text)
    except InvalidOperation:
        fail(f"unparseable deployCodeCost token {token!r}")
    if d.is_nan() or d.is_infinite():
        return None, "nan_or_inf"
    if d < 0:
        return None, "negative"
    ms = d * THOUSAND
    if ms != ms.to_integral_value():
        return None, "off_lattice"
    ms = int(ms)
    if ms > 0xFFFF:
        return None, "over_u16"
    return ms, None


def rederive(zf: zipfile.ZipFile, member: str):
    data = zf.read(member)  # reading the full member checks its CRC-32
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if not lines or lines[0].rstrip(b"\r") != HEADER:
        fail(f"{member}: header mismatch")
    col = HEADER.split(b",").index(b"deployCodeCost")
    values = []
    drops = collections.Counter()
    for line in lines[1:]:
        fields = line.rstrip(b"\r").split(b",")
        if len(fields) != 12:
            fail(f"{member}: malformed line with {len(fields)} fields")
        ms, reason = classify(fields[col])
        if reason:
            drops[reason] += 1
        else:
            values.append(ms)
    return values, drops, len(lines) - 1


def main() -> None:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series deploy_code_cost_ms_u16")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("uint", 16, "little"):
        fail("manifest series type is not little-endian uint16")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    stats_by_member = {f["member"]: f for f in stats["files"]}

    by_key = {}
    for row in rows:
        for key, typ in INDEX_KEYS.items():
            if not isinstance(row.get(key), typ):
                fail(f"index row missing/invalid {key}: {row}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row has wrong type fields: {row['sample_path']}")
        key = (row["region"], row["day"])
        if key in by_key:
            fail(f"duplicate index row for {key}")
        by_key[key] = row
    expected_keys = {(r, d) for r in REGIONS for d in DAYS}
    if set(by_key) != expected_keys:
        fail(f"index covers {len(by_key)} region-days, expected {len(expected_keys)}")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
    if on_disk != {row["sample_path"] for row in rows}:
        fail("sample files on disk differ from the index")

    total_rows = 0
    total_drops = 0
    total_values = 0
    total_bytes = 0
    hashes = set()
    for region in REGIONS:
        zip_path = data_root / "downloads" / DATASET_ID / f"{region}.zip"
        with zipfile.ZipFile(zip_path) as zf:
            for day in DAYS:
                member = f"{region}/day_{day:02d}.csv"
                row = by_key[(region, day)]
                values, drops, n_rows = rederive(zf, member)
                payload = struct.pack(f"<{len(values)}H", *values)
                sample_path = data_root / row["sample_path"]
                stored = sample_path.read_bytes()
                if stored != payload:
                    fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
                digest = hashlib.sha256(stored).hexdigest()
                if digest != row["sha256"]:
                    fail(f"{row['sample_path']}: sha256 differs from index")
                if digest in hashes:
                    fail(f"{row['sample_path']}: duplicate sample payload")
                hashes.add(digest)
                if row["value_count"] != len(values) or row["sample_size_bytes"] != 2 * len(values):
                    fail(f"{row['sample_path']}: value_count/sample_size_bytes mismatch")
                if len(values) < 2 or min(values) == max(values):
                    fail(f"{row['sample_path']}: constant or degenerate sample")
                if (row["min"], row["max"]) != (min(values), max(values)):
                    fail(f"{row['sample_path']}: index min/max mismatch")
                n_drop = sum(drops.values())
                if n_drop > MAX_DROP_FRACTION_FILE * n_rows:
                    fail(f"{member}: {n_drop}/{n_rows} dropped cells exceed 1%")
                st = stats_by_member.get(member)
                if st is None or st["rows"] != n_rows or st["kept"] != len(values):
                    fail(f"{member}: build_stats row/kept counts mismatch")
                if any(st["drops"].get(r, 0) != c for r, c in drops.items()) or sum(st["drops"].values()) != n_drop:
                    fail(f"{member}: build_stats drop counts mismatch ({dict(drops)} vs {st['drops']})")
                total_rows += n_rows
                total_drops += n_drop
                total_values += len(values)
                total_bytes += len(stored)
        print(f"{region}: verified 31 samples")

    if total_drops > MAX_DROP_FRACTION_TOTAL * total_rows:
        fail(f"{total_drops}/{total_rows} dropped cells exceed 0.1%")
    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != realized {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total_bytes}")
    if total_values < 10_000:
        fail("below the 10,000-value floor")
    print(
        f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} "
        f"source_rows={total_rows} dropped={total_drops}"
    )


if __name__ == "__main__":
    main()
