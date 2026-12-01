#!/usr/bin/env python3
"""Build the CEBS SCG int16 samples from local files only.

For each of the 21 kept records (b001, p001-p020): re-check the source
SHA-256 against download_inventory.json, parse the WFDB header, check the
WFDB checksum of all four interleaved signals, take the signal whose header
description is 'SCG', assert its lattice/homogeneity profile, and write it
unchanged as one little-endian int16 sample. ECG I, ECG II and RESP are
discarded, as are header comments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cebs_common import (  # noqa: E402
    BYTES_PER_FRAME,
    DATASET_ID,
    EXPECTED_DAT_BYTES,
    EXPECTED_PRIMARY_BYTES,
    EXPECTED_PRIMARY_VALUES,
    EXPECTED_SAMPLES,
    EXPECTED_TOTAL_FRAMES,
    KEPT_RECORDS,
    MAX_DISTINCT,
    MAX_DOMINANT_STEP,
    MAX_RAIL_FRACTION,
    MIN_DISTINCT,
    MIN_DOMINANT_STEP,
    MIN_LATTICE_FIT,
    MIN_TRANSITION_FRACTION,
    NATURAL_RECORD_KIND,
    SAMPLING_FREQUENCY,
    SERIES_ID,
    SESSION_BY_PREFIX,
    SIGNAL_COUNT,
    lattice_profile,
    parse_header,
    scg_signal,
    sha256_file,
    wfdb_checksum,
)


def longest_run(values) -> int:
    best = run = 1
    for left, right in zip(values, values[1:]):
        run = run + 1 if left == right else 1
        if run > best:
            best = run
    return best


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    data_root: Path = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    records = inventory["records"]
    if [r["record_id"] for r in records] != KEPT_RECORDS or int(inventory["data_bytes"]) != EXPECTED_DAT_BYTES:
        raise SystemExit("download inventory does not match the pinned scope; re-run download.sh")

    samples_root = series_dir.parent
    if samples_root.exists():
        for stale in samples_root.glob("*/*.bin"):
            stale.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    total_frames = 0
    for record in records:
        record_id = str(record["record_id"])
        header_path = download_dir / str(record["header_file"])
        data_path = download_dir / str(record["data_file"])
        for path, key in ((header_path, "header_sha256"), (data_path, "data_sha256")):
            if sha256_file(path) != record[key]:
                raise SystemExit(f"{path.name}: sha256 differs from download inventory")
        header = parse_header(header_path, record_id)
        frames = int(header["frames"])
        raw = data_path.read_bytes()
        if len(raw) != frames * BYTES_PER_FRAME:
            raise SystemExit(f"{record_id}: data size does not match header frame count")
        words = array("h")
        words.frombytes(raw)
        del raw
        if sys.byteorder != "little":
            words.byteswap()
        for signal in header["signals"]:
            if wfdb_checksum(words[int(signal["index"])::SIGNAL_COUNT]) != int(signal["checksum"]):
                raise SystemExit(f"{record_id}: WFDB checksum mismatch for signal {signal['name']}")
        total_frames += frames

        scg = scg_signal(header)
        values = words[int(scg["index"])::SIGNAL_COUNT]
        del words
        if len(values) != frames:
            raise SystemExit(f"{record_id}: SCG length mismatch")
        count = len(values)
        minimum = min(values)
        maximum = max(values)
        distinct = len(set(values))
        transitions = sum(1 for left, right in zip(values, values[1:]) if left != right)
        invalid = values.count(-32768)
        rail_low = values.count(-32767)
        rail_high = values.count(32767)
        profile = lattice_profile(values)
        if not (MIN_DOMINANT_STEP <= int(profile["dominant_step"]) <= MAX_DOMINANT_STEP):
            raise SystemExit(f"{record_id}: dominant SCG step {profile['dominant_step']} outside regime")
        if float(profile["lattice_fit"]) < MIN_LATTICE_FIT:
            raise SystemExit(f"{record_id}: SCG lattice fit {profile['lattice_fit']} below {MIN_LATTICE_FIT}")
        if (
            minimum >= maximum
            or distinct < MIN_DISTINCT
            or distinct > MAX_DISTINCT
            or transitions < MIN_TRANSITION_FRACTION * count
            or (invalid + rail_low + rail_high) > MAX_RAIL_FRACTION * count
        ):
            raise SystemExit(
                f"{record_id}: degenerate or out-of-regime SCG (distinct={distinct}, "
                f"transitions={transitions}, rails={invalid + rail_low + rail_high})"
            )
        out = array("h", values)
        if sys.byteorder != "little":
            out.byteswap()
        encoded = out.tobytes()
        output = series_dir / f"{record_id}_scg.bin"
        output.write_bytes(encoded)
        rows.append({
            "bit_width": 16,
            "dataset_id": DATASET_ID,
            "distinct_values": distinct,
            "dominant_abs_delta": profile["dominant_abs_delta"],
            "dominant_step": profile["dominant_step"],
            "element_size_bytes": 2,
            "endianness": "little",
            "estimated_step": profile["estimated_step"],
            "header_baseline": int(scg["baseline"]),
            "header_gain_per_mv": float(scg["gain_text"]),
            "invalid_sample_count": invalid,
            "lattice_fit": profile["lattice_fit"],
            "longest_constant_run": longest_run(values),
            "maximum": maximum,
            "minimum": minimum,
            "natural_record_kind": NATURAL_RECORD_KIND,
            "numeric_kind": "int",
            "rail_high_count": rail_high,
            "rail_low_count": rail_low,
            "record_id": record_id,
            "role": "primary",
            "sample_axes": ["time_sample"],
            "sample_path": output.relative_to(data_root).as_posix(),
            "sample_rank": 1,
            "sample_shape": [count],
            "sample_size_bytes": len(encoded),
            "sampling_frequency_hz": int(SAMPLING_FREQUENCY),
            "series_id": SERIES_ID,
            "session": SESSION_BY_PREFIX[record_id[0]],
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "source_sample": data_path.relative_to(data_root).as_posix(),
            "source_signal_index": int(scg["index"]),
            "subject": int(record_id[1:]),
            "transition_count": transitions,
            "value_count": count,
            "zero_delta_fraction": profile["zero_delta_fraction"],
        })
        print(f"{record_id}: values={count} step={profile['estimated_step']} distinct={distinct} "
              f"zero_delta={profile['zero_delta_fraction']} gain={scg['gain_text']}/mV")

    if total_frames != EXPECTED_TOTAL_FRAMES:
        raise SystemExit(f"total frames {total_frames} != {EXPECTED_TOTAL_FRAMES}")
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"sample count {len(rows)} != {EXPECTED_SAMPLES}")
    hashes = [str(row["sha256"]) for row in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate primary samples")
    primary_values = sum(int(row["value_count"]) for row in rows)
    primary_bytes = sum(int(row["sample_size_bytes"]) for row in rows)
    if primary_values != EXPECTED_PRIMARY_VALUES or primary_bytes != EXPECTED_PRIMARY_BYTES:
        raise SystemExit(f"primary totals changed: values={primary_values} bytes={primary_bytes}")

    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(index_path)

    steps = sorted(float(row["estimated_step"]) for row in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "records": len(rows),
        "samples": len(rows),
        "primary_values": primary_values,
        "primary_bytes": primary_bytes,
        "source_data_bytes": EXPECTED_DAT_BYTES,
        "total_frames": total_frames,
        "estimated_step_range": [steps[0], steps[-1]],
        "distinct_values_range": [min(int(r["distinct_values"]) for r in rows),
                                  max(int(r["distinct_values"]) for r in rows)],
        "zero_delta_fraction_range": [min(float(r["zero_delta_fraction"]) for r in rows),
                                      max(float(r["zero_delta_fraction"]) for r in rows)],
        "header_gain_per_mv_range": [min(float(r["header_gain_per_mv"]) for r in rows),
                                     max(float(r["header_gain_per_mv"]) for r in rows)],
        "rail_values": sum(int(r["rail_low_count"]) + int(r["rail_high_count"]) for r in rows),
        "invalid_values": sum(int(r["invalid_sample_count"]) for r in rows),
        "duplicate_pairs_excluded": [p["b_record"] for p in inventory["duplicate_pairs"]],
    }
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
