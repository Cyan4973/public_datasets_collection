#!/usr/bin/env python3
"""Independent re-derivation of the NGSIM Global_X/Global_Y passage samples.

Re-reads the local pages, groups rows into per-vehicle runs, removes exact
duplicate rows, splits runs at any (global_time, frame_id) step other than
(+100 ms, +1), applies the same >= 100-frame and non-constant-axis rules, and
rebuilds each expected sample from integer milli-feet (n / 1000, the correctly
rounded binary64). Every expected sample must exist with identical bytes, the
index must describe it exactly, there must be no extra sample files, and the
manifest totals must match the realized output.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "dot_ngsim_freeway_vehicle_trajectory_xy_f64"
SERIES_ID = "ngsim_freeway_global_xy_f64"
TAGS = {"us-101": "us101", "i-80": "i80"}
EXPECTED_ROWS = {"us-101": 4802933, "i-80": 4566387}
EXPECTED_EXACT_DUPLICATES = {"us-101": 704000, "i-80": 0}
MIN_FRAMES = 100
DEC_RE = re.compile(r"^([0-9]+)(?:\.([0-9]{1,3}))?$")
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}", file=sys.stderr)
    if len(errors) > 50:
        raise SystemExit("too many errors")


def millifeet(text: str) -> int:
    m = DEC_RE.match(text)
    if not m:
        raise SystemExit(f"bad decimal {text!r}")
    frac = (m.group(2) or "").ljust(3, "0")
    return int(m.group(1)) * 1000 + int(frac)


def vehicle_runs(location: str, page_dir: Path, counters: dict):
    """Yield (vehicle_id, rows) for each contiguous block of one vehicle_id."""
    current_v = None
    block: list[tuple] = []
    for page in sorted(page_dir.glob("page_*.csv")):
        with page.open(newline="", encoding="utf-8") as fh:
            rd = csv.reader(fh)
            next(rd)
            for rec in rd:
                counters["rows"] += 1
                v = int(rec[1])
                item = (int(rec[3]), int(rec[2]), millifeet(rec[4]), millifeet(rec[5]))
                if v != current_v:
                    if block:
                        yield current_v, block
                    current_v, block = v, []
                block.append(item)
    if block:
        yield current_v, block


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    page_root = data_root / "downloads" / DATASET_ID / "pages"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    index: dict[str, dict] = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["sample_path"] in index:
            err(f"duplicate index row {row['sample_path']}")
        index[row["sample_path"]] = row
    on_disk = {str(p.relative_to(data_root)) for p in sample_dir.glob("*")}
    if on_disk != set(index):
        err(f"sample files and index disagree: {len(on_disk - set(index))} extra files, {len(set(index) - on_disk)} missing files")

    seen: set[str] = set()
    hashes: dict[str, str] = {}
    for location, tag in TAGS.items():
        counters = {"rows": 0, "dups": 0, "short": 0, "constant": 0, "kept": 0}
        for v, block in vehicle_runs(location, page_root / location, counters):
            # block is in (global_time, :id) order from the keyset download.
            dedup: list[tuple] = []
            for item in block:
                if dedup and dedup[-1][0] == item[0]:
                    if dedup[-1] == item:
                        counters["dups"] += 1
                        continue
                    err(f"{location} vehicle {v}: conflicting rows at global_time {item[0]}")
                    continue
                if dedup and item[0] < dedup[-1][0]:
                    err(f"{location} vehicle {v}: global_time not ascending")
                dedup.append(item)
            cuts = [0]
            for i in range(1, len(dedup)):
                if (dedup[i][0] - dedup[i - 1][0], dedup[i][1] - dedup[i - 1][1]) != (100, 1):
                    cuts.append(i)
            cuts.append(len(dedup))
            for a, b in zip(cuts, cuts[1:]):
                part = dedup[a:b]
                if len(part) < MIN_FRAMES:
                    counters["short"] += 1
                    continue
                if len({p[2] for p in part}) == 1 or len({p[3] for p in part}) == 1:
                    counters["constant"] += 1
                    continue
                values: list[float] = []
                for p in part:
                    values.append(p[2] / 1000)
                    values.append(p[3] / 1000)
                expected = struct.pack(f"<{len(values)}d", *values)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{tag}_veh{v:04d}_t{part[0][0]}.bin"
                seen.add(rel)
                counters["kept"] += 1
                row = index.get(rel)
                if row is None:
                    err(f"missing index row for {rel}")
                    continue
                path = data_root / rel
                if not path.is_file() or path.read_bytes() != expected:
                    err(f"sample bytes differ from re-derivation: {rel}")
                    continue
                digest = hashlib.sha256(expected).hexdigest()
                if digest in hashes:
                    err(f"identical payloads {rel} and {hashes[digest]}")
                hashes[digest] = rel
                want = {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(expected),
                    "value_count": len(values),
                    "role": "primary",
                    "location": location,
                    "vehicle_id": v,
                    "frame_id_start": part[0][1],
                    "global_time_start_ms": part[0][0],
                    "frame_count": len(part),
                    "min_value": min(values),
                    "max_value": max(values),
                    "global_x_min": min(values[0::2]),
                    "global_x_max": max(values[0::2]),
                    "global_y_min": min(values[1::2]),
                    "global_y_max": max(values[1::2]),
                    "sha256": digest,
                }
                for key, val in want.items():
                    if row.get(key) != val:
                        err(f"{rel}: index {key}={row.get(key)!r} expected {val!r}")
        if counters["rows"] != EXPECTED_ROWS[location]:
            err(f"{location}: {counters['rows']} rows != {EXPECTED_ROWS[location]}")
        if counters["dups"] != EXPECTED_EXACT_DUPLICATES[location]:
            err(f"{location}: {counters['dups']} exact duplicates != {EXPECTED_EXACT_DUPLICATES[location]}")
        if counters["kept"] == 0:
            err(f"{location}: no passages kept")
        print(f"verify location={location} " + " ".join(f"{k}={v}" for k, v in counters.items()))

    if seen != set(index):
        err(f"index has {len(set(index) - seen)} rows not re-derived; {len(seen - set(index))} re-derived samples not indexed")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        err("manifest must declare exactly one series ngsim_freeway_global_xy_f64")
    else:
        s = series[0]
        total = sum(r["sample_size_bytes"] for r in index.values())
        if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
            err(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
    counts = sorted(r["value_count"] for r in index.values())
    if counts:
        median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
        print(f"verify samples={len(counts)} values={sum(counts)} median_values={median}")
        if median < 1000 or sum(counts) < 10000:
            err("primary floor not met")
    if errors:
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


if __name__ == "__main__":
    main()
