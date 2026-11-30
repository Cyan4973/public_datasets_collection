#!/usr/bin/env python3
"""Build the CTU-UHB fetal-heart-rate uint16 samples from local files only.

For each of the 552 official records: re-check the source SHA-256 values from
download_inventory.json, parse the WFDB header, check the initial value and the
16-bit WFDB checksum of both interleaved signals (FHR, UC), then write the FHR
channel (signal 0) as one little-endian uint16 sample. The UC
(tocodynamometer) channel and every clinical header comment are discarded.

WFDB format 16 is signed two's-complement int16. Every FHR code in this
release lies in 0..32767 (asserted), so the uint16 reinterpretation is a
byte-identical copy of the stored FHR words. 0 is the native signal-loss code
and is kept as-is; nothing is interpolated, rescaled or divided by 25.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ctg_common import (  # noqa: E402
    BYTES_PER_FRAME,
    COARSE_STEP,
    COARSE_TAIL_MIN_SHARE,
    DATASET_ID,
    EXPECTED_GCD100_BY_REC_TYPE,
    EXPECTED_NONZERO_GCD_TALLY,
    EXPECTED_RESOLUTION_SWITCH_RECORDS,
    EXPECTED_DAT_BYTES,
    EXPECTED_PRIMARY_BYTES,
    EXPECTED_PRIMARY_VALUES,
    EXPECTED_REC_TYPES,
    EXPECTED_RECORDS,
    EXPECTED_TOTAL_FRAMES,
    FHR_GAIN,
    FHR_LATTICE,
    MAX_ZERO_FRACTION,
    MIN_DISTINCT,
    MIN_TRANSITION_FRACTION,
    NATURAL_RECORD_KIND,
    SERIES_ID,
    SIGNAL_COUNT,
    SIGNAL_LOSS_CODE,
    ZERO_DOMINATED_FRACTION,
    parse_header,
    sha256_file,
)


def longest_run_of(values, target: int) -> int:
    best = run = 0
    for value in values:
        run = run + 1 if value == target else 0
        if run > best:
            best = run
    return best


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    data_root: Path = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    records = inventory["records"]
    if len(records) != EXPECTED_RECORDS or int(inventory["data_bytes"]) != EXPECTED_DAT_BYTES:
        raise SystemExit("download inventory does not match the pinned scope; re-run download.sh")

    if samples_root.exists():
        for stale in samples_root.rglob("*.bin"):
            stale.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    resolution_switches: list[str] = []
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
        if sys.byteorder != "little":
            words.byteswap()
        for signal in header["signals"]:
            channel = words[int(signal["index"])::SIGNAL_COUNT]
            if len(channel) != frames:
                raise SystemExit(f"{record_id}: signal {signal['index']} length mismatch")
            if channel[0] != int(signal["initial_value"]):
                raise SystemExit(f"{record_id}: signal {signal['index']} initial value mismatch")
            if (sum(channel) - int(signal["checksum"])) & 0xFFFF:
                raise SystemExit(f"{record_id}: signal {signal['index']} WFDB checksum mismatch")
        total_frames += frames

        fhr = words[0::SIGNAL_COUNT]
        if header["signals"][0]["name"] != "FHR":
            raise SystemExit(f"{record_id}: signal 0 is not FHR")
        if min(fhr) < 0:
            raise SystemExit(f"{record_id}: negative FHR code {min(fhr)}; uint16 reinterpretation would not be value-preserving")
        off_lattice = sum(1 for value in fhr if value % FHR_LATTICE)
        if off_lattice:
            raise SystemExit(f"{record_id}: {off_lattice} FHR codes are not multiples of {FHR_LATTICE}")
        values = array("H", fhr)
        encoded_array = array("H", values)
        if sys.byteorder != "little":
            encoded_array.byteswap()
        encoded = encoded_array.tobytes()
        source_words = b"".join(raw[offset:offset + 2] for offset in range(0, len(raw), BYTES_PER_FRAME))
        if encoded != source_words:
            raise SystemExit(f"{record_id}: uint16 sample is not byte-identical to the stored FHR words")
        count = len(values)
        zeros = values.count(SIGNAL_LOSS_CODE)
        nonzero = [value for value in values if value != SIGNAL_LOSS_CODE]
        distinct = len(set(values))
        transitions = sum(1 for left, right in zip(values, values[1:]) if left != right)
        zero_fraction = round(zeros / count, 6)
        if (
            not nonzero
            or min(values) == max(values)
            or distinct < MIN_DISTINCT
            or transitions < MIN_TRANSITION_FRACTION * count
            or zero_fraction > MAX_ZERO_FRACTION
        ):
            raise SystemExit(
                f"{record_id}: degenerate FHR trace (distinct={distinct} transitions={transitions} zero_fraction={zero_fraction})"
            )
        nonzero_gcd = 0
        for value in set(nonzero):
            nonzero_gcd = math.gcd(nonzero_gcd, value)
        fine_positions = [position for position, value in enumerate(values) if value and value % COARSE_STEP]
        coarse_tail = sum(1 for value in values[fine_positions[-1] + 1:] if value) if fine_positions else 0
        if fine_positions and coarse_tail >= COARSE_TAIL_MIN_SHARE * len(nonzero):
            resolution_switches.append(record_id)
        histogram = Counter(values)
        mode_count = max(histogram.values())
        mode_value = min(value for value, tally in histogram.items() if tally == mode_count)
        output = series_dir / f"{record_id}.bin"
        output.write_bytes(encoded)
        rows.append({
            "bit_width": 16,
            "dataset_id": DATASET_ID,
            "distinct_values": distinct,
            "element_size_bytes": 2,
            "endianness": "little",
            "fhr_gain_per_bpm": FHR_GAIN,
            "fhr_lattice_step": FHR_LATTICE,
            "longest_signal_loss_run": longest_run_of(values, SIGNAL_LOSS_CODE),
            "maximum": max(values),
            "minimum": min(values),
            "minimum_nonzero": min(nonzero),
            "mode_fraction": round(mode_count / count, 6),
            "mode_value": mode_value,
            "natural_record_kind": NATURAL_RECORD_KIND,
            "nonzero_code_gcd": nonzero_gcd,
            "numeric_kind": "uint",
            "rec_type": str(header["rec_type"]),
            "record_id": record_id,
            "role": "primary",
            "sample_axes": ["time_sample"],
            "sample_path": output.relative_to(data_root).as_posix(),
            "sample_rank": 1,
            "sample_shape": [count],
            "sample_size_bytes": len(encoded),
            "sampling_frequency_hz": 4,
            "series_id": SERIES_ID,
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "signal_loss_count": zeros,
            "signal_loss_fraction": zero_fraction,
            "source_sample": data_path.relative_to(data_root).as_posix(),
            "source_signal_index": 0,
            "transition_count": transitions,
            "value_count": count,
            "zero_dominated": zero_fraction > ZERO_DOMINATED_FRACTION,
        })

    if total_frames != EXPECTED_TOTAL_FRAMES:
        raise SystemExit(f"total frames {total_frames} != {EXPECTED_TOTAL_FRAMES}")
    if len(rows) != EXPECTED_RECORDS:
        raise SystemExit(f"sample count {len(rows)} != {EXPECTED_RECORDS}")
    hashes = [str(row["sha256"]) for row in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate primary samples")
    primary_values = sum(int(row["value_count"]) for row in rows)
    primary_bytes = sum(int(row["sample_size_bytes"]) for row in rows)
    if primary_values != EXPECTED_PRIMARY_VALUES or primary_bytes != EXPECTED_PRIMARY_BYTES:
        raise SystemExit(f"primary totals changed: values={primary_values} bytes={primary_bytes}")
    rec_types = dict(Counter(str(row["rec_type"]) for row in rows))
    if rec_types != EXPECTED_REC_TYPES:
        raise SystemExit(f"rec_type tally {rec_types} != {EXPECTED_REC_TYPES}")
    gcd_tally = dict(Counter(int(row["nonzero_code_gcd"]) for row in rows))
    if gcd_tally != EXPECTED_NONZERO_GCD_TALLY:
        raise SystemExit(f"nonzero_code_gcd tally {gcd_tally} != {EXPECTED_NONZERO_GCD_TALLY}")
    gcd100_records = [str(row["record_id"]) for row in rows if row["nonzero_code_gcd"] == COARSE_STEP]
    gcd100_by_type = dict(Counter(str(row["rec_type"]) for row in rows if row["nonzero_code_gcd"] == COARSE_STEP))
    if gcd100_by_type != EXPECTED_GCD100_BY_REC_TYPE:
        raise SystemExit(f"gcd-100 rec_type tally {gcd100_by_type} != {EXPECTED_GCD100_BY_REC_TYPE}")
    if resolution_switches != EXPECTED_RESOLUTION_SWITCH_RECORDS:
        raise SystemExit(f"resolution-switch records {resolution_switches} != {EXPECTED_RESOLUTION_SWITCH_RECORDS}")

    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(index_path)

    counts = sorted(int(row["value_count"]) for row in rows)
    loss = sorted(float(row["signal_loss_fraction"]) for row in rows)
    total_zeros = sum(int(row["signal_loss_count"]) for row in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "records": len(rows),
        "samples": len(rows),
        "primary_values": primary_values,
        "primary_bytes": primary_bytes,
        "source_data_bytes": EXPECTED_DAT_BYTES,
        "total_frames": total_frames,
        "rec_type_counts": rec_types,
        "nonzero_code_gcd_counts": {str(key): value for key, value in sorted(gcd_tally.items())},
        "nonzero_code_gcd_100_records": gcd100_records,
        "nonzero_code_gcd_100_rec_type_counts": gcd100_by_type,
        "resolution_switch_rule": f"last non-multiple-of-{COARSE_STEP} non-zero code is followed by >= {COARSE_TAIL_MIN_SHARE:.0%} of the record's non-zero codes, all multiples of {COARSE_STEP}",
        "resolution_switch_records": resolution_switches,
        "value_count_min": counts[0],
        "value_count_median": statistics.median(counts),
        "value_count_max": counts[-1],
        "global_minimum_nonzero": min(int(row["minimum_nonzero"]) for row in rows),
        "global_maximum": max(int(row["maximum"]) for row in rows),
        "min_distinct_values": min(int(row["distinct_values"]) for row in rows),
        "signal_loss_values": total_zeros,
        "signal_loss_fraction_overall": round(total_zeros / primary_values, 6),
        "signal_loss_fraction_min": loss[0],
        "signal_loss_fraction_median": round(statistics.median(loss), 6),
        "signal_loss_fraction_max": loss[-1],
        "zero_dominated_samples": sum(1 for row in rows if row["zero_dominated"]),
        "zero_is_mode_samples": sum(1 for row in rows if row["mode_value"] == 0),
    }
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
