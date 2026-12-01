#!/usr/bin/env python3
"""Independently re-derive and check the CEBS SCG int16 output.

Does not import cebs_common: it has its own header tokenizer, a struct-based
little-endian decoder that de-interleaves the SCG column frame by frame, its
own lattice estimator, and it checks the manifest totals, every index field,
and the sample bytes against the re-derived values.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_cebsdb_scg_i16"
RECORD_IDS = ["b001"] + ["p%03d" % n for n in range(1, 21)]
EXPECTED_NAMES = ["I", "II", "RESP", "SCG"]
REQUIRED_INDEX_FIELDS = (
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
)


def fail(message: str) -> None:
    raise SystemExit(f"verify FAILED: {message}")


def read_header(path: Path, record_id: str):
    rows = []
    for raw in path.read_bytes().decode("latin-1").split("\n"):
        line = raw.strip()
        if line and line[0] != "#":
            rows.append(line.split())
    head = rows[0]
    if head[0] != record_id or head[1] != "4" or head[2] != "5000":
        fail(f"{record_id}: header record line {head}")
    frames = int(head[3])
    signals = []
    for tokens in rows[1:]:
        if len(tokens) != 9 or tokens[0] != record_id + ".dat" or tokens[1] != "16":
            fail(f"{record_id}: header signal line {tokens}")
        gain_text, rest = tokens[2].split("(", 1)
        baseline = int(rest.split(")", 1)[0])
        signals.append({"name": tokens[8], "gain": float(gain_text), "baseline": baseline,
                        "checksum": int(tokens[6])})
    if [s["name"] for s in signals] != EXPECTED_NAMES:
        fail(f"{record_id}: signal names {[s['name'] for s in signals]}")
    return frames, signals


def decode_column(data: bytes, column: int, ncols: int) -> list[int]:
    frame = struct.Struct("<" + "h" * ncols)
    return [fields[column] for fields in frame.iter_unpack(data)]


def step_profile(values: list[int]):
    """Lattice step from distinct-level spacing (rails and -32768 excluded)."""
    hist = Counter()
    prev = values[0]
    for v in values[1:]:
        hist[abs(v - prev)] += 1
        prev = v
    zeros = hist.pop(0, 0)
    total = sum(hist.values())
    top_delta = sorted(hist.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    levels = sorted({v for v in values if v not in (-32768, -32767, 32767)})
    spacing = Counter(levels[i + 1] - levels[i] for i in range(len(levels) - 1))
    best = sorted(spacing.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    near = {k: spacing[k] for k in (best - 1, best, best + 1) if k in spacing}
    est = sum(k * c for k, c in near.items()) / sum(near.values())
    acc_k = acc_m = 0.0
    for mult in range(1, 5):
        for k, c in spacing.items():
            if abs(k - mult * est) <= 1.0:
                acc_k += k * c
                acc_m += mult * c
    est = acc_k / acc_m
    on_lattice = 0
    for k, c in hist.items():
        if abs(k - round(k / est) * est) <= 1.0:
            on_lattice += c
    return (best, round(est, 4), round(on_lattice / total, 6),
            round(zeros / (len(values) - 1), 6), top_delta)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    root = args.data_root.resolve()
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1:
        fail("expected exactly one primary series")
    series = primary[0]
    series_id = series["id"]

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r["record_id"] for r in rows] != RECORD_IDS:
        fail("index record order differs from the expected 21 records")
    sample_dir = root / series["output_path"]
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{r}_scg.bin" for r in RECORD_IDS):
        fail(f"unexpected sample files on disk: {on_disk}")

    downloads = root / "downloads" / DATASET_ID
    total_values = total_bytes = 0
    hashes = set()
    steps = []
    for row, record_id in zip(rows, RECORD_IDS):
        for field in REQUIRED_INDEX_FIELDS:
            if field not in row:
                fail(f"{record_id}: index lacks {field}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"], row["role"]) != (
                DATASET_ID, series_id, "int", 16, "little", 2, "primary"):
            fail(f"{record_id}: index type fields")
        frames, signals = read_header(downloads / f"{record_id}.hea", record_id)
        data = (downloads / f"{record_id}.dat").read_bytes()
        if len(data) != frames * 8:
            fail(f"{record_id}: .dat size")
        scg_col = EXPECTED_NAMES.index("SCG")
        columns = [decode_column(data, c, 4) for c in range(4)]
        for c, sig in enumerate(signals):
            s = sum(columns[c]) % 65536
            if s >= 32768:
                s -= 65536
            if s != sig["checksum"]:
                fail(f"{record_id}: checksum of {sig['name']}")
        expected = columns[scg_col]
        sample_path = root / row["sample_path"]
        if sample_path.parent.resolve() != sample_dir.resolve():
            fail(f"{record_id}: sample outside series directory")
        blob = sample_path.read_bytes()
        if blob != struct.pack("<%dh" % len(expected), *expected):
            fail(f"{record_id}: sample bytes differ from re-derived SCG column")
        n = len(expected)
        if row["value_count"] != n or row["sample_size_bytes"] != 2 * n or row["sample_shape"] != [n]:
            fail(f"{record_id}: size fields")
        digest = hashlib.sha256(blob).hexdigest()
        if row["sha256"] != digest or digest in hashes:
            fail(f"{record_id}: sha256 wrong or duplicate sample")
        hashes.add(digest)
        lo, hi = min(expected), max(expected)
        distinct = len(set(expected))
        changes = sum(1 for a, b in zip(expected, expected[1:]) if a != b)
        rails = sum(1 for v in expected if v in (-32768, -32767, 32767))
        best, est, fit, zero_frac, top_delta = step_profile(expected)
        checks = {
            "minimum": lo, "maximum": hi, "distinct_values": distinct, "transition_count": changes,
            "dominant_step": best, "dominant_abs_delta": top_delta, "estimated_step": est, "lattice_fit": fit,
            "zero_delta_fraction": zero_frac, "invalid_sample_count": expected.count(-32768),
            "rail_low_count": expected.count(-32767), "rail_high_count": expected.count(32767),
            "header_gain_per_mv": signals[scg_col]["gain"], "header_baseline": signals[scg_col]["baseline"],
        }
        for key, value in checks.items():
            if row[key] != value:
                fail(f"{record_id}: index {key}={row[key]!r}, re-derived {value!r}")
        # Same homogeneity / degeneracy policy as the build.
        if lo >= hi or distinct < 64 or distinct > 2048 or changes < 0.05 * n or rails > 0.01 * n:
            fail(f"{record_id}: degenerate or out-of-regime SCG")
        if not (30 <= best <= 200) or fit < 0.99:
            fail(f"{record_id}: lattice step {best}/{est} fit {fit} outside the single regime")
        steps.append(est)
        total_values += n
        total_bytes += len(blob)
        print(f"ok {record_id}: n={n} step={est} distinct={distinct} gain={signals[scg_col]['gain']}/mV")

    if len(rows) != series["sample_count"]:
        fail(f"sample_count {len(rows)} != manifest {series['sample_count']}")
    if total_bytes != series["total_size_bytes"]:
        fail(f"total bytes {total_bytes} != manifest {series['total_size_bytes']}")
    values = sorted(r["value_count"] for r in rows)
    if values[len(values) // 2] < 1000 or (total_values < 10000 and total_bytes < 100_000):
        fail("acceptance floor not met")
    print(f"verify ok: {len(rows)} samples, {total_values} values, {total_bytes} bytes, "
          f"estimated steps {min(steps)}-{max(steps)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
