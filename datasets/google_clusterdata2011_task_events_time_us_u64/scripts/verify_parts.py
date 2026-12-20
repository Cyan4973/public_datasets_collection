#!/usr/bin/env python3
"""Independently re-derive and check the clusterdata-2011-2 task_events time samples.

Separate code path from build_parts.py: raw zlib streaming (multi-member
aware), manual byte splitting instead of csv, struct '<Q' packing. Every
sample file must be byte-identical to the re-derived column. Applies the same
missing-value policy as the build (sentinels 0 and 2**63-1 dropped and
counted; every other value a decimal integer inside the part's fixed
trace-time slice and <= 2.6e12; 13 fields per row; non-decreasing file
order with equal values allowed), and checks the index, the stats file,
stray files, constant/degenerate samples and the manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import struct
import tomllib
import zlib
from pathlib import Path

SERIES_ID = "task_event_time_us_u64"
SENTINELS = (0, (1 << 63) - 1)
MAX_VALID_US = 2_600_000_000_000
INDEX_KEYS = (
    "dataset_id",
    "series_id",
    "sample_path",
    "numeric_kind",
    "bit_width",
    "endianness",
    "element_size_bytes",
    "sample_size_bytes",
    "value_count",
)
PART_RE = re.compile(r"^part-(\d{5})-of-00500\.csv\.gz$")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def gzip_lines(path: Path):
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    tail = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 22)
            if not chunk:
                break
            while chunk:
                data = decomp.decompress(chunk)
                if data:
                    parts = (tail + data).split(b"\n")
                    tail = parts.pop()
                    yield from parts
                if decomp.eof:
                    chunk = decomp.unused_data
                    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    chunk = b""
    tail += decomp.flush()
    if tail:
        yield tail


def derive(path: Path, k: int, t0: int, slice_us: int) -> tuple[list[int], dict]:
    lo_b, hi_b = t0 + k * slice_us, t0 + (k + 1) * slice_us
    out: list[int] = []
    rows = dropped0 = dropped_max = equal = 0
    for n, line in enumerate(gzip_lines(path), 1):
        if line.endswith(b"\r"):
            line = line[:-1]
        fields = line.split(b",")
        if len(fields) != 13:
            die(f"{path.name}:{n}: {len(fields)} fields")
        tok = fields[0]
        if not tok or not all(48 <= c <= 57 for c in tok):
            die(f"{path.name}:{n}: non-decimal time {tok!r}")
        rows += 1
        t = int(tok)
        if t == SENTINELS[0]:
            dropped0 += 1
            continue
        if t == SENTINELS[1]:
            dropped_max += 1
            continue
        if t > MAX_VALID_US or t < lo_b or t >= hi_b:
            die(f"{path.name}:{n}: time {t} outside [{lo_b}, {hi_b}) or above {MAX_VALID_US}")
        if out:
            if t < out[-1]:
                die(f"{path.name}:{n}: time decreases {out[-1]} -> {t}")
            if t == out[-1]:
                equal += 1
        out.append(t)
    return out, {
        "rows_read": rows,
        "sentinel_zero_dropped": dropped0,
        "sentinel_max_dropped": dropped_max,
        "equal_adjacent_values": equal,
        "slice_start_us": lo_b,
        "slice_end_us": hi_b,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--trace-start-us", type=int, required=True)
    parser.add_argument("--slice-us", type=int, required=True)
    parser.add_argument("--samples-dir", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--stats", required=True)
    parser.add_argument("--manifest", default="")
    args = parser.parse_args()

    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir).resolve()

    index: dict[int, dict] = {}
    seen_paths: set[str] = set()
    for number, line in enumerate(Path(args.index).read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        missing = [key for key in INDEX_KEYS if key not in row]
        if missing:
            die(f"index line {number}: missing {missing}")
        if row["dataset_id"] != args.dataset_id or row["series_id"] != SERIES_ID:
            die(f"index line {number}: bad dataset/series")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 64, "little", 8):
            die(f"index line {number}: bad type fields")
        if row["sample_size_bytes"] != row["value_count"] * 8:
            die(f"index line {number}: size/value_count mismatch")
        if row["sample_path"] in seen_paths or row["part_index"] in index:
            die(f"index line {number}: duplicate sample")
        seen_paths.add(row["sample_path"])
        index[row["part_index"]] = row
    on_disk = {p.relative_to(data_root).as_posix() for p in samples_dir.rglob("*") if p.is_file()}
    if on_disk != seen_paths:
        die(f"sample files and index disagree: stray={sorted(on_disk - seen_paths)[:5]} missing={sorted(seen_paths - on_disk)[:5]}")

    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    stats_parts = {p["part_index"]: p for p in stats["parts"]}

    parts = []
    for src in args.source:
        m = PART_RE.match(Path(src).name)
        if not m:
            die(f"unexpected source {src}")
        parts.append((int(m.group(1)), Path(src)))
    if sorted(k for k, _ in parts) != sorted(index):
        die("indexed parts differ from the pinned source parts")

    total_bytes = 0
    total_values = 0
    counts = []
    for k, path in parts:
        values, info = derive(path, k, args.trace_start_us, args.slice_us)
        row = index[k]
        label = f"part {k}"
        if len(values) < 1000:
            die(f"{label}: only {len(values)} values")
        stored = (data_root / row["sample_path"]).read_bytes()
        expected = struct.pack(f"<{len(values)}Q", *values)
        if stored != expected:
            die(f"{label}: sample bytes differ from the re-derived time column")
        if hashlib.sha256(stored).hexdigest() != row["sha256"]:
            die(f"{label}: sha256 mismatch")
        back = struct.unpack(f"<{len(stored) // 8}Q", stored)
        lo, hi = min(back), max(back)
        if not lo < hi:
            die(f"{label}: constant sample")
        gaps = [b - a for a, b in zip(back, back[1:])]
        if any(g < 0 for g in gaps):
            die(f"{label}: stored values decrease")
        if len(set(back)) * 10 < len(back):
            die(f"{label}: degenerate sample (fewer than 10% distinct values)")
        checks = {
            "value_count": len(values),
            "min_value": lo,
            "max_value": hi,
            "distinct_values": len(set(back)),
            "median_gap_us": statistics.median(gaps),
            "max_gap_us": max(gaps),
            "source_file": path.name,
            **info,
        }
        for key, want in checks.items():
            if row.get(key) != want:
                die(f"{label}: index {key}={row.get(key)!r}, re-derived {want!r}")
        sp = stats_parts.get(k)
        if sp is None:
            die(f"{label}: missing from stats")
        for key in ("rows_read", "sentinel_zero_dropped", "sentinel_max_dropped", "equal_adjacent_values", "slice_start_us", "slice_end_us"):
            if sp.get(key) != info[key]:
                die(f"{label}: stats {key} disagrees")
        total_bytes += len(stored)
        total_values += len(values)
        counts.append(len(values))
        print(f"verified {label}: values={len(values)} sentinels={info['sentinel_zero_dropped']}+{info['sentinel_max_dropped']} equal_adjacent={info['equal_adjacent_values']}", flush=True)

    if stats["total_bytes"] != total_bytes or stats["total_values"] != total_values or stats["samples"] != len(parts):
        die("stats totals disagree")
    if total_bytes > 1_000_000_000:
        die("primary bytes exceed 1e9")
    if statistics.median(counts) < 1000 or total_values < 10_000:
        die("below acceptance floor")

    if args.manifest:
        manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(series) != 1 or len(manifest["series"]) != 1:
            die("manifest must declare exactly the one primary series")
        s = series[0]
        if s["sample_count"] != len(parts) or s["total_size_bytes"] != total_bytes:
            die(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(parts)}/{total_bytes}")
        if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 64, "little", "primary"):
            die("manifest series type fields disagree")

    print(f"verify ok: samples={len(parts)} values={total_values} bytes={total_bytes} median_values={statistics.median(counts)}")


if __name__ == "__main__":
    main()
