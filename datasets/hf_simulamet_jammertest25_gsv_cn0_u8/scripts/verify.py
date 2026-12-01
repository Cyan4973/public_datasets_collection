#!/usr/bin/env python3
"""Independently re-derive the GPS C/N0 pass tracks from constellation.csv and
check every built sample, the index, the ingest stats and the manifest totals.

This file does not import build.py: it re-implements the same policy with a
separate parser (csv.DictReader + datetime.strptime).
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import json
import statistics
import tomllib
from pathlib import Path

DATASET_ID = "hf_simulamet_jammertest25_gsv_cn0_u8"
SERIES_ID = "gps_l1_cn0_dbhz_u8"
GAP_SPLIT = datetime.timedelta(seconds=600)
MIN_TRACK_VALUES = 1_000
CSV_SIZE = 111_329_822


def fresh_tracks(csv_path: Path) -> tuple[dict[tuple, bytes], collections.Counter]:
    counters = collections.Counter()
    cycle_rows: collections.Counter = collections.Counter()
    pool: list[tuple[str, int, int, datetime.datetime, int, int]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["ts", "node_id", "module_id", "prn", "elevation", "azimuth", "snr", "system"]:
            raise SystemExit(f"header mismatch: {reader.fieldnames}")
        for line, record in enumerate(reader, 1):
            if None in record or any(value is None for value in record.values()):
                raise SystemExit(f"ragged row {line}")
            counters["rows"] += 1
            if record["system"] != "GP":
                counters["non_gp"] += 1
                continue
            prn = int(record["prn"])
            if prn > 32 or prn < 1:
                counters["non_gps_prn"] += 1
                continue
            raw = record["snr"].strip()
            if not raw:
                counters["blank"] += 1
                continue
            number = float(raw)
            if not number.is_integer() or not 1 <= number <= 99:
                raise SystemExit(f"row {line}: snr {raw!r} is fractional, zero fill or out of range")
            when = datetime.datetime.strptime(record["ts"], "%Y-%m-%d %H:%M:%S.%f")
            if len(record["ts"]) != 23:
                raise SystemExit(f"row {line}: timestamp format {record['ts']!r}")
            node, module = record["node_id"], int(record["module_id"])
            cycle_rows[(node, module, when)] += 1
            pool.append((node, module, prn, when, line, int(number)))
    # One report per (node, module, prn, UTC second); prefer the row from the
    # largest exact-timestamp GSV group, then the earliest line.
    pool.sort(key=lambda r: (r[0], r[1], r[2], r[3].replace(microsecond=0), -cycle_rows[(r[0], r[1], r[3])], r[4]))
    per_track: dict[tuple[str, int, int], list[tuple[datetime.datetime, int, int]]] = collections.defaultdict(list)
    previous_key = None
    kept_value = None
    for node, module, prn, when, line, value in pool:
        bucket = (node, module, prn, when.replace(microsecond=0))
        if bucket == previous_key:
            counters["same_second_same" if value == kept_value else "same_second_conflict"] += 1
            continue
        previous_key, kept_value = bucket, value
        per_track[(node, module, prn)].append((when, line, value))
    expected: dict[tuple, bytes] = {}
    for (node, module, prn), reports in per_track.items():
        reports.sort()
        start = 0
        for i in range(1, len(reports) + 1):
            if i == len(reports) or reports[i][0] - reports[i - 1][0] > GAP_SPLIT:
                chunk = reports[start:i]
                values = bytes(item[2] for item in chunk)
                counters["segments"] += 1
                if len(values) >= MIN_TRACK_VALUES and len(set(values)) > 1:
                    expected[(node, module, prn, chunk[0][0].strftime("%Y-%m-%d %H:%M:%S.%f")[:23])] = values
                else:
                    counters["rejected_segments"] += 1
                start = i
    return expected, counters


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    root = args.data_root
    csv_path = root / "downloads" / DATASET_ID / "constellation.csv"
    if csv_path.stat().st_size != CSV_SIZE:
        raise SystemExit("source size mismatch")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected, counters = fresh_tracks(csv_path)
    if len(rows) != len(expected):
        raise SystemExit(f"sample count mismatch: index={len(rows)} fresh={len(expected)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {path.name for path in sample_dir.iterdir()}
    if len(on_disk) != len(rows):
        raise SystemExit(f"stray or missing sample files: disk={len(on_disk)} index={len(rows)}")
    hashes = set()
    counts = []
    per_module = collections.Counter()
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise SystemExit("identity mismatch")
        if (row["numeric_kind"], row["bit_width"], row["element_size_bytes"], row["endianness"]) != ("uint", 8, 1, "little"):
            raise SystemExit("type mismatch")
        key = (row["node_id"], int(row["module_id"]), int(row["prn"]), row["start_ts"])
        want = expected.pop(key, None)
        data = (root / row["sample_path"]).read_bytes()
        if want is None or data != want:
            raise SystemExit(f"sample differs from fresh decode: {row['sample_path']}")
        if len(data) != row["value_count"] or len(data) != row["sample_size_bytes"] or len(data) < MIN_TRACK_VALUES:
            raise SystemExit(f"size mismatch {row['sample_path']}")
        histogram = collections.Counter(data)
        if len(histogram) < 2 or min(data) != row["minimum"] or max(data) != row["maximum"]:
            raise SystemExit(f"degenerate or min/max mismatch {row['sample_path']}")
        if histogram.most_common(1)[0][1] > 0.9 * len(data):
            raise SystemExit(f"near-constant sample {row['sample_path']}")
        if min(data) < 1 or max(data) > 99:
            raise SystemExit(f"value outside 1..99 {row['sample_path']}")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["sha256"] or digest in hashes:
            raise SystemExit(f"hash mismatch or duplicate sample {row['sample_path']}")
        hashes.add(digest)
        counts.append(len(data))
        per_module[int(row["module_id"])] += 1
    if expected:
        raise SystemExit(f"fresh tracks missing from index: {list(expected)[:3]}")
    total = sum(counts)
    median = statistics.median(counts)
    if total < 10_000 or median < 1_000 or total > 1_000_000_000:
        raise SystemExit(f"size policy failed: total={total} median={median}")
    checks = {
        "rows": counters["rows"],
        "dropped_non_gp_rows": counters["non_gp"],
        "dropped_blank_snr_rows": counters["blank"],
        "samples": len(rows),
        "primary_values": total,
        "segments": counters["segments"],
    }
    for name, value in checks.items():
        if int(stats.get(name, -1)) != value:
            raise SystemExit(f"ingest stats {name}={stats.get(name)} but fresh={value}")
    gps_prn_drops = int(stats.get("dropped_sbas_prn_rows", 0)) + int(stats.get("dropped_other_prn_rows", 0))
    if gps_prn_drops != counters["non_gps_prn"]:
        raise SystemExit("PRN filter count mismatch")
    if int(stats.get("dropped_same_second_rows_same_snr", 0)) != counters["same_second_same"]:
        raise SystemExit("same-second (same snr) drop count mismatch")
    if int(stats.get("dropped_same_second_rows_conflicting_snr", 0)) != counters["same_second_conflict"]:
        raise SystemExit("same-second (conflicting snr) drop count mismatch")
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = next(item for item in manifest["series"] if item["id"] == SERIES_ID)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest totals stale: sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']} "
            f"realized samples={len(rows)} bytes={total}"
        )
    print(
        f"verified dataset={DATASET_ID} samples={len(rows)} values={total} median={median:g} "
        f"min={min(counts)} max={max(counts)} per_module={dict(sorted(per_module.items()))} "
        f"dropped_blank={counters['blank']} dropped_non_gp={counters['non_gp']} dropped_prn33plus={counters['non_gps_prn']} "
        f"same_second_drops={counters['same_second_same']}+{counters['same_second_conflict']} rejected_segments={counters['rejected_segments']}"
    )


if __name__ == "__main__":
    main()
