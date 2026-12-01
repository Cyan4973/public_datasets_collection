#!/usr/bin/env python3
"""Validate, build and verify the NIST mds2-3799 dual-comb time-transfer series.

Subcommands:
  validate-source --downloads DIR            size/SHA-256 + MAT element layout check
  build  --data-root DIR                     decode the two clock-offset variables
  verify --data-root DIR --manifest FILE     independent re-check of the output
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import operator
import os
import shutil
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matv5  # noqa: E402

DATASET_ID = "nist_mds2_3799_dualcomb_time_transfer_offsets_f64"
VALUE_COUNT = 27_151_548
SAMPLE_BYTES = VALUE_COUNT * 8
CANONICAL_NAN = 0xFFF8000000000000

SOURCES = {
    "Fig5.mat": {
        "size": 635_891_729,
        "sha256": "7d78d0ab1887d50859b71bded178f5731bd29167db364767734cf34f7eaa25fb",
        "layout": [
            ("Clock_offset_1m", 128, 182_131_421),
            ("Clock_offset_1m_Elapsed_Time", 182_131_557, 137_357_809),
            ("Clock_offset_4km", 319_489_374, 184_793_239),
            ("Clock_offset_4km_Elapsed_Time", 504_282_621, 131_609_100),
        ],
    },
}

CLOCK_SERIES = "dualcomb_ottt_clock_offset_f64"
SAMPLES = [
    {
        "series_id": CLOCK_SERIES,
        "source_file": "Fig5.mat",
        "source_variable": "Clock_offset_1m",
        "file_name": "clock_offset_1m_fiber_reference.f64",
        "natural_record_kind": "dualcomb_clock_offset_campaign_record_per_path",
        "path_label": "1 m fiber reference arm",
    },
    {
        "series_id": CLOCK_SERIES,
        "source_file": "Fig5.mat",
        "source_variable": "Clock_offset_4km",
        "file_name": "clock_offset_4p4km_free_space.f64",
        "natural_record_kind": "dualcomb_clock_offset_campaign_record_per_path",
        "path_label": "4.4 km open-air link",
    },
]

# Degeneracy / sanity limits applied identically by build and verify.
MAX_NAN_FRACTION = 0.5
MAX_ZERO_FRACTION = 0.05
MAX_REPEAT_FRACTION = 0.05
MIN_DISTINCT_PREFIX = 10_000
DISTINCT_PREFIX_VALUES = 1_000_000
MAX_ABS_SECONDS = 1e-10


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def validate_layout(path: Path, name: str) -> None:
    spec = SOURCES[name]
    elements = matv5.describe(str(path))
    got = [(e["name"], e["offset"], e["nbytes"]) for e in elements]
    if got != spec["layout"]:
        raise SystemExit(f"{name}: unexpected MAT element layout {got}")
    for e in elements:
        if e["type"] != matv5.MI_COMPRESSED or e["class"] != matv5.MX_DOUBLE_CLASS:
            raise SystemExit(f"{name}:{e['name']}: not a compressed double matrix")
        if e["dims"] != [VALUE_COUNT, 1] or e.get("value_count") != VALUE_COUNT:
            raise SystemExit(f"{name}:{e['name']}: dims {e['dims']} != [{VALUE_COUNT}, 1]")


def validate_source(downloads: Path, check_hash: bool = True) -> dict[str, str]:
    hashes = {}
    for name, spec in SOURCES.items():
        path = downloads / name
        if not path.is_file() or path.stat().st_size != spec["size"]:
            raise SystemExit(f"missing or wrong-sized source {path}")
        with path.open("rb") as fh:
            text = matv5.read_header(fh)
        if "PCWIN64" not in text:
            raise SystemExit(f"{name}: unexpected MAT header text {text!r}")
        if check_hash:
            actual = sha256_file(path)
            if actual != spec["sha256"]:
                raise SystemExit(f"{name}: SHA-256 mismatch {actual}")
        validate_layout(path, name)
        hashes[name] = spec["sha256"]
        print(f"source_ok file={name} bytes={spec['size']} sha256={spec['sha256']}")
    return hashes


class Stats:
    """Streaming statistics over little-endian float64 bytes (any chunking)."""

    def __init__(self) -> None:
        self.carry = b""
        self.count = 0
        self.nan = 0
        self.nan_noncanonical = 0
        self.inf = 0
        self.zero = 0
        self.minimum = math.inf
        self.maximum = -math.inf
        self.repeats = 0
        self.prev = math.nan
        self.nan_runs = 0
        self.max_nan_run = 0
        self.cur_run = 0
        self.distinct: set[float] = set()
        self.digest = hashlib.sha256()

    def update(self, piece: bytes) -> None:
        self.digest.update(piece)
        data = self.carry + piece
        usable = len(data) - len(data) % 8
        self.carry = data[usable:]
        if not usable:
            return
        values = array.array("d")
        values.frombytes(data[:usable])
        words = array.array("Q")
        words.frombytes(data[:usable])
        if sys.byteorder != "little":
            values.byteswap()
            words.byteswap()
        n = len(values)
        finite = [v for v in values if v == v]
        nan_idx = [i for i, v in enumerate(values) if v != v] if len(finite) != n else []
        self.nan += len(nan_idx)
        self.nan_noncanonical += sum(1 for i in nan_idx if words[i] != CANONICAL_NAN)
        # NaN runs across chunk boundaries
        # last = index of the previous NaN relative to this chunk (-1: the value
        # just before the chunk was NaN and its run is still open)
        last = -1 if self.cur_run > 0 else -2
        for i in nan_idx:
            if i == last + 1:
                self.cur_run += 1
            else:
                self.max_nan_run = max(self.max_nan_run, self.cur_run)
                self.cur_run = 1
                self.nan_runs += 1
            last = i
        if last != n - 1:
            self.max_nan_run = max(self.max_nan_run, self.cur_run)
            self.cur_run = 0
        self.inf += finite.count(math.inf) + finite.count(-math.inf)
        self.zero += finite.count(0.0)
        if finite:
            self.minimum = min(self.minimum, min(finite))
            self.maximum = max(self.maximum, max(finite))
        self.repeats += sum(map(operator.eq, values[1:], values[:-1])) + (values[0] == self.prev)
        self.prev = values[-1]
        if self.count < DISTINCT_PREFIX_VALUES:
            take = DISTINCT_PREFIX_VALUES - self.count
            self.distinct.update(v for v in values[:take] if v == v)
        self.count += n

    def result(self) -> dict:
        if self.carry:
            raise SystemExit("sample byte length is not a multiple of 8")
        self.max_nan_run = max(self.max_nan_run, self.cur_run)
        finite = self.count - self.nan
        return {
            "value_count": self.count,
            "finite_count": finite,
            "nan_count": self.nan,
            "nan_noncanonical_count": self.nan_noncanonical,
            "nan_fraction": round(self.nan / self.count, 8) if self.count else None,
            "nan_run_count": self.nan_runs,
            "max_nan_run": self.max_nan_run,
            "inf_count": self.inf,
            "zero_count": self.zero,
            "adjacent_repeat_count": self.repeats,
            "distinct_finite_in_first_1m": len(self.distinct),
            "min": self.minimum if finite else None,
            "max": self.maximum if finite else None,
            "sample_sha256": self.digest.hexdigest(),
        }


def check_degenerate(label: str, s: dict) -> None:
    problems = []
    if s["value_count"] != VALUE_COUNT:
        problems.append(f"value_count {s['value_count']} != {VALUE_COUNT}")
    if s["inf_count"]:
        problems.append(f"{s['inf_count']} infinite values")
    if s["finite_count"] == 0:
        problems.append("no finite values")
    else:
        if s["nan_count"] / s["value_count"] > MAX_NAN_FRACTION:
            problems.append(f"NaN fraction {s['nan_fraction']} > {MAX_NAN_FRACTION}")
        if not s["min"] < s["max"]:
            problems.append("constant finite values")
        if max(abs(s["min"]), abs(s["max"])) >= MAX_ABS_SECONDS:
            problems.append(f"|value| >= {MAX_ABS_SECONDS} s (min {s['min']}, max {s['max']})")
        if s["zero_count"] / s["finite_count"] > MAX_ZERO_FRACTION:
            problems.append(f"zero fraction above {MAX_ZERO_FRACTION}")
        if s["adjacent_repeat_count"] / s["finite_count"] > MAX_REPEAT_FRACTION:
            problems.append(f"adjacent repeat fraction above {MAX_REPEAT_FRACTION}")
        if s["distinct_finite_in_first_1m"] < MIN_DISTINCT_PREFIX:
            problems.append(f"only {s['distinct_finite_in_first_1m']} distinct values in the first 1M")
    if problems:
        raise SystemExit(f"{label}: degenerate or invalid: " + "; ".join(problems))


def decode(source: Path, variable: str, sink) -> dict:
    meta = None
    for info, piece in matv5.iter_double_chunks(str(source), variable):
        meta = info
        sink(piece)
    if meta is None or meta["value_count"] != VALUE_COUNT or meta["dims"] != [VALUE_COUNT, 1]:
        raise SystemExit(f"{variable}: unexpected shape")
    return meta


def index_row(spec: dict, rel_path: str, stats: dict) -> dict:
    row = {
        "dataset_id": DATASET_ID,
        "series_id": spec["series_id"],
        "role": "primary",
        "sample_path": rel_path,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": SAMPLE_BYTES,
        "natural_record_kind": spec["natural_record_kind"],
        "unit": "second",
        "source_file": spec["source_file"],
        "source_sha256": SOURCES[spec["source_file"]]["sha256"],
        "source_variable": spec["source_variable"],
        "path_label": spec["path_label"],
    }
    row.update(stats)
    return row


def build(args: argparse.Namespace) -> None:
    root = args.data_root.resolve()
    downloads = root / "downloads" / DATASET_ID
    samples_root = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    validate_source(downloads, check_hash=not args.skip_hash)
    tmp_root = root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    rows = []
    for spec in SAMPLES:
        out_dir = tmp_root / spec["series_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / spec["file_name"]
        stats = Stats()
        with out_path.open("wb") as fh:

            def sink(piece: bytes, fh=fh, stats=stats) -> None:
                fh.write(piece)
                stats.update(piece)

            decode(downloads / spec["source_file"], spec["source_variable"], sink)
        result = stats.result()
        if out_path.stat().st_size != SAMPLE_BYTES:
            raise SystemExit(f"{out_path}: wrong size")
        check_degenerate(spec["source_variable"], result)
        rel = (Path("samples") / DATASET_ID / spec["series_id"] / spec["file_name"]).as_posix()
        rows.append(index_row(spec, rel, result))
        print(
            f"sample {rel} values={result['value_count']} nan={result['nan_count']} "
            f"({result['nan_fraction']}) zero={result['zero_count']} min={result['min']!r} "
            f"max={result['max']!r} sha256={result['sample_sha256']}"
        )
    if samples_root.exists():
        shutil.rmtree(samples_root)
    tmp_root.rename(samples_root)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "sources": {k: {"size": v["size"], "sha256": v["sha256"]} for k, v in SOURCES.items()},
        "series": {},
    }
    for row in rows:
        entry = summary["series"].setdefault(row["series_id"], {"sample_count": 0, "total_size_bytes": 0})
        entry["sample_count"] += 1
        entry["total_size_bytes"] += row["sample_size_bytes"]
    summary["samples"] = rows
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(rows)} bytes={len(rows) * SAMPLE_BYTES} series={summary['series']}")


def verify(args: argparse.Namespace) -> None:
    root = args.data_root.resolve()
    downloads = root / "downloads" / DATASET_ID
    samples_root = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    validate_source(downloads)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(SAMPLES):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(SAMPLES)}")
    expected_files = set()
    for spec, row in zip(SAMPLES, rows):
        rel = (Path("samples") / DATASET_ID / spec["series_id"] / spec["file_name"]).as_posix()
        expected_files.add(rel)
        fixed = {
            "dataset_id": DATASET_ID,
            "series_id": spec["series_id"],
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": SAMPLE_BYTES,
            "value_count": VALUE_COUNT,
            "source_variable": spec["source_variable"],
            "source_file": spec["source_file"],
        }
        for key, value in fixed.items():
            if row.get(key) != value:
                raise SystemExit(f"{rel}: index field {key}={row.get(key)!r}, expected {value!r}")
        path = root / rel
        if not path.is_file() or path.stat().st_size != SAMPLE_BYTES:
            raise SystemExit(f"{rel}: missing or wrong size")
        # 1) statistics recomputed from the emitted file alone
        stats = Stats()
        with path.open("rb") as fh:
            while block := fh.read(8 << 20):
                stats.update(block)
        result = stats.result()
        check_degenerate(rel, result)
        for key, value in result.items():
            if row.get(key) != value:
                raise SystemExit(f"{rel}: index {key}={row.get(key)!r} but file gives {value!r}")
        # 2) independent re-decode from the pinned MAT file, byte-compared
        redecoded = hashlib.sha256()
        decode(downloads / spec["source_file"], spec["source_variable"], redecoded.update)
        if redecoded.hexdigest() != result["sample_sha256"]:
            raise SystemExit(f"{rel}: re-decoded source bytes differ from the sample file")
        print(
            f"verified {rel} nan={result['nan_count']} max_nan_run={result['max_nan_run']} "
            f"zero={result['zero_count']} repeats={result['adjacent_repeat_count']} "
            f"distinct1m={result['distinct_finite_in_first_1m']} min={result['min']!r} max={result['max']!r}"
        )
    actual_files = {
        p.relative_to(root).as_posix() for p in samples_root.rglob("*") if p.is_file()
    }
    if actual_files != expected_files:
        raise SystemExit(f"unexpected sample files: {sorted(actual_files ^ expected_files)}")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    for series in primary:
        mine = [r for r in rows if r["series_id"] == series["id"]]
        if series["sample_count"] != len(mine) or series["total_size_bytes"] != sum(
            r["sample_size_bytes"] for r in mine
        ):
            raise SystemExit(f"manifest totals for {series['id']} do not match the output")
    if {s["id"] for s in primary} != {r["series_id"] for r in rows}:
        raise SystemExit("manifest primary series do not match the index")
    print(f"verify_ok samples={len(rows)} bytes={len(rows) * SAMPLE_BYTES}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-source")
    p.add_argument("--downloads", type=Path, required=True)
    p.add_argument("--layout-only", action="store_true", help="skip SHA-256 (already checked by curl wrapper)")
    p = sub.add_parser("build")
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--skip-hash", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p = sub.add_parser("selftest-stats")
    args = parser.parse_args()
    if args.cmd == "validate-source":
        validate_source(args.downloads, check_hash=not args.layout_only)
    elif args.cmd == "build":
        build(args)
    elif args.cmd == "verify":
        verify(args)
    else:
        selftest_stats()


def selftest_stats() -> None:
    nan = float("nan")
    values = [nan, nan, 1.0, 2.0, 2.0, nan, 3.0, nan, nan, nan, 0.0, nan]
    raw = struct.pack(f"<{len(values)}d", *values)
    for split in range(0, len(raw) + 1, 3):
        s = Stats()
        s.update(raw[:split])
        s.update(raw[split:])
        r = s.result()
        assert r["nan_count"] == 7 and r["nan_run_count"] == 4 and r["max_nan_run"] == 3, (split, r)
        assert r["zero_count"] == 1 and r["adjacent_repeat_count"] == 1, (split, r)
        assert r["min"] == 0.0 and r["max"] == 3.0 and r["value_count"] == 12, (split, r)
        assert r["distinct_finite_in_first_1m"] == 4
    print("stats selftest ok")


if __name__ == "__main__":
    main()
