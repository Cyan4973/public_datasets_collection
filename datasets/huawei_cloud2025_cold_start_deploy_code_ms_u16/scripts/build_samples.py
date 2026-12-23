#!/usr/bin/env python3
"""Build uint16 deployCodeCost (ms) samples from the Huawei 2025 cold-start zips.

Usage: build_samples.py <data_root>

One sample = the deployCodeCost column of one region-day member
R<k>/day_<dd>.csv, in native row order, as little-endian uint16 milliseconds
(round(seconds * 1000), asserted to lie on the exact 1 ms lattice).
Members are enumerated from each zip's central directory and streamed with
zipfile + csv; nothing is extracted to disk.
"""
import collections
import csv
import hashlib
import io
import json
import math
import re
import shutil
import statistics
import sys
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "huawei_cloud2025_cold_start_deploy_code_ms_u16"
SERIES_ID = "deploy_code_cost_ms_u16"
REGIONS = ["R1", "R2", "R3", "R4", "R5"]
FIELD = "deployCodeCost"
EXPECTED_COLUMNS = 12
LATTICE_TOL = 1e-6
U16_MAX = 65535
# Missing-value policy shared with verify_samples.py: blank, NaN/Inf,
# negative, off-lattice and >65535 ms cells are dropped and counted; the build
# fails if they exceed a trace (0.1% of all rows, or 1% of any one file).
MAX_DROP_FRACTION_TOTAL = 1e-3
MAX_DROP_FRACTION_FILE = 1e-2
DROP_REASONS = ["blank", "nan_or_inf", "negative", "off_lattice", "over_u16"]


def fail(message: str) -> None:
    raise SystemExit(f"build_samples: {message}")


def convert(token: str):
    """Return (ms, None) for a kept cell or (None, reason) for a dropped one."""
    text = token.strip()
    if text == "":
        return None, "blank"
    try:
        x = float(text)
    except ValueError:
        fail(f"unparseable {FIELD} token {token!r}")
    if not math.isfinite(x):
        return None, "nan_or_inf"
    if x < 0:
        return None, "negative"
    scaled = x * 1000.0
    ms = round(scaled)
    if abs(scaled - ms) >= LATTICE_TOL:
        return None, "off_lattice"
    if ms > U16_MAX:
        return None, "over_u16"
    return ms, None


def main() -> None:
    data_root = Path(sys.argv[1])
    download_dir = data_root / "downloads" / DATASET_ID
    inventory_path = download_dir / "download_inventory.json"
    if not inventory_path.is_file():
        fail(f"missing {inventory_path}; run download.sh first")
    inventory = json.loads(inventory_path.read_text())
    if not inventory.get("validated"):
        fail("download_inventory.json is not marked validated")
    inv_regions = {r["region"]: r for r in inventory["resources"]}
    if sorted(inv_regions) != REGIONS:
        fail(f"inventory regions {sorted(inv_regions)} != {REGIONS}")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if sample_dir.parent.exists():
        shutil.rmtree(sample_dir.parent)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    file_stats = []
    region_stats = {}
    header_ref = None
    total_rows = 0
    total_drops = collections.Counter()

    for region in REGIONS:
        zip_path = download_dir / f"{region}.zip"
        if not zip_path.is_file():
            fail(f"missing {zip_path}")
        if zip_path.stat().st_size != inv_regions[region]["bytes"]:
            fail(f"{zip_path.name}: size differs from download_inventory.json")
        member_re = re.compile(rf"^{region}/day_(\d{{2}})\.csv$")
        region_counter = collections.Counter()
        region_values = 0
        with zipfile.ZipFile(zip_path) as zf:
            members = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                match = member_re.match(info.filename)
                if not match:
                    fail(f"{zip_path.name}: unexpected member {info.filename!r}")
                members.append((int(match.group(1)), info))
            members.sort(key=lambda item: item[0])
            if [d for d, _ in members] != list(range(31)):
                fail(f"{zip_path.name}: day members {[d for d, _ in members]} != 0..30")
            for day, info in members:
                values = array("H")
                drops = collections.Counter()
                rows = 0
                time_decreases = 0
                prev_time = None
                with zf.open(info) as raw:
                    reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                    header = next(reader)
                    if header_ref is None:
                        header_ref = header
                        if len(header) != EXPECTED_COLUMNS or FIELD not in header:
                            fail(f"unexpected header {header}")
                    elif header != header_ref:
                        fail(f"{info.filename}: header {header} differs from {header_ref}")
                    col = header.index(FIELD)
                    time_col = header.index("time")
                    day_col = header.index("day")
                    for row in reader:
                        if len(row) != EXPECTED_COLUMNS:
                            fail(f"{info.filename}: row {rows + 2} has {len(row)} columns")
                        rows += 1
                        if row[day_col] != str(day):
                            fail(f"{info.filename}: row {rows + 1} day {row[day_col]!r} != {day}")
                        try:
                            t = float(row[time_col])
                        except ValueError:
                            t = None
                        if t is not None and prev_time is not None and t < prev_time:
                            time_decreases += 1
                        if t is not None:
                            prev_time = t
                        ms, reason = convert(row[col])
                        if reason is not None:
                            drops[reason] += 1
                        else:
                            values.append(ms)
                n_drop = sum(drops.values())
                if rows == 0:
                    fail(f"{info.filename}: no data rows")
                if n_drop > MAX_DROP_FRACTION_FILE * rows:
                    fail(f"{info.filename}: {n_drop}/{rows} dropped cells {dict(drops)} exceed 1%")
                if len(values) < 2 or min(values) == max(values):
                    fail(f"{info.filename}: degenerate sample ({len(values)} values)")
                if sys.byteorder != "little":
                    values.byteswap()
                payload = values.tobytes()
                name = f"{region}_day_{day:02d}.bin"
                out_path = sample_dir / name
                out_path.write_bytes(payload)
                rel = out_path.relative_to(data_root).as_posix()
                vmin, vmax = min(values), max(values)
                index_rows.append(
                    {
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_path": rel,
                        "numeric_kind": "uint",
                        "bit_width": 16,
                        "endianness": "little",
                        "element_size_bytes": 2,
                        "sample_size_bytes": len(payload),
                        "value_count": len(values),
                        "region": region,
                        "day": day,
                        "source_member": f"{region}.zip:{info.filename}",
                        "source_rows": rows,
                        "dropped_cells": n_drop,
                        "min": vmin,
                        "max": vmax,
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }
                )
                region_counter.update(values)
                region_values += len(values)
                total_rows += rows
                total_drops.update(drops)
                file_stats.append(
                    {
                        "member": f"{region}/day_{day:02d}.csv",
                        "rows": rows,
                        "kept": len(values),
                        "drops": {r: drops.get(r, 0) for r in DROP_REASONS},
                        "time_decreases": time_decreases,
                        "min": vmin,
                        "max": vmax,
                    }
                )
                print(f"{info.filename}: rows={rows} kept={len(values)} drops={dict(drops)} min={vmin} max={vmax}")
        top = region_counter.most_common(5)
        region_stats[region] = {
            "values": region_values,
            "distinct": len(region_counter),
            "top_values": [[v, c, round(c / region_values, 4)] for v, c in top],
            "max": max(region_counter),
        }
        print(f"{region}: values={region_values} distinct={len(region_counter)} top={region_stats[region]['top_values']}")

    n_drop_total = sum(total_drops.values())
    if n_drop_total > MAX_DROP_FRACTION_TOTAL * total_rows:
        fail(f"{n_drop_total}/{total_rows} dropped cells {dict(total_drops)} exceed 0.1% of all rows")

    counts = sorted(r["value_count"] for r in index_rows)
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "source_rows": total_rows,
        "values": sum(counts),
        "bytes": 2 * sum(counts),
        "drops": {r: total_drops.get(r, 0) for r in DROP_REASONS},
        "sample_value_counts": {
            "min": counts[0],
            "p10": counts[len(counts) // 10],
            "median": statistics.median(counts),
            "p90": counts[(9 * len(counts)) // 10],
            "max": counts[-1],
        },
        "regions": region_stats,
        "files": file_stats,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(
        f"samples={len(index_rows)} values={sum(counts)} bytes={2 * sum(counts)} "
        f"source_rows={total_rows} drops={dict(total_drops)} value_counts={stats['sample_value_counts']}"
    )


if __name__ == "__main__":
    main()
