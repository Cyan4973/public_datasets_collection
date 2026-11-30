#!/usr/bin/env python3
"""Validate and build the EcoSIS CABO 2018-2019 leaf R/T spectra (float64).

Subcommands:
  validate  structural check of a downloaded CSV (used by download.sh)
  build     emit one little-endian float64 sample per leaf spectrum row

Pure standard library. Values are parsed with float() directly from the
published decimal strings (R write.csv, <=15 significant digits) and packed
with struct '<d'; nothing is rounded through float32 and nothing is rescaled.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

DATASET_ID = "ecosis_cabo_leaf_reflectance_transmittance_f64"
WAVELENGTHS = [str(w) for w in range(400, 2401)]
N_BANDS = len(WAVELENGTHS)  # 2001
# series_id -> (local CSV name, expected leading metadata column count)
SERIES = {
    "leaf_reflectance_f64": ("ref_spec.csv", 59),
    "leaf_transmittance_f64": ("trans_spec.csv", 39),
}
MISSING_TOKENS = {"", "NA", "NaN", "nan", "Inf", "-Inf", "inf", "-inf"}
# Plausibility envelope for a decimal-fraction leaf R or T. A value outside
# this range means a percent-scaled block or a corrupt cell: fatal, never
# silently rescaled.
ABS_LIMIT = 1.5

csv.field_size_limit(1 << 24)


def read_header_and_rows(path: Path):
    handle = path.open("r", encoding="utf-8", newline="")
    reader = csv.reader(handle)
    header = next(reader)
    return handle, header, reader


def band_offset(header: list[str], expected_meta: int, path: Path) -> int:
    if header[0] != "sample_id":
        raise SystemExit(f"{path}: first column is {header[0]!r}, expected 'sample_id'")
    try:
        offset = header.index("400")
    except ValueError as exc:
        raise SystemExit(f"{path}: no '400' band column") from exc
    if header[offset:] != WAVELENGTHS:
        raise SystemExit(f"{path}: band columns are not exactly 400..2400 at 1 nm ending the header")
    if offset != expected_meta:
        raise SystemExit(f"{path}: {offset} metadata columns before bands, expected {expected_meta}")
    return offset


def classify_row(row: list[str], offset: int):
    """Return (values or None, reason). None means the row is skipped."""
    tokens = row[offset:]
    if len(tokens) != N_BANDS:
        raise SystemExit(f"row {row[:1]} has {len(tokens)} band cells, expected {N_BANDS}")
    missing = sum(1 for t in tokens if t.strip() in MISSING_TOKENS)
    if missing:
        return None, f"missing_band_cells={missing}"
    values = []
    for t in tokens:
        x = float(t)
        if not math.isfinite(x):
            return None, "non_finite"
        if abs(x) > ABS_LIMIT:
            raise SystemExit(f"sample_id={row[0]}: band value {t} outside +-{ABS_LIMIT}; percent scaling or corruption")
        values.append(x)
    return values, ""


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.csv)
    expected_meta = SERIES[args.series][1]
    handle, header, reader = read_header_and_rows(path)
    with handle:
        offset = band_offset(header, expected_meta, path)
        width = len(header)
        rows = 0
        for row in reader:
            if len(row) != width:
                raise SystemExit(f"{path}: data row {rows + 1} has {len(row)} fields, header has {width}")
            rows += 1
    if rows < 1000:
        raise SystemExit(f"{path}: only {rows} data rows; expected about 2,000")
    raw = path.read_bytes()
    if not raw.endswith(b"\r\n"):
        raise SystemExit(f"{path}: file does not end with CRLF; truncated?")
    print(f"validate_ok series={args.series} file={path.name} rows={rows} meta_columns={offset} bands={N_BANDS}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    stats: dict = {"dataset_id": DATASET_ID, "series": {}}
    for series_id, (csv_name, expected_meta) in SERIES.items():
        out_dir = samples_root / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.bin"):
            stale.unlink()
        handle, header, reader = read_header_and_rows(downloads / csv_name)
        seen_ids: dict[str, int] = {}
        seen_hash: dict[str, str] = {}
        skipped = []
        dup_ids = []
        dup_vectors = []
        near_copies = 0
        min_consecutive_maxdiff = None
        prev = None
        emitted = 0
        total_bytes = 0
        gmin = math.inf
        gmax = -math.inf
        neg_values = 0
        with handle:
            offset = band_offset(header, expected_meta, downloads / csv_name)
            for row_number, row in enumerate(reader, start=1):
                if len(row) != len(header):
                    raise SystemExit(f"{csv_name}: row {row_number} has {len(row)} fields, header has {len(header)}")
                sample_id = row[0].strip()
                if not sample_id or not sample_id.isdigit():
                    raise SystemExit(f"{csv_name}: row {row_number} has malformed sample_id {row[0]!r}")
                values, reason = classify_row(row, offset)
                if values is None:
                    skipped.append({"row": row_number, "sample_id": sample_id, "reason": reason})
                    continue
                payload = struct.pack(f"<{N_BANDS}d", *values)
                digest = hashlib.sha256(payload).hexdigest()
                if digest in seen_hash:
                    dup_vectors.append({"row": row_number, "sample_id": sample_id, "same_as": seen_hash[digest]})
                    skipped.append({"row": row_number, "sample_id": sample_id, "reason": "exact_duplicate_spectrum"})
                    continue
                if sample_id in seen_ids:
                    dup_ids.append({"row": row_number, "sample_id": sample_id, "first_row": seen_ids[sample_id]})
                seen_ids.setdefault(sample_id, row_number)
                seen_hash[digest] = f"row{row_number}:{sample_id}"
                if len(set(values)) < 100 or max(values) - min(values) < 1e-3:
                    raise SystemExit(f"{csv_name}: sample_id={sample_id} is degenerate")
                if prev is not None:
                    maxdiff = max(abs(a - b) for a, b in zip(values, prev))
                    if min_consecutive_maxdiff is None or maxdiff < min_consecutive_maxdiff:
                        min_consecutive_maxdiff = maxdiff
                    if maxdiff < 1e-4:
                        near_copies += 1
                prev = values
                name = f"r{row_number:05d}_{sample_id}.bin"
                path = out_dir / name
                path.write_bytes(payload)
                smin = min(values)
                smax = max(values)
                gmin = min(gmin, smin)
                gmax = max(gmax, smax)
                neg_values += sum(1 for v in values if v < 0)
                emitted += 1
                total_bytes += len(payload)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": series_id,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": N_BANDS,
                    "source_file": csv_name,
                    "source_row": row_number,
                    "sample_id": sample_id,
                    "wavelength_start_nm": 400,
                    "wavelength_step_nm": 1,
                    "min": smin,
                    "max": smax,
                    "sha256": digest,
                })
        stats["series"][series_id] = {
            "source_file": csv_name,
            "data_rows": row_number,
            "emitted": emitted,
            "total_bytes": total_bytes,
            "skipped_count": len(skipped),
            "skipped": skipped,
            "duplicate_sample_ids": dup_ids,
            "exact_duplicate_spectra": dup_vectors,
            "consecutive_near_copies_maxdiff_lt_1e-4": near_copies,
            "min_consecutive_maxdiff": min_consecutive_maxdiff,
            "value_min": gmin,
            "value_max": gmax,
            "negative_values": neg_values,
        }
        print(f"series={series_id} rows={row_number} emitted={emitted} skipped={len(skipped)} "
              f"dup_ids={len(dup_ids)} dup_vectors={len(dup_vectors)} near_copies={near_copies} "
              f"min={gmin!r} max={gmax!r} negatives={neg_values} bytes={total_bytes}")
        if emitted == 0:
            raise SystemExit(f"{series_id}: no samples emitted")

    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(index_rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_total samples={stats['sample_count']} bytes={stats['total_size_bytes']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--csv", required=True)
    v.add_argument("--series", required=True, choices=sorted(SERIES))
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    args = parser.parse_args()
    return {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
