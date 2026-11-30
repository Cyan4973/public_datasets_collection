#!/usr/bin/env python3
"""Build physionet_bigideas_e4_eda_f32 samples from local files.

One sample per participant: every data row of EDA_<id>.csv, in file order,
with the 'eda' column (microsiemens) written as little-endian IEEE float32.
Nothing is dropped, trimmed, resampled or filled. Timestamps are not emitted
as a series: every row-to-row step that is not exactly 250 ms is recorded as a
discontinuity in filtered/<id>/timeline/p<id>.json, so the full timestamp
column can be reconstructed from the first timestamp plus that list.
Any malformed row is fatal.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime
import hashlib
import io
import json
import math
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # keep the recipe directory free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eda_pins as pins  # noqa: E402
import eda_synth as synth  # noqa: E402

TS_RE = re.compile(rb"([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?")
VALUE_RE = re.compile(rb"-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
STEP_US = pins.NOMINAL_STEP_MS * 1000
F32_MAX = 3.4028234663852886e38


class ParseError(ValueError):
    pass


def parse_eda(stream) -> tuple[array.array, dict]:
    """Parse an EDA csv byte stream. Return (float32 array, timeline/line stats)."""
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('f')")
    header = stream.readline()
    if header not in (pins.HEADER + b"\n", pins.HEADER + b"\r\n"):
        raise ParseError(f"bad header line {header[:80]!r}")
    values = array.array("f")
    append = values.append
    day_cache: dict[bytes, int] = {}
    discontinuities: list[list] = []
    prev_us = None
    prev_text = ""
    first_text = last_text = ""
    crlf_rows = lf_rows = 0
    final_newline = True
    max_err = 0.0
    row = 0
    for line in stream:
        if line.endswith(b"\n"):
            line = line[:-1]
            if line.endswith(b"\r"):
                line = line[:-1]
                crlf_rows += 1
            else:
                lf_rows += 1
        else:
            final_newline = False
        if b"\r" in line:
            raise ParseError(f"row {row}: stray carriage return")
        parts = line.split(b",")
        if len(parts) != 2:
            raise ParseError(f"row {row}: expected 2 fields, got {len(parts)}: {line[:80]!r}")
        ts_text = parts[0].strip()
        value_text = parts[1].strip()
        m = TS_RE.fullmatch(ts_text)
        if m is None:
            raise ParseError(f"row {row}: bad timestamp {ts_text[:40]!r}")
        if not VALUE_RE.fullmatch(value_text):
            raise ParseError(f"row {row}: bad eda value {value_text[:40]!r}")
        date_key = ts_text[:10]
        day = day_cache.get(date_key)
        if day is None:
            try:
                day = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).toordinal()
            except ValueError as exc:
                raise ParseError(f"row {row}: bad date {date_key!r}") from exc
            day_cache[date_key] = day
        hour, minute, second = int(m.group(4)), int(m.group(5)), int(m.group(6))
        if hour > 23 or minute > 59 or second > 59:
            raise ParseError(f"row {row}: bad time of day {ts_text!r}")
        frac = m.group(7)
        micro = int(frac.ljust(6, b"0")) if frac else 0
        t_us = ((day * 24 + hour) * 60 + minute) * 60_000_000 + second * 1_000_000 + micro
        text = ts_text.decode("ascii")
        if prev_us is None:
            first_text = text
        elif t_us - prev_us != STEP_US:
            discontinuities.append([row, prev_text, text, t_us - prev_us])
        prev_us = t_us
        prev_text = text
        value = float(value_text)
        if not math.isfinite(value) or abs(value) > F32_MAX:
            raise ParseError(f"row {row}: eda value {value_text!r} not representable as float32")
        append(value)
        err = abs(value - values[-1])
        if err > max_err:
            max_err = err
        row += 1
    if row == 0:
        raise ParseError("no data rows")
    last_text = prev_text
    timeline = {
        "first_timestamp": first_text,
        "last_timestamp": last_text,
        "discontinuities": discontinuities,
        "crlf_rows": crlf_rows,
        "lf_rows": lf_rows,
        "final_newline": final_newline,
        "max_f32_abs_error": max_err,
    }
    return values, timeline


def describe(values: array.array, timeline: dict) -> dict:
    """Per-sample descriptive statistics, from the stored float32 values."""
    vals = values.tolist()
    n = len(vals)
    counts = collections.Counter(vals)
    top = max(counts.values())
    most_common_value = min(v for v, c in counts.items() if c == top)
    repeats = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
    disc = timeline["discontinuities"]
    backward = sum(1 for d in disc if d[3] <= 0)
    gap_us = sum(d[3] - STEP_US for d in disc if d[3] > STEP_US)
    return {
        "row_count": n,
        "min": min(vals),
        "max": max(vals),
        "zero_count": counts.get(0.0, 0),
        "zero_fraction": round(counts.get(0.0, 0) / n, 6),
        "negative_count": sum(1 for v in vals if v < 0),
        "distinct_values": len(counts),
        "most_common_value": most_common_value,
        "most_common_value_fraction": round(top / n, 6),
        "repeat_fraction": round(repeats / max(1, n - 1), 6),
        "first_timestamp": timeline["first_timestamp"],
        "last_timestamp": timeline["last_timestamp"],
        "discontinuity_count": len(disc),
        "backward_jump_count": backward,
        "gap_total_s": round(gap_us / 1e6, 3),
        "regular_step_fraction": round((n - 1 - len(disc)) / max(1, n - 1), 6),
        "recorded_duration_h": round(n / pins.NOMINAL_RATE_HZ / 3600, 4),
        "crlf_rows": timeline["crlf_rows"],
        "lf_rows": timeline["lf_rows"],
        "final_newline": timeline["final_newline"],
        "max_f32_abs_error": timeline["max_f32_abs_error"],
    }


def degenerate_reason(stats: dict) -> str | None:
    if stats["row_count"] < pins.MIN_VALUES:
        return f"only {stats['row_count']} values (< {pins.MIN_VALUES})"
    if stats["distinct_values"] < pins.MIN_DISTINCT_VALUES:
        return f"only {stats['distinct_values']} distinct values"
    if stats["most_common_value_fraction"] > pins.MAX_MOST_COMMON_FRACTION:
        return f"most common value {stats['most_common_value']} covers {stats['most_common_value_fraction']}"
    return None


def self_test() -> None:
    for trailing in (True, False):
        data, expected, disc = synth.good(trailing_newline=trailing)
        values, timeline = parse_eda(io.BytesIO(data))
        assert values.tobytes() == expected, "synthetic good input mis-decoded"
        assert timeline["discontinuities"] == disc, timeline["discontinuities"]
        assert timeline["final_newline"] == trailing
        assert timeline["lf_rows"] == 1
    for label, data in synth.bad():
        try:
            parse_eda(io.BytesIO(data))
        except ParseError:
            continue
        raise AssertionError(f"synthetic bad input accepted: {label}")
    print(f"self-test ok: build parser (2 good variants, {len(synth.bad())} rejected variants)")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--filtered-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--self-test-only", action="store_true")
    args = parser.parse_args()

    self_test()
    if args.self_test_only:
        return 0
    inventory = json.loads((args.download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    by_participant = {row["participant"]: row for row in inventory["eda_files"]}

    series_dir = args.samples_root / pins.SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*.bin"):
        stale.unlink()
    timeline_dir = args.filtered_dir / "timeline"
    timeline_dir.mkdir(parents=True, exist_ok=True)
    for stale in timeline_dir.glob("*.json"):
        stale.unlink()
    args.index.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    for participant, release_path, size, sha in pins.EDA_FILES:
        name = pins.sample_name(participant)
        source = args.download_dir / "eda" / pins.local_name(participant)
        if source.stat().st_size != size or sha256_file(source) != sha or by_participant[participant]["sha256"] != sha:
            raise SystemExit(f"{name}: source size/hash mismatch; rerun download.sh")
        try:
            with source.open("rb") as fh:
                values, timeline = parse_eda(fh)
        except ParseError as exc:
            raise SystemExit(f"{name}: {exc}")
        stats = describe(values, timeline)
        reason = degenerate_reason(stats)
        if reason:
            raise SystemExit(f"{name}: degenerate sample: {reason}")
        raw = values.tobytes()
        out = series_dir / f"{name}.bin"
        out.write_bytes(raw)
        timeline_path = timeline_dir / f"{name}.json"
        timeline_doc = {
            "participant": f"{participant:03d}",
            "source_path": release_path,
            "first_timestamp": timeline["first_timestamp"],
            "nominal_step_us": STEP_US,
            "row_count": stats["row_count"],
            "discontinuity_columns": ["row_index", "previous_timestamp", "timestamp", "delta_us"],
            "discontinuities": timeline["discontinuities"],
        }
        timeline_path.write_text(json.dumps(timeline_doc, indent=1) + "\n", encoding="utf-8")
        row = {
            "dataset_id": pins.DATASET_ID,
            "series_id": pins.SERIES_ID,
            "sample_path": out.relative_to(args.data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "participant": f"{participant:03d}",
            "source_path": release_path,
            "source_sha256": sha,
            "unit": "microsiemens",
            "nominal_rate_hz": pins.NOMINAL_RATE_HZ,
            "timeline_path": timeline_path.relative_to(args.data_root).as_posix(),
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
            **stats,
        }
        rows.append(row)
        print(
            f"{name}: values={len(values)} min={stats['min']} max={stats['max']} zero={stats['zero_fraction']} "
            f"top={stats['most_common_value']}@{stats['most_common_value_fraction']} distinct={stats['distinct_values']} "
            f"repeat={stats['repeat_fraction']} disc={stats['discontinuity_count']} back={stats['backward_jump_count']} "
            f"gap_h={round(stats['gap_total_s'] / 3600, 2)} f32err={stats['max_f32_abs_error']:.3g}"
        )

    with args.index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(row["value_count"] for row in rows)
    middle = len(sizes) // 2
    median = sizes[middle] if len(sizes) % 2 else (sizes[middle - 1] + sizes[middle]) / 2
    aggregate = hashlib.sha256()
    for row in rows:
        aggregate.update(row["sample_sha256"].encode("ascii"))
    total_values = sum(sizes)
    summary = {
        "dataset_id": pins.DATASET_ID,
        "series_id": pins.SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_bytes": 4 * total_values,
        "median_sample_values": median,
        "min_sample_values": sizes[0],
        "max_sample_values": sizes[-1],
        "total_recorded_h": round(total_values / pins.NOMINAL_RATE_HZ / 3600, 3),
        "zero_fraction": round(sum(row["zero_count"] for row in rows) / total_values, 6),
        "max_sample_zero_fraction": max(row["zero_fraction"] for row in rows),
        "max_most_common_value_fraction": max(row["most_common_value_fraction"] for row in rows),
        "discontinuity_count": sum(row["discontinuity_count"] for row in rows),
        "backward_jump_count": sum(row["backward_jump_count"] for row in rows),
        "negative_count": sum(row["negative_count"] for row in rows),
        "max_f32_abs_error": max(row["max_f32_abs_error"] for row in rows),
        "aggregate_sample_sha256": aggregate.hexdigest(),
    }
    (args.filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
