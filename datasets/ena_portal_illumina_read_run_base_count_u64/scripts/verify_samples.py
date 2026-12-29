#!/usr/bin/env python3
"""Independent re-derivation and checks for the base_count uint64 samples.

Re-reads every downloaded month TSV with the csv module (build uses plain
split), applies the same missing-value policy (empty base_count and the ENA "not computed"
sentinel -1 dropped,
zeros kept), sorts by (prefix, integer serial) of run_accession, packs with
array('Q') in little-endian order and requires byte equality with the
sample file. Also checks the index rows, the manifest totals and rejects
degenerate samples.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ena_portal_illumina_read_run_base_count_u64"
SERIES_ID = "base_count_u64"
ACCESSION = re.compile(r"^([DES]RR)([0-9]{6,9})$")
MAX_TOP_FRACTION = 0.80
MIN_VALUES = 1000
MIN_DISTINCT = 500
INDEX_REQUIRED = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
    "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
}


def fail(message: str) -> None:
    print(f"VERIFY FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def derive(tsv: Path, count_file: Path) -> tuple[array.array, int, int, int]:
    count_lines = count_file.read_text().strip().splitlines()
    if count_lines[0].strip() != "count":
        fail(f"{count_file}: not a count response")
    expected = int(count_lines[1])
    with tsv.open(newline="", encoding="ascii") as handle:
        reader = csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader)
        if header != ["run_accession", "base_count"]:
            fail(f"{tsv}: header {header}")
        keyed = []
        rows = empty = sentinel = 0
        accessions = set()
        for record in reader:
            rows += 1
            if len(record) != 2:
                fail(f"{tsv}: malformed record {record[:3]}")
            match = ACCESSION.match(record[0])
            if not match:
                fail(f"{tsv}: bad accession {record[0]!r}")
            if record[0] in accessions:
                fail(f"{tsv}: duplicate accession {record[0]}")
            accessions.add(record[0])
            if not record[1]:
                empty += 1
                continue
            if record[1] == "-1":  # ENA "not computed" sentinel -> missing
                sentinel += 1
                continue
            if not record[1].isdigit():
                fail(f"{tsv}: non-integer base_count {record[1]!r}")
            value = int(record[1])
            if value >= 2 ** 64:
                fail(f"{tsv}: base_count exceeds uint64: {value}")
            keyed.append(((match.group(1), int(match.group(2))), value))
    if rows != expected:
        fail(f"{tsv}: rows {rows} != stored count {expected}")
    keyed.sort(key=lambda item: item[0])
    values = array.array("Q", (value for _, value in keyed))
    if values.itemsize != 8:
        fail("array('Q') is not 8 bytes on this platform")
    if sys.byteorder != "little":
        values.byteswap()
    return values, rows, empty, sentinel


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--months", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--data-root", required=True, type=Path)
    args = parser.parse_args()
    root = args.data_root
    downloads = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    months = [line.split("\t")[0] for line in args.months.read_text().splitlines()[1:] if line.strip()]
    if len(months) != 52 or len(set(months)) != 52:
        fail(f"months.tsv must list 52 distinct months, got {len(months)}")
    index_rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if [r.get("first_public_month") for r in index_rows] != months:
        fail("index rows do not cover months.tsv in order")
    sample_files = sorted((root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if len(sample_files) != len(months):
        fail(f"{len(sample_files)} sample files on disk, expected {len(months)}")

    total_values = total_bytes = total_zero = total_wide = 0
    for month, row in zip(months, index_rows):
        for key, want in INDEX_REQUIRED.items():
            if row.get(key) != want:
                fail(f"{month}: index {key}={row.get(key)!r} != {want!r}")
        sample = root / row["sample_path"]
        payload = sample.read_bytes()
        values, rows, empty, sentinel = derive(downloads / f"read_run_illumina_base_count_{month}.tsv",
                                     downloads / f"count_{month}.txt")
        expected = values.tobytes()
        if payload != expected:
            fail(f"{month}: sample bytes differ from independent re-derivation")
        n = len(values)
        if row["value_count"] != n or row["sample_size_bytes"] != len(payload) or len(payload) != 8 * n:
            fail(f"{month}: index sizes inconsistent")
        if row["sha256"] != hashlib.sha256(payload).hexdigest():
            fail(f"{month}: sha256 mismatch")
        if row["source_rows"] != rows or row["dropped_empty"] != empty \
                or row["dropped_sentinel"] != sentinel:
            fail(f"{month}: source_rows/dropped_empty/dropped_sentinel mismatch")
        if sentinel > max(10, rows // 100):
            fail(f"{month}: {sentinel} sentinel -1 rows (>1%), unexpected source change")
        stored = array.array("Q", payload)
        if sys.byteorder != "little":
            stored.byteswap()
        if row["min_value"] != min(stored) or row["max_value"] != max(stored):
            fail(f"{month}: min/max mismatch")
        counts: dict[int, int] = {}
        for v in stored:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values())
        zeros = counts.get(0, 0)
        wide = sum(1 for v in stored if v >= 1 << 32)
        if n < MIN_VALUES:
            fail(f"{month}: only {n} values")
        if len(counts) < MIN_DISTINCT:
            fail(f"{month}: degenerate, only {len(counts)} distinct values")
        if top / n >= MAX_TOP_FRACTION:
            fail(f"{month}: one value fills {top / n:.1%} of the sample")
        if row["zero_count"] != zeros or row["values_ge_2_32"] != wide or row["distinct_values"] != len(counts):
            fail(f"{month}: index statistics mismatch")
        print(f"ok {month}: values={n} empty_dropped={empty} sentinel_dropped={sentinel} zeros={zeros} ({zeros / n:.1%}) "
              f"ge2^32={wide} ({wide / n:.1%}) distinct={len(counts)} top={top / n:.1%}")
        total_values += n
        total_bytes += len(payload)
        total_zero += zeros
        total_wide += wide

    if total_wide == 0:
        fail("no value uses the upper 32 bits; uint64 width would be hollow")
    manifest = tomllib.loads(args.manifest.read_text())
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series base_count_u64")
    if primary[0]["sample_count"] != len(index_rows) or primary[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} != "
             f"realized {len(index_rows)}/{total_bytes}")
    print(f"VERIFY OK samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"zero_fraction={total_zero / total_values:.4f} ge_2_32_fraction={total_wide / total_values:.4f}")


if __name__ == "__main__":
    main()
