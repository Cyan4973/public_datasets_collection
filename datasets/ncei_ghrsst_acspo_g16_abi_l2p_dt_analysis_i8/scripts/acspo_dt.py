#!/usr/bin/env python3
"""Decode the int8 ``dt_analysis`` grid of NOAA/STAR ACSPO v2.70 GOES-16 ABI
L2P granules (GHRSST GDS2, NetCDF4/HDF5) with the pure-stdlib h5lite reader.

Sub-commands:

* ``check-file``  full structural + semantic decode of one downloaded granule
* ``build``       decode every pinned granule into one raw int8 sample each
* ``verify``      independent re-derivation (creation-order link index,
                  different stitching path), statistics, index and manifest
                  totals
* ``selftest``    run the synthetic HDF5 self-test (scripts/selftest_acspo.py)

The sample is the complete ``dt_analysis`` variable (time=1, nj=5424,
ni=5424) in stored row-major (nj, ni) order, as native signed 8-bit counts
(0.1 K per count, offset 0).  The fill value -128 (space, land, cloud,
ice and other non-retrieved pixels) is kept in place.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8"
SERIES_ID = "dt_analysis_i8"
VARIABLE = "dt_analysis"
GRID = (5424, 5424)          # (nj, ni)
CHUNK = (2712, 2712)
FILL = -128
FILL_BYTE = FILL & 0xFF
FILENAME_SUFFIX = "-STAR-L2P_GHRSST-SSTsubskin-ABI_G16-ACSPO_V2.70-v02.0-fv01.0.nc"
UTC_HOUR = 21
# HDF5 datatype message: fixed-point class 0, version 1, little-endian, signed, size 1, precision 8.
I8_DATATYPE = bytes.fromhex("100800000100000000000800")
I32_DATATYPE = bytes.fromhex("100800000400000000002000")
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2

EXPECTED_GLOBALS = {
    "id": "ABI_G16-STAR-L2P-v2.7",
    "platform": "GOES-16",
    "sensor": "ABI",
    "product_version": "2.70",
    "processing_level": "L2P",
    "gds_version_id": "02.0",
    "institution": "NOAA/NESDIS/STAR",
    "naming_authority": "org.ghrsst",
    "title": "ABI L2P SST",
    "license": "GHRSST protocol describes data use as free and open",
}
EXPECTED_VAR_STRINGS = {
    "long_name": "deviation from SST reference",
    "units": "kelvin",
    "source": "CMC0.1deg-CMC-L4-GLOB-v2.0",
}
VAR_COMMENT_NEEDLE = "dt_analysis = SST - reference SST"
SCALE_F32 = struct.unpack("<f", struct.pack("<f", 0.1))[0]
EPOCH_1981 = dt.datetime(1981, 1, 1)

# Acceptance thresholds on a full-disk grid (both build and verify).
MAX_FILL_FRACTION = 0.97
MIN_VALID_FRACTION = 0.03
MIN_DISTINCT_VALID = 20
MIN_QUADRANT_VALID = 10_000


class DecodeError(ValueError):
    pass


# ----------------------------------------------------------------- helpers
def granule_hour(filename: str) -> dt.datetime:
    if not filename.endswith(FILENAME_SUFFIX) or len(filename) != 14 + len(FILENAME_SUFFIX):
        raise DecodeError(f"unexpected granule file name {filename!r}")
    stamp = dt.datetime.strptime(filename[:14], "%Y%m%d%H%M%S")
    if (stamp.minute, stamp.second) != (0, 0):
        raise DecodeError(f"granule {filename} is not on the hour")
    return stamp


def sample_name(filename: str) -> str:
    return f"dt_analysis_{granule_hour(filename).strftime('%Y%m%dT%H%MZ')}.bin"


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["doy", "date", "filename", "size", "etag", "last_modified", "probe_fill_fraction", "sha256"]
    if header != want:
        raise SystemExit(f"sources.tsv header {header} != {want}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) != len(want):
            raise SystemExit(f"bad sources.tsv row: {line!r}")
        row = dict(zip(want, cells))
        row["size"] = int(row["size"])
        stamp = granule_hour(row["filename"])
        if stamp.strftime("%Y-%m-%d") != row["date"] or f"{stamp.timetuple().tm_yday:03d}" != row["doy"]:
            raise SystemExit(f"sources.tsv date/doy disagree with {row['filename']}")
        if stamp.hour != UTC_HOUR:
            raise SystemExit(f"{row['filename']} is not at the pinned {UTC_HOUR:02d} UTC hour")
        rows.append(row)
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names) or names != sorted(names):
        raise SystemExit("sources.tsv file names must be unique and sorted")
    return rows


def _scalar(value, label: str):
    if not isinstance(value, list) or len(value) != 1:
        raise DecodeError(f"attribute {label} is not a one-element array: {value!r}")
    return value[0]


def apply_filters(stored: bytes, filters: list, mask: int, element_size: int, expected_len: int) -> bytes:
    """Reverse the HDF5 filter pipeline for one chunk, honoring the chunk's filter mask."""
    data = stored
    for position in range(len(filters) - 1, -1, -1):
        if mask & (1 << position):
            continue  # filter was skipped for this chunk when it was written
        fid, _flags, values = filters[position]
        if fid == FILTER_DEFLATE:
            try:
                inflater = zlib.decompressobj()
                data = inflater.decompress(data, expected_len + 1)
            except zlib.error as exc:
                raise DecodeError(f"deflate error: {exc}") from exc
            if not inflater.eof or inflater.unconsumed_tail:
                raise DecodeError("deflate stream truncated or longer than the chunk")
        elif fid == FILTER_SHUFFLE:
            if tuple(values[:1]) != (element_size,):
                raise DecodeError(f"shuffle element size {values} != {element_size}")
            if element_size > 1:
                if len(data) % element_size:
                    raise DecodeError("shuffled chunk length is not a multiple of the element size")
                n = len(data) // element_size
                out = bytearray(len(data))
                for b in range(element_size):
                    out[b::element_size] = data[b * n:(b + 1) * n]
                data = bytes(out)
        else:
            raise DecodeError(f"filter id {fid} is out of scope")
    if mask >> len(filters):
        raise DecodeError(f"chunk filter mask {mask:#x} references a nonexistent filter")
    if len(data) != expected_len:
        raise DecodeError(f"chunk decodes to {len(data)} bytes, expected {expected_len}")
    return bytes(data)


def read_time_seconds(f: H5File, addr: int) -> int:
    info = f.dataset(addr)
    if info["shape"] != (1,) or info["datatype"] != I32_DATATYPE:
        raise DecodeError(f"time variable shape/datatype unexpected: {info['shape']} {info['datatype'].hex()}")
    attrs = f.attributes(addr)
    if attrs.get("units") != "seconds since 1981-01-01 00:00:00":
        raise DecodeError(f"time units {attrs.get('units')!r}")
    if info["layout_class"] == 2:
        entries, _final = f.chunk_index(info["chunk_btree"], 2)
        if len(entries) != 1 or entries[0][2] != (0, 0):
            raise DecodeError("time variable chunk index unexpected")
        size, mask, _offsets, caddr = entries[0]
        data = apply_filters(f.raw[caddr:caddr + size], info["filters"], mask, 4, 4 * info["chunk_dims"][0])[:4]
    elif info["layout_class"] == 1:
        caddr, csize = struct.unpack_from("<QQ", info["layout_raw"], 2)
        if csize != 4:
            raise DecodeError("contiguous time variable is not 4 bytes")
        data = f.raw[caddr:caddr + 4]
    elif info["layout_class"] == 0:
        csize = struct.unpack_from("<H", info["layout_raw"], 2)[0]
        data = info["layout_raw"][4:4 + csize]
    else:
        raise DecodeError("time variable layout out of scope")
    return struct.unpack("<i", data)[0]


# ------------------------------------------------------------------ decode
def inspect(raw, filename: str, index: str = "name", grid: tuple[int, int] = GRID,
            chunk: tuple[int, int] = CHUNK) -> tuple[H5File, dict, list]:
    """Validate metadata; return (file, meta, chunk entries with filters)."""
    stamp = granule_hour(filename)
    f = H5File(raw)
    links = f.links(f.root_addr, index)
    for name in (VARIABLE, "time", "sea_surface_temperature", "quality_level", "l2p_flags"):
        if name not in links:
            raise DecodeError(f"root group lacks variable {name!r}")
    ga = f.attributes(f.root_addr)
    for key, want in EXPECTED_GLOBALS.items():
        if ga.get(key) != want:
            raise DecodeError(f"global attribute {key}={ga.get(key)!r}, expected {want!r}")
    hour_tag = stamp.strftime("%Y%m%dT%H")
    for key in ("start_time", "time_coverage_start"):
        value = ga.get(key)
        if not isinstance(value, str) or not value.startswith(hour_tag):
            raise DecodeError(f"global {key}={value!r} does not start with {hour_tag}")
    ssp = _scalar(ga.get("SSP_longitude"), "SSP_longitude")
    if abs(ssp + 75.2) > 0.05:
        raise DecodeError(f"SSP_longitude {ssp} is not the GOES-East slot")
    hour_start = int((stamp - EPOCH_1981).total_seconds())
    tsec = read_time_seconds(f, links["time"])
    if not hour_start <= tsec < hour_start + 3600:
        raise DecodeError(f"time variable {tsec} outside the granule hour starting {hour_start}")

    addr = links[VARIABLE]
    info = f.dataset(addr)
    nj, ni = grid
    cj, ci = chunk
    if info["shape"] != (1, nj, ni):
        raise DecodeError(f"{VARIABLE} shape {info['shape']} != (1, {nj}, {ni})")
    if info["datatype"] != I8_DATATYPE:
        raise DecodeError(f"{VARIABLE} datatype {info['datatype'].hex()} is not little-endian signed int8")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (1, cj, ci, 1):
        raise DecodeError(f"{VARIABLE} layout {info['layout_class']} chunk dims {info.get('chunk_dims')}")
    filters = info["filters"]
    if [(fid, tuple(v[:1])) for fid, _fl, v in filters][:1] != [(FILTER_SHUFFLE, (1,))] or \
            [fid for fid, _fl, _v in filters] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise DecodeError(f"{VARIABLE} filter pipeline {filters} != shuffle(1) + deflate")
    va = f.attributes(addr)
    for key, want in EXPECTED_VAR_STRINGS.items():
        if va.get(key) != want:
            raise DecodeError(f"{VARIABLE} attribute {key}={va.get(key)!r}, expected {want!r}")
    if VAR_COMMENT_NEEDLE not in str(va.get("comment", "")):
        raise DecodeError(f"{VARIABLE} comment lacks {VAR_COMMENT_NEEDLE!r}")
    checks = {
        "scale_factor": SCALE_F32,
        "add_offset": 0.0,
        "_FillValue": FILL,
        "valid_min": -127,
        "valid_max": 127,
    }
    for key, want in checks.items():
        got = _scalar(va.get(key), key)
        if got != want:
            raise DecodeError(f"{VARIABLE} attribute {key}={got!r}, expected {want!r}")
    entries, final_key = f.chunk_index(info["chunk_btree"], 4)
    expected_offsets = {(0, r, c, 0) for r in range(0, nj, cj) for c in range(0, ni, ci)}
    offsets = [e[2] for e in entries]
    if len(offsets) != len(expected_offsets) or set(offsets) != expected_offsets:
        raise DecodeError(f"{VARIABLE} chunk offsets {sorted(offsets)} != {sorted(expected_offsets)}")
    for size, _mask, _off, caddr in entries:
        if size <= 0 or caddr + size > len(f.raw):
            raise DecodeError("chunk extent exceeds the file")
    meta = {
        "granule": filename,
        "granule_hour_utc": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "time_seconds_since_1981": tsec,
        "start_time": ga["start_time"],
        "stop_time": ga.get("stop_time"),
        "date_created": ga.get("date_created"),
        "uuid": ga.get("uuid"),
        "file_quality_level": ga.get("file_quality_level"),
        "chunk_stored_bytes": sum(e[0] for e in entries),
        "chunk_filter_masks": sorted({e[1] for e in entries}),
        "checked_metadata_blocks": f.checked_blocks,
        "link_index": index,
    }
    return f, meta, [(e, filters) for e in entries]


def decode(raw, filename: str, index: str = "name", grid: tuple[int, int] = GRID,
           chunk: tuple[int, int] = CHUNK) -> tuple[bytes, dict]:
    """Build-path decode: paste each chunk's rows into a preallocated grid."""
    f, meta, entries = inspect(raw, filename, index, grid, chunk)
    nj, ni = grid
    cj, ci = chunk
    out = bytearray(nj * ni)
    for (size, mask, offsets, caddr), filters in entries:
        data = apply_filters(f.raw[caddr:caddr + size], filters, mask, 1, cj * ci)
        r0, c0 = offsets[1], offsets[2]
        for row in range(cj):
            start = (r0 + row) * ni + c0
            out[start:start + ci] = data[row * ci:(row + 1) * ci]
    return bytes(out), meta


def decode_rowwise(raw, filename: str, index: str = "creation_order", grid: tuple[int, int] = GRID,
                   chunk: tuple[int, int] = CHUNK) -> tuple[bytes, dict]:
    """Verify-path decode: concatenate chunk-row slices in output row order."""
    f, meta, entries = inspect(raw, filename, index, grid, chunk)
    nj, ni = grid
    cj, ci = chunk
    tiles = {}
    for (size, mask, offsets, caddr), filters in entries:
        tiles[(offsets[1] // cj, offsets[2] // ci)] = memoryview(
            apply_filters(f.raw[caddr:caddr + size], filters, mask, 1, cj * ci))
    parts = []
    for j in range(nj):
        tj, rj = divmod(j, cj)
        for ti in range(ni // ci):
            parts.append(tiles[(tj, ti)][rj * ci:(rj + 1) * ci])
    return b"".join(parts), meta


# ----------------------------------------------------------------- profile
def profile(grid_bytes: bytes, grid: tuple[int, int] = GRID, strict: bool = True) -> dict:
    """Statistics from the stored int8 values; raise on degenerate grids."""
    nj, ni = grid
    if len(grid_bytes) != nj * ni:
        raise DecodeError(f"grid holds {len(grid_bytes)} bytes, expected {nj * ni}")
    hist = collections.Counter(grid_bytes)
    signed = {(k - 256 if k > 127 else k): c for k, c in hist.items()}
    fill = signed.get(FILL, 0)
    valid = len(grid_bytes) - fill
    valid_vals = sorted(k for k in signed if k != FILL)
    stats = {
        "value_count": len(grid_bytes),
        "fill_count": fill,
        "fill_fraction": round(fill / len(grid_bytes), 6),
        "valid_count": valid,
        "distinct_values": len(signed),
        "distinct_valid_values": len(valid_vals),
        "min": min(signed),
        "max": max(signed),
        "valid_min": valid_vals[0] if valid_vals else None,
        "valid_max": valid_vals[-1] if valid_vals else None,
        "valid_mean_counts": round(sum(k * signed[k] for k in valid_vals) / valid, 4) if valid else None,
        "valid_mode": max(valid_vals, key=lambda k: (signed[k], -abs(k))) if valid_vals else None,
    }
    if not strict:
        return stats
    if not valid_vals:
        raise DecodeError("grid is entirely fill")
    if fill / len(grid_bytes) > MAX_FILL_FRACTION or valid / len(grid_bytes) < MIN_VALID_FRACTION:
        raise DecodeError(f"fill fraction {fill / len(grid_bytes):.4f} too high")
    if len(valid_vals) < MIN_DISTINCT_VALID:
        raise DecodeError(f"only {len(valid_vals)} distinct valid values")
    if stats["valid_min"] > -3 or stats["valid_max"] < 3:
        raise DecodeError(f"valid range {stats['valid_min']}..{stats['valid_max']} implausibly narrow")
    # Off-disk space must be fill: the four corners of the full-disk frame.
    for j, i in ((0, 0), (0, ni - 1), (nj - 1, 0), (nj - 1, ni - 1)):
        if grid_bytes[j * ni + i] != FILL_BYTE:
            raise DecodeError(f"corner pixel ({j},{i}) is not fill")
    # Every disk quadrant holds ocean, so each must carry retrievals.
    quads = []
    hj, hi = nj // 2, ni // 2
    for qj in (0, 1):
        for qi in (0, 1):
            count = 0
            for j in range(qj * hj, (qj + 1) * hj):
                row = grid_bytes[j * ni + qi * hi:j * ni + (qi + 1) * hi]
                count += hi - row.count(FILL_BYTE)
            quads.append(count)
    stats["quadrant_valid_counts"] = quads
    if min(quads) < MIN_QUADRANT_VALID:
        raise DecodeError(f"a disk quadrant has too few retrievals: {quads}")
    return stats


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 22):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- commands
def check_file(args) -> None:
    rows = {r["filename"]: r for r in read_sources(Path(args.sources))}
    if args.name not in rows:
        raise SystemExit(f"{args.name} is not pinned in sources.tsv")
    row = rows[args.name]
    path = Path(args.file)
    if path.stat().st_size != row["size"]:
        raise SystemExit(f"{args.name}: size {path.stat().st_size} != pinned {row['size']}")
    digest = sha256_file(path)
    if row["sha256"] not in ("-", "") and digest != row["sha256"]:
        raise SystemExit(f"{args.name}: sha256 {digest} != pinned {row['sha256']}")
    raw = path.read_bytes()
    try:
        grid, meta = decode(raw, args.name, "name")
        stats = profile(grid)
    except (H5Error, DecodeError, struct.error, KeyError, IndexError) as exc:
        raise SystemExit(f"{args.name}: decode/validation failed: {exc}")
    print(f"ok {args.name} sha256={digest} fill_fraction={stats['fill_fraction']:.4f} "
          f"valid={stats['valid_count']} valid_range={stats['valid_min']}..{stats['valid_max']} "
          f"start_time={meta['start_time']}")


def index_row(rel_path: str, row: dict, grid_bytes: bytes, stats: dict, meta: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel_path,
        "numeric_kind": "int",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(grid_bytes),
        "value_count": len(grid_bytes),
        "shape": list(GRID),
        "axes": ["nj", "ni"],
        "source_file": row["filename"],
        "source_sha256": row.get("observed_sha256", row["sha256"]),
        "granule_hour_utc": meta["granule_hour_utc"],
        "start_time": meta["start_time"],
        "sample_sha256": hashlib.sha256(grid_bytes).hexdigest(),
        "fill_value": FILL,
        "scale_factor": 0.1,
        "add_offset": 0.0,
        "units": "kelvin",
        "min": stats["min"],
        "max": stats["max"],
        "fill_count": stats["fill_count"],
        "fill_fraction": stats["fill_fraction"],
        "valid_count": stats["valid_count"],
        "valid_min": stats["valid_min"],
        "valid_max": stats["valid_max"],
        "distinct_values": stats["distinct_values"],
        "valid_mode": stats["valid_mode"],
        "valid_mean_counts": stats["valid_mean_counts"],
    }


def build(args) -> None:
    data_root = Path(args.data_root)
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    for row in rows:
        path = downloads / row["filename"]
        if not path.is_file() or path.stat().st_size != row["size"]:
            raise SystemExit(f"missing or wrong-size local file {path}")
        digest = sha256_file(path)
        if row["sha256"] not in ("-", "") and digest != row["sha256"]:
            raise SystemExit(f"{row['filename']}: sha256 {digest} != pinned {row['sha256']}")
        row["observed_sha256"] = digest
        grid, meta = decode(path.read_bytes(), row["filename"], "name")
        stats = profile(grid)
        target = out_dir / sample_name(row["filename"])
        tmp = target.with_suffix(".bin.tmp")
        tmp.write_bytes(grid)
        os.replace(tmp, target)
        rel = target.relative_to(data_root).as_posix()
        index_rows.append(index_row(rel, row, grid, stats, meta))
        print(f"sample {rel} fill_fraction={stats['fill_fraction']:.4f} valid={stats['valid_count']} "
              f"range={stats['valid_min']}..{stats['valid_max']} mode={stats['valid_mode']}", flush=True)
    tmp_index = index_dir / "samples.jsonl.tmp"
    with tmp_index.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp_index, index_dir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    fills = [r["fill_fraction"] for r in index_rows]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": total,
        "total_values": total,
        "valid_values": sum(r["valid_count"] for r in index_rows),
        "fill_fraction_min": min(fills),
        "fill_fraction_max": max(fills),
        "fill_fraction_mean": round(sum(fills) / len(fills), 6),
        "observed_source_sha256": {r["source_file"]: r["source_sha256"] for r in index_rows},
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"build_summary samples={len(index_rows)} bytes={total} valid_values={summary['valid_values']} "
          f"fill_fraction={summary['fill_fraction_min']:.4f}..{summary['fill_fraction_max']:.4f} "
          f"mean={summary['fill_fraction_mean']:.4f}")


def verify(args) -> None:
    data_root = Path(args.data_root)
    rows = read_sources(Path(args.sources))
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(rows):
        raise SystemExit(f"index has {len(index_rows)} rows, sources.tsv pins {len(rows)}")
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    expected_names = sorted(sample_name(r["filename"]) for r in rows)
    if on_disk != expected_names:
        raise SystemExit(f"sample files on disk differ from pinned granules: {on_disk} vs {expected_names}")
    hashes = set()
    total = 0
    for row, entry in zip(rows, index_rows):
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(row['filename'])}"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
                 "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                 "sample_size_bytes": GRID[0] * GRID[1], "value_count": GRID[0] * GRID[1],
                 "source_file": row["filename"], "fill_value": FILL}
        for key, want in fixed.items():
            if entry.get(key) != want:
                raise SystemExit(f"index {rel}: {key}={entry.get(key)!r}, expected {want!r}")
        src = downloads / row["filename"]
        if src.stat().st_size != row["size"]:
            raise SystemExit(f"{src} size changed")
        digest = sha256_file(src)
        if row["sha256"] not in ("-", "") and digest != row["sha256"]:
            raise SystemExit(f"{row['filename']}: sha256 {digest} != pinned {row['sha256']}")
        if entry["source_sha256"] != digest:
            raise SystemExit(f"{row['filename']}: source changed since build")
        fresh, meta = decode_rowwise(src.read_bytes(), row["filename"], "creation_order")
        sample = (data_root / rel).read_bytes()
        if sample != fresh:
            raise SystemExit(f"{rel} differs from an independent re-decode")
        stats = profile(sample)
        # Independent fill count straight from the bytes.
        if sample.count(bytes([FILL_BYTE])) != entry["fill_count"] or stats["fill_count"] != entry["fill_count"]:
            raise SystemExit(f"{rel}: fill_count mismatch")
        for key in ("min", "max", "valid_count", "valid_min", "valid_max", "distinct_values", "fill_fraction"):
            if stats[key] != entry[key]:
                raise SystemExit(f"{rel}: {key} {stats[key]!r} != index {entry[key]!r}")
        # min/max from the stored int8 bytes, computed a second way.
        signed = sorted({b - 256 if b > 127 else b for b in set(sample)})
        if (signed[0], signed[-1]) != (entry["min"], entry["max"]):
            raise SystemExit(f"{rel}: stored min/max mismatch")
        if meta["granule_hour_utc"] != entry["granule_hour_utc"]:
            raise SystemExit(f"{rel}: granule hour mismatch")
        h = hashlib.sha256(sample).hexdigest()
        if h != entry["sample_sha256"] or h in hashes:
            raise SystemExit(f"{rel}: sample hash mismatch or duplicate sample")
        hashes.add(h)
        total += len(sample)
        print(f"verified {rel} fill_fraction={stats['fill_fraction']:.4f} valid={stats['valid_count']} "
              f"range={stats['valid_min']}..{stats['valid_max']}", flush=True)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID:
        raise SystemExit("manifest series/dataset id mismatch")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if s["numeric_kind"] != "int" or s["bit_width"] != 8 or s["role"] != "primary":
        raise SystemExit("manifest series typing mismatch")
    print(f"verify_ok samples={len(rows)} bytes={total}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--sources", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--name", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    if args.cmd == "check-file":
        check_file(args)
    elif args.cmd == "build":
        build(args)
    elif args.cmd == "verify":
        verify(args)
    else:
        import selftest_acspo
        selftest_acspo.main()


if __name__ == "__main__":
    main()
