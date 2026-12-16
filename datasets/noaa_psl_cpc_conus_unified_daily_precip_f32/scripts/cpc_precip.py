#!/usr/bin/env python3
"""Download checks, build and verify for the NOAA PSL copy of the CPC Unified
Gauge-Based Analysis of Daily Precipitation over CONUS, V1.0 retrospective
(0.25 degree, 120 x 300 grid), years 1997-2006.

Network I/O is done by download.sh with curl; this script only parses what
curl fetched.  Each yearly NetCDF4 file holds ``precip`` as float32
(days, 120, 300), one shuffle(4)+deflate chunk per day.  One primary sample is
one analysis day: the decoded 120 x 300 float32 grid, stored values unchanged
(including the missing_value fill cells outside the CONUS analysis domain), in
stored row-major order (lat south-to-north, lon west-to-east), little-endian.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import itertools
import json
import math
import shutil
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "noaa_psl_cpc_conus_unified_daily_precip_f32"
SERIES_ID = "cpc_conus_unified_v1_daily_precip_f32"
NATURAL_RECORD_KIND = "cpc_unified_conus_v1_daily_quarter_degree_precip_analysis_grid"
VARIABLE = "precip"
BASE_URL = "https://downloads.psl.noaa.gov/Datasets/cpc_us_precip"

# Scope: the V1.0 retrospective yearly files 1997-2006 (never RT/, never the
# 0.5-degree global product).  Pinned 2026-12-15 by HEAD requests; the files
# were re-stamped on PSL on 2026-10-13.  (size, ETag, Last-Modified, sha256).
# sha256 was "" until the first complete download (2026-12-15) was observed; the
# observed digests (downloads/<id>/sha256.observed.tsv) are pinned here and any
# later change is fatal.
PINS: dict[int, tuple[int, str, str, str]] = {
    1997: (11494530, '"af6482-65dbd65dcd6c7"', "Tue, 13 Oct 2026 18:58:19 GMT", "7f255794f00859b0295befc211f0b9ec79bed4b1c7b3a23a357e9c0c46c53996"),
    1998: (11574756, '"b09de4-65dbd65df39c2"', "Tue, 13 Oct 2026 18:58:19 GMT", "582ab54e89f8d8613b1b5e9e02e6538fc6d6b6dcc05ace2dac1f334099bc719c"),
    1999: (10777196, '"a4726c-65dbd65e1a11f"', "Tue, 13 Oct 2026 18:58:19 GMT", "8f53e904d4ecf1cc6eccc3eb4d7ac6e348599326bc6b1ee32eb6e6d8e0419bf4"),
    2000: (11236108, '"ab730c-65dbd65e3dd41"', "Tue, 13 Oct 2026 18:58:19 GMT", "ea0e23f106b971e88dac9e767c58dbbbcc48ccf1fe627b3a007ab14995a289a3"),
    2001: (11019064, '"a82338-65dbd65e63da0"', "Tue, 13 Oct 2026 18:58:20 GMT", "af6c461aa45672f76de32cdfdd43a80d320dbfdce1527d0de745448cc0daf4cc"),
    2002: (10804735, '"a4ddff-65dbd65e87727"', "Tue, 13 Oct 2026 18:58:20 GMT", "f3bc007b89bbd875d6c7b8ac3669256856126860453ae9f7020e97aed05bca26"),
    2003: (10927633, '"a6be11-65dbd65eabc59"', "Tue, 13 Oct 2026 18:58:20 GMT", "55355c3b8ecbdf3dc528ff17fd8ef1c96803b68cf00c505d46197093559b6c14"),
    2004: (10103731, '"9a2bb3-65dbd65ef26cb"', "Tue, 13 Oct 2026 18:58:20 GMT", "2a5df2d2e56517e7cb75c5050c796f529d67904c0961441ed9063e8c8c3c6ffc"),
    2005: (9655520, '"9354e0-65dbd65f139f1"', "Tue, 13 Oct 2026 18:58:20 GMT", "00512104705e7607802a3dee80d5fd3dffcaa05532746481b27eddf75ec51fbb"),
    2006: (9438585, '"900579-65dbd65f3489b"', "Tue, 13 Oct 2026 18:58:20 GMT", "2a03fcc7ce816d1113b3039251b59a7dc442e740d75dd04c95e58165f4afa755"),
}
YEARS = sorted(PINS)
EXPECTED_SOURCE_BYTES = 107_031_858
EXPECTED_DAYS = 3652

DISCLAIMER_NAME = "psl_disclaimer.html"
DISCLAIMER_NEEDLE = "information on government servers are in the public domain"

ROWS, COLS = 120, 300
VALUE_COUNT = ROWS * COLS
STORED_BYTES = 4 * VALUE_COUNT
# HDF5 datatype messages: little-endian IEEE float32 / float64.
F32_DATATYPE = bytes.fromhex("11201f000400000000002000170800177f000000")
F64_DATATYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
# missing_value attribute: float32 raw bytes 00 00 f0 fc = -9.96921e36
# (the negated netCDF default float fill).  Classified by this 32-bit pattern.
FILL_WORD = 0xFCF00000
FILL_BYTES = struct.pack("<I", FILL_WORD)
FILL_FLOAT = struct.unpack("<f", FILL_BYTES)[0]
VALID_MAX = 700.0
MIN_NONFILL_CELLS = 1000
MIN_DISTINCT_NONFILL = 1000
MAX_ONE_VALUE_FRACTION = 0.80

LAT0, LON0, STEP = 20.125, 230.125, 0.25
EPOCH = dt.date(1800, 1, 1)
TIME_UNITS = "hours since 1800-01-01 00:00:0.0"
EXPECTED_GLOBAL_ATTRS = {
    "title": "CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS at PSD",
    "dataset_title": "CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS",
    "Conventions": "COARDS",
}
EXPECTED_VARIABLE_ATTRS = {
    "long_name": "Daily Accumulated Precipitation",
    "units": "mm",
    "valid_range": [0.0, VALID_MAX],
    "dataset": "CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS",
}
FORBIDDEN_VARIABLE_ATTRS = ("scale_factor", "add_offset")
EXPECTED_LINKS = {"lat", "lon", "time", VARIABLE}


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_name(year: int) -> str:
    return f"precip.V1.0.{year}.nc"


def year_dates(year: int) -> list[dt.date]:
    start = dt.date(year, 1, 1)
    return [start + dt.timedelta(days=i) for i in range((dt.date(year + 1, 1, 1) - start).days)]


def check_pins() -> None:
    if sum(p[0] for p in PINS.values()) != EXPECTED_SOURCE_BYTES:
        fail("pinned sizes do not add up to EXPECTED_SOURCE_BYTES")
    if sum(len(year_dates(y)) for y in YEARS) != EXPECTED_DAYS:
        fail("pinned years do not hold EXPECTED_DAYS days")


# --------------------------------------------------------------------------
# download checks (called by download.sh)
def parse_headers(text: str) -> dict[str, str]:
    """Headers of the last HTTP response block in a curl -D dump."""
    blocks = [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip().startswith("HTTP/")]
    if not blocks:
        fail("no HTTP response in header dump")
    lines = blocks[-1].strip().split("\n")
    status = lines[0].split()
    if len(status) < 2 or status[1] != "200":
        fail(f"HEAD status {lines[0]!r}")
    out = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            out[key.strip().lower()] = value.strip()
    return out


def cmd_check_head(args: argparse.Namespace) -> None:
    size, etag, modified, _sha = PINS[args.year]
    headers = parse_headers(args.headers.read_text(encoding="latin-1"))
    got = (headers.get("content-length"), headers.get("etag"), headers.get("last-modified"))
    want = (str(size), etag, modified)
    if got != want:
        fail(f"{file_name(args.year)} upstream drift: HEAD (length, etag, last-modified)={got} != pinned {want}")
    print(f"head_ok {file_name(args.year)} size={size} etag={etag}")


def check_source_bytes(data: bytes, year: int) -> str | None:
    size, _etag, _modified, sha = PINS[year]
    if len(data) != size:
        return f"size {len(data)} != pinned {size}"
    if data[:8] != h5lite.HDF5_SIGNATURE:
        return "missing HDF5 signature"
    if sha and sha256_hex(data) != sha:
        return f"sha256 {sha256_hex(data)} != pinned {sha}"
    return None


def cmd_check_file(args: argparse.Namespace) -> None:
    data = args.path.read_bytes() if args.path.is_file() else b""
    problem = check_source_bytes(data, args.year)
    if problem:
        fail(f"{args.path.name}: {problem}")
    print(f"file_ok {args.path.name}")


def check_disclaimer(downloads: Path) -> None:
    path = downloads / DISCLAIMER_NAME
    if not path.is_file():
        fail("PSL disclaimer page missing")
    text = " ".join(path.read_text(encoding="utf-8", errors="replace").split())
    if DISCLAIMER_NEEDLE not in text:
        fail("PSL disclaimer no longer contains the public-domain statement")
    print("license_statement=ok")


# --------------------------------------------------------------------------
# decoding
class CPCH5(h5lite.H5File):
    """h5lite reader that also keeps the raw (datatype, value bytes) of every
    decoded attribute, so the missing_value bit pattern is read exactly."""

    def __init__(self, raw: bytes):
        super().__init__(raw)
        self.attr_raw: dict[str, tuple[bytes, bytes]] = {}

    def decode_attribute(self, payload: bytes) -> tuple[str, object]:
        name, value = super().decode_attribute(payload)
        version = payload[0]
        name_size, type_size, space_size = struct.unpack_from("<HHH", payload, 2)
        pos = 8 + (1 if version == 3 else 0)

        def span(size: int) -> int:
            return ((size + 7) & ~7) if version == 1 else size

        dtype_start = pos + span(name_size)
        data_start = dtype_start + span(type_size) + span(space_size)
        self.attr_raw[name] = (payload[dtype_start:dtype_start + type_size], payload[data_start:])
        return name, value


def unshuffle_slices(shuffled: bytes) -> bytes:
    """HDF5 shuffle inverse for 4-byte elements (build route)."""
    n = len(shuffled) // 4
    out = bytearray(len(shuffled))
    for j in range(4):
        out[j::4] = shuffled[j * n:(j + 1) * n]
    return bytes(out)


def unshuffle_zip(shuffled: bytes) -> bytes:
    """Independent shuffle inverse (verify route): 4-way interleave."""
    n = len(shuffled) // 4
    planes = [shuffled[j * n:(j + 1) * n] for j in range(4)]
    return bytes(itertools.chain.from_iterable(zip(*planes)))


def read_axis(h5: h5lite.H5File, addr: int, count: int) -> tuple[float, ...]:
    info = h5.dataset(addr)
    if info["shape"] != (count,) or info["datatype"] != F32_DATATYPE or info["filters"]:
        raise h5lite.H5Error(f"axis is not an unfiltered float32[{count}]")
    layout = info["layout_raw"]
    if info["layout_class"] != 1 or len(layout) != 18:
        raise h5lite.H5Error(f"axis layout is not contiguous: {layout.hex()}")
    data_addr, size = struct.unpack_from("<QQ", layout, 2)
    if size != 4 * count or data_addr + size > len(h5.raw):
        raise h5lite.H5Error("axis extent mismatch")
    return struct.unpack_from(f"<{count}f", h5.raw, data_addr)


def read_time(h5: h5lite.H5File, addr: int, count: int) -> list[float]:
    """time: float64[count] stored as unfiltered (1,) chunks (unlimited dim)."""
    info = h5.dataset(addr)
    if info["shape"] != (count,) or info["datatype"] != F64_DATATYPE or info["filters"]:
        raise h5lite.H5Error(f"time is not an unfiltered float64[{count}]")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (1, 8):
        raise h5lite.H5Error(f"time layout is not (1,) chunks: {info['layout_raw'].hex()}")
    chunks, _final = h5.chunk_index(info["chunk_btree"], 2)
    chunks = sorted(chunks, key=lambda c: c[2])
    if [c[2] for c in chunks] != [(i, 0) for i in range(count)]:
        raise h5lite.H5Error("time chunk keys are not 0..count-1")
    out = []
    for size, mask, _offsets, caddr in chunks:
        if size != 8 or mask != 0 or caddr + 8 > len(h5.raw):
            raise h5lite.H5Error("unexpected time chunk")
        out.append(struct.unpack_from("<d", h5.raw, caddr)[0])
    return out


def decode_file(raw: bytes, start: dt.date, ndays: int, link_index: str, unshuffle) -> tuple[list[bytes], dict]:
    """Decode and validate one yearly file; returns the per-day little-endian
    120x300 float32 grids (stored values, row-major) and file metadata."""
    h5 = CPCH5(raw)
    links = h5.links(h5.root_addr, index=link_index)
    if set(links) != EXPECTED_LINKS:
        raise h5lite.H5Error(f"root links {sorted(links)} != {sorted(EXPECTED_LINKS)}")
    attrs_global = h5.attributes(h5.root_addr)
    for key, expected in EXPECTED_GLOBAL_ATTRS.items():
        if attrs_global.get(key) != expected:
            raise h5lite.H5Error(f"global attribute {key}={attrs_global.get(key)!r} != {expected!r}")
    lat = read_axis(h5, links["lat"], ROWS)
    lon = read_axis(h5, links["lon"], COLS)
    if any(v != LAT0 + STEP * i for i, v in enumerate(lat)):
        raise h5lite.H5Error("lat axis is not 20.125 .. 49.875 by 0.25")
    if any(v != LON0 + STEP * j for j, v in enumerate(lon)):
        raise h5lite.H5Error("lon axis is not 230.125 .. 304.875 by 0.25")
    time_attrs = h5.attributes(links["time"])
    if time_attrs.get("units") != TIME_UNITS:
        raise h5lite.H5Error(f"time units {time_attrs.get('units')!r} != {TIME_UNITS!r}")
    times = read_time(h5, links["time"], ndays)
    first = (start - EPOCH).days * 24
    if times != [float(first + 24 * i) for i in range(ndays)]:
        raise h5lite.H5Error(f"time axis is not consecutive days from {start}")

    addr = links[VARIABLE]
    h5.attr_raw = {}
    attrs = h5.attributes(addr)
    for key, expected in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    for key in FORBIDDEN_VARIABLE_ATTRS:
        if key in attrs:
            raise h5lite.H5Error(f"{VARIABLE} carries packing attribute {key}={attrs[key]!r}")
    if "missing_value" not in h5.attr_raw:
        raise h5lite.H5Error("precip has no missing_value attribute")
    for key in ("missing_value", "_FillValue"):
        if key in h5.attr_raw:
            dtype_bytes, value_bytes = h5.attr_raw[key]
            if dtype_bytes != F32_DATATYPE or value_bytes != FILL_BYTES:
                raise h5lite.H5Error(
                    f"{VARIABLE}.{key} is not float32 0x{FILL_WORD:08x}: dtype={dtype_bytes.hex()} value={value_bytes.hex()}"
                )

    info = h5.dataset(addr)
    if info["shape"] != (ndays, ROWS, COLS):
        raise h5lite.H5Error(f"dataspace {info['shape']} != {(ndays, ROWS, COLS)}")
    if info["datatype"] != F32_DATATYPE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian IEEE float32")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (1, ROWS, COLS, 4):
        raise h5lite.H5Error(f"layout is not one (1,{ROWS},{COLS}) chunk per day: {info['layout_raw'].hex()}")
    filters = info["filters"]
    if [fid for fid, _flags, _cd in filters] != [FILTER_SHUFFLE, FILTER_DEFLATE] or filters[0][2] != (4,):
        raise h5lite.H5Error(f"filter pipeline {filters} is not shuffle(4) + deflate")
    deflate_params = filters[1][2]
    if len(deflate_params) != 1 or not 0 <= deflate_params[0] <= 9:
        raise h5lite.H5Error(f"unexpected deflate parameters {deflate_params}")
    chunks, _final = h5.chunk_index(info["chunk_btree"], 4)
    chunks = sorted(chunks, key=lambda c: c[2])
    if [c[2] for c in chunks] != [(d, 0, 0, 0) for d in range(ndays)]:
        raise h5lite.H5Error(f"chunk keys are not one per day 0..{ndays - 1} (found {len(chunks)})")
    grids = []
    stored_total = 0
    for stored_size, mask, offsets, chunk_addr in chunks:
        if mask != 0:
            raise h5lite.H5Error(f"chunk {offsets} has filter mask {mask}")
        if stored_size <= 0 or chunk_addr + stored_size > len(raw):
            raise h5lite.H5Error(f"chunk {offsets} extent exceeds file")
        inflater = zlib.decompressobj()
        shuffled = inflater.decompress(raw[chunk_addr:chunk_addr + stored_size], STORED_BYTES + 1)
        if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail or len(shuffled) != STORED_BYTES:
            raise h5lite.H5Error(f"chunk {offsets} does not inflate to exactly {STORED_BYTES} bytes")
        grids.append(unshuffle(shuffled))
        stored_total += stored_size
    meta = {
        "writer": attrs_global.get("_NCProperties"),
        "superblock_version": h5.superblock_version,
        "deflate_level": deflate_params[0],
        "stored_chunk_bytes": stored_total,
        "checked_metadata_blocks": h5.checked_blocks,
    }
    return grids, meta


# ------------------------------------------------------- missing-value policy
def classify_array(grid: bytes) -> tuple[int, list[float], bytes]:
    """Build route: typed array and float comparison against the
    missing_value float.  Returns (fill count, non-fill values, fill mask)."""
    if len(grid) != STORED_BYTES:
        raise h5lite.H5Error("grid has the wrong byte length")
    values = array.array("f")
    values.frombytes(grid)
    if sys.byteorder == "big":
        values.byteswap()
    mask = bytes(1 if v == FILL_FLOAT else 0 for v in values)
    kept = [v for v in values if v != FILL_FLOAT]
    for v in kept:
        if v != v or v in (math.inf, -math.inf):
            raise h5lite.H5Error("NaN or infinite non-fill value")
        if v < 0 or (v == 0 and math.copysign(1.0, v) < 0):
            raise h5lite.H5Error(f"negative non-fill value {v!r}")
    return VALUE_COUNT - len(kept), kept, mask


def classify_bits(grid: bytes) -> tuple[int, list[float], bytes]:
    """Verify route: classify each 32-bit word by pattern (fill, NaN/inf by
    all-ones exponent, negative by sign bit, including -0.0)."""
    if len(grid) != STORED_BYTES:
        raise h5lite.H5Error("grid has the wrong byte length")
    words = struct.unpack(f"<{VALUE_COUNT}I", grid)
    mask = bytearray(VALUE_COUNT)
    kept_words = []
    for i, word in enumerate(words):
        if word == FILL_WORD:
            mask[i] = 1
        elif word & 0x7F800000 == 0x7F800000:
            raise h5lite.H5Error(f"NaN/inf word 0x{word:08x}")
        elif word & 0x80000000:
            raise h5lite.H5Error(f"negative non-fill word 0x{word:08x}")
        else:
            kept_words.append(word)
    kept = list(struct.unpack(f"<{len(kept_words)}f", struct.pack(f"<{len(kept_words)}I", *kept_words)))
    return VALUE_COUNT - len(kept), kept, bytes(mask)


def day_profile(grid: bytes, fill: int, kept: list[float], mask: bytes) -> dict:
    count = len(kept)
    if count + fill != VALUE_COUNT:
        raise h5lite.H5Error("fill + non-fill cells != grid size")
    if count < MIN_NONFILL_CELLS:
        raise h5lite.H5Error(f"only {count} non-fill cells (< {MIN_NONFILL_CELLS})")
    lo, hi = min(kept), max(kept)
    if hi > VALID_MAX:
        raise h5lite.H5Error(f"non-fill value {hi} above valid_range max {VALID_MAX}")
    counts = collections.Counter(kept)
    if len(counts) < MIN_DISTINCT_NONFILL:
        raise h5lite.H5Error(f"only {len(counts)} distinct non-fill values (degenerate)")
    top_nonfill = counts.most_common(1)[0][1]
    top_fraction = max(fill, top_nonfill) / VALUE_COUNT
    if top_fraction >= MAX_ONE_VALUE_FRACTION:
        raise h5lite.H5Error(f"one value holds {top_fraction:.3f} of the grid (>= {MAX_ONE_VALUE_FRACTION})")
    zero = counts.get(0.0, 0)
    return {
        "value_count": VALUE_COUNT,
        "fill_cells": fill,
        "fill_fraction": round(fill / VALUE_COUNT, 6),
        "zero_cells": zero,
        "zero_fraction": round(zero / VALUE_COUNT, 6),
        "positive_cells": count - zero,
        "min": lo,
        "max": hi,
        "mean_nonfill": round(math.fsum(kept) / count, 6),
        "distinct_nonfill_values": len(counts),
        "most_common_fraction": round(top_fraction, 6),
        "fill_mask_sha256": sha256_hex(mask),
        "sha256": sha256_hex(grid),
    }


# --------------------------------------------------------------------------
def source_path(downloads: Path, year: int) -> Path:
    return downloads / file_name(year)


def sample_rel(day: dt.date) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{day.year}/cpc_conus_precip_{day:%Y%m%d}.bin"


def index_row(year: int, number: int, day: dt.date, source_sha: str, profile: dict) -> dict:
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(day),
        "numeric_kind": "float",
        "float_format": "ieee754",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": STORED_BYTES,
        "sample_shape": [ROWS, COLS],
        "sample_axes": ["lat_south_to_north", "lon_west_to_east"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_name": file_name(year),
        "source_size_bytes": PINS[year][0],
        "source_sha256": source_sha,
        "source_day_index": number,
        "date": day.isoformat(),
        "time_hours_since_1800": (day - EPOCH).days * 24,
        "missing_value_bits": f"0x{FILL_WORD:08x}",
    }
    row.update(profile)
    return row


def scan(args: argparse.Namespace, link_index: str, unshuffle, classify, consumer) -> dict:
    check_pins()
    profiles = []
    masks = collections.Counter()
    writers = collections.Counter()
    observed_sha = {}
    aggregate = hashlib.sha256()
    for year in YEARS:
        path = source_path(args.downloads, year)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, year)
        if problem:
            fail(f"{path.name}: {problem}")
        observed_sha[year] = sha256_hex(raw)
        dates = year_dates(year)
        try:
            grids, meta = decode_file(raw, dates[0], len(dates), link_index, unshuffle)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: {error}")
        writers[str(meta["writer"])] += 1
        for number, (day, grid) in enumerate(zip(dates, grids)):
            try:
                fill, kept, mask = classify(grid)
                profile = day_profile(grid, fill, kept, mask)
            except h5lite.H5Error as error:
                fail(f"{path.name} {day}: {error}")
            profiles.append(profile)
            masks[profile["fill_mask_sha256"]] += 1
            aggregate.update(grid)
            consumer(year, number, day, grid, observed_sha[year], profile)
        print(f"processed {path.name} days={len(dates)} writer={meta['writer']} deflate={meta['deflate_level']}", flush=True)
    if len(profiles) != EXPECTED_DAYS:
        fail(f"{len(profiles)} days decoded, expected {EXPECTED_DAYS}")

    def spread(key: str) -> list:
        vals = [p[key] for p in profiles]
        return [min(vals), statistics.median(vals), max(vals)]

    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(profiles),
        "value_count": len(profiles) * VALUE_COUNT,
        "total_size_bytes": len(profiles) * STORED_BYTES,
        "grid_shape": [ROWS, COLS],
        "fill_fraction_min_median_max": spread("fill_fraction"),
        "zero_fraction_min_median_max": spread("zero_fraction"),
        "most_common_fraction_max": max(p["most_common_fraction"] for p in profiles),
        "distinct_nonfill_min_median_max": spread("distinct_nonfill_values"),
        "positive_cells_min_median_max": spread("positive_cells"),
        "distinct_fill_masks": len(masks),
        "days_with_most_common_fill_mask": masks.most_common(1)[0][1],
        "nonfill_min": min(p["min"] for p in profiles),
        "nonfill_max": max(p["max"] for p in profiles),
        "source_sha256": {str(y): observed_sha[y] for y in YEARS},
        "writers": dict(sorted(writers.items())),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def run_selftest() -> None:
    import selftest_cpc_precip

    selftest_cpc_precip.main(quiet=True)


def cmd_build(args: argparse.Namespace) -> None:
    run_selftest()
    out_dir = args.data_root / "samples" / DATASET_ID
    tmp_dir = args.data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    rows_out: list[dict] = []

    def emit(year, number, day, grid, source_sha, profile) -> None:
        rel = sample_rel(day)
        target = tmp_dir / Path(rel).relative_to(f"samples/{DATASET_ID}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(grid)
        rows_out.append(index_row(year, number, day, source_sha, profile))

    try:
        summary = scan(args, "name", unshuffle_slices, classify_array, emit)
    except BaseException:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        raise
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.replace(out_dir)
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_out), encoding="utf-8")
    stats = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats.parent.mkdir(parents=True, exist_ok=True)
    stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    run_selftest()
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    stats = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if not index.is_file() or not stats.is_file():
        fail("missing index or ingest stats; run build.sh first")
    indexed = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines() if line.strip()]
    position = 0
    seen: set[Path] = set()

    def compare(year, number, day, grid, source_sha, profile) -> None:
        nonlocal position
        if position >= len(indexed):
            fail("index has fewer rows than decoded days")
        entry = indexed[position]
        position += 1
        expected = index_row(year, number, day, source_sha, profile)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            fail(f"index row for {day} differs from fresh decode: {diff}")
        path = args.data_root / entry["sample_path"]
        if not path.is_file() or path.read_bytes() != grid:
            fail(f"sample {path} differs from fresh independent decode")
        seen.add(path.resolve())

    # Independent route: creation-order link index (build uses the name index),
    # a different shuffle inverse and bit-pattern fill/NaN/sign classification.
    summary = scan(args, "creation_order", unshuffle_zip, classify_bits, compare)
    if position != len(indexed):
        fail("index has extra rows")
    on_disk = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk - seen)} stale and {len(seen - on_disk)} missing files")
    if json.loads(stats.read_text(encoding="utf-8")) != summary:
        fail("ingest stats differ from fresh scan")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0].get("sample_count") != summary["sample_count"] or series[0].get("total_size_bytes") != summary["total_size_bytes"]:
        fail(
            f"manifest sample_count/total_size_bytes ({series[0].get('sample_count')}, {series[0].get('total_size_bytes')}) "
            f"disagree with realized output ({summary['sample_count']}, {summary['total_size_bytes']})"
        )
    if len({e["sha256"] for e in indexed}) != len(indexed):
        fail("duplicate sample payloads")
    for entry in indexed:
        if entry["value_count"] * entry["element_size_bytes"] != entry["sample_size_bytes"]:
            fail(f"index size fields inconsistent for {entry['sample_path']}")
    print(
        f"verified samples={summary['sample_count']} values={summary['value_count']} bytes={summary['total_size_bytes']} "
        f"fill_fraction={summary['fill_fraction_min_median_max']} zero_fraction={summary['zero_fraction_min_median_max']} "
        f"distinct_fill_masks={summary['distinct_fill_masks']} aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: licence statement present, every yearly file
    matches its pins and decodes to valid daily grids.  Records the observed
    sha256 of every file."""
    check_disclaimer(args.downloads)
    summary = scan(args, "name", unshuffle_slices, classify_array, lambda *a: None)
    observed = args.downloads / "sha256.observed.tsv"
    observed.write_text(
        "".join(f"{y}\t{file_name(y)}\t{PINS[y][0]}\t{summary['source_sha256'][str(y)]}\n" for y in YEARS),
        encoding="utf-8",
    )
    unpinned = [y for y in YEARS if not PINS[y][3]]
    if unpinned:
        print(f"NOTE: sha256 not yet pinned for {unpinned}; observed digests written to {observed}")
    print(
        f"download_check=ok files={len(YEARS)} days={summary['sample_count']} "
        f"fill_fraction={summary['fill_fraction_min_median_max']} zero_fraction={summary['zero_fraction_min_median_max']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-head")
    p.add_argument("--year", type=int, choices=YEARS, required=True)
    p.add_argument("--headers", type=Path, required=True)
    p.set_defaults(func=cmd_check_head)
    p = sub.add_parser("check-file")
    p.add_argument("--year", type=int, choices=YEARS, required=True)
    p.add_argument("--path", type=Path, required=True)
    p.set_defaults(func=cmd_check_file)
    p = sub.add_parser("check-downloads")
    p.add_argument("--downloads", type=Path, required=True)
    p.set_defaults(func=cmd_check_downloads)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("years")
    p.set_defaults(func=lambda a: print(" ".join(str(y) for y in YEARS)))
    p = sub.add_parser("size")
    p.add_argument("--year", type=int, choices=YEARS, required=True)
    p.set_defaults(func=lambda a: print(PINS[a.year][0]))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
