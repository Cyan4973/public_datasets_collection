#!/usr/bin/env python3
"""Build little-endian uint64 base_count samples, one per first_public month.

Local files only. For every month of months.tsv:
  - read downloads/<id>/read_run_illumina_base_count_<month>.tsv
  - require the exact header and a row count equal to the stored count file
  - drop rows whose base_count is empty or the ENA sentinel -1 ("not
    computed"; read_count is -1 too), keep zeros, require 0 <= v < 2**64
  - sort rows by run_accession in natural accession order
    (archive prefix DRR/ERR/SRR, then the integer serial)
  - pack the base_count values with struct '<Q'
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
from pathlib import Path

DATASET_ID = "ena_portal_illumina_read_run_base_count_u64"
SERIES_ID = "base_count_u64"
HEADER = "run_accession\tbase_count"
EXPECTED_MONTHS = 52


def accession_key(accession: str) -> tuple[str, int]:
    return accession[:3], int(accession[3:])


def read_count(path: Path) -> int:
    lines = path.read_text().split()
    if len(lines) != 2 or lines[0] != "count":
        raise SystemExit(f"{path}: bad count file")
    return int(lines[1])


def load_month(tsv: Path, expected_rows: int) -> tuple[list[int], dict]:
    text = tsv.read_text(encoding="ascii")
    if not text.endswith("\n"):
        raise SystemExit(f"{tsv}: missing final newline")
    lines = text[:-1].split("\n")
    if lines[0] != HEADER:
        raise SystemExit(f"{tsv}: header {lines[0]!r}")
    rows = []
    empty = 0
    sentinel = 0
    seen = set()
    for line in lines[1:]:
        accession, value = line.split("\t")
        if accession in seen:
            raise SystemExit(f"{tsv}: duplicate accession {accession}")
        seen.add(accession)
        if value == "":
            empty += 1
            continue
        if value == "-1":  # ENA "not computed" sentinel -> missing
            sentinel += 1
            continue
        number = int(value)
        if not 0 <= number < 1 << 64:
            raise SystemExit(f"{tsv}: base_count out of uint64 range: {value}")
        rows.append((accession_key(accession), number))
    if len(lines) - 1 != expected_rows:
        raise SystemExit(f"{tsv}: {len(lines) - 1} rows != stored count {expected_rows}")
    rows.sort()
    values = [number for _, number in rows]
    return values, {"source_rows": len(lines) - 1, "dropped_empty": empty, "dropped_sentinel": sentinel}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--months", required=True, type=Path)
    parser.add_argument("--data-root", required=True, type=Path)
    args = parser.parse_args()

    root = args.data_root
    downloads = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "build_stats.json"
    for path in (sample_dir, index_path.parent, stats_path.parent):
        path.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()

    months = [line.split("\t")[0] for line in args.months.read_text().splitlines()[1:] if line.strip()]
    if len(months) != EXPECTED_MONTHS:
        raise SystemExit(f"months.tsv lists {len(months)} months, expected {EXPECTED_MONTHS}")

    index_rows = []
    per_month = []
    total_values = total_bytes = total_zero = total_wide = 0
    for month in months:
        tsv = downloads / f"read_run_illumina_base_count_{month}.tsv"
        expected = read_count(downloads / f"count_{month}.txt")
        values, info = load_month(tsv, expected)
        if len(values) < 1000:
            raise SystemExit(f"{month}: only {len(values)} values")
        payload = struct.pack(f"<{len(values)}Q", *values)
        name = f"illumina_read_runs_first_public_{month}.bin"
        out = sample_dir / name
        out.write_bytes(payload)
        stored = struct.unpack(f"<{len(values)}Q", payload)
        counter = collections.Counter(stored)
        top_value, top_count = counter.most_common(1)[0]
        zeros = counter.get(0, 0)
        wide = sum(1 for v in stored if v >= 1 << 32)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "first_public_month": month,
            "source_rows": info["source_rows"],
            "dropped_empty": info["dropped_empty"],
            "dropped_sentinel": info["dropped_sentinel"],
            "zero_count": zeros,
            "values_ge_2_32": wide,
            "distinct_values": len(counter),
            "top_value_fraction": round(top_count / len(values), 6),
            "min_value": min(stored),
            "max_value": max(stored),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        index_rows.append(row)
        per_month.append({k: row[k] for k in ("first_public_month", "source_rows", "dropped_empty", "dropped_sentinel", "value_count",
                                               "zero_count", "values_ge_2_32", "distinct_values",
                                               "top_value_fraction", "min_value", "max_value", "sha256")})
        total_values += len(values)
        total_bytes += len(payload)
        total_zero += zeros
        total_wide += wide
        print(f"{month}: rows={info['source_rows']} empty={info['dropped_empty']} sentinel={info['dropped_sentinel']} values={len(values)} "
              f"zeros={zeros} ge2^32={wide} top={top_value}:{top_count} max={row['max_value']}")

    with index_path.open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "zero_fraction": round(total_zero / total_values, 6),
        "ge_2_32_fraction": round(total_wide / total_values, 6),
        "median_sample_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in index_rows).encode()).hexdigest(),
        "months": per_month,
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"zero_fraction={stats['zero_fraction']} ge_2_32_fraction={stats['ge_2_32_fraction']}")


if __name__ == "__main__":
    main()
