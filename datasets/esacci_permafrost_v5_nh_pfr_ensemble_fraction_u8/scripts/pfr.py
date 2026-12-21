#!/usr/bin/env python3
"""Download checks, build and verify for ESA Permafrost_cci v5.0 Northern-
Hemisphere permafrost extent: the annual PFR (permafrost area fraction, uint8
percent) grid of four MODIS-forced CryoGrid years.

Network I/O is done by download.sh with curl; this script only parses what
curl fetched.  One primary sample = the complete decoded PFR raster of one
annual NetCDF4 file (6000 x 36000 cells, stored row-major lat, lon), with the
native _FillValue 255 kept in place.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8"
SERIES_ID = "esacci_permafrost_v5_nh_pfr_annual_u8"
NATURAL_RECORD_KIND = "esacci_permafrost_annual_northern_hemisphere_pfr_grid"
VARIABLE = "PFR"
FILE_NAME = "ESACCI-PERMAFROST-L4-PFR-MODISLST_CRYOGRID-AREA4_PP-{year}-fv05.0.nc"
# year -> (size in bytes, MD5) from the CEDA catalogue listing
# https://data.ceda.ac.uk/neodc/esacci/permafrost/data/permafrost_extent/L4/area4/pp/v05.0/northern_hemisphere/<year>?json
FILES = {
    2003: (12_206_399, "7cff6a057e9bc61712e02498f53619b7"),
    2010: (12_297_393, "c2a9565ae115a9c73d7029247f6f6cd8"),
    2016: (12_275_270, "cba2b5deacc10c2aabbc4351d683a19e"),
    2023: (12_448_396, "920d156636b29061b80a0aabdc9f6128"),
}
README_NAME = "00README_catalogue_and_licence.txt"
README_SIZE = 862
README_SHA256 = "5f1c729629f2d38923d07e0d85d0a75eb9d8c3a728ee71fa3ce5995117ac5826"
TERMS_NAME = "esacci_permafrost_terms_and_conditions.pdf"
TERMS_URL = "https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_permafrost_terms_and_conditions.pdf"
TERMS_SIZE = 411_777
TERMS_SHA256 = "64c0b7dead083064bd0df01b92419cc0080f5af2cb9ae4271deebe2554a6a9fe"

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
U8_DATATYPE = bytes.fromhex("100000000100000000000800")  # class 0 v1, LE unsigned, size 1, precision 8
F32_DATATYPE = bytes.fromhex("11201f000400000000002000170800177f000000")
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
FILL = 255
VALID_MAX = 100
LATTICE = (0, 14, 29, 43, 57, 71, 86, 100)  # round(100*k/7), k = 0..7
LINK_NAMES = frozenset({"spatial_ref", "time", "lat", "lon", "PFR", "PFR_uncertainty"})


class Geometry:
    """Grid geometry; the production values are fixed, the self-test shrinks them."""

    def __init__(self, rows: int = 6000, cols: int = 36000, chunk_rows: int = 1000, chunk_cols: int = 1000):
        if rows % chunk_rows or cols % chunk_cols:
            raise ValueError("grid is not an exact multiple of the chunk shape")
        self.rows, self.cols = rows, cols
        self.chunk_rows, self.chunk_cols = chunk_rows, chunk_cols
        self.chunk_size = chunk_rows * chunk_cols
        self.n_row_blocks = rows // chunk_rows
        self.n_col_blocks = cols // chunk_cols
        self.n_chunks = self.n_row_blocks * self.n_col_blocks
        self.value_count = rows * cols


PRODUCTION = Geometry()
LAT_FIRST, LON_FIRST, STEP = 25.005, -179.995, 0.01


def expected_globals(year: int) -> dict:
    return {
        "id": FILE_NAME.format(year=year),
        "title": "CCI Permafrost extent",
        "product_version": "05.0",
        "time_coverage_start": f"{year}0101T000000Z",
        "time_coverage_end": f"{year}1231T235959Z",
        "time_coverage_resolution": "P1Y",
        "license": "ESA CCI Data Policy: free and open access",
        "geospatial_lat_min": "25",
        "geospatial_lat_max": "85",
        "geospatial_lon_min": "-180",
        "geospatial_lon_max": "180",
        "geospatial_lat_resolution": "0.01",
        "geospatial_lon_resolution": "0.01",
        "key_variables": "permafrost fraction",
    }


SOURCE_PREFIX = "MODIS MOD11A1 and MYD11A1"
EXPECTED_VARIABLE_ATTRS = {
    "_FillValue": [FILL],
    "valid_min": [0],
    "valid_max": [VALID_MAX],
    "units": "percent",
    "standard_name": "permafrost_area_fraction",
}
FORBIDDEN_VARIABLE_ATTRS = ("scale_factor", "add_offset", "missing_value")


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def file_path(downloads: Path, year: int) -> Path:
    return downloads / "nc" / FILE_NAME.format(year=year)


def sample_rel(year: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/pfr_nh_{year}.bin"


# --------------------------------------------------------------------------
# HDF5 decoding
def inflate_exact(stored: bytes, expected: int, what: str) -> bytes:
    inflater = zlib.decompressobj()
    data = inflater.decompress(stored, expected + 1)
    if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise h5lite.H5Error(f"{what}: deflate stream is truncated or has trailing bytes")
    if len(data) != expected:
        raise h5lite.H5Error(f"{what}: inflated {len(data)} bytes, expected {expected}")
    return data


def unshuffle_slices(data: bytes, element_size: int) -> bytes:
    """HDF5 shuffle inverse by strided slice assignment (build route)."""
    if element_size == 1:
        return data
    n = len(data) // element_size
    out = bytearray(len(data))
    for lane in range(element_size):
        out[lane::element_size] = data[lane * n:(lane + 1) * n]
    return bytes(out)


def unshuffle_zip(data: bytes, element_size: int) -> bytes:
    """HDF5 shuffle inverse by lane interleave (verify route)."""
    n = len(data) // element_size
    lanes = [data[lane * n:(lane + 1) * n] for lane in range(element_size)]
    return bytes(b for group in zip(*lanes) for b in group)


def check_filters(filters: list, element_size: int, what: str) -> int:
    ids = [f[0] for f in filters]
    if ids != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise h5lite.H5Error(f"{what}: filter pipeline {ids} is not shuffle+deflate")
    if tuple(filters[0][2]) != (element_size,):
        raise h5lite.H5Error(f"{what}: shuffle element size {filters[0][2]} != {element_size}")
    if len(filters[1][2]) != 1 or not 0 <= filters[1][2][0] <= 9:
        raise h5lite.H5Error(f"{what}: unexpected deflate parameters {filters[1][2]}")
    return filters[1][2][0]


def read_axis(h5: h5lite.H5File, addr: int, count: int, first: float, unshuffle) -> tuple[float, float]:
    info = h5.dataset(addr)
    if info["shape"] != (count,) or info["datatype"] != F32_DATATYPE or info["layout_class"] != 2:
        raise h5lite.H5Error("axis variable has unexpected shape, datatype or layout")
    check_filters(info["filters"], 4, "axis")
    chunk = info["chunk_dims"][0]
    if info["chunk_dims"][1] != 4 or count % chunk:
        raise h5lite.H5Error("axis chunking is out of scope")
    entries, _final = h5.chunk_index(info["chunk_btree"], 2)
    buf = bytearray(4 * count)
    seen = set()
    for size, mask, offsets, addr_c in entries:
        o = offsets[0]
        if mask or offsets[1] or o % chunk or o >= count or o in seen:
            raise h5lite.H5Error("axis chunk key out of scope")
        seen.add(o)
        data = unshuffle(inflate_exact(h5.raw[addr_c:addr_c + size], 4 * chunk, "axis chunk"), 4)
        buf[4 * o:4 * (o + chunk)] = data
    if len(seen) != count // chunk:
        raise h5lite.H5Error("axis has unallocated chunks")
    values = struct.unpack(f"<{count}f", buf)
    for i, v in enumerate(values):
        if abs(v - (first + STEP * i)) > 2e-4:
            raise h5lite.H5Error(f"axis value {i} = {v} is off the {first} + {STEP}*i lattice")
    return values[0], values[-1]


def open_pfr(raw: bytes, year: int, link_index: str, geom: Geometry) -> tuple[h5lite.H5File, dict, list, dict]:
    """Validate file, globals, PFR metadata and axes; return (h5, info, chunk entries, meta)."""
    if raw[:8] != HDF5_SIGNATURE:
        raise h5lite.H5Error("missing HDF5 signature")
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    if set(links) != LINK_NAMES:
        raise h5lite.H5Error(f"unexpected root links {sorted(links)}")
    globals_ = h5.attributes(h5.root_addr)
    for key, value in expected_globals(year).items():
        if globals_.get(key) != value:
            raise h5lite.H5Error(f"global attribute {key}={globals_.get(key)!r}, expected {value!r}")
    if not str(globals_.get("source", "")).startswith(SOURCE_PREFIX):
        raise h5lite.H5Error("global attribute source does not name MODIS MOD11A1/MYD11A1 forcing")
    info = h5.dataset(links[VARIABLE])
    if info["shape"] != (1, geom.rows, geom.cols):
        raise h5lite.H5Error(f"PFR shape {info['shape']}")
    if info["datatype"] != U8_DATATYPE:
        raise h5lite.H5Error("PFR datatype is not little-endian unsigned 8-bit")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (1, geom.chunk_rows, geom.chunk_cols, 1):
        raise h5lite.H5Error(f"PFR layout/chunking {info.get('chunk_dims')} out of scope")
    level = check_filters(info["filters"], 1, "PFR")
    attrs = h5.attributes(links[VARIABLE])
    for key, value in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != value:
            raise h5lite.H5Error(f"PFR attribute {key}={attrs.get(key)!r}, expected {value!r}")
    for key in FORBIDDEN_VARIABLE_ATTRS:
        if key in attrs:
            raise h5lite.H5Error(f"PFR has packing attribute {key}")
    entries, _final = h5.chunk_index(info["chunk_btree"], 4)
    placed: dict[tuple[int, int], tuple[int, int]] = {}
    for size, mask, offsets, addr in entries:
        _t, r, c, e = offsets
        if mask != 0:
            raise h5lite.H5Error("PFR chunk with nonzero filter mask")
        if _t != 0 or e != 0 or r % geom.chunk_rows or c % geom.chunk_cols or r >= geom.rows or c >= geom.cols:
            raise h5lite.H5Error(f"PFR chunk key {offsets} is misaligned or out of range")
        key = (r // geom.chunk_rows, c // geom.chunk_cols)
        if key in placed:
            raise h5lite.H5Error(f"duplicate PFR chunk {offsets}")
        if size == 0 or addr + size > len(raw):
            raise h5lite.H5Error(f"PFR chunk {offsets} extent exceeds file")
        placed[key] = (addr, size)
    lat = read_axis(h5, links["lat"], geom.rows, LAT_FIRST, unshuffle_slices if link_index == "name" else unshuffle_zip)
    lon = read_axis(h5, links["lon"], geom.cols, LON_FIRST, unshuffle_slices if link_index == "name" else unshuffle_zip)
    meta = {
        "deflate_level": level,
        "allocated_chunks": len(placed),
        "unallocated_chunks": geom.n_chunks - len(placed),
        "lat_first_last": [round(lat[0], 4), round(lat[1], 4)],
        "lon_first_last": [round(lon[0], 4), round(lon[1], 4)],
        "netcdf_properties": globals_.get("_NCProperties"),
        "date_created": globals_.get("date_created"),
    }
    return h5, info, placed, meta


def decode_grid(raw: bytes, year: int, geom: Geometry = PRODUCTION) -> tuple[bytes, dict]:
    """Build route: name-index link lookup, assemble the whole grid in memory."""
    h5, _info, placed, meta = open_pfr(raw, year, "name", geom)
    grid = bytearray(bytes([FILL]) * geom.value_count)
    cr, cc, cols = geom.chunk_rows, geom.chunk_cols, geom.cols
    for (bi, bj), (addr, size) in placed.items():
        data = unshuffle_slices(inflate_exact(raw[addr:addr + size], geom.chunk_size, f"PFR chunk {bi},{bj}"), 1)
        base = bi * cr * cols + bj * cc
        for r in range(cr):
            start = base + r * cols
            grid[start:start + cc] = data[r * cc:(r + 1) * cc]
    return bytes(grid), meta


def iter_rows_independent(raw: bytes, year: int, geom: Geometry = PRODUCTION):
    """Verify route: creation-order link lookup; yields (row-block bytes, value Counter) per block of rows."""
    _h5, _info, placed, meta = open_pfr(raw, year, "creation_order", geom)
    missing = bytes([FILL]) * geom.chunk_size

    def gen():
        cr, cc = geom.chunk_rows, geom.chunk_cols
        for bi in range(geom.n_row_blocks):
            chunks = []
            counts: collections.Counter = collections.Counter()
            for bj in range(geom.n_col_blocks):
                if (bi, bj) in placed:
                    addr, size = placed[(bi, bj)]
                    data = unshuffle_zip(inflate_exact(raw[addr:addr + size], geom.chunk_size, "PFR chunk"), 1)
                else:
                    data = missing
                counts.update(data)
                chunks.append(data)
            block = b"".join(chunks[bj][r * cc:(r + 1) * cc] for r in range(cr) for bj in range(geom.n_col_blocks))
            yield block, counts

    return meta, gen()


# --------------------------------------------------------------------------
# value profile
DISALLOWED = bytes(range(VALID_MAX + 1, FILL))


def profile_from_counts(counts: list[int], sha256: str) -> dict:
    total = sum(counts)
    nonfill = total - counts[FILL]
    lattice = sum(counts[v] for v in LATTICE)
    present = [v for v in range(256) if counts[v]]
    return {
        "value_counts": {str(v): counts[v] for v in present},
        "distinct_values": len(present),
        "fill_count": counts[FILL],
        "fill_fraction": round(counts[FILL] / total, 6),
        "nonfill_count": nonfill,
        "lattice_count": lattice,
        "lattice_share_of_nonfill": round(lattice / nonfill, 6) if nonfill else 0.0,
        "off_lattice_count": nonfill - lattice,
        "min_nonfill": min((v for v in present if v != FILL), default=None),
        "max_nonfill": max((v for v in present if v != FILL), default=None),
        "sha256": sha256,
    }


def profile_build(grid: bytes) -> dict:
    """Build route: translate-delete for out-of-domain codes, bytes.count per code."""
    if grid.translate(None, bytes(v for v in range(256) if v not in range(VALID_MAX + 1, FILL))):
        bad = sorted(set(grid.translate(None, bytes(range(VALID_MAX + 1)) + bytes([FILL]))))
        raise h5lite.H5Error(f"PFR codes outside 0..100 and fill 255: {bad[:10]}")
    counts = [0] * 256
    for v in list(range(VALID_MAX + 1)) + [FILL]:
        counts[v] = grid.count(bytes([v]))
    if sum(counts) != len(grid):
        raise h5lite.H5Error("value counts do not cover the grid")
    return profile_from_counts(counts, hashlib.sha256(grid).hexdigest())


def profile_verify(counter: collections.Counter, sha256: str) -> dict:
    """Verify route: Counter over the inflated chunks."""
    bad = sorted(v for v in counter if VALID_MAX < v < FILL)
    if bad:
        raise h5lite.H5Error(f"PFR codes outside 0..100 and fill 255: {bad[:10]}")
    return profile_from_counts([counter.get(v, 0) for v in range(256)], sha256)


def check_profile(profile: dict, geom: Geometry = PRODUCTION) -> None:
    """Production acceptance thresholds (identical in build and verify)."""
    if profile["nonfill_count"] < 10_000_000:
        raise h5lite.H5Error(f"only {profile['nonfill_count']} non-fill cells")
    if not 0.60 <= profile["fill_fraction"] <= 0.95:
        raise h5lite.H5Error(f"fill fraction {profile['fill_fraction']} outside [0.60, 0.95]")
    if profile["lattice_share_of_nonfill"] < 0.99:
        raise h5lite.H5Error(f"lattice share {profile['lattice_share_of_nonfill']} < 0.99")
    for v in LATTICE:
        if profile["value_counts"].get(str(v), 0) < 100_000:
            raise h5lite.H5Error(f"lattice level {v} has fewer than 100,000 cells")
    if profile["distinct_values"] < 9 or profile["min_nonfill"] != 0 or profile["max_nonfill"] != VALID_MAX:
        raise h5lite.H5Error("degenerate PFR value set")


# --------------------------------------------------------------------------
# download checks
def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_source_file(downloads: Path, year: int) -> bytes:
    path = file_path(downloads, year)
    size, md5 = FILES[year]
    if not path.is_file():
        fail(f"missing {path}")
    if path.stat().st_size != size:
        fail(f"{path.name}: size {path.stat().st_size} != pinned {size}")
    raw = path.read_bytes()
    if raw[:8] != HDF5_SIGNATURE:
        fail(f"{path.name}: not an HDF5 file")
    if hashlib.md5(raw).hexdigest() != md5:
        fail(f"{path.name}: MD5 mismatch")
    return raw


def check_licence(downloads: Path) -> None:
    readme = downloads / README_NAME
    terms = downloads / TERMS_NAME
    if not readme.is_file() or not terms.is_file():
        fail("licence artefacts missing")
    text = readme.read_bytes()
    if TERMS_URL.encode() not in text or b"Permafrost extent for the Northern Hemisphere, v5.0" not in text:
        fail("00README no longer points at the ESA CCI Permafrost terms for the v5.0 NH product")
    if len(text) != README_SIZE or hashlib.sha256(text).hexdigest() != README_SHA256:
        fail("00README changed since authoring; re-review the licence")
    pdf = terms.read_bytes()
    if not pdf.startswith(b"%PDF"):
        fail("terms file is not a PDF")
    if len(pdf) != TERMS_SIZE or hashlib.sha256(pdf).hexdigest() != TERMS_SHA256:
        fail("ESA CCI Permafrost terms PDF changed since authoring; re-review the licence")


def cmd_file_ok(args: argparse.Namespace) -> None:
    """Exit 0 when the year's file is present with the pinned size and MD5 (used by download.sh to skip)."""
    path = file_path(args.downloads, args.year)
    size, md5 = FILES[args.year]
    ok = path.is_file() and path.stat().st_size == size and md5_file(path) == md5
    raise SystemExit(0 if ok else 1)


def cmd_promote(args: argparse.Namespace) -> None:
    """Validate a completed .part transfer (size, signature, MD5) and rename it into place."""
    final = file_path(args.downloads, args.year)
    part = final.with_name(final.name + ".part")
    size, md5 = FILES[args.year]
    if not part.is_file():
        fail(f"missing {part}")
    actual = part.stat().st_size
    if actual > size:
        part.unlink()
        fail(f"{part.name}: {actual} bytes exceeds pinned {size}; removed, rerun download.sh")
    if actual < size:
        fail(f"{part.name}: incomplete ({actual}/{size} bytes); rerun download.sh to resume")
    with part.open("rb") as fh:
        if fh.read(8) != HDF5_SIGNATURE:
            part.unlink()
            fail(f"{part.name}: payload is not HDF5; removed")
    if md5_file(part) != md5:
        part.unlink()
        fail(f"{part.name}: MD5 mismatch; removed, rerun download.sh")
    part.replace(final)
    print(f"promoted {final.name} bytes={size} md5={md5}")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    check_licence(args.downloads)
    total = 0
    for year in sorted(FILES):
        raw = check_source_file(args.downloads, year)
        try:
            grid, meta = decode_grid(raw, year)
            profile = profile_build(grid)
            check_profile(profile)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{year}: semantically invalid PFR file: {error}")
        total += len(raw)
        print(f"checked year={year} fill_fraction={profile['fill_fraction']} nonfill={profile['nonfill_count']} "
              f"unallocated_chunks={meta['unallocated_chunks']}", flush=True)
    print(f"download_check=ok files={len(FILES)} bytes={total}")


# --------------------------------------------------------------------------
# build / verify
def index_row(year: int, meta: dict, profile: dict) -> dict:
    size, md5 = FILES[year]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(year),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": PRODUCTION.value_count,
        "value_count": PRODUCTION.value_count,
        "sample_shape": [PRODUCTION.rows, PRODUCTION.cols],
        "sample_axes": ["lat_ascending_25.005_to_84.995", "lon_-179.995_to_179.995"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_file": FILE_NAME.format(year=year),
        "source_md5": md5,
        "source_size_bytes": size,
        "year": year,
        "fill_value": FILL,
        "min": 0,
        "max": FILL,
        **meta,
        **profile,
    }


def summarize(rows: list[dict]) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "value_count": sum(r["value_count"] for r in rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "nonfill_values": sum(r["nonfill_count"] for r in rows),
        "fill_fraction_by_year": {str(r["year"]): r["fill_fraction"] for r in rows},
        "lattice_share_by_year": {str(r["year"]): r["lattice_share_of_nonfill"] for r in rows},
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest(),
    }


def run_selftest() -> None:
    import selftest_pfr

    selftest_pfr.main(quiet=True)


def cmd_build(args: argparse.Namespace) -> None:
    run_selftest()
    check_licence(args.downloads)
    out_dir = args.data_root / "samples" / DATASET_ID
    tmp_dir = args.data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    rows: list[dict] = []
    try:
        for year in sorted(FILES):
            raw = check_source_file(args.downloads, year)
            try:
                grid, meta = decode_grid(raw, year)
                profile = profile_build(grid)
                check_profile(profile)
            except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
                fail(f"{year}: {error}")
            target = tmp_dir / Path(sample_rel(year)).relative_to(f"samples/{DATASET_ID}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(grid)
            rows.append(index_row(year, meta, profile))
            print(f"built year={year} fill_fraction={profile['fill_fraction']} nonfill={profile['nonfill_count']} "
                  f"lattice_share={profile['lattice_share_of_nonfill']} unallocated_chunks={meta['unallocated_chunks']}",
                  flush=True)
            del grid
    except BaseException:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        raise
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.replace(out_dir)
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    summary = summarize(rows)
    stats = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats.parent.mkdir(parents=True, exist_ok=True)
    stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    run_selftest()
    check_licence(args.downloads)
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    stats = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if not index.is_file() or not stats.is_file():
        fail("missing index or ingest stats; run build.sh first")
    indexed = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(indexed) != len(FILES):
        fail(f"index has {len(indexed)} rows, expected {len(FILES)}")
    rows: list[dict] = []
    seen: set[Path] = set()
    for entry, year in zip(indexed, sorted(FILES)):
        raw = check_source_file(args.downloads, year)
        sample = args.data_root / sample_rel(year)
        if not sample.is_file() or sample.stat().st_size != PRODUCTION.value_count:
            fail(f"sample {sample} missing or wrong size")
        sha = hashlib.sha256()
        counter: collections.Counter = collections.Counter()
        try:
            meta, blocks = iter_rows_independent(raw, year)
            with sample.open("rb") as fh:
                for number, (block, counts) in enumerate(blocks):
                    if fh.read(len(block)) != block:
                        fail(f"{sample.name}: row block {number} differs from independent decode")
                    sha.update(block)
                    counter.update(counts)
                if fh.read(1):
                    fail(f"{sample.name}: trailing bytes")
            profile = profile_verify(counter, sha.hexdigest())
            check_profile(profile)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{year}: {error}")
        expected = index_row(year, meta, profile)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            fail(f"index row for {year} differs from independent decode: {diff}")
        seen.add(sample.resolve())
        rows.append(expected)
        print(f"verified year={year} fill_fraction={profile['fill_fraction']} sha256={profile['sha256']}", flush=True)
    on_disk = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk - seen)} stale and {len(seen - on_disk)} missing files")
    summary = summarize(rows)
    if json.loads(stats.read_text(encoding="utf-8")) != summary:
        fail("ingest stats differ from fresh scan")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate samples")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0].get("sample_count") != summary["sample_count"] or series[0].get("total_size_bytes") != summary["total_size_bytes"]:
        fail("manifest sample_count/total_size_bytes disagree with realized output")
    print(json.dumps(summary, indent=2, sort_keys=True))
    print(f"verified samples={summary['sample_count']} values={summary['value_count']} "
          f"bytes={summary['total_size_bytes']} aggregate_sha256={summary['aggregate_sha256']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("file-ok", cmd_file_ok), ("promote", cmd_promote)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--year", type=int, choices=sorted(FILES), required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("check-downloads")
    p.add_argument("--downloads", type=Path, required=True)
    p.set_defaults(func=cmd_check_downloads)
    p = sub.add_parser("years")
    p.set_defaults(func=lambda _a: print(" ".join(str(y) for y in sorted(FILES))))
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.set_defaults(func=lambda _a: __import__("selftest_pfr").main())
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
