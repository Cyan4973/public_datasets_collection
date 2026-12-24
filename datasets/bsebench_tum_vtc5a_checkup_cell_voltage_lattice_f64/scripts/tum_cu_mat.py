#!/usr/bin/env python3
"""Decode TUM VTC5A check-up MAT v5 files (Wildfeuer et al. 2023, CU_Dynamic).

Pure standard library. Subcommands:
  selftest   round-trip the MAT v5 parser on synthetic files
  preflight  validate evidence files, mirror tree, source checksums and MAT payloads
  build      emit one little-endian float64 sample of Dataset.U per check-up file
  verify     re-decode every source and compare against samples, index and manifest
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import struct
import sys
import tempfile
import tomllib
import zlib


DATASET_ID = "bsebench_tum_vtc5a_checkup_cell_voltage_lattice_f64"
SERIES_ID = "cell_terminal_voltage_f64"
REVISION = "45f98f1a2b38b304db6348fb510249b6d0c8590d"
REPO_PREFIX = "source/m1713382/Data_publication/CU_Dynamic/"
CHECKSUM_PREFIX = "source/m1713382/"
EXPECTED_SELECTED = 198
EXPECTED_SOURCE_BYTES = 379_202_316
EXPECTED_EXCLUDED = 1
# Realized value total at the pinned revision; None until the first build pins it.
EXPECTED_TOTAL_VALUES: int | None = 11710633
EVIDENCE = {
    "upstream_readme": ("Readme.txt", 8_292, "22e8609a8dfabf70784d4bc418a427a8b222f4ca3c0ed5d69f6b777df1ee292e"),
    "upstream_readme_update": ("Readme_update.txt", 2_552, "63d02ea18dbf822769caa214c0ca2e2c7210b1d50129b85e4b67c9985b4a090a"),
    "mirror_card": ("mirror_README.md", 3_170, "6ce03bb66ffba6eb13f2ef9e5883a2867c4a1741b7986360b211a929ba167a33"),
    "mirror_provenance": ("BSEBENCH_SOURCE.json", 2_608, "c12962f2d09911389a08ad9f20d0612cf7d0da4189040718ac1937c3a4c8a8ce"),
    "source_checksums": ("checksums.sha256", 1_146_246, "f5ce50f798cc4f27bdbdbe4b0500bbba053091cdbb7b7add9ceb3ea014631f64"),
}
TREE_NAME = f"hf_tree_CU_Dynamic_{REVISION}.json"

# Acceptance thresholds shared by preflight, build and verify.
V_MIN, V_MAX = 2.0, 4.5
MIN_VALUES_PER_FILE = 1_000
MIN_DISTINCT_PER_FILE = 500
MAX_TOP_VALUE_FRACTION = 0.80

# MAT v5 constants.
MI_INT8, MI_UINT8, MI_INT16, MI_UINT16, MI_INT32, MI_UINT32 = 1, 2, 3, 4, 5, 6
MI_SINGLE, MI_DOUBLE, MI_INT64, MI_UINT64 = 7, 9, 12, 13
MI_MATRIX, MI_COMPRESSED, MI_UTF8, MI_UTF16, MI_UTF32 = 14, 15, 16, 17, 18
MX_CELL, MX_STRUCT, MX_OBJECT, MX_CHAR, MX_SPARSE, MX_DOUBLE = 1, 2, 3, 4, 5, 6
MX_UINT8, MX_OPAQUE = 9, 17
FLAG_COMPLEX = 0x0800


class MatError(ValueError):
    pass


# ---------------------------------------------------------------- MAT parser

def iter_elements(data: bytes, *, top_level: bool = False):
    """Yield (type, payload) for consecutive MAT v5 data elements.

    Handles the packed small-data-element form (upper 16 bits of the first
    tag word hold the byte count, 1..4 data bytes in the same 8 bytes) and
    8-byte padding. Top-level miCOMPRESSED elements are not padded.
    """
    offset = 0
    size_total = len(data)
    while offset < size_total:
        if size_total - offset < 8:
            if any(data[offset:]):
                raise MatError("nonzero trailing bytes after last MAT element")
            return
        word = struct.unpack_from("<I", data, offset)[0]
        if word >> 16:
            element_type = word & 0xFFFF
            nbytes = word >> 16
            if nbytes > 4:
                raise MatError(f"invalid small data element size {nbytes}")
            yield element_type, data[offset + 4:offset + 4 + nbytes]
            offset += 8
            continue
        element_type = word
        nbytes = struct.unpack_from("<I", data, offset + 4)[0]
        start = offset + 8
        if start + nbytes > size_total:
            raise MatError(f"truncated MAT element type={element_type} size={nbytes}")
        yield element_type, data[start:start + nbytes]
        if top_level and element_type == MI_COMPRESSED:
            offset = start + nbytes
        else:
            offset = start + ((nbytes + 7) // 8) * 8


def inflate(payload: bytes) -> bytes:
    decoder = zlib.decompressobj()
    try:
        out = decoder.decompress(payload) + decoder.flush()
    except zlib.error as error:
        raise MatError(f"invalid miCOMPRESSED stream: {error}") from error
    if not decoder.eof or decoder.unused_data:
        raise MatError("miCOMPRESSED stream incomplete or followed by extra bytes")
    return out


def parse_matrix(payload: bytes) -> dict:
    """Parse one miMATRIX payload. Struct fields are kept unparsed (lazy).

    mxOPAQUE (class 17, MCOS datetime/string objects) has no dimensions
    subelement and is returned as an opaque marker.
    """
    if not payload:
        return {"class": None, "dims": (0, 0), "name": "", "empty": True}
    parts = list(iter_elements(payload))
    if not parts:
        raise MatError("miMATRIX without subelements")
    flag_type, flag_bytes = parts[0]
    if flag_type != MI_UINT32 or len(flag_bytes) != 8:
        raise MatError("invalid array flags subelement")
    flags = struct.unpack_from("<I", flag_bytes)[0]
    mx_class = flags & 0xFF
    if mx_class == MX_OPAQUE:
        if len(parts) < 4 or parts[1][0] != MI_INT8 or parts[2][0] != MI_INT8 or parts[3][0] != MI_INT8:
            raise MatError("malformed mxOPAQUE element")
        return {
            "class": mx_class, "flags": flags, "dims": (), "empty": False, "opaque": True,
            "name": parts[1][1].decode("ascii"), "type_system": parts[2][1].decode("ascii"),
            "object_class": parts[3][1].decode("ascii"),
        }
    if len(parts) < 3:
        raise MatError("miMATRIX has fewer than 3 subelements")
    (dim_type, dim_bytes), (name_type, name_bytes) = parts[1:3]
    if dim_type != MI_INT32 or not dim_bytes or len(dim_bytes) % 4:
        raise MatError("invalid dimensions subelement")
    dims = struct.unpack("<%di" % (len(dim_bytes) // 4), dim_bytes)
    if any(value < 0 for value in dims):
        raise MatError(f"negative dimensions {dims}")
    if name_type != MI_INT8:
        raise MatError("invalid array name subelement")
    name = name_bytes.decode("ascii")
    out = {"class": mx_class, "flags": flags, "dims": dims, "name": name, "empty": False}
    rest = parts[3:]
    if mx_class == MX_STRUCT:
        if len(rest) < 2 or rest[0][0] != MI_INT32 or len(rest[0][1]) != 4:
            raise MatError("struct lacks field-name-length subelement")
        name_len = struct.unpack("<i", rest[0][1])[0]
        if rest[1][0] != MI_INT8 or name_len <= 0 or len(rest[1][1]) % name_len:
            raise MatError("struct field-name array malformed")
        raw_names = rest[1][1]
        names = [
            raw_names[i:i + name_len].split(b"\0", 1)[0].decode("ascii")
            for i in range(0, len(raw_names), name_len)
        ]
        if len(set(names)) != len(names):
            raise MatError(f"duplicate struct field names {names}")
        count = math.prod(dims)
        values = rest[2:]
        if len(values) != count * len(names):
            raise MatError("struct field matrix count mismatch")
        fields = {}
        if count == 1:
            for field_name, (element_type, sub) in zip(names, values):
                if element_type != MI_MATRIX:
                    raise MatError(f"struct field {field_name} is not miMATRIX")
                fields[field_name] = sub
        out["field_names"] = names
        out["fields"] = fields
    elif mx_class == MX_CELL:
        count = math.prod(dims)
        if len(rest) != count or any(element_type != MI_MATRIX for element_type, _ in rest):
            raise MatError("cell array element count/type mismatch")
        out["cell_count"] = count
    elif mx_class in (MX_OBJECT, MX_SPARSE):
        out["opaque"] = True
    else:
        if not rest:
            if math.prod(dims) == 0:
                out["data_type"], out["data"], out["complex"] = None, b"", False
                return out
            raise MatError(f"numeric array {name!r} lacks real-part data")
        out["data_type"], out["data"] = rest[0]
        out["complex"] = bool(flags & FLAG_COMPLEX)
        if out["complex"] and len(rest) < 2:
            raise MatError("complex array lacks imaginary part")
    return out


def read_variables(path: Path) -> dict:
    raw = path.read_bytes()
    if len(raw) < 136 or not raw.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MATLAB 5.0 MAT-file")
    version, endian = struct.unpack_from("<H2s", raw, 124)
    if endian != b"IM" or version != 0x0100:
        raise MatError(f"unsupported MAT header version={version:#x} endian={endian!r}")
    variables = {}
    for element_type, payload in iter_elements(raw[128:], top_level=True):
        if element_type == MI_COMPRESSED:
            inner = list(iter_elements(inflate(payload)))
            if len(inner) != 1 or inner[0][0] != MI_MATRIX:
                raise MatError("miCOMPRESSED element does not hold exactly one miMATRIX")
            matrix_payload = inner[0][1]
        elif element_type == MI_MATRIX:
            matrix_payload = payload
        else:
            raise MatError(f"unexpected top-level element type {element_type}")
        matrix = parse_matrix(matrix_payload)
        if matrix["name"] in variables:
            raise MatError(f"duplicate MAT variable {matrix['name']!r}")
        variables[matrix["name"]] = matrix
    return variables


def read_dataset(path: Path) -> dict:
    """Return the parsed 1x1 struct variable 'Dataset'."""
    variables = read_variables(path)
    dataset = variables.get("Dataset")
    if dataset is None or dataset["class"] != MX_STRUCT or tuple(dataset["dims"]) != (1, 1):
        raise MatError(f"no 1x1 struct 'Dataset' (variables: {sorted(variables)})")
    return dataset


def double_column(dataset: dict, field: str) -> tuple[bytes, int]:
    """Return (little-endian float64 bytes, N) for an N x 1 mxDOUBLE/miDOUBLE field."""
    if field not in dataset["fields"]:
        raise MatError(f"Dataset lacks field {field!r} (fields: {dataset['field_names']})")
    matrix = parse_matrix(dataset["fields"][field])
    if matrix["empty"] or matrix["class"] != MX_DOUBLE:
        raise MatError(f"{field}: not an mxDOUBLE array")
    if matrix["complex"]:
        raise MatError(f"{field}: complex array")
    dims = tuple(matrix["dims"])
    if len(dims) != 2 or dims[1] != 1 or dims[0] < 1:
        raise MatError(f"{field}: dims {dims} are not N x 1")
    if matrix["data_type"] != MI_DOUBLE:
        raise MatError(f"{field}: stored as MAT type {matrix['data_type']}, not miDOUBLE")
    payload = matrix["data"]
    if len(payload) != dims[0] * 8:
        raise MatError(f"{field}: payload {len(payload)} bytes != 8 * {dims[0]}")
    return bytes(payload), dims[0]


# --------------------------------------------------------------- validation

def analyze(path: Path) -> tuple[bytes, dict]:
    """Decode Dataset.U (and Time for row-count agreement), apply the shared rules."""
    dataset = read_dataset(path)
    names = dataset["field_names"]
    for required in ("U", "I", "Time"):
        if required not in names:
            raise MatError(f"Dataset lacks {required}")
    voltage, count = double_column(dataset, "U")
    time_bytes, time_count = double_column(dataset, "Time")
    _, current_count = double_column(dataset, "I")
    if time_count != count or current_count != count:
        raise MatError(f"row counts differ: U={count} Time={time_count} I={current_count}")
    if count < MIN_VALUES_PER_FILE:
        raise MatError(f"only {count} U rows")
    values = struct.unpack("<%dd" % count, voltage)
    if not all(math.isfinite(value) for value in values):
        raise MatError("U contains non-finite values")
    v_lo, v_hi = min(values), max(values)
    if v_lo < V_MIN or v_hi > V_MAX:
        raise MatError(f"U outside [{V_MIN}, {V_MAX}] V: {v_lo}..{v_hi}")
    counter = collections.Counter(voltage[i:i + 8] for i in range(0, len(voltage), 8))
    distinct = len(counter)
    if distinct < MIN_DISTINCT_PER_FILE:
        raise MatError(f"U has only {distinct} distinct values")
    top_fraction = counter.most_common(1)[0][1] / count
    if top_fraction >= MAX_TOP_VALUE_FRACTION:
        raise MatError(f"one U value fills {top_fraction:.3f} of the file")
    levels = sorted(set(values))
    lattice_step = min(b - a for a, b in zip(levels, levels[1:]))
    lattice_dev = max(abs((v - levels[0]) / lattice_step - round((v - levels[0]) / lattice_step)) for v in levels)
    float32_exact = sum(1 for v in values if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    times = struct.unpack("<%dd" % count, time_bytes)
    finite_times = [t for t in times if math.isfinite(t)]
    duration_h = round(max(finite_times) - min(finite_times), 6) if finite_times else None
    stats = {
        "value_count": count,
        "min": v_lo,
        "max": v_hi,
        "distinct_values": distinct,
        "top_value_fraction": round(top_fraction, 6),
        "lattice_step_v": float("%.12g" % lattice_step),
        "lattice_max_int_deviation": float("%.3g" % lattice_dev),
        "float32_exact_values": float32_exact,
        "duration_h": duration_h,
        "time_decreasing_steps": sum(1 for a, b in zip(times, times[1:]) if b < a),
    }
    return voltage, stats


# ------------------------------------------------------------ recipe tables

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


SELECTION_COLS = ["seq", "cu_folder", "cell_id", "measurement_no", "cu_label", "repo_path", "size_bytes", "sha256"]
FILE_RE = re.compile(r"BW-VTC-(\d{3})_(\d{4})_CU_cyc_(\d{3}b?)_BW-VTC-AgeVal\.mat")


def load_selection(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SELECTION_COLS:
        raise SystemExit("selection.tsv schema changed")
    if len(rows) != EXPECTED_SELECTED:
        raise SystemExit(f"selection.tsv has {len(rows)} rows, expected {EXPECTED_SELECTED}")
    ids = set()
    for position, row in enumerate(rows, 1):
        row["seq"] = int(row["seq"])
        row["size_bytes"] = int(row["size_bytes"])
        if row["seq"] != position:
            raise SystemExit("selection.tsv seq order broken")
        if not row["repo_path"].startswith(REPO_PREFIX):
            raise SystemExit(f"bad repo_path {row['repo_path']!r}")
        folder, _, base = row["repo_path"][len(REPO_PREFIX):].partition("/")
        match = FILE_RE.fullmatch(base)
        if not match or folder != row["cu_folder"] or folder != "CU" + match.group(3)[:3]:
            raise SystemExit(f"file name / folder mismatch: {row['repo_path']}")
        if row["cell_id"] != "BW-VTC-" + match.group(1) or row["measurement_no"] != match.group(2) or row["cu_label"] != match.group(3):
            raise SystemExit(f"selection columns disagree with file name: {row['repo_path']}")
        row["sample_id"] = f"{row['cu_folder']}_{row['cell_id']}_{row['measurement_no']}"
        if row["sample_id"] in ids:
            raise SystemExit(f"duplicate sample {row['sample_id']}")
        ids.add(row["sample_id"])
        if not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise SystemExit(f"bad sha256 for {row['sample_id']}")
    if sum(row["size_bytes"] for row in rows) != EXPECTED_SOURCE_BYTES:
        raise SystemExit("selection.tsv source byte total changed")
    return rows


def load_excluded(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != EXPECTED_EXCLUDED or list(rows[0].keys()) != ["repo_path", "size_bytes", "reason"]:
        raise SystemExit("excluded.tsv count or schema changed")
    for row in rows:
        if row["reason"] != "failed_and_incomplete_folder" or "/failed and incomplete/" not in row["repo_path"]:
            raise SystemExit(f"unexpected exclusion {row}")
    return rows


def local_source(files_dir: Path, row: dict) -> Path:
    return files_dir / f"{row['sample_id']}.mat"


def sample_name(row: dict) -> str:
    return f"{row['seq']:03d}_{row['sample_id']}.bin"


# ---------------------------------------------------------------- preflight

def check_evidence(downloads: Path) -> None:
    for name, size, digest in EVIDENCE.values():
        path = downloads / name
        if not path.is_file() or path.stat().st_size != size or file_sha256(path) != digest:
            raise SystemExit(f"evidence file identity mismatch: {name}")
    readme = (downloads / "Readme.txt").read_text(encoding="utf-8", errors="replace")
    for needle in (
        "The data is published under the CC BY 4.0 license.",
        "DOI: 10.1016/j.jpowsour.2022.232498",
        "Note that check-ups were always performed at 20",
        "U\t\t\tVoltage in V.",
        "contains a struct named \"Dataset\"",
    ):
        if needle not in readme:
            raise SystemExit(f"Readme.txt lacks expected text: {needle!r}")
    update = (downloads / "Readme_update.txt").read_text(encoding="utf-8", errors="replace")
    if "No changes have been made to the experimental data itself." not in update:
        raise SystemExit("Readme_update.txt lacks the no-data-change clarification")
    card = (downloads / "mirror_README.md").read_text(encoding="utf-8")
    for needle in ("license: cc-by-4.0", "10.14459/2023MP1713382", "by, http://creativecommons.org/licenses/by/4.0"):
        if needle not in card:
            raise SystemExit(f"mirror card lacks expected text: {needle!r}")


def load_source_checksums(path: Path) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, sep, rel = line.partition(" *")
        if not sep or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SystemExit(f"malformed checksums.sha256 line: {line[:100]!r}")
        out[CHECKSUM_PREFIX + rel.replace("\\", "/")] = digest
    return out


def check_tree(tree_path: Path, selection: list[dict], excluded: list[dict]) -> None:
    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    if not isinstance(tree, list):
        raise SystemExit("mirror tree listing is not a JSON list")
    files = {entry["path"]: entry for entry in tree if entry.get("type") == "file"}
    for row in selection:
        entry = files.get(row["repo_path"])
        if entry is None:
            raise SystemExit(f"selected file missing from mirror tree: {row['repo_path']}")
        oid = (entry.get("lfs") or {}).get("oid")
        if int(entry.get("size", -1)) != row["size_bytes"] or oid != row["sha256"]:
            raise SystemExit(f"mirror tree size/oid disagrees for {row['repo_path']}")
    for row in excluded:
        entry = files.get(row["repo_path"])
        if entry is None or int(entry.get("size", -1)) != int(row["size_bytes"]):
            raise SystemExit(f"excluded file missing or resized in mirror tree: {row['repo_path']}")
    mats = {path for path in files if path.startswith(REPO_PREFIX) and path.endswith(".mat")}
    accounted = {row["repo_path"] for row in selection} | {row["repo_path"] for row in excluded}
    if mats != accounted:
        raise SystemExit(f"CU_Dynamic coverage changed: unaccounted={sorted(mats - accounted)[:5]} missing={sorted(accounted - mats)[:5]}")
    print(f"mirror tree ok: {len(selection)} selected + {len(excluded)} excluded = {len(mats)} CU_Dynamic .mat files")


def cmd_preflight(args: argparse.Namespace) -> None:
    selection = load_selection(args.selection)
    excluded = load_excluded(args.excluded)
    check_evidence(args.downloads)
    check_tree(args.downloads / TREE_NAME, selection, excluded)
    checksums = load_source_checksums(args.downloads / "checksums.sha256")
    for row in selection:
        if checksums.get(row["repo_path"]) != row["sha256"]:
            raise SystemExit(f"upstream checksums.sha256 disagrees for {row['repo_path']}")
    print(f"upstream checksums.sha256 ok for all {len(selection)} selected files")
    total = 0
    for row in selection:
        path = local_source(args.downloads / "files", row)
        if not path.is_file() or path.stat().st_size != row["size_bytes"] or file_sha256(path) != row["sha256"]:
            raise SystemExit(f"source identity mismatch: {path.name}")
        try:
            _, stats = analyze(path)
        except MatError as error:
            raise SystemExit(f"{path.name}: {error}") from error
        total += stats["value_count"]
        print(f"preflight ok {row['sample_id']} n={stats['value_count']} U={stats['min']}..{stats['max']} step={stats['lattice_step_v']}")
    print(f"preflight ok: {len(selection)} files, {total} U values")


# -------------------------------------------------------------- build/verify

def index_row(row: dict, stats: dict, sample_rel: str, digest: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel,
        "numeric_kind": "float",
        "float_format": "ieee754",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": stats["value_count"] * 8,
        "value_count": stats["value_count"],
        "sha256": digest,
        "seq": row["seq"],
        "sample_id": row["sample_id"],
        "cu_folder": row["cu_folder"],
        "cu_label": row["cu_label"],
        "cell_id": row["cell_id"],
        "measurement_no": row["measurement_no"],
        "source_path": row["repo_path"],
        "source_sha256": row["sha256"],
        "min": stats["min"],
        "max": stats["max"],
        "distinct_values": stats["distinct_values"],
        "top_value_fraction": stats["top_value_fraction"],
        "lattice_step_v": stats["lattice_step_v"],
        "lattice_max_int_deviation": stats["lattice_max_int_deviation"],
        "float32_exact_values": stats["float32_exact_values"],
        "duration_h": stats["duration_h"],
        "time_decreasing_steps": stats["time_decreasing_steps"],
    }


def summarize(rows: list[dict]) -> dict:
    counts = sorted(row["value_count"] for row in rows)
    steps = collections.Counter("%.7g" % row["lattice_step_v"] for row in rows)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "mirror_revision": REVISION,
        "sample_count": len(rows),
        "total_values": sum(counts),
        "total_bytes": sum(row["sample_size_bytes"] for row in rows),
        "median_values": statistics.median(counts),
        "min_values": counts[0],
        "max_values": counts[-1],
        "global_min_v": min(row["min"] for row in rows),
        "global_max_v": max(row["max"] for row in rows),
        "max_top_value_fraction": max(row["top_value_fraction"] for row in rows),
        "float32_exact_values": sum(row["float32_exact_values"] for row in rows),
        "lattice_step_histogram_v": dict(sorted(steps.items())),
        "max_lattice_int_deviation": max(row["lattice_max_int_deviation"] for row in rows),
        "files_with_time_decreasing_steps": sum(1 for row in rows if row["time_decreasing_steps"]),
        "per_cu_folder_samples": dict(sorted(collections.Counter(row["cu_folder"] for row in rows).items())),
        "distinct_cells": len({row["cell_id"] for row in rows}),
    }


def cmd_build(args: argparse.Namespace) -> None:
    selection = load_selection(args.selection)
    files_dir = args.downloads / "files"
    series_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        for stale in sorted(args.samples_dir.rglob("*"), reverse=True):
            if stale.is_file():
                stale.unlink()
            else:
                stale.rmdir()
    series_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for row in selection:
        source = local_source(files_dir, row)
        if not source.is_file() or source.stat().st_size != row["size_bytes"] or file_sha256(source) != row["sha256"]:
            raise SystemExit(f"source identity mismatch: {source}")
        try:
            voltage, stats = analyze(source)
        except MatError as error:
            raise SystemExit(f"{source.name}: {error}") from error
        target = series_dir / sample_name(row)
        target.write_bytes(voltage)
        digest = hashlib.sha256(voltage).hexdigest()
        rows.append(index_row(row, stats, target.relative_to(args.data_root).as_posix(), digest))
        print(f"wrote {target.name} values={stats['value_count']} U={stats['min']}..{stats['max']} distinct={stats['distinct_values']} top={stats['top_value_fraction']} step={stats['lattice_step_v']}")
    if len({row["sha256"] for row in rows}) != len(rows):
        raise SystemExit("duplicate U samples")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = summarize(rows)
    if EXPECTED_TOTAL_VALUES is not None and summary["total_values"] != EXPECTED_TOTAL_VALUES:
        raise SystemExit(f"realized value total {summary['total_values']} != pinned {EXPECTED_TOTAL_VALUES}")
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    selection = load_selection(args.selection)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [item for item in manifest["series"] if item["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise SystemExit("manifest primary series missing")
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(selection):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(selection)}")
    series_dir = args.samples_dir / SERIES_ID
    expected_names = {sample_name(row) for row in selection}
    actual_names = {path.name for path in args.samples_dir.rglob("*") if path.is_file()}
    if actual_names != expected_names:
        raise SystemExit(f"sample directory mismatch: extra={sorted(actual_names - expected_names)[:3]} missing={sorted(expected_names - actual_names)[:3]}")
    digests = set()
    for row, sel in zip(rows, selection):
        source = local_source(args.downloads / "files", sel)
        if file_sha256(source) != sel["sha256"]:
            raise SystemExit(f"source identity mismatch: {source}")
        try:
            voltage, stats = analyze(source)
        except MatError as error:
            raise SystemExit(f"{source.name}: {error}") from error
        sample = series_dir / sample_name(sel)
        data = sample.read_bytes()
        if data != voltage:
            raise SystemExit(f"{sample.name}: bytes differ from re-decoded source U")
        expected = index_row(sel, stats, sample.relative_to(args.data_root).as_posix(), hashlib.sha256(data).hexdigest())
        if row != expected:
            diff = sorted(key for key in set(row) | set(expected) if row.get(key) != expected.get(key))
            raise SystemExit(f"{sample.name}: index row disagrees on {diff}")
        values = struct.unpack("<%dd" % (len(data) // 8), data)
        stored_min, stored_max = min(values), max(values)
        if stored_min != row["min"] or stored_max != row["max"] or stored_min == stored_max:
            raise SystemExit(f"{sample.name}: stored min/max mismatch or constant")
        if not all(V_MIN <= value <= V_MAX for value in values):
            raise SystemExit(f"{sample.name}: stored value outside voltage window")
        top = collections.Counter(values).most_common(1)[0][1] / len(values)
        if top >= MAX_TOP_VALUE_FRACTION:
            raise SystemExit(f"{sample.name}: one value fills {top:.3f}")
        digests.add(row["sha256"])
    if len(digests) != len(rows):
        raise SystemExit("duplicate samples")
    summary = summarize(rows)
    stored = json.loads(args.stats.read_text(encoding="utf-8"))
    if stored != json.loads(json.dumps(summary, sort_keys=True)):
        raise SystemExit("ingest_stats.json disagrees with re-derived summary")
    if series[0]["sample_count"] != summary["sample_count"] or series[0]["total_size_bytes"] != summary["total_bytes"]:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {summary['sample_count']}/{summary['total_bytes']}"
        )
    if EXPECTED_TOTAL_VALUES is None or summary["total_values"] != EXPECTED_TOTAL_VALUES:
        raise SystemExit(f"realized value total {summary['total_values']} != pinned {EXPECTED_TOTAL_VALUES}")
    if summary["median_values"] < 1_000 or summary["total_values"] < 10_000:
        raise SystemExit("primary floor not met")
    print(json.dumps(summary, sort_keys=True))
    print(f"verify ok: {summary['sample_count']} samples, {summary['total_values']} values, {summary['total_bytes']} bytes")


# ----------------------------------------------------------------- selftest

def _tag(element_type: int, payload: bytes, *, allow_small: bool = True) -> bytes:
    if allow_small and 0 < len(payload) <= 4:
        return struct.pack("<I", (len(payload) << 16) | element_type) + payload.ljust(4, b"\0")
    padded = payload + b"\0" * ((8 - len(payload) % 8) % 8)
    return struct.pack("<II", element_type, len(payload)) + padded


def _matrix(mx_class: int, dims: tuple[int, ...], name: str, body: bytes, flags_extra: int = 0) -> bytes:
    content = (
        _tag(MI_UINT32, struct.pack("<II", mx_class | flags_extra, 0), allow_small=False)
        + _tag(MI_INT32, struct.pack("<%di" % len(dims), *dims), allow_small=False)
        + _tag(MI_INT8, name.encode("ascii"))
        + body
    )
    return _tag(MI_MATRIX, content, allow_small=False)


def _double(values: list[float], name: str = "") -> bytes:
    return _matrix(MX_DOUBLE, (len(values), 1), name, _tag(MI_DOUBLE, struct.pack("<%dd" % len(values), *values), allow_small=False))


def _uint8_as_double(values: list[int]) -> bytes:
    return _matrix(MX_DOUBLE, (len(values), 1), "", _tag(MI_UINT8, bytes(values), allow_small=False))


def _char(text: str) -> bytes:
    return _matrix(MX_CHAR, (1, len(text)), "", _tag(MI_UTF8, text.encode("ascii")))


def _opaque(object_class: str) -> bytes:
    content = (
        _tag(MI_UINT32, struct.pack("<II", MX_OPAQUE, 0), allow_small=False)
        + struct.pack("<II", MI_INT8, 0)  # empty name, as MATLAB writes it
        + _tag(MI_INT8, b"MCOS")
        + _tag(MI_INT8, object_class.encode("ascii"), allow_small=False)
        + _matrix(MX_UINT8 + 4, (6, 1), "", _tag(MI_UINT32, struct.pack("<6I", 0xDD000000, 2, 1, 1, 1, 1), allow_small=False))
    )
    return _tag(MI_MATRIX, content, allow_small=False)


def _struct(name: str, fields: list[tuple[str, bytes]]) -> bytes:
    name_len = 32
    names = b"".join(field.encode("ascii").ljust(name_len, b"\0") for field, _ in fields)
    body = _tag(MI_INT32, struct.pack("<i", name_len)) + _tag(MI_INT8, names, allow_small=False)
    body += b"".join(payload for _, payload in fields)
    return _matrix(MX_STRUCT, (1, 1), name, body)


def _mat_file(elements: list[bytes]) -> bytes:
    header = b"MATLAB 5.0 MAT-file, Platform: PCWIN64, Created on: selftest".ljust(116, b" ")
    header += b"\0" * 8 + struct.pack("<H2s", 0x0100, b"IM")
    return header + b"".join(elements)


def _compressed(matrix: bytes) -> bytes:
    blob = zlib.compress(matrix)
    return struct.pack("<II", MI_COMPRESSED, len(blob)) + blob  # top-level: unpadded


def _synthetic(n: int, *, voltage_override=None, complex_voltage=False, short_time=False) -> tuple[bytes, list[float]]:
    step = 0.000190753426
    voltage = [2.5 + step * ((i * 37) % 9000) for i in range(n)]
    if voltage_override:
        voltage_override(voltage)
    times = [i * 0.02 / 3600 for i in range(n - (1 if short_time else 0))]
    if complex_voltage:
        payload = struct.pack("<%dd" % n, *voltage)
        volt = _matrix(MX_DOUBLE, (n, 1), "", _tag(MI_DOUBLE, payload, allow_small=False) * 2, flags_extra=FLAG_COMPLEX)
    else:
        volt = _double(voltage)
    command = _matrix(MX_CELL, (3, 1), "", b"".join(_char(c) for c in ("Pause", "Discharge", "Charge")))
    info = _struct("", [("TestStart", _opaque("datetime")), ("TestProcedure", _opaque("string"))])
    dataset = _struct("Dataset", [
        ("Time", _double(times)),
        ("DataSet", _matrix(MX_DOUBLE, (n, 1), "", _tag(MI_UINT16, struct.pack("<%dH" % n, *[i % 60000 for i in range(n)]), allow_small=False))),
        ("Command", command),
        ("U", volt),
        ("I", _double([(-1.0) ** i * 2.5 for i in range(n)])),
        ("Line", _uint8_as_double([i % 200 for i in range(n)])),
        ("Info", info),
        ("DateTime", _opaque("datetime")),
        ("CycCount", _matrix(MX_DOUBLE, (1, 1), "", _tag(MI_UINT8, b"\x07"))),  # packed small element
    ])
    subsystem = _matrix(MX_UINT8, (1, 16), "", _tag(MI_UINT8, bytes(range(16)), allow_small=False))
    raw = _mat_file([_compressed(dataset), _compressed(subsystem)])
    return raw, voltage


def cmd_selftest(_: argparse.Namespace) -> None:
    with tempfile.TemporaryDirectory(prefix="tum_cu_selftest_") as tmp:
        tmpdir = Path(tmp)
        good, expected = _synthetic(3_000)
        path = tmpdir / "good.mat"
        path.write_bytes(good)
        voltage, stats = analyze(path)
        assert voltage == struct.pack("<%dd" % len(expected), *expected), "U bytes differ"
        assert stats["value_count"] == 3_000 and stats["distinct_values"] == 3_000, stats
        assert abs(stats["lattice_step_v"] - 0.000190753426) < 1e-12, stats
        dataset = read_dataset(path)
        assert parse_matrix(dataset["fields"]["Command"])["cell_count"] == 3
        assert parse_matrix(dataset["fields"]["DateTime"])["object_class"] == "datetime"
        info = parse_matrix(dataset["fields"]["Info"])
        assert parse_matrix(info["fields"]["TestProcedure"])["object_class"] == "string"
        small = parse_matrix(dataset["fields"]["CycCount"])
        assert small["data_type"] == MI_UINT8 and small["data"] == b"\x07"
        failures = {
            "range_high": dict(voltage_override=lambda v: v.__setitem__(5, 4.6)),
            "range_low": dict(voltage_override=lambda v: v.__setitem__(5, 1.9)),
            "nan": dict(voltage_override=lambda v: v.__setitem__(5, float("nan"))),
            "inf": dict(voltage_override=lambda v: v.__setitem__(5, float("inf"))),
            "complex": dict(complex_voltage=True),
            "row_mismatch": dict(short_time=True),
            "constant": dict(voltage_override=lambda v: v.__setitem__(slice(None), [3.7] * len(v))),
            "fill": dict(voltage_override=lambda v: v.__setitem__(slice(0, 2500), [3.7] * 2500)),
        }
        for label, kwargs in failures.items():
            bad, _ = _synthetic(3_000, **kwargs)
            bad_path = tmpdir / f"{label}.mat"
            bad_path.write_bytes(bad)
            try:
                analyze(bad_path)
            except MatError:
                continue
            raise AssertionError(f"selftest: {label} file was accepted")
        truncated = tmpdir / "truncated.mat"
        truncated.write_bytes(good[:len(good) // 2])
        try:
            analyze(truncated)
        except (MatError, struct.error):
            pass
        else:
            raise AssertionError("selftest: truncated file was accepted")
        nodata = tmpdir / "nodataset.mat"
        nodata.write_bytes(_mat_file([_compressed(_double([3.7] * 10, "x"))]))
        try:
            analyze(nodata)
        except MatError:
            pass
        else:
            raise AssertionError("selftest: file without Dataset was accepted")
    print(
        "selftest ok: synthetic MAT v5 (packed small elements, struct field names, nested struct, cell array, "
        "mxOPAQUE MCOS objects, uint8/uint16-stored doubles, two compressed top-level variables) decoded byte-exactly; "
        "range/NaN/inf/complex/row-mismatch/constant/fill/truncated/no-Dataset inputs rejected"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    probe = sub.add_parser("probe")
    probe.add_argument("files", type=Path, nargs="+")
    for name in ("preflight", "build", "verify"):
        command = sub.add_parser(name)
        command.add_argument("--selection", type=Path, required=True)
        command.add_argument("--downloads", type=Path, required=True)
        if name == "preflight":
            command.add_argument("--excluded", type=Path, required=True)
        else:
            command.add_argument("--samples-dir", type=Path, required=True)
            command.add_argument("--index", type=Path, required=True)
            command.add_argument("--stats", type=Path, required=True)
            command.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            command.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "probe":
        for path in args.files:
            _, stats = analyze(path)
            print(path.name, json.dumps(stats, sort_keys=True))
        return
    {"selftest": cmd_selftest, "preflight": cmd_preflight, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
