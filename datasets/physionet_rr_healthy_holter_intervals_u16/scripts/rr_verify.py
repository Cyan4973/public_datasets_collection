#!/usr/bin/env python3
"""Independently verify the RR-interval uint16 output.

Does not import the build helpers. Starting from the pinned SHA256SUMS.txt it
re-hashes every subject file, re-parses it with its own line-based parser
(str.splitlines + str.isdecimal, ASCII only, positive integers <= 65535,
anything else fatal), decodes every sample with explicit struct '<H'
unpacking, and requires the sample values to equal the source values exactly
and in order. It re-computes every index field, applies the same
non-degeneracy rules (>= 1000 values, >= 32 distinct values, >= 50% non-zero
beat-to-beat changes, no duplicate samples), checks that no stray sample files
exist, and checks the manifest's sample_count and total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_rr_healthy_holter_intervals_u16"
SERIES_ID = "rr_healthy_holter_interval_ms_u16"
NATURAL_RECORD_KIND = "complete_subject_24h_holter_rr_interval_series"
PINNED_SUMS = "569d6d3e4f9b33fbe22400341cfbc84e273dd12b90a294c81da431ef5d0e745e"
FILE_TOTAL = 147
SOURCE_BYTE_TOTAL = 92_185_383
STEP = 1000 / 128
SENTINEL_FILE = "008.txt"
# Published byte-identical copy (404.txt == 403.txt); it yields no sample.
COPY_FILE, COPY_OF = "404.txt", "403.txt"
EXPECTED_KEYS = {
    "bit_width", "dataset_id", "delta_entropy_bits", "distinct_values", "element_size_bytes",
    "endianness", "lattice_fraction", "maximum", "median", "minimum", "natural_record_kind",
    "numeric_kind", "role", "sample_axes", "sample_path", "sample_rank", "sample_shape",
    "sample_size_bytes", "series_id", "sha256", "source_file", "source_sha256",
    "source_size_bytes", "subject_id", "unit", "value_count", "value_entropy_bits",
    "zero_delta_fraction",
}


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def parse_source(raw: bytes, label: str) -> list[int]:
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        fail(f"{label}: not ASCII")
    out = []
    lines = text.splitlines()
    while lines and lines[-1] == "":
        lines.pop()
    if label == SENTINEL_FILE:
        # Independent handling of the published 008.txt quirk: its final
        # non-empty line is exactly "@" and is not an RR value.
        if not lines or lines[-1] != "@":
            fail(f"{label}: expected final sentinel line '@'")
        lines.pop()
    for lineno, line in enumerate(lines, 1):
        if line == "":
            continue
        if not line.isdecimal() or line[0] == "0":
            fail(f"{label}:{lineno}: not a positive integer without leading zero: {line[:20]!r}")
        value = int(line)
        if not 1 <= value <= 65535:
            fail(f"{label}:{lineno}: value {value} outside 1..65535")
        out.append(value)
    if "\r" in text.replace("\r\n", "") or "\x0b" in text or "\x0c" in text:
        fail(f"{label}: unexpected line separators")
    return out


def shannon(counter: Counter) -> float:
    total = sum(counter.values())
    acc = 0.0
    for n in counter.values():
        p = n / total
        acc -= p * math.log2(p)
    return acc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    root: Path = args.data_root.resolve()
    downloads = root / "downloads" / DATASET_ID
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    sums_raw = (downloads / "SHA256SUMS.txt").read_bytes()
    if hashlib.sha256(sums_raw).hexdigest() != PINNED_SUMS:
        fail("SHA256SUMS.txt is not the pinned release checksum list")
    sums = {}
    for line in sums_raw.decode("ascii").splitlines():
        if line.strip():
            digest, name = line.split()
            sums[name] = digest
    subject_names = [n for n in sums if n.endswith(".txt") and n[:-4].isdecimal()]
    subject_names.sort(key=lambda n: int(n[:-4]))
    if len(subject_names) != FILE_TOTAL:
        fail(f"{len(subject_names)} subject files listed, expected {FILE_TOTAL}")
    source_total = 0

    if (downloads / "rr" / COPY_FILE).read_bytes() != (downloads / "rr" / COPY_OF).read_bytes():
        fail(f"{COPY_FILE} is no longer a byte copy of {COPY_OF}")
    if sums.get(COPY_FILE) != sums.get(COPY_OF):
        fail(f"SHA256SUMS.txt no longer lists {COPY_FILE} and {COPY_OF} with one digest")
    source_total += (downloads / "rr" / COPY_FILE).stat().st_size
    emitted_names = [n for n in subject_names if n != COPY_FILE]
    if len(emitted_names) != FILE_TOTAL - 1:
        fail("copy file not listed in SHA256SUMS.txt")

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(emitted_names):
        fail(f"index has {len(rows)} rows, expected {len(emitted_names)}")
    if [r.get("source_file") for r in rows] != emitted_names:
        fail("index rows are not one per subject file in numeric subject-ID order")

    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(f"{n[:-4]}.bin" for n in emitted_names):
        fail("sample directory does not hold exactly one .bin per subject file")

    value_total = 0
    byte_total = 0
    digests = set()
    level_low = 0
    for name, row in zip(emitted_names, rows):
        raw = (downloads / "rr" / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sums[name]:
            fail(f"{name}: source sha256 mismatch")
        source_total += len(raw)
        values = parse_source(raw, name)
        n = len(values)

        sample_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name[:-4]}.bin"
        blob = (root / sample_rel).read_bytes()
        if len(blob) != 2 * n:
            fail(f"{name}: sample has {len(blob)} bytes, expected {2 * n}")
        decoded = list(struct.unpack(f"<{n}H", blob))
        if decoded != values:
            fail(f"{name}: sample values differ from the source text")
        digest = hashlib.sha256(blob).hexdigest()
        if digest in digests:
            fail(f"{name}: duplicate sample payload")
        digests.add(digest)

        values_counter = Counter(values)
        diffs = Counter(values[i + 1] - values[i] for i in range(n - 1))
        nonzero_changes = sum(c for d, c in diffs.items() if d != 0)
        if n < 1000 or len(values_counter) < 32 or nonzero_changes < 0.5 * (n - 1):
            fail(f"{name}: degenerate series n={n} distinct={len(values_counter)} changes={nonzero_changes}")
        on_lattice = sum(c for v, c in values_counter.items() if abs(v - STEP * round(v / STEP)) <= 1.0)
        ordered = sorted(values)
        expected = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 2 * n,
            "value_count": n,
            "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND,
            "sample_rank": 1,
            "sample_shape": [n],
            "sample_axes": ["beat"],
            "unit": "ms",
            "subject_id": name[:-4],
            "source_file": name,
            "source_sha256": sums[name],
            "source_size_bytes": len(raw),
            "sha256": digest,
            "minimum": ordered[0],
            "maximum": ordered[-1],
            "median": ordered[(n - 1) // 2],
            "distinct_values": len(values_counter),
        }
        if set(row) != EXPECTED_KEYS:
            fail(f"{name}: index keys {sorted(set(row) ^ EXPECTED_KEYS)} differ")
        for key, want in expected.items():
            if row[key] != want:
                fail(f"{name}: index {key}={row[key]!r}, re-derived {want!r}")
        approx = {
            "zero_delta_fraction": diffs.get(0, 0) / (n - 1),
            "delta_entropy_bits": shannon(diffs),
            "value_entropy_bits": shannon(values_counter),
            "lattice_fraction": on_lattice / n,
        }
        for key, want in approx.items():
            if abs(float(row[key]) - want) > 1e-4:
                fail(f"{name}: index {key}={row[key]!r}, re-derived {want:.6f}")
        if ordered[(n - 1) // 2] < 600:
            level_low += 1
        value_total += n
        byte_total += len(blob)

    if source_total != SOURCE_BYTE_TOTAL:
        fail(f"source bytes {source_total} != {SOURCE_BYTE_TOTAL}")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    entry = series[0]
    if entry["sample_count"] != len(rows) or entry["total_size_bytes"] != byte_total:
        fail(
            f"manifest sample_count/total_size_bytes {entry['sample_count']}/{entry['total_size_bytes']} "
            f"!= realized {len(rows)}/{byte_total}"
        )
    if (entry["numeric_kind"], entry["bit_width"], entry["endianness"], entry["role"]) != ("uint", 16, "little", "primary"):
        fail("manifest series type fields do not match the output")
    median_count = sorted(int(r["value_count"]) for r in rows)[(len(rows) - 1) // 2]
    if value_total < 10_000 or median_count < 1000:
        fail("below the repository floor")
    print(
        f"verify ok: {len(rows)} samples, {value_total} values, {byte_total} bytes, "
        f"median {median_count} values/sample, {level_low} samples with median RR < 600 ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
