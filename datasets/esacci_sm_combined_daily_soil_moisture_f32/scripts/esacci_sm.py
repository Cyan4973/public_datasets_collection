#!/usr/bin/env python3
"""Inventory, download planning, build and verify for the ESA CCI Soil
Moisture v09.2 COMBINED daily product (0.25 degree, calendar year 2020).

Network I/O is done by discover.sh / download.sh with curl; this script only
parses what curl fetched.  Primary samples are the valid cells of the decoded
``sm`` float32 variable of each daily NetCDF4 file (1 x 720 x 1440, row-major
lat north-to-south, lon west-to-east), stored float32 values unchanged, with
the -9999 _FillValue cells (and any NaN cells) removed.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import itertools
import json
import re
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

DATASET_ID = "esacci_sm_combined_daily_soil_moisture_f32"
SERIES_ID = "esacci_sm_v092_combined_daily_sm_valid_f32"
VARIABLE = "sm"
NATURAL_RECORD_KIND = "esacci_sm_combined_daily_global_quarter_degree_sm_grid_valid_cells"

# Scope: every day of calendar year 2020 (366 files).
YEAR = 2020
EXPECTED_FILES = 366
LISTING_PATH = "/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020"
FILESET = "spot-61631-v09.2"
NAME_RE = re.compile(r"^ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-(\d{8})000000-fv09\.2\.nc$")
INVENTORY_PATH = SCRIPT_DIR / "inventory.tsv"
INVENTORY_HEADER = "date\tname\tsize_bytes\tmd5\n"
# Pinned by discover.sh on 2026-11-29 from the data.ceda.ac.uk ?json listing
# (size + md5 per file); any upstream change stops the download.
INVENTORY_SHA256 = "18951a90c564a4be823ac6a299094cb10b64e83265654d2abe123f72d625fb05"
EXPECTED_SOURCE_BYTES = 724_454_063

# License artefacts fetched by download.sh (pinned 2026-11-29).
README_NAME = "00README_catalogue_and_licence.txt"
README_SHA256 = "2e3d54878f9c3ea7ec037dc233e36f41aad4434ab749748620724347b6d3004b"
TERMS_NAME = "esacci_soilmoisture_terms_and_conditions_v2.pdf"
TERMS_SIZE = 433_642
TERMS_SHA256 = "19ebf6868149c09701fba29466d54b7dcafa8cb51d6140b7bdfd69b6b5576c46"
TERMS_URL = "https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_soilmoisture_terms_and_conditions_v2.pdf"

SHAPE = (1, 720, 1440)
ROWS, COLS = SHAPE[1], SHAPE[2]
VALUE_COUNT = ROWS * COLS
STORED_BYTES = 4 * VALUE_COUNT
# HDF5 datatype message: floating-point class v1, little-endian, implied-msb
# mantissa normalisation, sign bit 31, size 4, offset 0, precision 32,
# exponent at bit 23 (8 bits), mantissa at bit 0 (23 bits), bias 127.
F32_DATATYPE = bytes.fromhex("11201f000400000000002000170800177f000000")
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
FILL = -9999.0
FILL_BITS = struct.pack("<f", FILL)
VALID_MIN, VALID_MAX = 0.0, 1.0
MIN_VALID_CELLS_PER_DAY = 1000
MIN_MEDIAN_VALID_CELLS = 50_000
MIN_DISTINCT_VALUES = 1000

EXPECTED_VARIABLE_ATTRS = {
    "long_name": "Volumetric Soil Moisture",
    "units": "m3 m-3",
    "_FillValue": [FILL],
    "valid_range": [VALID_MIN, VALID_MAX],
}
# Packing attributes that would make stored values differ from physical ones.
FORBIDDEN_VARIABLE_ATTRS = ("scale_factor", "add_offset", "missing_value")
EXPECTED_GLOBAL_ATTRS = {
    "title": "ESA CCI Surface Soil Moisture COMBINED active+passive Product",
    "product_version": "v09.2",
    "key_variables": "sm",
    "time_coverage_resolution": "P1D",
    "geospatial_lat_resolution": "0.25 degree",
    "geospatial_lon_resolution": "0.25 degree",
    "geospatial_lat_min": "-90.0",
    "geospatial_lat_max": "90.0",
    "geospatial_lon_min": "-180.0",
    "geospatial_lon_max": "180.0",
    "license": "ESA CCI Data Policy: free and open access.",
}
LAT0, LON0, STEP = 89.875, -179.875, 0.25


# --------------------------------------------------------------------------
# helpers
def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def selected_dates() -> list[dt.date]:
    start = dt.date(YEAR, 1, 1)
    return [start + dt.timedelta(days=i) for i in range((dt.date(YEAR + 1, 1, 1) - start).days)]


def file_name(day: dt.date) -> str:
    return f"ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-{day:%Y%m%d}000000-fv09.2.nc"


def source_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / row["name"]


# --------------------------------------------------------------------------
# inventory (discover.sh)
def build_inventory(listing: Path) -> str:
    doc = json.loads(listing.read_text(encoding="utf-8"))
    if doc.get("path") != LISTING_PATH:
        fail(f"listing path {doc.get('path')!r} != {LISTING_PATH!r}")
    wanted = {file_name(day): day for day in selected_dates()}
    rows = []
    for item in doc.get("items", []):
        name = item.get("name", "")
        if item.get("type") != "file" or not NAME_RE.match(name):
            fail(f"unexpected listing entry {name!r} type={item.get('type')!r}")
        if name not in wanted:
            fail(f"file outside the 2020 calendar: {name}")
        if item.get("path") != f"{LISTING_PATH}/{name}" or item.get("fileset") != FILESET:
            fail(f"{name}: unexpected path or fileset")
        md5 = item.get("md5", "")
        size = int(item.get("size") or 0)
        if not re.fullmatch(r"[0-9a-f]{32}", md5):
            fail(f"{name}: listing md5 is not a hex MD5: {md5!r}")
        if not 1_000_000 <= size <= 4_000_000:
            fail(f"{name}: implausible size {size}")
        rows.append((wanted[name].isoformat(), name, size, md5))
    rows.sort()
    if len(rows) != EXPECTED_FILES or len({r[1] for r in rows}) != EXPECTED_FILES:
        fail(f"inventory has {len(rows)} files, expected {EXPECTED_FILES}")
    return INVENTORY_HEADER + "".join(f"{d}\t{n}\t{s}\t{m}\n" for d, n, s, m in rows)


def cmd_inventory(args: argparse.Namespace) -> None:
    text = build_inventory(args.listing)
    total = sum(int(line.split("\t")[2]) for line in text.splitlines()[1:])
    print(f"inventory_files={EXPECTED_FILES} inventory_bytes={total} inventory_sha256={sha256_hex(text.encode())}")
    args.out.write_text(text, encoding="utf-8")


def load_inventory() -> list[dict]:
    if not INVENTORY_PATH.is_file():
        fail(f"missing pinned inventory {INVENTORY_PATH}")
    text = INVENTORY_PATH.read_text(encoding="utf-8")
    digest = sha256_hex(text.encode("utf-8"))
    if digest != INVENTORY_SHA256:
        fail(f"inventory SHA-256 {digest} != pinned {INVENTORY_SHA256}")
    lines = text.splitlines()
    if lines[0] + "\n" != INVENTORY_HEADER:
        fail("inventory header changed")
    rows = []
    for line in lines[1:]:
        date, name, size, md5 = line.split("\t")
        rows.append({"date": date, "name": name, "size": int(size), "md5": md5})
    expected = [(day.isoformat(), file_name(day)) for day in selected_dates()]
    if [(r["date"], r["name"]) for r in rows] != expected:
        fail("inventory dates/names differ from the declared 2020 daily scope")
    if sum(r["size"] for r in rows) != EXPECTED_SOURCE_BYTES:
        fail("inventory byte total differs from pinned EXPECTED_SOURCE_BYTES")
    return rows


# --------------------------------------------------------------------------
# download planning / validation (called by download.sh between curl passes)
def check_source_bytes(data: bytes, row: dict) -> str | None:
    if len(data) != row["size"]:
        return f"size {len(data)} != {row['size']}"
    if data[:8] != h5lite.HDF5_SIGNATURE:
        return "missing HDF5 signature"
    digest = md5_hex(data)
    if digest != row["md5"]:
        return f"md5 {digest} != {row['md5']}"
    return None


def cmd_plan(args: argparse.Namespace) -> None:
    rows = load_inventory()
    pending = []
    promoted = rejected = 0
    for row in rows:
        final = source_path(args.downloads, row)
        part = final.with_name(final.name + ".part")
        if final.is_file():
            problem = check_source_bytes(final.read_bytes(), row)
            if problem is None:
                continue
            print(f"rejecting cached {final.name}: {problem}")
            final.unlink()
            rejected += 1
        if part.is_file():
            data = part.read_bytes()
            problem = check_source_bytes(data, row)
            if problem is None:
                part.replace(final)
                promoted += 1
                continue
            if len(data) >= row["size"]:
                print(f"rejecting partial {part.name}: {problem}")
                part.unlink()
                rejected += 1
        final.parent.mkdir(parents=True, exist_ok=True)
        pending.append((args.base_url.rstrip("/") + "/" + row["name"], part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan pending={len(pending)} promoted={promoted} rejected={rejected}")


def check_license_files(downloads: Path) -> None:
    readme = downloads / README_NAME
    terms = downloads / TERMS_NAME
    if not readme.is_file() or not terms.is_file():
        fail("license artefacts missing (00README / terms PDF)")
    text = readme.read_text(encoding="utf-8", errors="replace")
    for needle in ("COMBINED product, Version 09.2", TERMS_URL,
                   "Public data: access to these data is available to both registered and non-registered users."):
        if needle not in text:
            fail(f"00README no longer contains {needle!r}")
    if sha256_hex(readme.read_bytes()) != README_SHA256:
        fail("00README changed (SHA-256 mismatch); re-review the licence pointer")
    data = terms.read_bytes()
    if not data.startswith(b"%PDF-") or len(data) != TERMS_SIZE or sha256_hex(data) != TERMS_SHA256:
        fail("terms PDF changed (size/SHA-256 mismatch); re-review the licence text")
    print(f"license_artefacts=ok readme_sha256={README_SHA256} terms_sha256={TERMS_SHA256}")


# --------------------------------------------------------------------------
# decoding
def unshuffle_slices(shuffled: bytes) -> bytes:
    """HDF5 shuffle inverse for 4-byte elements (build route): byte j of
    element i is stored at j * n + i."""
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


def decode_grid(raw: bytes, row: dict, link_index: str, unshuffle) -> tuple[bytes, dict]:
    """Decode and validate the sm float32 grid of one daily file; returns the
    little-endian stored bytes in (lat, lon) row-major order."""
    day = row["date"].replace("-", "")
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    for name in (VARIABLE, "lat", "lon"):
        if name not in links:
            raise h5lite.H5Error(f"no root link named {name!r}")
    attrs_global = h5.attributes(h5.root_addr)
    for key, expected in EXPECTED_GLOBAL_ATTRS.items():
        if attrs_global.get(key) != expected:
            raise h5lite.H5Error(f"global attribute {key}={attrs_global.get(key)!r} != {expected!r}")
    if attrs_global.get("id") != row["name"]:
        raise h5lite.H5Error(f"global id {attrs_global.get('id')!r} != file name")
    if attrs_global.get("time_coverage_start") != f"{day}T000000Z":
        raise h5lite.H5Error(f"time_coverage_start {attrs_global.get('time_coverage_start')!r} != {day}")
    if attrs_global.get("time_coverage_end") != f"{day}T235959Z":
        raise h5lite.H5Error(f"time_coverage_end {attrs_global.get('time_coverage_end')!r} != {day}")
    lat = read_axis(h5, links["lat"], ROWS)
    lon = read_axis(h5, links["lon"], COLS)
    if any(v != LAT0 - STEP * i for i, v in enumerate(lat)):
        raise h5lite.H5Error("lat axis is not 89.875 .. -89.875 by -0.25")
    if any(v != LON0 + STEP * j for j, v in enumerate(lon)):
        raise h5lite.H5Error("lon axis is not -179.875 .. 179.875 by 0.25")
    addr = links[VARIABLE]
    attrs = h5.attributes(addr)
    for key, expected in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    for key in FORBIDDEN_VARIABLE_ATTRS:
        if key in attrs:
            raise h5lite.H5Error(f"{VARIABLE} carries packing attribute {key}={attrs[key]!r}")
    info = h5.dataset(addr)
    if info["shape"] != SHAPE:
        raise h5lite.H5Error(f"dataspace {info['shape']} != {SHAPE}")
    if info["datatype"] != F32_DATATYPE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian IEEE float32")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != SHAPE + (4,):
        raise h5lite.H5Error(f"layout is not one {SHAPE} chunk: {info['layout_raw'].hex()}")
    filters = info["filters"]
    if [fid for fid, _flags, _cd in filters] != [FILTER_SHUFFLE, FILTER_DEFLATE] or filters[0][2] != (4,):
        raise h5lite.H5Error(f"filter pipeline {filters} is not shuffle(4) + deflate")
    deflate_params = filters[1][2]
    if len(deflate_params) != 1 or not 0 <= deflate_params[0] <= 9:
        raise h5lite.H5Error(f"unexpected deflate parameters {deflate_params}")
    chunks, final_key = h5.chunk_index(info["chunk_btree"], 4)
    if len(chunks) != 1:
        raise h5lite.H5Error(f"expected exactly one chunk, found {len(chunks)}")
    stored_size, mask, offsets, chunk_addr = chunks[0]
    if mask != 0 or offsets != (0, 0, 0, 0) or final_key != SHAPE + (4,):
        raise h5lite.H5Error(f"unexpected chunk key mask={mask} offsets={offsets} final={final_key}")
    if stored_size <= 0 or chunk_addr + stored_size > len(raw):
        raise h5lite.H5Error("chunk extent exceeds file")
    inflater = zlib.decompressobj()
    shuffled = inflater.decompress(raw[chunk_addr:chunk_addr + stored_size], STORED_BYTES + 1)
    if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail or len(shuffled) != STORED_BYTES:
        raise h5lite.H5Error(f"chunk does not inflate to exactly {STORED_BYTES} bytes")
    payload = unshuffle(shuffled)
    meta = {
        "writer": attrs_global.get("_NCProperties"),
        "date_created": attrs_global.get("date_created"),
        "superblock_version": h5.superblock_version,
        "deflate_level": deflate_params[0],
        "stored_chunk_size": stored_size,
        "checked_metadata_blocks": h5.checked_blocks,
    }
    return payload, meta


# ------------------------------------------------------- missing-value policy
def extract_valid_array(payload: bytes) -> tuple[bytes, int, int]:
    """Build route: float comparison on a typed array.  Drops cells equal to
    the -9999.0 _FillValue and NaN cells; keeps row-major order."""
    if len(payload) != STORED_BYTES:
        raise h5lite.H5Error("grid has the wrong byte length")
    values = array.array("f")
    values.frombytes(payload)
    if sys.byteorder == "big":
        values.byteswap()
    fill = values.count(FILL)
    kept = array.array("f", [v for v in values if v == v and v != FILL])
    nan = VALUE_COUNT - fill - len(kept)
    if sys.byteorder == "big":
        kept.byteswap()
    return kept.tobytes(), fill, nan


def extract_valid_bits(payload: bytes) -> tuple[bytes, int, int]:
    """Verify route: bit-pattern classification of each 4-byte word."""
    if len(payload) != STORED_BYTES:
        raise h5lite.H5Error("grid has the wrong byte length")
    out = bytearray()
    fill = nan = 0
    for (word,) in struct.iter_unpack("<I", payload):
        if word == 0xC61C3C00:  # -9999.0f
            fill += 1
        elif word & 0x7F800000 == 0x7F800000 and word & 0x007FFFFF:
            nan += 1
        else:
            out += struct.pack("<I", word)
    return bytes(out), fill, nan


def sample_profile(sample: bytes, fill: int, nan: int) -> dict:
    """Degeneracy and range checks on one emitted sample (valid cells)."""
    count = len(sample) // 4
    if count + fill + nan != VALUE_COUNT:
        raise h5lite.H5Error("valid + fill + NaN cells != grid size")
    if count < MIN_VALID_CELLS_PER_DAY:
        raise h5lite.H5Error(f"only {count} valid cells (< {MIN_VALID_CELLS_PER_DAY})")
    values = struct.unpack(f"<{count}f", sample)
    lo, hi = min(values), max(values)
    if not (VALID_MIN <= lo and hi <= VALID_MAX):  # also rejects +-inf
        raise h5lite.H5Error(f"valid values {lo}..{hi} outside valid_range {VALID_MIN}..{VALID_MAX}")
    counts = collections.Counter(values)
    if len(counts) < MIN_DISTINCT_VALUES:
        raise h5lite.H5Error(f"only {len(counts)} distinct values (degenerate)")
    top_value, top_count = counts.most_common(1)[0]
    words = struct.unpack(f"<{count}I", sample)
    low12_zero = sum(1 for w in words if not w & 0xFFF)
    return {
        "value_count": count,
        "fill_cells": fill,
        "nan_cells": nan,
        "min": lo,
        "max": hi,
        "mean": round(sum(values) / count, 6),
        "distinct_values": len(counts),
        "most_common_value": top_value,
        "most_common_fraction": round(top_count / count, 6),
        "zero_cells": counts.get(0.0, 0),
        "one_cells": counts.get(1.0, 0),
        "low12_mantissa_zero_fraction": round(low12_zero / count, 6),
        "sha256": sha256_hex(sample),
    }


def scan(args: argparse.Namespace, link_index: str, unshuffle, extract, consumer) -> dict:
    rows = load_inventory()
    writers = collections.Counter()
    aggregate = hashlib.sha256()
    valid_counts = []
    total_bytes = 0
    nan_total = 0
    lo = hi = None
    distinct_per_day = []
    low12 = []
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_grid(raw, row, link_index, unshuffle)
            sample, fill, nan = extract(payload)
            profile = sample_profile(sample, fill, nan)
        except (h5lite.H5Error, struct.error, KeyError, IndexError) as error:
            fail(f"{path.name}: {error}")
        writers[str(meta["writer"])] += 1
        valid_counts.append(profile["value_count"])
        distinct_per_day.append(profile["distinct_values"])
        low12.append(profile["low12_mantissa_zero_fraction"])
        total_bytes += len(sample)
        nan_total += nan
        lo = profile["min"] if lo is None else min(lo, profile["min"])
        hi = profile["max"] if hi is None else max(hi, profile["max"])
        aggregate.update(sample)
        consumer(row, sample, meta, profile)
        if number % 30 == 0:
            print(f"processed={number}/{len(rows)}", flush=True)
    median_valid = statistics.median(valid_counts)
    if median_valid < MIN_MEDIAN_VALID_CELLS:
        fail(f"median valid cells per day {median_valid} < {MIN_MEDIAN_VALID_CELLS}")
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_sha256": INVENTORY_SHA256,
        "sample_count": len(rows),
        "value_count": sum(valid_counts),
        "total_size_bytes": total_bytes,
        "grid_cells_per_day": VALUE_COUNT,
        "valid_cells_per_day_min": min(valid_counts),
        "valid_cells_per_day_median": median_valid,
        "valid_cells_per_day_max": max(valid_counts),
        "valid_fraction_overall": round(sum(valid_counts) / (len(rows) * VALUE_COUNT), 6),
        "nan_cells_total": nan_total,
        "distinct_values_per_day_min": min(distinct_per_day),
        "distinct_values_per_day_median": statistics.median(distinct_per_day),
        "low12_mantissa_zero_fraction_median": statistics.median(low12),
        "value_min": lo,
        "value_max": hi,
        "writers": dict(sorted(writers.items())),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def sample_rel(row: dict) -> str:
    day = row["date"].replace("-", "")
    return f"samples/{DATASET_ID}/{SERIES_ID}/{day[:4]}/esacci_sm_{day}.bin"


def index_row(row: dict, meta: dict, profile: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "float",
        "float_format": "ieee754",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * profile["value_count"],
        "value_count": profile["value_count"],
        "sample_shape": [profile["value_count"]],
        "sample_axes": ["valid_cell_row_major"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_name": row["name"],
        "source_md5": row["md5"],
        "source_size_bytes": row["size"],
        "date": row["date"],
        "writer": meta["writer"],
        "date_created": meta["date_created"],
        "grid_cells": VALUE_COUNT,
        "fill_cells": profile["fill_cells"],
        "nan_cells": profile["nan_cells"],
        "min": profile["min"],
        "max": profile["max"],
        "mean": profile["mean"],
        "distinct_values": profile["distinct_values"],
        "most_common_value": profile["most_common_value"],
        "most_common_fraction": profile["most_common_fraction"],
        "zero_cells": profile["zero_cells"],
        "one_cells": profile["one_cells"],
        "low12_mantissa_zero_fraction": profile["low12_mantissa_zero_fraction"],
        "sha256": profile["sha256"],
    }


def run_selftest() -> None:
    import selftest_esacci_sm

    selftest_esacci_sm.main(quiet=True)


def cmd_build(args: argparse.Namespace) -> None:
    run_selftest()
    out_dir = args.data_root / "samples" / DATASET_ID
    tmp_dir = args.data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    rows_out: list[dict] = []

    def emit(row: dict, sample: bytes, meta: dict, profile: dict) -> None:
        rel = sample_rel(row)
        target = tmp_dir / Path(rel).relative_to(f"samples/{DATASET_ID}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sample)
        rows_out.append(index_row(row, meta, profile))

    try:
        summary = scan(args, "name", unshuffle_slices, extract_valid_array, emit)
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

    def compare(row: dict, sample: bytes, meta: dict, profile: dict) -> None:
        nonlocal position
        if position >= len(indexed):
            fail("index has fewer rows than the inventory")
        entry = indexed[position]
        position += 1
        expected = index_row(row, meta, profile)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            fail(f"index row for {row['date']} differs from fresh decode: {diff}")
        path = args.data_root / entry["sample_path"]
        if not path.is_file() or path.read_bytes() != sample:
            fail(f"sample {path} differs from fresh independent decode")
        seen.add(path.resolve())

    # Independent route: creation-order link index (build uses the name index),
    # a different shuffle inverse and bit-pattern fill/NaN classification.
    summary = scan(args, "creation_order", unshuffle_zip, extract_valid_bits, compare)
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
    print(
        f"verified samples={summary['sample_count']} values={summary['value_count']} "
        f"bytes={summary['total_size_bytes']} valid_per_day min/median/max="
        f"{summary['valid_cells_per_day_min']}/{summary['valid_cells_per_day_median']}/{summary['valid_cells_per_day_max']} "
        f"aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: license artefacts and every file decodes to a
    valid sm grid with enough valid cells."""
    check_license_files(args.downloads)
    rows = load_inventory()
    total = 0
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        raw = path.read_bytes() if path.is_file() else b""
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, _meta = decode_grid(raw, row, "name", unshuffle_slices)
            sample, fill, nan = extract_valid_array(payload)
            sample_profile(sample, fill, nan)
        except (h5lite.H5Error, struct.error, KeyError, IndexError) as error:
            fail(f"{path.name}: semantically invalid: {error}")
        total += len(raw)
        if number % 30 == 0:
            print(f"checked={number}/{len(rows)}", flush=True)
    print(f"download_check=ok files={len(rows)} bytes={total}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--listing", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_inventory)
    p = sub.add_parser("plan")
    p.add_argument("--downloads", type=Path, required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--config", type=Path, required=True)
    p.set_defaults(func=cmd_plan)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("check-downloads")
    p.add_argument("--downloads", type=Path, required=True)
    p.set_defaults(func=cmd_check_downloads)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
