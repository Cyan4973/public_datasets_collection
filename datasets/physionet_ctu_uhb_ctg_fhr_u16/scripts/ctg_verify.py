#!/usr/bin/env python3
"""Independently verify the CTU-UHB fetal-heart-rate uint16 output.

Does not import the build helpers. Starting from the official SHA256SUMS.txt
and RECORDS, it re-hashes every source file, re-parses each WFDB header with
its own parser, re-decodes the interleaved .dat with explicit little-endian
struct unpacking (signed '<h', as WFDB format 16 defines it), checks both
per-signal WFDB checksums, asserts that every FHR code is non-negative and a
multiple of 25 (so the uint16 output is value- and byte-identical to the
signed source words), and compares every sample byte and every index field
with the re-derived values. It applies the same missing-value policy as the
build (0 = signal loss, kept, never imputed) and the same non-degeneracy
rules, and checks the manifest's sample_count and total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import struct
import tomllib
from pathlib import Path

DATASET_ID = "physionet_ctu_uhb_ctg_fhr_u16"
SERIES_ID = "ctu_uhb_ctg_fhr_u16"
PINNED_SUMS = "48f264e5ac64b2727014635bf71efe7dd6d52c948e2b8caa5f93067bafddcd0c"
RECORD_TOTAL = 552
FRAME_TOTAL = 9_825_177
REC_TYPE_TALLY = {"1": 413, "2": 102, "12": 35, "-1": 2}
GCD_TALLY = {25: 506, 100: 46}
GCD100_REC_TYPES = {"1": 14, "2": 31, "12": 1}
SWITCH_RECORDS = ["1064", "1091", "1098", "1352", "1405", "1482", "2012", "2014"]
ALLOWED_INDEX_KEYS = {
    "bit_width", "dataset_id", "distinct_values", "element_size_bytes", "endianness",
    "fhr_gain_per_bpm", "fhr_lattice_step", "longest_signal_loss_run", "maximum", "minimum",
    "minimum_nonzero", "mode_fraction", "mode_value", "natural_record_kind", "nonzero_code_gcd", "numeric_kind",
    "rec_type", "record_id", "role", "sample_axes", "sample_path", "sample_rank", "sample_shape",
    "sample_size_bytes", "sampling_frequency_hz", "series_id", "sha256", "signal_loss_count",
    "signal_loss_fraction", "source_sample", "source_signal_index", "transition_count",
    "value_count", "zero_dominated",
}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def header_info(path: Path, record_id: str) -> tuple[int, list[tuple[int, int]], str]:
    text = path.read_text(encoding="ascii")
    rows = [line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if len(rows) != 3 or rows[0][:3] != [record_id, "2", "4"] or len(rows[0]) != 4:
        fail(f"{record_id}: record line / signal count {rows[:1]}")
    pairs = []
    for position, (gain, name) in enumerate((("100(0)/bpm", "FHR"), ("100/nd", "UC"))):
        fields = rows[1 + position]
        if len(fields) != 9 or fields[:5] != [f"{record_id}.dat", "16", gain, "12", "0"] or fields[7:] != ["0", name]:
            fail(f"{record_id}: signal line {position} {fields}")
        pairs.append((int(fields[5]), int(fields[6])))
    found = [line.split()[-1] for line in text.splitlines() if re.match(r"#Rec\. type\s", line)]
    if len(found) != 1 or found[0] not in REC_TYPE_TALLY:
        fail(f"{record_id}: '#Rec. type' {found}")
    return int(rows[0][3]), pairs, found[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    data_root: Path = args.data_root.resolve()
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")
    series = manifest.get("series", [])
    if [entry.get("id") for entry in series] != [SERIES_ID]:
        fail(f"manifest series {[entry.get('id') for entry in series]} != [{SERIES_ID}]")
    spec = series[0]
    if (spec.get("role"), spec.get("numeric_kind"), spec.get("bit_width"), spec.get("endianness")) != ("primary", "uint", 16, "little"):
        fail("manifest series type fields")
    if spec.get("output_path") != f"samples/{DATASET_ID}/{SERIES_ID}/":
        fail("manifest output_path")
    natural_kind = spec.get("natural_record_kind")

    sums_path = downloads / "SHA256SUMS.txt"
    if file_sha256(sums_path) != PINNED_SUMS:
        fail("SHA256SUMS.txt is not the pinned official list")
    sums = {}
    for line in sums_path.read_text(encoding="ascii").splitlines():
        if line.strip():
            digest, name = line.split()
            sums[name] = digest
    if file_sha256(downloads / "RECORDS") != sums["RECORDS"]:
        fail("RECORDS checksum")
    entries = [line.strip() for line in (downloads / "RECORDS").read_text(encoding="ascii").splitlines() if line.strip()]
    if len(entries) != RECORD_TOTAL or len(set(entries)) != RECORD_TOTAL or not all(re.fullmatch(r"[12]\d{3}", e) for e in entries):
        fail("RECORDS inventory")

    expected_rows = []
    frame_sum = 0
    tally: dict[str, int] = {}
    switches: list[str] = []
    for record_id in entries:
        hea = downloads / "records" / f"{record_id}.hea"
        dat = downloads / "records" / f"{record_id}.dat"
        if file_sha256(hea) != sums[f"{record_id}.hea"] or file_sha256(dat) != sums[f"{record_id}.dat"]:
            fail(f"{record_id}: source checksum")
        frames, pairs, rec_type = header_info(hea, record_id)
        tally[rec_type] = tally.get(rec_type, 0) + 1
        blob = dat.read_bytes()
        if len(blob) != frames * 4:
            fail(f"{record_id}: .dat length {len(blob)} != {frames} * 4")
        frame_sum += frames
        decoded = struct.unpack(f"<{frames * 2}h", blob)
        for signal, (initial, checksum) in enumerate(pairs):
            column = decoded[signal::2]
            if column[0] != initial or (sum(column) & 0xFFFF) != (checksum & 0xFFFF):
                fail(f"{record_id}: signal {signal} initial value or checksum")
        fhr = decoded[0::2]
        if any(value < 0 for value in fhr):
            fail(f"{record_id}: negative FHR code; uint16 reinterpretation invalid")
        if any(value % 25 for value in fhr):
            fail(f"{record_id}: FHR code off the 25-unit (0.25 bpm) lattice")
        payload = struct.pack(f"<{frames}H", *fhr)
        if payload != struct.pack(f"<{frames}h", *fhr):
            fail(f"{record_id}: uint16 and int16 encodings differ")
        relative = f"samples/{DATASET_ID}/{SERIES_ID}/{record_id}.bin"
        if not (data_root / relative).is_file():
            fail(f"{relative}: missing sample")
        if (data_root / relative).read_bytes() != payload:
            fail(f"{relative}: bytes differ from source decode")

        histogram: dict[int, int] = {}
        for value in fhr:
            histogram[value] = histogram.get(value, 0) + 1
        zeros = histogram.get(0, 0)
        changes = 0
        run = best_zero_run = 0
        previous = None
        for value in fhr:
            if previous is not None and value != previous:
                changes += 1
            run = run + 1 if value == 0 else 0
            best_zero_run = max(best_zero_run, run)
            previous = value
        loss_fraction = round(zeros / frames, 6)
        nonzero_values = [value for value in histogram if value != 0]
        if (not nonzero_values or len(histogram) < 32 or changes < 0.02 * frames
                or loss_fraction > 0.9):
            fail(f"{record_id}: degenerate FHR trace")
        code_gcd = math.gcd(*nonzero_values)
        # Resolution switch: scan backwards; count non-zero multiples of 100
        # until the first non-zero code that is not a multiple of 100.
        tail_coarse = 0
        saw_fine = False
        for value in reversed(fhr):
            if value == 0:
                continue
            if value % 100:
                saw_fine = True
                break
            tail_coarse += 1
        if saw_fine and tail_coarse * 10 >= frames - zeros:
            switches.append(record_id)
        top = max(histogram.values())
        mode = min(value for value, count in histogram.items() if count == top)
        expected_rows.append({
            "bit_width": 16,
            "dataset_id": DATASET_ID,
            "distinct_values": len(histogram),
            "element_size_bytes": 2,
            "endianness": "little",
            "fhr_gain_per_bpm": 100,
            "fhr_lattice_step": 25,
            "longest_signal_loss_run": best_zero_run,
            "maximum": max(histogram),
            "minimum": min(histogram),
            "minimum_nonzero": min(nonzero_values),
            "mode_fraction": round(top / frames, 6),
            "mode_value": mode,
            "natural_record_kind": natural_kind,
            "nonzero_code_gcd": code_gcd,
            "numeric_kind": "uint",
            "rec_type": rec_type,
            "record_id": record_id,
            "role": "primary",
            "sample_axes": ["time_sample"],
            "sample_path": relative,
            "sample_rank": 1,
            "sample_shape": [frames],
            "sample_size_bytes": 2 * frames,
            "sampling_frequency_hz": 4,
            "series_id": SERIES_ID,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "signal_loss_count": zeros,
            "signal_loss_fraction": loss_fraction,
            "source_sample": f"downloads/{DATASET_ID}/records/{record_id}.dat",
            "source_signal_index": 0,
            "transition_count": changes,
            "value_count": frames,
            "zero_dominated": loss_fraction > 0.5,
        })

    if frame_sum != FRAME_TOTAL:
        fail(f"frame total {frame_sum} != {FRAME_TOTAL}")
    if tally != REC_TYPE_TALLY:
        fail(f"'#Rec. type' tally {tally} != {REC_TYPE_TALLY}")
    gcd_tally: dict[int, int] = {}
    gcd100_types: dict[str, int] = {}
    for row in expected_rows:
        gcd_tally[row["nonzero_code_gcd"]] = gcd_tally.get(row["nonzero_code_gcd"], 0) + 1
        if row["nonzero_code_gcd"] == 100:
            gcd100_types[row["rec_type"]] = gcd100_types.get(row["rec_type"], 0) + 1
    if gcd_tally != GCD_TALLY or gcd100_types != GCD100_REC_TYPES:
        fail(f"nonzero_code_gcd tally {gcd_tally} / gcd-100 rec types {gcd100_types} changed")
    if switches != SWITCH_RECORDS:
        fail(f"resolution-switch records {switches} != {SWITCH_RECORDS}")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if (stats.get("nonzero_code_gcd_counts") != {str(k): v for k, v in sorted(GCD_TALLY.items())}
            or stats.get("nonzero_code_gcd_100_records") != [r["record_id"] for r in expected_rows if r["nonzero_code_gcd"] == 100]
            or stats.get("resolution_switch_records") != SWITCH_RECORDS):
        fail("ingest_stats.json resolution fields differ from re-derivation")

    actual_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in actual_rows:
        if set(row) != ALLOWED_INDEX_KEYS:
            fail(f"index row keys differ: {sorted(set(row) ^ ALLOWED_INDEX_KEYS)}")
    if len(actual_rows) != len(expected_rows):
        fail(f"index rows {len(actual_rows)} != {len(expected_rows)}")
    for actual, expected in zip(actual_rows, expected_rows):
        if actual != expected:
            diff = sorted(key for key in expected if actual.get(key) != expected[key])
            fail(f"index row {expected['record_id']} differs from re-derivation in {diff}")
    on_disk = sorted(path.relative_to(data_root).as_posix() for path in samples_root.rglob("*") if path.is_file())
    if on_disk != sorted(str(row["sample_path"]) for row in expected_rows):
        fail("sample tree contains missing or extra files")
    digests = [row["sha256"] for row in expected_rows]
    if len(set(digests)) != len(digests):
        fail("duplicate samples")

    total_bytes = sum(int(row["sample_size_bytes"]) for row in expected_rows)
    if spec.get("sample_count") != len(expected_rows) or spec.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count={spec.get('sample_count')} total_size_bytes={spec.get('total_size_bytes')} "
             f"!= realized {len(expected_rows)} / {total_bytes}")
    if len(expected_rows) != RECORD_TOTAL or total_bytes != 2 * FRAME_TOTAL:
        fail("realized scope differs from the pinned 552-record population")
    counts = sorted(int(row["value_count"]) for row in expected_rows)
    loss_total = sum(int(row["signal_loss_count"]) for row in expected_rows)
    dominated = sum(1 for row in expected_rows if row["zero_dominated"])
    print(f"verify ok: records={len(entries)} samples={len(expected_rows)} values={sum(counts)} bytes={total_bytes} "
          f"median_values={statistics.median(counts):g} signal_loss_fraction={loss_total / sum(counts):.4f} "
          f"zero_dominated_samples={dominated} rec_types={tally} nonzero_code_gcd={gcd_tally} "
          f"resolution_switches={len(switches)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
