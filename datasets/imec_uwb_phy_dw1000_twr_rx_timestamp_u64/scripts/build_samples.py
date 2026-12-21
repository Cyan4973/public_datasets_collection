#!/usr/bin/env python3
"""Emit one little-endian uint64 sample of DW1000 T4 ticks per tag-node file.

Usage: build_samples.py <data_root>

For each office_lab_node_NN_short.csv (NN = 01..15) the T4 column (looked up
by exact header name, never RAWT4) is parsed row by row in file order and
written as struct '<Q' to samples/<id>/<series>/node_NN.bin.
"""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def process_file(path: Path) -> tuple[list[int], dict]:
    stats: collections.Counter = collections.Counter()
    values: list[int] = []
    keys: list[tuple[str, ...]] = []  # (anchor, channel, bitrate, preamble, prf, txpower_tag) per kept row
    slots: list[int] = []
    tof_checked = tof_match = 0
    with path.open("r", encoding="ascii", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != C.EXPECTED_HEADER:
            raise SystemExit(f"{path.name}: unexpected header {header}")
        t4_idx = header.index(C.T4_COLUMN)
        if header.count(C.T4_COLUMN) != 1 or header[t4_idx] != "T4":
            raise SystemExit(f"{path.name}: T4 column not unique")
        for row in reader:
            if not row:
                continue  # blank line (csv.DictReader in verify skips these too)
            stats["rows"] += 1
            if len(row) != len(header):
                stats["drop_malformed_row"] += 1
                continue
            v, kind = C.parse_tick(row[t4_idx])
            stats[f"t4_{kind}"] += 1
            if v is None:
                stats["drop_t4_" + kind] += 1
                continue
            if not 0 <= v < C.COUNTER_MODULUS:
                raise SystemExit(f"{path.name}: T4 {v} outside 0..2^40-1 (row {stats['rows']})")
            values.append(v)
            keys.append(tuple(row[C.COL[k]].strip() for k in C.CONFIG_BLOCK_COLUMNS))
            slot = row[C.COL["slot_ID_tag"]].strip()
            if slot.isdigit():
                slots.append(int(slot))
            # Unit check: ADS-TWR ToF from T1..T6 must reproduce `distance` (mm).
            ts = [C.parse_tick(row[C.COL[k]])[0] for k in ("T1", "T2", "T3", "T4", "T5", "T6")]
            try:
                dist = float(row[C.COL["distance"]])
            except ValueError:
                dist = None
            if None not in ts and dist is not None:
                tof_checked += 1
                if abs(C.ads_twr_tof_mm(*ts) - dist) <= 2.0:
                    tof_match += 1
    rows = stats["rows"]
    dropped = rows - len(values)
    lo, hi = C.SLOT_DELTA_BAND
    deltas = [(b - a) % C.COUNTER_MODULUS for a, b in zip(values, values[1:])]
    in_band = sum(1 for d in deltas if lo <= d <= hi)
    # A T4 decrease inside a configuration block is a 2^40 counter wrap; at a
    # block boundary (PHY switch / anchor change) the firmware re-initialises
    # the DW1000 and the system-time counter restarts.
    wraps = reinits = 0
    blocks = 1 if values else 0
    for i in range(1, len(values)):
        boundary = keys[i] != keys[i - 1]
        blocks += boundary
        if values[i] < values[i - 1]:
            if boundary:
                reinits += 1
            else:
                wraps += 1
    slot_breaks = sum(1 for a, b in zip(slots, slots[1:]) if b < a)
    info = {
        "rows": rows,
        "kept": len(values),
        "dropped": dropped,
        "drop_fraction": round(dropped / rows, 6) if rows else 1.0,
        "counts": dict(sorted(stats.items())),
        "slot_delta_in_band_fraction": round(in_band / len(deltas), 6) if deltas else 0.0,
        "counter_wraps": wraps,
        "counter_reinits": reinits,
        "config_blocks": blocks,
        "slot_id_decreases": slot_breaks,
        "tof_checked": tof_checked,
        "tof_match_fraction": round(tof_match / tof_checked, 6) if tof_checked else 0.0,
    }
    return values, info


def main() -> int:
    data_root = Path(sys.argv[1])
    dsid = C.DATASET_ID
    dl = data_root / "downloads" / dsid
    out_dir = data_root / "samples" / dsid / C.SERIES_ID
    idx_dir = data_root / "index" / dsid
    filt_dir = data_root / "filtered" / dsid
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    rows_out = []
    ingest = {}
    payload_hashes = set()
    for name, (size, sha) in C.SHORT_FILES.items():
        path = dl / name
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local input {path}; run download.sh")
        if sha:
            got = hashlib.sha256(path.read_bytes()).hexdigest()
            if got != sha:
                raise SystemExit(f"{name}: sha256 {got} != pinned {sha}")
        values, info = process_file(path)
        node = C.node_of(name)
        ingest[name] = info
        print(f"{name}: rows={info['rows']} kept={info['kept']} dropped={info['dropped']} "
              f"({info['drop_fraction']:.4%}) in_band={info['slot_delta_in_band_fraction']:.4f} "
              f"wraps={info['counter_wraps']} reinits={info['counter_reinits']} "
              f"blocks={info['config_blocks']} slot_decreases={info['slot_id_decreases']} "
              f"tof_match={info['tof_match_fraction']:.4f}/{info['tof_checked']}")
        if info["rows"] < C.MIN_ROWS_PER_FILE:
            raise SystemExit(f"{name}: only {info['rows']} rows")
        if info["drop_fraction"] > C.MAX_DROP_FRACTION:
            raise SystemExit(f"{name}: drop fraction {info['drop_fraction']} > {C.MAX_DROP_FRACTION}")
        if info["slot_delta_in_band_fraction"] < C.MIN_SLOT_DELTA_FRACTION:
            raise SystemExit(f"{name}: rows do not follow the 26.8e9..27.9e9-tick slot schedule")
        if info["tof_match_fraction"] < C.MIN_TOF_MATCH_FRACTION:
            raise SystemExit(f"{name}: ADS-TWR ToF from T1..T6 does not reproduce distance; tick unit doubtful")
        if len(set(values)) < 0.5 * len(values):
            raise SystemExit(f"{name}: T4 degenerate ({len(set(values))} distinct of {len(values)})")
        raw = struct.pack(f"<{len(values)}Q", *values)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in payload_hashes:
            raise SystemExit(f"{name}: duplicate payload")
        payload_hashes.add(digest)
        rel = Path("samples") / dsid / C.SERIES_ID / f"node_{node}.bin"
        (data_root / rel).write_bytes(raw)
        rows_out.append({
            "dataset_id": dsid,
            "series_id": C.SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "source_file": f"{C.DAV_DIR}/{name}",
            "tag_node": int(node),
            "source_rows": info["rows"],
            "dropped_rows": info["dropped"],
            "min": min(values),
            "max": max(values),
            "distinct_values": len(set(values)),
            "counter_wraps": info["counter_wraps"],
            "counter_reinits": info["counter_reinits"],
            "config_blocks": info["config_blocks"],
            "sha256": digest,
        })

    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_rows = sum(i["rows"] for i in ingest.values())
    total_kept = sum(i["kept"] for i in ingest.values())
    summary = {
        "files": ingest,
        "total_rows": total_rows,
        "total_kept": total_kept,
        "total_dropped": total_rows - total_kept,
        "drop_fraction": round((total_rows - total_kept) / total_rows, 6),
        "total_counter_wraps": sum(i["counter_wraps"] for i in ingest.values()),
        "total_counter_reinits": sum(i["counter_reinits"] for i in ingest.values()),
        "total_config_blocks": sum(i["config_blocks"] for i in ingest.values()),
        "sample_count": len(rows_out),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"samples={summary['sample_count']} values={total_kept} bytes={summary['total_size_bytes']} "
          f"rows={total_rows} dropped={summary['total_dropped']} ({summary['drop_fraction']:.4%}) "
          f"blocks={summary['total_config_blocks']} wraps={summary['total_counter_wraps']} "
          f"reinits={summary['total_counter_reinits']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
