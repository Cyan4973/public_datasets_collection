#!/usr/bin/env python3
"""OpenKBP head-and-neck IMRT dose.csv validation and sample builder.

Pure standard library. Subcommands:

  validate --downloads DIR --list TSV --sha256-out FILE
      Semantic validation of every downloaded dose.csv (run by download.sh).
  build --downloads DIR --list TSV --data-root DIR --dataset-id ID --series-id SID
      Emit one little-endian float64 sample per patient plus samples.jsonl.

Each upstream dose.csv is a pandas sparse-vector dump: a header line ",data"
followed by "<raveled voxel index>,<dose in Gy>" rows for the nonzero part of
the 128x128x128 dose grid, in ascending voxel-index order. Doses are printed
with 1 to 3 decimals. The dose column is parsed with float() (correctly
rounded decimal -> binary64, the same value pandas.read_csv yields upstream)
and written as '<d' in the stored row order. The voxel index is validated but
not emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

GRID_VOXELS = 128 * 128 * 128
MAX_DOSE_GY = 100.0
HEADER = ",data"
INDEX_RE = re.compile(r"0|[1-9][0-9]*")
DOSE_RE = re.compile(r"(?:0|[1-9][0-9]*)\.[0-9]{1,3}")
LFS_PREFIX = b"version https://git-lfs"
MIN_ROWS = 1000


def read_list(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ["patient", "split", "size_bytes", "git_blob_sha1"]:
        raise SystemExit(f"unexpected list header in {path}")
    for line in lines[1:]:
        patient, split, size, blob = line.split("\t")
        rows.append({"patient": patient, "split": split, "size_bytes": int(size), "git_blob_sha1": blob})
    if len(rows) != 340 or len({r["patient"] for r in rows}) != 340:
        raise SystemExit(f"expected 340 distinct patients in {path}, found {len(rows)}")
    return rows


def local_file(downloads: Path, row: dict) -> Path:
    return downloads / row["split"] / row["patient"] / "dose.csv"


def parse_dose_csv(raw: bytes, label: str) -> tuple[list[float], dict]:
    """Strictly parse one dose.csv; any deviation is fatal."""
    if raw.startswith(LFS_PREFIX):
        raise SystemExit(f"{label}: Git LFS pointer instead of data")
    if not raw.endswith(b"\n"):
        raise SystemExit(f"{label}: truncated (no final newline)")
    text = raw.decode("ascii")
    lines = text.split("\n")
    lines.pop()  # trailing empty string after the final newline
    if not lines or lines[0] != HEADER:
        raise SystemExit(f"{label}: header {lines[0] if lines else ''!r} != {HEADER!r}")
    values: list[float] = []
    prev = -1
    zero = 0
    decimals = [0, 0, 0, 0]
    for number, line in enumerate(lines[1:], 2):
        parts = line.split(",")
        if len(parts) != 2 or not INDEX_RE.fullmatch(parts[0]) or not DOSE_RE.fullmatch(parts[1]):
            raise SystemExit(f"{label}:{number}: malformed row {line!r}")
        index = int(parts[0])
        if index <= prev or index >= GRID_VOXELS:
            raise SystemExit(f"{label}:{number}: voxel index {index} not strictly ascending within the 128^3 grid")
        prev = index
        value = float(parts[1])
        if not (0.0 <= value <= MAX_DOSE_GY) or not math.isfinite(value):
            raise SystemExit(f"{label}:{number}: dose {value} outside [0, {MAX_DOSE_GY}] Gy")
        if value == 0.0:
            zero += 1
        decimals[len(parts[1]) - parts[1].index(".") - 1] += 1
        values.append(value)
    if len(values) < MIN_ROWS:
        raise SystemExit(f"{label}: only {len(values)} dose rows")
    if max(values) == min(values):
        raise SystemExit(f"{label}: constant dose distribution")
    info = {
        "voxel_count": len(values),
        "zero_dose_rows": zero,
        "decimals_1": decimals[1],
        "decimals_2": decimals[2],
        "decimals_3": decimals[3],
        "first_voxel_index": int(lines[1].split(",")[0]),
        "last_voxel_index": prev,
    }
    return values, info


def git_blob_sha1(raw: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def cmd_validate(args) -> None:
    rows = read_list(Path(args.list))
    downloads = Path(args.downloads)
    total_rows = 0
    total_bytes = 0
    sums = []
    for row in rows:
        path = local_file(downloads, row)
        raw = path.read_bytes()
        label = f"{row['split']}/{row['patient']}/dose.csv"
        if len(raw) != row["size_bytes"]:
            raise SystemExit(f"{label}: size {len(raw)} != pinned {row['size_bytes']}")
        if git_blob_sha1(raw) != row["git_blob_sha1"]:
            raise SystemExit(f"{label}: git blob SHA-1 mismatch")
        values, _ = parse_dose_csv(raw, label)
        total_rows += len(values)
        total_bytes += len(raw)
        sums.append(f"{hashlib.sha256(raw).hexdigest()}  {row['split']}/{row['patient']}/dose.csv")
    Path(args.sha256_out).write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(f"semantic_validation=ok files={len(rows)} bytes={total_bytes} dose_rows={total_rows}")


def cmd_build(args) -> None:
    rows = read_list(Path(args.list))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    dataset_id = args.dataset_id
    series_id = args.series_id
    sample_dir = data_root / "samples" / dataset_id / series_id
    index_path = data_root / "index" / dataset_id / "samples.jsonl"
    stats_path = data_root / "filtered" / dataset_id / "ingest_stats.json"
    for directory in (sample_dir, index_path.parent, stats_path.parent):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    index_lines = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "zero_dose_rows": 0, "per_split": {}}
    for row in rows:
        path = local_file(downloads, row)
        raw = path.read_bytes()
        label = f"{row['split']}/{row['patient']}/dose.csv"
        if len(raw) != row["size_bytes"] or git_blob_sha1(raw) != row["git_blob_sha1"]:
            raise SystemExit(f"{label}: local file does not match the pinned size/blob SHA-1; rerun download.sh")
        values, info = parse_dose_csv(raw, label)
        payload = struct.pack(f"<{len(values)}d", *values)
        stored = struct.unpack(f"<{len(values)}d", payload)
        name = f"{row['split'].removesuffix('-pats')}_{row['patient']}.bin"
        out = sample_dir / name
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        tmp.replace(out)
        record = {
            "dataset_id": dataset_id,
            "series_id": series_id,
            "role": "primary",
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "natural_record_kind": "one_patient_complete_openkbp_dose_distribution",
            "min": min(stored),
            "max": max(stored),
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
            "source_path": f"provided-data/{row['split']}/{row['patient']}/dose.csv",
            "source_git_blob_sha1": row["git_blob_sha1"],
            "split": row["split"],
            "patient": row["patient"],
            **info,
        }
        index_lines.append(json.dumps(record, sort_keys=True))
        totals["samples"] += 1
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["zero_dose_rows"] += info["zero_dose_rows"]
        split = totals["per_split"].setdefault(row["split"], {"samples": 0, "values": 0})
        split["samples"] += 1
        split["values"] += len(values)
    index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    stats_path.write_text(json.dumps(totals, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build=ok samples={totals['samples']} values={totals['values']} bytes={totals['bytes']}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--downloads", required=True)
    v.add_argument("--list", required=True)
    v.add_argument("--sha256-out", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--list", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--dataset-id", required=True)
    b.add_argument("--series-id", required=True)
    args = parser.parse_args()
    {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
