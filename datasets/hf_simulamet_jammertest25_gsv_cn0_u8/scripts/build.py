#!/usr/bin/env python3
"""Build per-satellite GPS L1 C/N0 pass tracks (uint8 dB-Hz) from the
Jammertest 2025 NMEA GSV table.

Policy (mirrored independently by verify.py):
  * keep system == "GP" and PRN 1..32 (GPS space vehicles); GLONASS rows and
    GP-talker SBAS PRNs 33..64 are dropped and counted
  * drop rows whose snr field is blank (satellite in view but not tracked)
  * snr must be an integral decimal in 1..99; 0, fractions or out-of-range
    values are fatal
  * at most one report per (node_id, module_id, prn, UTC second of ts): among
    rows sharing a second, keep the one whose exact-ts GSV group (rows of the
    same node/module/ts that passed the filters above) is largest, then the
    earliest file row; drops are counted (same / conflicting snr)
  * natural record = one (node_id, module_id, prn) track sorted by ts, split
    wherever two consecutive retained reports are more than 600 s apart
  * tracks shorter than 1,000 values or constant are dropped (counted)
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import json
import re
import shutil
import statistics
from pathlib import Path

DATASET_ID = "hf_simulamet_jammertest25_gsv_cn0_u8"
SERIES_ID = "gps_l1_cn0_dbhz_u8"
HEADER = ["ts", "node_id", "module_id", "prn", "elevation", "azimuth", "snr", "system"]
GAP_SPLIT_MS = 600_000
MIN_TRACK_VALUES = 1_000
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})$")
EPOCH = datetime.datetime(1970, 1, 1)


def ts_to_ms(text: str) -> int:
    match = TS_RE.match(text)
    if not match:
        raise SystemExit(f"bad timestamp {text!r}")
    y, mo, d, h, mi, s, ms = (int(part) for part in match.groups())
    delta = datetime.datetime(y, mo, d, h, mi, s) - EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000 + ms


def parse_snr(text: str) -> int:
    value = float(text)
    if value != int(value):
        raise SystemExit(f"non-integral snr {text!r}")
    value = int(value)
    if value == 0:
        raise SystemExit("snr fill value 0 present")
    if not 1 <= value <= 99:
        raise SystemExit(f"snr out of NMEA range: {text!r}")
    return value


def derive(csv_path: Path):
    stats = collections.Counter()
    systems = collections.Counter()
    tracks: dict[tuple[str, int, int], list[tuple[int, int, int, str]]] = collections.defaultdict(list)
    candidates: list[tuple[str, str, int, int, int, int]] = []
    group_size: collections.Counter = collections.Counter()
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        if next(reader) != HEADER:
            raise SystemExit("header mismatch")
        for row_number, row in enumerate(reader, 1):
            if len(row) != 8:
                raise SystemExit(f"row {row_number}: {len(row)} fields")
            stats["rows"] += 1
            ts, node, module, prn_text, _elev, _azim, snr_text, system = row
            systems[system] += 1
            if system != "GP":
                stats["dropped_non_gp_rows"] += 1
                continue
            prn = int(prn_text)
            if 33 <= prn <= 64:
                stats["dropped_sbas_prn_rows"] += 1
                continue
            if not 1 <= prn <= 32:
                stats["dropped_other_prn_rows"] += 1
                continue
            if snr_text == "":
                stats["dropped_blank_snr_rows"] += 1
                continue
            snr = parse_snr(snr_text)
            module_id = int(module)
            ts_to_ms(ts)  # validates the timestamp format
            candidates.append((ts, node, module_id, prn, snr, row_number))
            group_size[(ts, node, module_id)] += 1
            stats["candidate_rows"] += 1
    # One report per (node, module, prn, UTC second). Module 2 in particular
    # emits extra partial GSV groups a few ms after (or before) the full cycle,
    # repeating the same satellites' SNR; exact-ts dedup cannot catch these.
    # Winner: the row whose (ts, node, module) GSV group is largest, then the
    # earliest file row.
    best: dict[tuple[str, int, int, str], tuple[int, int, int, str]] = {}
    for ts, node, module_id, prn, snr, row_number in candidates:
        key = (node, module_id, prn, ts[:19])
        rank = (-group_size[(ts, node, module_id)], row_number)
        held = best.get(key)
        if held is None or rank < held[0]:
            best[key] = (rank, snr, row_number, ts)
    for ts, node, module_id, prn, snr, row_number in candidates:
        key = (node, module_id, prn, ts[:19])
        _rank, kept_snr, kept_row, _kept_ts = best[key]
        if kept_row == row_number:
            continue
        if kept_snr == snr:
            stats["dropped_same_second_rows_same_snr"] += 1
        else:
            stats["dropped_same_second_rows_conflicting_snr"] += 1
    for (node, module_id, prn, _second), (_rank, snr, row_number, ts) in best.items():
        tracks[(node, module_id, prn)].append((ts_to_ms(ts), row_number, snr, ts))
        stats["retained_rows"] += 1
    segments = []
    for (node, module_id, prn), reports in sorted(tracks.items()):
        reports.sort()
        current = [reports[0]]
        for previous, report in zip(reports, reports[1:]):
            if report[0] - previous[0] > GAP_SPLIT_MS:
                segments.append((node, module_id, prn, current))
                current = [report]
            else:
                current.append(report)
        segments.append((node, module_id, prn, current))
    kept = []
    for node, module_id, prn, reports in segments:
        values = bytes(report[2] for report in reports)
        stats["segments"] += 1
        if len(values) < MIN_TRACK_VALUES:
            stats["dropped_short_segments"] += 1
            stats["dropped_short_segment_values"] += len(values)
            continue
        if len(set(values)) < 2:
            stats["dropped_constant_segments"] += 1
            stats["dropped_constant_segment_values"] += len(values)
            continue
        kept.append((node, module_id, prn, reports, values))
    kept.sort(key=lambda item: (item[1], item[2], item[3][0][0], item[0]))
    return kept, stats, systems


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.data_root
    csv_path = root / "downloads" / DATASET_ID / "constellation.csv"
    if not csv_path.is_file():
        raise SystemExit(f"missing {csv_path}; run download.sh first")
    kept, stats, systems = derive(csv_path)
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir = root / "filtered" / DATASET_ID
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    names = set()
    for node, module_id, prn, reports, values in kept:
        start, end = reports[0][3], reports[-1][3]
        stamp = start[:19].replace("-", "").replace(":", "").replace(" ", "T")
        name = f"n{node}_m{module_id}_prn{prn:02d}_{stamp}.bin"
        if name in names:
            raise SystemExit(f"duplicate sample name {name}")
        names.add(name)
        path = sample_dir / name
        path.write_bytes(values)
        gaps = [b[0] - a[0] for a, b in zip(reports, reports[1:])]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(values),
            "value_count": len(values),
            "node_id": node,
            "module_id": module_id,
            "gnss_system": "GP",
            "prn": prn,
            "start_ts": start,
            "end_ts": end,
            "max_internal_gap_ms": max(gaps) if gaps else 0,
            "minimum": min(values),
            "maximum": max(values),
            "distinct_values": len(set(values)),
            "sha256": hashlib.sha256(values).hexdigest(),
        })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = [row["value_count"] for row in rows]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "gap_split_ms": GAP_SPLIT_MS,
        "min_track_values": MIN_TRACK_VALUES,
        "systems": dict(sorted(systems.items())),
        **{key: int(value) for key, value in sorted(stats.items())},
        "samples": len(rows),
        "primary_values": sum(counts),
        "median_values": statistics.median(counts) if counts else 0,
        "min_values": min(counts) if counts else 0,
        "max_values": max(counts) if counts else 0,
        "samples_per_module": dict(sorted(collections.Counter(str(row["module_id"]) for row in rows).items())),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
