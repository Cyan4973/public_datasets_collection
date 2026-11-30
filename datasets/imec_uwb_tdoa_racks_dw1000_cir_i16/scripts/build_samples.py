#!/usr/bin/env python3
"""Build one int16 sample per TDoA superframe from the Racks processed.csv.

Usage: build_samples.py <data_dir> [--csv PATH] [--dataset-id ID]
                        [--min-kept N] [--expected-bytes N]

Each kept superframe (one tag blink received by >= 2 anchors) becomes
samples/<id>/<series>/sf<superframe:07d>.bin: the per-anchor 300-tap CIRs
(interleaved re, im little-endian int16, exactly as stored in the hex
column) concatenated in ascending anchor-id order.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def sample_stats(raw: bytes) -> dict:
    values = struct.unpack(f"<{len(raw) // 2}h", raw)
    counts = collections.Counter(values)
    modal_value, modal_count = counts.most_common(1)[0]
    return {
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "modal_value": modal_value,
        "modal_fraction": round(modal_count / len(values), 6),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("data_dir")
    parser.add_argument("--csv")
    parser.add_argument("--dataset-id", default=C.DATASET_ID)
    parser.add_argument("--min-kept", type=int, default=C.MIN_KEPT_SUPERFRAMES)
    parser.add_argument("--expected-bytes", type=int, default=C.CSV_BYTES)
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    dsid = args.dataset_id
    csv_path = Path(args.csv) if args.csv else data_dir / "downloads" / dsid / C.CSV_NAME
    if not csv_path.is_file():
        raise SystemExit(f"missing local input {csv_path}; run download.sh first")
    if args.expected_bytes and csv_path.stat().st_size != args.expected_bytes:
        raise SystemExit(f"{csv_path} size {csv_path.stat().st_size} != {args.expected_bytes}")

    C.raise_field_limit()
    stats = collections.Counter()
    phy_seen = collections.Counter()
    groups: dict[int, list[tuple[int, int, int, bytes]]] = collections.defaultdict(list)

    with csv_path.open("r", encoding="ascii", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != C.EXPECTED_HEADER:
            raise SystemExit(f"unexpected header: {header}")
        for row in reader:
            stats["rows"] += 1
            if len(row) != len(C.EXPECTED_HEADER):
                stats["drop_malformed_row"] += 1
                continue
            phy = tuple(row[C.COL[k]].strip() for k in C.EXPECTED_PHY)
            phy_seen[phy] += 1
            if phy != tuple(C.EXPECTED_PHY.values()):
                stats["drop_phy_deviation"] += 1
                continue
            sf = C.superframe_id(row[C.COL["superframe"]])
            anchor = C.anchor_id(row[C.COL["anchor"]])
            rxpacc = C.rxpacc_value(row[C.COL["rxpacc"]])
            fp = C.fp_index_milli(row[C.COL["fp_index"]])
            if sf is None or anchor is None or rxpacc is None or fp is None:
                stats["drop_malformed_row"] += 1
                continue
            cir = row[C.COL["cir"]].strip()
            if len(cir) != C.CIR_HEX_CHARS or not C.HEX_RE.match(cir):
                stats["drop_bad_cir"] += 1
                continue
            raw = bytes.fromhex(cir)
            values = struct.unpack("<600h", raw)
            if min(values) == max(values):
                stats["drop_constant_cir"] += 1
                continue
            # The hex string already is the little-endian int16 byte image.
            assert struct.pack("<600h", *values) == raw
            groups[sf].append((anchor, rxpacc, fp, raw))
            stats["rows_parsed"] += 1

    rows = stats["rows"]
    if rows == 0:
        raise SystemExit("no data rows")
    row_drops = stats["drop_malformed_row"] + stats["drop_bad_cir"] + stats["drop_constant_cir"]
    if row_drops > C.MAX_ROW_DROP_FRACTION * rows:
        raise SystemExit(f"too many malformed/bad-cir rows: {row_drops}/{rows}")
    if stats["drop_phy_deviation"] > C.MAX_PHY_DEVIATION_FRACTION * rows:
        raise SystemExit(f"too many PHY deviations: {stats['drop_phy_deviation']}/{rows} {dict(phy_seen)}")

    sample_dir = data_dir / "samples" / dsid / C.PRIMARY_SERIES
    aux_dir = data_dir / "samples" / dsid / C.AUX_SERIES
    index_dir = data_dir / "index" / dsid
    filtered_dir = data_dir / "filtered" / dsid
    for path in (sample_dir, aux_dir, index_dir, filtered_dir):
        path.mkdir(parents=True, exist_ok=True)
    if any(sample_dir.iterdir()) or any(aux_dir.iterdir()):
        raise SystemExit(f"output directories are not empty: {sample_dir}")

    index_rows = []
    aux_records = []
    anchors_hist = collections.Counter()
    seen_sha = {}
    stats["superframes_total"] = len(groups)
    for sf in sorted(groups):
        members = groups[sf]
        anchors = [m[0] for m in members]
        if len(set(anchors)) != len(anchors):
            stats["drop_sf_duplicate_anchor"] += 1
            continue
        if len(members) < C.MIN_ANCHORS_PER_SUPERFRAME:
            stats["drop_sf_single_anchor"] += 1
            continue
        members.sort(key=lambda m: m[0])
        payload = b"".join(m[3] for m in members)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_sha:
            raise SystemExit(f"duplicate payload: superframes {seen_sha[digest]} and {sf}")
        seen_sha[digest] = sf
        st = sample_stats(payload)
        if st["distinct_values"] < C.MIN_DISTINCT_PER_SAMPLE or st["modal_fraction"] > C.MAX_MODAL_FRACTION:
            raise SystemExit(f"degenerate superframe {sf}: {st}")
        name = f"sf{sf:07d}.bin"
        (sample_dir / name).write_bytes(payload)
        n = len(members)
        anchors_hist[n] += 1
        for anchor, rxpacc, fp, _ in members:
            aux_records.append((sf, anchor, rxpacc, fp))
        index_rows.append({
            "dataset_id": dsid,
            "series_id": C.PRIMARY_SERIES,
            "sample_path": f"samples/{dsid}/{C.PRIMARY_SERIES}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2,
            "superframe": sf,
            "anchor_count": n,
            "anchors": [f"0x{m[0]:04X}" for m in members],
            "shape": [n, C.CIR_TAPS, 2],
            "axes": ["anchor", "cir_tap", "iq"],
            "sha256": digest,
            **st,
        })

    kept = len(index_rows)
    sf_total = stats["superframes_total"]
    if kept < args.min_kept:
        raise SystemExit(f"only {kept} superframes kept (< {args.min_kept})")
    if stats["drop_sf_single_anchor"] > C.MAX_SINGLE_ANCHOR_SF_FRACTION * sf_total:
        raise SystemExit(f"too many single-anchor superframes: {stats['drop_sf_single_anchor']}/{sf_total}")
    if stats["drop_sf_duplicate_anchor"] > C.MAX_DUP_ANCHOR_SF_FRACTION * sf_total:
        raise SystemExit(f"too many duplicate-anchor superframes: {stats['drop_sf_duplicate_anchor']}/{sf_total}")
    counts = sorted(r["value_count"] for r in index_rows)
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    if median < C.MIN_MEDIAN_VALUES:
        raise SystemExit(f"median superframe value count {median} < {C.MIN_MEDIAN_VALUES}")

    aux_raw = b"".join(struct.pack("<4i", *rec) for rec in aux_records)
    aux_name = "racks_cir_row_metadata.bin"
    (aux_dir / aux_name).write_bytes(aux_raw)
    index_rows.append({
        "dataset_id": dsid,
        "series_id": C.AUX_SERIES,
        "sample_path": f"samples/{dsid}/{C.AUX_SERIES}/{aux_name}",
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(aux_raw),
        "value_count": len(aux_raw) // 4,
        "shape": [len(aux_records), 4],
        "columns": ["superframe", "anchor_id", "rxpacc", "fp_index_milli_taps"],
        "sha256": hashlib.sha256(aux_raw).hexdigest(),
    })

    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")

    summary = {
        **{k: v for k, v in stats.items()},
        "superframes_kept": kept,
        "cir_rows_kept": len(aux_records),
        "primary_values": sum(counts),
        "primary_bytes": 2 * sum(counts),
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
        "anchors_per_superframe": {str(k): v for k, v in sorted(anchors_hist.items())},
        "phy_configs_seen": {"|".join(k): v for k, v in phy_seen.items()},
        "readme_superframe_count": C.EXPECTED_SUPERFRAMES_README,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
