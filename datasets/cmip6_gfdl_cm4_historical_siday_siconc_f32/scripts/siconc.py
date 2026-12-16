#!/usr/bin/env python3
"""Build / verify the GFDL-CM4 CMIP6 historical daily sea-ice area fraction samples.

Sources: two pinned NetCDF4 files of the same CMIP6 dataset
(CMIP6.CMIP.NOAA-GFDL.GFDL-CM4.historical.r1i1p1f1.SIday.siconc.gr2.v20180701)
from the anonymous ``esgf-world`` S3 bucket:

* siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_19900101-20091231.nc (7300 days)
* siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_20100101-20141231.nc (1825 days)

``siconc`` (time, lat, lon) = (n, 90, 144) is little-endian IEEE float32,
stored one HDF5 chunk (1, 90, 144) per day with shuffle(4) + deflate.  Build
inflates and unshuffles every chunk and writes the stored 51,840 bytes
unchanged, one raw little-endian file per model day, (lat, lon) row-major.
Cells with no ocean hold the declared _FillValue 1e20 (bit pattern
0x60AD78EC); they are kept in place and classified by that exact pattern.

Subcommands:
  check-source  structural validation used by download.sh (no output files)
  build         decode all days, write samples + index + summary
  verify        independently re-derive every sample and check the index,
                statistics, missing-value policy and manifest totals

Pure standard library; works from local files only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import mmap
import os
import struct
import sys
import zlib
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import H5Error  # noqa: E402

DATASET_ID = "cmip6_gfdl_cm4_historical_siday_siconc_f32"
SERIES_ID = "siconc_day_f32"
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
FILL_F32_BYTES = struct.pack("<f", 1e20)            # ec 78 ad 60
FILL_BITS = struct.unpack("<I", FILL_F32_BYTES)[0]  # 0x60AD78EC
FILL_F32 = struct.unpack("<f", FILL_F32_BYTES)[0]   # 1.0000000200408773e+20
FILL_MESSAGE_V3 = bytes([3, 0x2B]) + struct.pack("<I", 4) + FILL_F32_BYTES
NEG_ZERO_BITS = 0x80000000
NOLEAP_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
BASE_YEAR = 1850  # time units: days since 1850-01-01 00:00:00, noleap

COMMON_ATTRS = {
    "source_id": "GFDL-CM4",
    "institution_id": "NOAA-GFDL",
    "experiment_id": "historical",
    "activity_id": "CMIP",
    "variant_label": "r1i1p1f1",
    "variable_id": "siconc",
    "table_id": "SIday",
    "frequency": "day",
    "grid_label": "gr2",
    "realm": "seaIce",
    "mip_era": "CMIP6",
}

SPEC = {
    "n_lat": 90,
    "n_lon": 144,
    "fill_cells": 3605,           # cells without any ocean on the native grid (probed; constant mask)
    "min_distinct_values": 500,   # real days have about 2,400-2,600 distinct non-fill values
    "min_ice_cells": 500,         # real days have about 2,500 cells with 0 < siconc <= 100
    "check_coords": True,
    "license_needle": "is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License",
    "grid_needle": "regridded from tripolar - nominal 0.25 deg latitude/longitude to 90,144; interpolation method: conserve_order1",
    "files": [
        {
            "name": "siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_19900101-20091231.nc",
            "size": 83402421,
            "tracking_id": "hdl:21.14100/78c6bafc-14e8-4bc8-ac89-4903cbffa0b8",
            "n_time": 7300,
            "time_first": 51100.5,    # 1990-01-01 12:00 in days since 1850-01-01 (noleap)
            "date_first": "19900101",
            "date_last": "20091231",
        },
        {
            "name": "siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_20100101-20141231.nc",
            "size": 20718067,
            "tracking_id": "hdl:21.14100/832589f9-2177-4058-a23d-99faa005a95c",
            "n_time": 1825,
            "time_first": 58400.5,    # 2010-01-01 12:00
            "date_first": "20100101",
            "date_last": "20141231",
        },
    ],
}


class RecipeError(ValueError):
    """Semantic problem with the source or the derived output."""


def require(condition: bool, what: str) -> None:
    if not condition:
        raise RecipeError(what)


# ------------------------------------------------------------ calendar
def noleap_date(days: float) -> str:
    """YYYYMMDD of the model day containing 'days since 1850-01-01' (noleap)."""
    require(days >= 0 and days - math.floor(days) == 0.5, f"time value {days!r} is not a mid-day stamp")
    n = int(math.floor(days))
    year = BASE_YEAR + n // 365
    doy = n % 365
    month = 0
    while doy >= NOLEAP_MONTH_DAYS[month]:
        doy -= NOLEAP_MONTH_DAYS[month]
        month += 1
    return f"{year:04d}{month + 1:02d}{doy + 1:02d}"


# ------------------------------------------------------------ HDF5 helpers
def open_raw(path: Path):
    fh = path.open("rb")
    size = os.fstat(fh.fileno()).st_size
    if size == 0:
        raise RecipeError(f"{path} is empty")
    return fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)


def attr_scalar(value):
    if isinstance(value, list):
        require(len(value) == 1, f"attribute holds {len(value)} values, expected 1")
        return value[0]
    return value


def check_filters(filters, element_size: int) -> None:
    ids = [fid for fid, _flags, _values in filters]
    require(ids == [h5lite.FILTER_SHUFFLE, h5lite.FILTER_DEFLATE], f"filter pipeline {filters} is not shuffle+deflate")
    require(tuple(filters[0][2]) == (element_size,), f"shuffle element size {filters[0][2]} != {element_size}")


def read_leading_chunked(f: h5lite.H5File, info: dict, element_size: int) -> bytes:
    """Whole dataset (C order) when only the leading axis is split into chunks."""
    shape = info["shape"]
    require(info["layout_class"] == 2, "dataset is not chunked")
    cd = info["chunk_dims"]
    require(len(cd) == len(shape) + 1 and cd[-1] == element_size, f"chunk dims {cd} vs element size {element_size}")
    require(tuple(cd[1:-1]) == tuple(shape[1:]), f"chunk dims {cd} split a non-leading axis of {shape}")
    entries, _final = f.chunk_index(info["chunk_btree"], len(shape) + 1)
    per_chunk = element_size
    for dim in cd[:-1]:
        per_chunk *= dim
    by_offset = {}
    for size, mask, offsets, addr in entries:
        require(all(o == 0 for o in offsets[1:]), f"unexpected chunk offsets {offsets}")
        require(offsets[0] % cd[0] == 0, f"misaligned chunk offset {offsets}")
        require(offsets[0] not in by_offset, f"duplicate chunk {offsets}")
        by_offset[offsets[0]] = (size, mask, addr)
    require(sorted(by_offset) == list(range(0, shape[0], cd[0])), "chunk index is incomplete")
    out = bytearray()
    for start in sorted(by_offset):
        size, mask, addr = by_offset[start]
        out += h5lite.decode_chunk(f.raw[addr:addr + size], info["filters"], mask, element_size, per_chunk)
    total = element_size
    for dim in shape:
        total *= dim
    return bytes(out[:total])


def open_source(path: Path, fspec: dict, spec: dict, link_index: str = "name", log=print) -> dict:
    """Open and validate one source file; return handles and decoded metadata."""
    fh, raw = open_raw(path)
    require(fspec["size"] is None or len(raw) == fspec["size"], f"{path.name}: size {len(raw)} != pinned {fspec['size']}")
    f = h5lite.H5File(raw)
    require(f.superblock_version == 2, f"{path.name}: superblock version {f.superblock_version}, expected 2")
    links = f.links(f.root_addr, link_index)
    for name in ("siconc", "time", "time_bnds", "lat", "lon"):
        require(name in links, f"{path.name}: root group lacks {name!r}")
    gattrs = f.attributes(f.root_addr)
    want = dict(COMMON_ATTRS, tracking_id=fspec["tracking_id"])
    for key, value in want.items():
        require(gattrs.get(key) == value, f"{path.name}: global attribute {key}={gattrs.get(key)!r}, expected {value!r}")
    license_text = gattrs.get("license", "")
    require(isinstance(license_text, str) and spec["license_needle"] in license_text,
            f"{path.name}: global license attribute unexpected: {license_text!r}")
    grid = gattrs.get("grid", "")
    require(isinstance(grid, str) and spec["grid_needle"] in grid, f"{path.name}: grid attribute {grid!r}")

    nt, ny, nx = fspec["n_time"], spec["n_lat"], spec["n_lon"]
    msgs = f.messages(links["siconc"])
    var = f.dataset(links["siconc"], msgs)
    require(var["shape"] == (nt, ny, nx), f"{path.name}: siconc shape {var['shape']} != {(nt, ny, nx)}")
    require(var["datatype"] == F32LE, f"{path.name}: siconc datatype {var['datatype'].hex()} is not LE IEEE float32")
    require(var["layout_class"] == 2 and tuple(var["chunk_dims"]) == (1, ny, nx, 4),
            f"{path.name}: siconc chunking {var.get('chunk_dims')} is not one (1,{ny},{nx}) chunk per day")
    check_filters(var["filters"], 4)
    fill = var["fill_value_raw"]
    require(fill == FILL_MESSAGE_V3, f"{path.name}: siconc fill value message {fill.hex() if fill else None}")
    vattrs = f.attributes(links["siconc"], msgs)
    expect_attrs = {
        "units": "%",
        "standard_name": "sea_ice_area_fraction",
        "long_name": "Sea Ice Area Fraction (Ocean Grid)",
        "cell_methods": "area: mean where sea time: mean",
        "interp_method": "conserve_order1",
    }
    for key, value in expect_attrs.items():
        require(vattrs.get(key) == value, f"{path.name}: siconc {key}={vattrs.get(key)!r}, expected {value!r}")
    for key in ("_FillValue", "missing_value"):
        v = attr_scalar(vattrs.get(key))
        require(isinstance(v, float) and struct.pack("<f", v) == FILL_F32_BYTES and v == FILL_F32,
                f"{path.name}: siconc {key}={vattrs.get(key)!r} is not float32 1e20")

    t_msgs = f.messages(links["time"])
    t_info = f.dataset(links["time"], t_msgs)
    require(t_info["shape"] == (nt,) and t_info["datatype"] == F64LE, f"{path.name}: time is not float64 (n_time,)")
    t_attrs = f.attributes(links["time"], t_msgs)
    require(t_attrs.get("units") == "days since 1850-01-01 00:00:00", f"{path.name}: time units {t_attrs.get('units')!r}")
    require(t_attrs.get("calendar") == "noleap", f"{path.name}: time calendar {t_attrs.get('calendar')!r}")
    check_filters(t_info["filters"], 8)
    times = list(struct.unpack(f"<{nt}d", read_leading_chunked(f, t_info, 8)))
    for i, t in enumerate(times):
        require(t == fspec["time_first"] + i, f"{path.name}: time[{i}]={t} is not time_first+{i}")
    b_info = f.dataset(links["time_bnds"])
    require(b_info["shape"] == (nt, 2) and b_info["datatype"] == F64LE, f"{path.name}: time_bnds is not float64 (n_time, 2)")
    check_filters(b_info["filters"], 8)
    bnds = struct.unpack(f"<{2 * nt}d", read_leading_chunked(f, b_info, 8))
    for i in range(nt):
        require(bnds[2 * i] == times[i] - 0.5 and bnds[2 * i + 1] == times[i] + 0.5,
                f"{path.name}: time_bnds[{i}]={bnds[2 * i:2 * i + 2]} is not time[{i}] -/+ 0.5")
    if spec["check_coords"]:
        lat_info = f.dataset(links["lat"])
        lon_info = f.dataset(links["lon"])
        require(lat_info["shape"] == (ny,) and lon_info["shape"] == (nx,), f"{path.name}: lat/lon shapes")
        check_filters(lat_info["filters"], 8)
        check_filters(lon_info["filters"], 8)
        lats = struct.unpack(f"<{ny}d", read_leading_chunked(f, lat_info, 8))
        lons = struct.unpack(f"<{nx}d", read_leading_chunked(f, lon_info, 8))
        lat0, dlat = -90.0 + 180.0 / (2 * ny), 180.0 / ny
        lon0, dlon = 360.0 / (2 * nx), 360.0 / nx
        require(all(abs(lats[i] - (lat0 + dlat * i)) < 1e-9 for i in range(ny)),
                f"{path.name}: lat is not {lat0}..{-lat0} step {dlat}")
        require(all(abs(lons[i] - (lon0 + dlon * i)) < 1e-9 for i in range(nx)),
                f"{path.name}: lon is not {lon0}..{360 - lon0} step {dlon}")

    entries, _final = f.chunk_index(var["chunk_btree"], 4)
    chunks = {}
    for size, mask, offsets, addr in entries:
        require(offsets[1:] == (0, 0, 0), f"{path.name}: siconc chunk offsets {offsets} split the grid")
        require(0 <= offsets[0] < nt and offsets[0] not in chunks, f"{path.name}: chunk offset {offsets} duplicate/out of range")
        require(mask == 0, f"{path.name}: siconc chunk {offsets[0]} has filter mask {mask:#x}")
        require(0 < size and addr + size <= len(raw), f"{path.name}: siconc chunk {offsets[0]} extent exceeds file")
        chunks[offsets[0]] = (addr, size)
    require(len(chunks) == nt, f"{path.name}: chunk index holds {len(chunks)} chunks, expected {nt}")
    dates = [noleap_date(t) for t in times]
    require(dates[0] == fspec["date_first"] and dates[-1] == fspec["date_last"],
            f"{path.name}: date span {dates[0]}..{dates[-1]}")
    log(f"source ok: {path.name} bytes={len(raw)} siconc={var['shape']} chunks={len(chunks)} "
        f"filters={var['filters']} dates={dates[0]}..{dates[-1]} checked_blocks={f.checked_blocks} index={link_index}")
    return {"fh": fh, "raw": raw, "f": f, "var": var, "chunks": chunks, "times": times, "bnds": bnds,
            "dates": dates, "license": license_text, "name": path.name}


def close_source(src: dict) -> None:
    src["raw"].close()
    src["fh"].close()


def decode_day(src: dict, index: int, spec: dict) -> bytes:
    addr, size = src["chunks"][index]
    nbytes = 4 * spec["n_lat"] * spec["n_lon"]
    return h5lite.decode_chunk(src["raw"][addr:addr + size], src["var"]["filters"], 0, 4, nbytes)


def field_stats(data: bytes, spec: dict, fill_positions: tuple[int, ...] | None) -> tuple[dict, tuple[int, ...]]:
    """Statistics of one stored float32 field (build path); raises on the missing-value policy.

    Returns (stats, fill_positions).  When ``fill_positions`` is given the
    field's fill cells must be exactly those positions.
    """
    bits = array("I")
    bits.frombytes(data)
    vals = array("f")
    vals.frombytes(data)
    if sys.byteorder != "little":
        bits.byteswap()
        vals.byteswap()
    n_fill = bits.count(FILL_BITS)
    if fill_positions is None:
        fill_positions = tuple(i for i, b in enumerate(bits) if b == FILL_BITS)
    require(n_fill == len(fill_positions) and all(bits[i] == FILL_BITS for i in fill_positions),
            f"fill mask changed: {n_fill} fill cells, expected the fixed {len(fill_positions)}-cell mask")
    require(spec["fill_cells"] is None or n_fill == spec["fill_cells"],
            f"{n_fill} fill cells, expected {spec['fill_cells']}")
    fill_set = set(fill_positions)
    good = [v for i, v in enumerate(vals) if i not in fill_set]
    for v in set(good):
        require(v == v and not math.isinf(v), f"non-finite value {v!r} in field")
        require(0.0 <= v <= 100.0, f"value {v!r} outside the 0..100 % range (and not the exact 1e20 fill pattern)")
    distinct = set(good)
    stats = {
        "min": min(distinct),
        "max": max(distinct),
        "fill_values": n_fill,
        "zero_values": good.count(0.0),
        "negative_zero_values": bits.count(NEG_ZERO_BITS),
        "hundred_values": good.count(100.0),
        "ice_values": sum(1 for v in good if v > 0.0),
        "distinct_values": len(distinct),
    }
    require(stats["distinct_values"] >= spec["min_distinct_values"],
            f"degenerate field: only {stats['distinct_values']} distinct non-fill values")
    require(stats["ice_values"] >= spec["min_ice_cells"], f"degenerate field: only {stats['ice_values']} ice cells")
    return stats, fill_positions


def sample_rel_path(date: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/siconc_SIday_{date}.bin"


def mask_digest(positions) -> str:
    return hashlib.sha256(struct.pack(f"<{len(positions)}I", *positions)).hexdigest()


def source_paths(download_dir: Path, spec: dict) -> list[Path]:
    return [download_dir / fs["name"] for fs in spec["files"]]


# ------------------------------------------------------------ build
def build(sources: list[Path], data_root: Path, spec: dict = SPEC, log=print) -> dict:
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*"):
        stale.unlink()
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir = data_root / "filtered" / DATASET_ID
    filtered_dir.mkdir(parents=True, exist_ok=True)
    ny, nx = spec["n_lat"], spec["n_lon"]
    ncell = ny * nx
    rows = []
    totals = {"fill_values": 0, "zero_values": 0, "hundred_values": 0, "ice_values": 0,
              "negative_zero_values": 0, "bytes": 0}
    gmin, gmax = math.inf, -math.inf
    max_zero_share = max_fill_share = max_hundred_share = 0.0
    fill_positions = None
    licenses = {}
    seen_hashes = set()
    prev_time = None
    record = 0
    for fspec, source in zip(spec["files"], sources):
        src = open_source(source, fspec, spec, "name", log)
        licenses[src["name"]] = src["license"]
        require(prev_time is None or src["times"][0] == prev_time + 1.0,
                f"{src['name']}: time axis does not continue the previous file ({prev_time} -> {src['times'][0]})")
        prev_time = src["times"][-1]
        for i in range(fspec["n_time"]):
            data = decode_day(src, i, spec)
            stats, fill_positions = field_stats(data, spec, fill_positions)
            digest = hashlib.sha256(data).hexdigest()
            require(digest not in seen_hashes, f"{src['name']} day {i}: duplicate field")
            seen_hashes.add(digest)
            rel = sample_rel_path(src["dates"][i])
            out = data_root / rel
            tmp = out.with_suffix(".bin.tmp")
            tmp.write_bytes(data)
            tmp.replace(out)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "float_format": "ieee754",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": ncell,
                "shape": [ny, nx],
                "axes": ["lat", "lon"],
                "record_index": record,
                "source_file": src["name"],
                "source_time_index": i,
                "time_days_since_1850_01_01_noleap": src["times"][i],
                "time_bnds": [src["bnds"][2 * i], src["bnds"][2 * i + 1]],
                "date_label": src["dates"][i],
                "fill_bits": f"0x{FILL_BITS:08X}",
                "sha256": digest,
            }
            row.update(stats)
            rows.append(row)
            for key in ("fill_values", "zero_values", "hundred_values", "ice_values", "negative_zero_values"):
                totals[key] += stats[key]
            totals["bytes"] += len(data)
            gmin, gmax = min(gmin, stats["min"]), max(gmax, stats["max"])
            max_zero_share = max(max_zero_share, stats["zero_values"] / ncell)
            max_fill_share = max(max_fill_share, stats["fill_values"] / ncell)
            max_hundred_share = max(max_hundred_share, stats["hundred_values"] / ncell)
            record += 1
            if record % 1000 == 0:
                log(f"  decoded {record} fields (last {src['dates'][i]})")
        close_source(src)
    index_path = index_dir / "samples.jsonl"
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_path)
    nval = len(rows) * ncell
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_files": [fs["name"] for fs in spec["files"]],
        "samples": len(rows),
        "values": nval,
        "total_size_bytes": totals["bytes"],
        "fill_bits": f"0x{FILL_BITS:08X}",
        "fill_cells_per_day": len(fill_positions),
        "fill_mask_sha256": mask_digest(fill_positions),
        "fill_share": totals["fill_values"] / nval,
        "zero_share": totals["zero_values"] / nval,
        "hundred_share": totals["hundred_values"] / nval,
        "ice_share": totals["ice_values"] / nval,
        "negative_zero_values": totals["negative_zero_values"],
        "max_day_fill_share": max_fill_share,
        "max_day_zero_share": max_zero_share,
        "max_day_hundred_share": max_hundred_share,
        "min_non_fill": gmin,
        "max_non_fill": gmax,
        "date_first": rows[0]["date_label"],
        "date_last": rows[-1]["date_label"],
        "license_attributes": licenses,
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    log(f"build ok: samples={summary['samples']} values={nval} bytes={totals['bytes']} "
        f"fill_share={summary['fill_share']:.4f} zero_share={summary['zero_share']:.4f} "
        f"hundred_share={summary['hundred_share']:.6f} max_day_zero_share={max_zero_share:.4f} "
        f"max_day_fill_share={max_fill_share:.4f} min={gmin!r} max={gmax!r}")
    return summary


# ------------------------------------------------------------ verify
def verify_unshuffle4(data: bytes) -> bytes:
    """Independent per-element inverse of the 4-byte HDF5 shuffle (slow; spot checks only)."""
    n = len(data) // 4
    out = bytearray(4 * n)
    for k in range(n):
        out[4 * k] = data[k]
        out[4 * k + 1] = data[n + k]
        out[4 * k + 2] = data[2 * n + k]
        out[4 * k + 3] = data[3 * n + k]
    return bytes(out) + data[4 * n:]


def verify_date(days: float) -> str:
    """Independent noleap date: cumulative day-of-year table lookup."""
    n = int(days - 0.5)
    if n + 0.5 != days:
        raise RecipeError(f"time {days} is not a mid-day stamp")
    starts = [0]
    for m in NOLEAP_MONTH_DAYS:
        starts.append(starts[-1] + m)
    year, doy = divmod(n, 365)
    month = max(m for m in range(12) if starts[m] <= doy)
    return "%04d%02d%02d" % (BASE_YEAR + year, month + 1, doy - starts[month] + 1)


def verify_stats(data: bytes, spec: dict) -> tuple[dict, tuple[int, ...]]:
    """Recompute field statistics from bit patterns and sorted values (different path from build)."""
    n = len(data) // 4
    bits = struct.unpack(f"<{n}I", data)
    fill_pos = tuple(i for i in range(n) if bits[i] == FILL_BITS)
    good_bits = [b for b in bits if b != FILL_BITS]
    for b in set(good_bits):
        if (b & 0x7F800000) == 0x7F800000:
            raise RecipeError("NaN/Inf bit pattern present")
        if b & 0x80000000 and b != NEG_ZERO_BITS:
            raise RecipeError(f"negative value bit pattern {b:#010x} present")
    good = sorted(struct.unpack(f"<{len(good_bits)}f", struct.pack(f"<{len(good_bits)}I", *good_bits)))
    if not good or good[-1] > 100.0:
        raise RecipeError(f"value above 100 % present ({good[-1] if good else None})")
    zeros = 0
    while zeros < len(good) and good[zeros] == 0.0:
        zeros += 1
    lo = len(good)
    while lo > 0 and good[lo - 1] == 100.0:
        lo -= 1
    distinct = 1 + sum(1 for a, b in zip(good, good[1:]) if a != b)
    stats = {
        "min": good[0],
        "max": good[-1],
        "fill_values": len(fill_pos),
        "zero_values": zeros,
        "negative_zero_values": good_bits.count(NEG_ZERO_BITS),
        "hundred_values": len(good) - lo,
        "ice_values": len(good) - zeros,
        "distinct_values": distinct,
    }
    if distinct < spec["min_distinct_values"] or stats["ice_values"] < spec["min_ice_cells"]:
        raise RecipeError(f"degenerate field (distinct={distinct}, ice cells={stats['ice_values']})")
    return stats, fill_pos


def verify(sources: list[Path], data_root: Path, manifest: Path | None, spec: dict = SPEC, log=print) -> dict:
    ny, nx = spec["n_lat"], spec["n_lon"]
    total_days = sum(fs["n_time"] for fs in spec["files"])
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(len(rows) == total_days, f"index has {len(rows)} rows, expected {total_days}")
    sample_root = data_root / "samples" / DATASET_ID
    require(sorted(p.name for p in sample_root.iterdir()) == [SERIES_ID], "unexpected series directories")
    on_disk = sorted(p.name for p in (sample_root / SERIES_ID).iterdir())
    require(on_disk == sorted(Path(r["sample_path"]).name for r in rows), "sample files and index rows differ")
    summary = json.loads((data_root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))
    total_bytes = 0
    record = 0
    mask = None
    counts = {"fill_values": 0, "zero_values": 0, "hundred_values": 0}
    hashes = set()
    prev_date_time = None
    for fspec, source in zip(spec["files"], sources):
        # Independent link resolution: creation-order index instead of the name index.
        src = open_source(source, fspec, spec, "creation_order", log)
        nt = fspec["n_time"]
        spot = set(range(0, nt, 365)) | {nt - 1}
        for i in range(nt):
            row = rows[record]
            t = src["times"][i]
            require(prev_date_time is None or t == prev_date_time + 1.0, f"record {record}: time not contiguous")
            prev_date_time = t
            date = verify_date(t)
            expect = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "float_format": "ieee754",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * ny * nx,
                "value_count": ny * nx, "shape": [ny, nx], "axes": ["lat", "lon"], "record_index": record,
                "source_file": fspec["name"], "source_time_index": i, "date_label": date,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/siconc_SIday_{date}.bin",
                "time_days_since_1850_01_01_noleap": t, "time_bnds": [t - 0.5, t + 0.5],
                "fill_bits": "0x60AD78EC",
            }
            for key, value in expect.items():
                require(row.get(key) == value, f"row {record} field {key}={row.get(key)!r}, expected {value!r}")
            stored = (data_root / row["sample_path"]).read_bytes()
            require(len(stored) == 4 * ny * nx, f"row {record} sample has {len(stored)} bytes")
            require(stored == decode_day(src, i, spec), f"row {record} sample bytes differ from the re-decoded chunk")
            if i in spot:
                addr, size = src["chunks"][i]
                independent = verify_unshuffle4(zlib.decompress(bytes(src["raw"][addr:addr + size])))
                require(independent == stored, f"row {record} independent unshuffle disagrees")
            digest = hashlib.sha256(stored).hexdigest()
            require(row.get("sha256") == digest, f"row {record} sha256 mismatch")
            hashes.add(digest)
            stats, fill_pos = verify_stats(stored, spec)
            if mask is None:
                mask = fill_pos
                require(spec["fill_cells"] is None or len(mask) == spec["fill_cells"],
                        f"{len(mask)} fill cells, expected {spec['fill_cells']}")
            require(fill_pos == mask, f"row {record}: fill mask differs from the first day's")
            for key, value in stats.items():
                require(row.get(key) == value, f"row {record} {key}={row.get(key)!r}, recomputed {value!r}")
            for key in counts:
                counts[key] += stats[key]
            total_bytes += len(stored)
            record += 1
            if record % 1000 == 0:
                log(f"  verified {record}/{total_days} fields (last {date})")
        close_source(src)
    require(len(hashes) == total_days, "duplicate daily fields")
    nval = total_days * ny * nx
    require(summary.get("samples") == total_days and summary.get("total_size_bytes") == total_bytes,
            "build summary totals disagree")
    require(summary.get("fill_mask_sha256") == mask_digest(mask), "build summary fill mask digest disagrees")
    for key, name in (("fill_values", "fill_share"), ("zero_values", "zero_share"), ("hundred_values", "hundred_share")):
        require(abs(summary.get(name, -1) - counts[key] / nval) < 1e-12, f"build summary {name} disagrees")
    if manifest is not None:
        import tomllib
        doc = tomllib.loads(manifest.read_text(encoding="utf-8"))
        require(doc.get("dataset_id") == DATASET_ID, "manifest dataset_id")
        series = [s for s in doc.get("series", []) if s.get("id") == SERIES_ID]
        require(len(series) == 1, "manifest lacks the series")
        require(len(doc.get("series", [])) == 1, "manifest declares extra series")
        require(series[0].get("sample_count") == total_days,
                f"manifest sample_count {series[0].get('sample_count')} != {total_days}")
        require(series[0].get("total_size_bytes") == total_bytes,
                f"manifest total_size_bytes {series[0].get('total_size_bytes')} != {total_bytes}")
        for fspec in spec["files"]:
            res = [r for r in doc.get("resources", []) if r.get("local_path", "").endswith(fspec["name"])]
            require(len(res) == 1 and res[0].get("size_bytes") == fspec["size"], f"manifest resource size {fspec['name']}")
    log(f"verify ok: samples={total_days} bytes={total_bytes} fill_cells_per_day={len(mask)} "
        f"fill_share={counts['fill_values'] / nval:.4f} zero_share={counts['zero_values'] / nval:.4f} "
        f"hundred_share={counts['hundred_values'] / nval:.6f}")
    return {"samples": total_days, "total_size_bytes": total_bytes}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check-source", "build", "verify"])
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    sources = source_paths(args.download_dir, SPEC)
    try:
        if args.command == "check-source":
            mask = None
            for fspec, source in zip(SPEC["files"], sources):
                src = open_source(source, fspec, SPEC)
                for i in (0, fspec["n_time"] // 2, fspec["n_time"] - 1):
                    stats, mask = field_stats(decode_day(src, i, SPEC), SPEC, mask)
                    print(f"  {source.name} day {src['dates'][i]}: max={stats['max']!r} fill={stats['fill_values']} "
                          f"zero={stats['zero_values']} ice={stats['ice_values']} hundred={stats['hundred_values']} "
                          f"distinct={stats['distinct_values']}")
                print(f"  license attribute: {src['license'][:140]}...")
                close_source(src)
        elif args.command == "build":
            build(sources, args.data_root)
        else:
            verify(sources, args.data_root, args.manifest)
    except (RecipeError, H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
