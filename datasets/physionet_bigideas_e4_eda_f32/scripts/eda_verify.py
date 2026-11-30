#!/usr/bin/env python3
"""Independent verification for physionet_bigideas_e4_eda_f32.

Re-decodes every pinned EDA_<id>.csv with a different tokenizer from the
build (csv module, str regexes, datetime.fromisoformat, struct.pack per
value), then compares the sample bytes, every index field, the timeline
files, the ingest stats, and the manifest totals. Applies the same
missing-value policy (no row may be dropped or filled; malformed rows are
fatal) and the same degenerate-sample rule as the build.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True  # keep the recipe directory free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eda_pins as pins  # noqa: E402
import eda_synth as synth  # noqa: E402

TS_PATTERN = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,6})?", re.ASCII)
NUM_PATTERN = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", re.ASCII)
EPOCH = datetime.datetime(1, 1, 1)
STEP_US = pins.NOMINAL_STEP_MS * 1000
PACK = struct.Struct("<f")


class VerifyError(ValueError):
    pass


def decode(data: bytes) -> tuple[bytes, dict]:
    """Return (float32 LE payload, timeline facts) for a whole EDA csv file."""
    newline_at = data.find(b"\n")
    if newline_at < 0:
        raise VerifyError("no header line")
    header = data[:newline_at].removesuffix(b"\r")
    if header != b"datetime, eda":
        raise VerifyError(f"header {header[:80]!r}")
    if data.count(b"\r") != data.count(b"\r\n"):
        raise VerifyError("carriage return outside CRLF line endings")
    header_crlf = data[:newline_at].endswith(b"\r")
    try:
        text = data[newline_at + 1:].decode("ascii")
    except UnicodeDecodeError as exc:
        raise VerifyError("non-ascii byte") from exc
    reader = csv.reader(io.StringIO(text, newline=""), quoting=csv.QUOTE_NONE, strict=True)
    out = bytearray()
    disc = []
    prev = None
    prev_ts = first_ts = ""
    max_err = 0.0
    count = 0
    for fields in reader:
        if len(fields) != 2:
            raise VerifyError(f"row {count}: {len(fields)} fields")
        ts, num = fields[0].strip(), fields[1].strip()
        if not TS_PATTERN.fullmatch(ts):
            raise VerifyError(f"row {count}: timestamp {ts[:40]!r}")
        if not NUM_PATTERN.fullmatch(num):
            raise VerifyError(f"row {count}: value {num[:40]!r}")
        try:
            moment = datetime.datetime.fromisoformat(ts)
        except ValueError as exc:
            raise VerifyError(f"row {count}: timestamp {ts!r}") from exc
        delta = moment - EPOCH
        t_us = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
        if prev is None:
            first_ts = ts
        elif t_us - prev != STEP_US:
            disc.append([count, prev_ts, ts, t_us - prev])
        prev, prev_ts = t_us, ts
        value = float(num)
        if not math.isfinite(value):
            raise VerifyError(f"row {count}: non-finite value {num!r}")
        try:
            packed = PACK.pack(value)
        except OverflowError as exc:
            raise VerifyError(f"row {count}: value {num!r} overflows float32") from exc
        out += packed
        err = abs(value - PACK.unpack(packed)[0])
        if err > max_err:
            max_err = err
        count += 1
    if count == 0:
        raise VerifyError("no data rows")
    crlf = data.count(b"\r\n") - (1 if header_crlf else 0)
    body_newlines = data.count(b"\n") - 1
    return bytes(out), {
        "first_timestamp": first_ts,
        "last_timestamp": prev_ts,
        "discontinuities": disc,
        "crlf_rows": crlf,
        "lf_rows": body_newlines - crlf,
        "final_newline": data.endswith(b"\n") and body_newlines == count,
        "max_f32_abs_error": max_err,
    }


def stats_of(payload: bytes, facts: dict) -> dict:
    vals = [v for (v,) in PACK.iter_unpack(payload)]
    n = len(vals)
    hist: dict[float, int] = collections.defaultdict(int)
    zero = neg = rep = 0
    lo, hi = math.inf, -math.inf
    previous = None
    for v in vals:
        hist[v] += 1
        if v == 0.0:
            zero += 1
        elif v < 0:
            neg += 1
        if v < lo:
            lo = v
        if v > hi:
            hi = v
        if previous is not None and v == previous:
            rep += 1
        previous = v
    ranked = sorted(hist.items(), key=lambda item: (-item[1], item[0]))
    mode, mode_count = ranked[0]
    disc = facts["discontinuities"]
    return {
        "row_count": n,
        "min": lo,
        "max": hi,
        "zero_count": zero,
        "zero_fraction": round(zero / n, 6),
        "negative_count": neg,
        "distinct_values": len(hist),
        "most_common_value": mode,
        "most_common_value_fraction": round(mode_count / n, 6),
        "repeat_fraction": round(rep / max(1, n - 1), 6),
        "first_timestamp": facts["first_timestamp"],
        "last_timestamp": facts["last_timestamp"],
        "discontinuity_count": len(disc),
        "backward_jump_count": len([d for d in disc if d[3] <= 0]),
        "gap_total_s": round(sum(max(0, d[3] - STEP_US) for d in disc) / 1e6, 3),
        "regular_step_fraction": round((n - 1 - len(disc)) / max(1, n - 1), 6),
        "recorded_duration_h": round(n / pins.NOMINAL_RATE_HZ / 3600, 4),
        "crlf_rows": facts["crlf_rows"],
        "lf_rows": facts["lf_rows"],
        "final_newline": facts["final_newline"],
        "max_f32_abs_error": facts["max_f32_abs_error"],
    }


def degenerate(stats: dict) -> str | None:
    if stats["row_count"] < pins.MIN_VALUES:
        return "too short"
    if stats["distinct_values"] < pins.MIN_DISTINCT_VALUES:
        return "too few distinct values"
    if stats["most_common_value_fraction"] > pins.MAX_MOST_COMMON_FRACTION:
        return "dominated by one value"
    if stats["min"] == stats["max"]:
        return "constant"
    return None


def self_test() -> None:
    for trailing in (True, False):
        data, expected, disc = synth.good(trailing_newline=trailing)
        payload, facts = decode(data)
        assert payload == expected, "synthetic good input mis-decoded"
        assert facts["discontinuities"] == disc, facts["discontinuities"]
        assert facts["final_newline"] == trailing and facts["lf_rows"] == 1, facts
    for label, data in synth.bad():
        try:
            decode(data)
        except (VerifyError, csv.Error):
            continue
        raise AssertionError(f"synthetic bad input accepted: {label}")
    print(f"self-test ok: verify parser (2 good variants, {len(synth.bad())} rejected variants)")


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--filtered-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--self-test-only", action="store_true")
    args = parser.parse_args()

    self_test()
    if args.self_test_only:
        return 0
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins.EDA_FILES):
        fail(f"index has {len(rows)} rows, expected {len(pins.EDA_FILES)}")
    series_dir = args.samples_root / pins.SERIES_ID
    expected_bins = {f"{pins.sample_name(p)}.bin" for p, _, _, _ in pins.EDA_FILES}
    present = {p.name for p in args.samples_root.rglob("*") if p.is_file()}
    if present != expected_bins or {p.parent for p in args.samples_root.rglob("*.bin")} != {series_dir}:
        fail(f"sample tree differs from the 16 expected files: {sorted(present ^ expected_bins)}")

    aggregate = hashlib.sha256()
    totals = collections.Counter()
    for row, (participant, release_path, size, sha) in zip(rows, pins.EDA_FILES):
        name = pins.sample_name(participant)
        source = args.download_dir / "eda" / pins.local_name(participant)
        data = source.read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            fail(f"{name}: source size/hash mismatch")
        try:
            payload, facts = decode(data)
        except (VerifyError, csv.Error) as exc:
            fail(f"{name}: {exc}")
        del data
        stats = stats_of(payload, facts)
        reason = degenerate(stats)
        if reason:
            fail(f"{name}: degenerate sample: {reason}")
        sample_path = series_dir / f"{name}.bin"
        if sample_path.read_bytes() != payload:
            fail(f"{name}: sample bytes differ from independent decode")
        expected_row = {
            "dataset_id": pins.DATASET_ID,
            "series_id": pins.SERIES_ID,
            "sample_path": sample_path.relative_to(args.data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 4,
            "participant": f"{participant:03d}",
            "source_path": release_path,
            "source_sha256": sha,
            "unit": "microsiemens",
            "nominal_rate_hz": pins.NOMINAL_RATE_HZ,
            "timeline_path": (args.filtered_dir / "timeline" / f"{name}.json").relative_to(args.data_root).as_posix(),
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
            **stats,
        }
        if row != expected_row:
            diff = sorted(k for k in set(row) | set(expected_row) if row.get(k) != expected_row.get(k))
            fail(f"{name}: index row differs in {diff}: {[(k, row.get(k), expected_row.get(k)) for k in diff][:6]}")
        timeline = json.loads((args.filtered_dir / "timeline" / f"{name}.json").read_text(encoding="utf-8"))
        if (timeline["discontinuities"] != facts["discontinuities"] or timeline["first_timestamp"] != facts["first_timestamp"]
                or timeline["row_count"] != stats["row_count"] or timeline["nominal_step_us"] != STEP_US):
            fail(f"{name}: timeline file differs from independent decode")
        aggregate.update(expected_row["sample_sha256"].encode("ascii"))
        totals["values"] += stats["row_count"]
        totals["zero"] += stats["zero_count"]
        totals["disc"] += stats["discontinuity_count"]
        print(f"{name}: ok values={stats['row_count']} zero={stats['zero_fraction']} "
              f"top={stats['most_common_value_fraction']} disc={stats['discontinuity_count']}")

    ingest = json.loads((args.filtered_dir / "ingest_stats.json").read_text(encoding="utf-8"))
    checks = {
        "sample_count": len(rows),
        "total_values": totals["values"],
        "total_bytes": 4 * totals["values"],
        "discontinuity_count": totals["disc"],
        "aggregate_sample_sha256": aggregate.hexdigest(),
        "zero_fraction": round(totals["zero"] / totals["values"], 6),
    }
    for key, value in checks.items():
        if ingest.get(key) != value:
            fail(f"ingest_stats {key}={ingest.get(key)!r}, expected {value!r}")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == pins.SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare the series exactly once")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != 4 * totals["values"]:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{4 * totals['values']}")
    print(f"verify ok: {len(rows)} samples, {totals['values']} float32 values, {4 * totals['values']} bytes, "
          f"aggregate {aggregate.hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
