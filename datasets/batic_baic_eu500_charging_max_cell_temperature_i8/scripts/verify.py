#!/usr/bin/env python3
"""Independent re-derivation of the int8 max-cell-temperature samples.

Re-extracts every archive with `bsdtar -xf` into its own fresh directory, checks
the CSV against the CRC32/size read from the RAR5 header (not from build
output), parses the CSV with plain line splitting and regex integer matching
(not the csv module), applies the same missing-value policy as build.py, and
requires byte-identical sample files, a consistent samples.jsonl, manifest
totals that match the realized output, the repository floors, and no constant
or degenerate series.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rar5  # noqa: E402

DATASET_ID = "batic_baic_eu500_charging_max_cell_temperature_i8"
SERIES_ID = "max_cell_temperature_i8"
INT_RE = re.compile(r"-?[0-9]+")
MISSING = {"", "nan", "NaN", "NAN"}
HEADER = ",record_time,soc,pack_voltage (V),charge_current (A),max_cell_voltage (V),min_cell_voltage (V),max_temperature (\u2103),min_temperature (\u2103),available_energy (kw),available_capacity (Ah)"
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def rederive(archive: Path, pack: int, work: Path) -> tuple[bytes, int, int, int]:
    entries = rar5.read_entries(str(archive))
    if len(entries) != 1 or entries[0]["name"] != f"#{pack}.csv":
        fail(f"{archive.name}: unexpected RAR5 entries {entries}")
    entry = entries[0]
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        subprocess.run(["bsdtar", "-xf", str(archive), "-C", str(work)], check=True)
        if os.listdir(work) != [entry["name"]]:
            fail(f"{archive.name}: extracted {os.listdir(work)}")
        raw = (work / entry["name"]).read_bytes()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if len(raw) != entry["unpacked_size"] or zlib.crc32(raw) != entry["crc32"]:
        fail(f"{archive.name}: extracted CSV does not match RAR5 size/CRC32")
    text = raw.decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if lines[0] != HEADER:
        fail(f"{archive.name}: header {lines[0]!r}")
    names = lines[0].split(",")
    imax = names.index("max_temperature (\u2103)")
    imin = names.index("min_temperature (\u2103)")
    out = bytearray()
    missing = dropout = 0
    for n, line in enumerate(lines[1:], 1):
        cells = line.split(",")
        if len(cells) != len(names):
            fail(f"{archive.name}: row {n} has {len(cells)} cells")
        a = cells[imax].strip()
        if a in MISSING:
            missing += 1
            continue
        if not INT_RE.fullmatch(a):
            fail(f"{archive.name}: row {n} max_temperature {a!r} is not an integer")
        v = int(a)
        b = cells[imin].strip()
        if v == 0 and b not in MISSING and INT_RE.fullmatch(b) and int(b) == 0:
            dropout += 1
            continue
        if v < -128 or v > 127:
            fail(f"{archive.name}: row {n} value {v} outside int8")
        out.append(v & 0xFF)
    rows = len(lines) - 1
    if dropout > 0.001 * rows:
        fail(f"{archive.name}: {dropout} dropout rows of {rows}")
    return bytes(out), rows, missing, dropout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    recipe = Path(__file__).resolve().parent.parent
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("expected exactly one primary series")
    ser = series[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("int", 8, "little"):
        fail("series type mismatch")

    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / ser["output_path"]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 20:
        fail(f"index has {len(rows)} rows, want 20")
    expected_files = {f"pack_{k:02d}.bin" for k in range(1, 21)}
    actual_files = {p.name for p in sample_dir.iterdir()}
    if actual_files != expected_files:
        fail(f"sample directory mismatch: extra={sorted(actual_files - expected_files)} missing={sorted(expected_files - actual_files)}")

    work_root = data_root / "extracted" / DATASET_ID / "verify"
    counts = []
    total_missing = total_dropout = 0
    lo, hi = 127, -128
    for k, row in zip(range(1, 21), rows):
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index row {k} lacks {key}")
        want_path = f"{ser['output_path'].rstrip('/')}/pack_{k:02d}.bin"
        if row["sample_path"] != want_path or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"index row {k} identity mismatch: {row}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 8, "little", 1):
            fail(f"index row {k} type mismatch")
        data, nrows, missing, dropout = rederive(download_dir / f"#{k}.rar", k, work_root / f"pack_{k:02d}")
        stored = (data_root / row["sample_path"]).read_bytes()
        if stored != data:
            fail(f"pack {k}: stored sample differs from independent re-derivation")
        if row["sample_size_bytes"] != len(stored) or row["value_count"] != len(stored):
            fail(f"pack {k}: index size/count mismatch")
        vals = [b - 256 if b > 127 else b for b in stored]
        vmin, vmax = min(vals), max(vals)
        distinct = len(set(vals))
        if distinct < 2 or vmin == vmax:
            fail(f"pack {k}: constant series")
        if row.get("min") != vmin or row.get("max") != vmax or row.get("distinct_values") != distinct:
            fail(f"pack {k}: index min/max/distinct mismatch")
        changes = sum(1 for a, b in zip(stored, stored[1:]) if a != b)
        if changes < 100:
            fail(f"pack {k}: only {changes} value changes (degenerate)")
        counts.append(len(stored))
        total_missing += missing
        total_dropout += dropout
        lo, hi = min(lo, vmin), max(hi, vmax)
        print(f"pack {k:2d}: ok rows={nrows} values={len(stored)} missing={missing} dropout={dropout} "
              f"range={vmin}..{vmax} distinct={distinct} changes={changes}", flush=True)
    shutil.rmtree(work_root, ignore_errors=True)

    total = sum(counts)
    if ser["sample_count"] != len(counts) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(counts)}/{total}")
    if total < 10000:
        fail("below primary floor")
    if statistics.median(counts) < 1000:
        fail("median sample below 1,000 values")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok: samples={len(counts)} values={total} bytes={total} median={statistics.median(counts)} "
          f"missing_dropped={total_missing} dropout_dropped={total_dropout} range={lo}..{hi}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
