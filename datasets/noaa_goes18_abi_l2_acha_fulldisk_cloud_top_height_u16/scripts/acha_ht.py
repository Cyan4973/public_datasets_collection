#!/usr/bin/env python3
"""Inventory, download planning, build and verify for GOES-18 ABI L2 ACHAF
(Enterprise cloud height algorithm, full disk 10 km) cloud-top-height codes.

Network I/O is done by discover.sh / download.sh with curl; this script only
parses what curl fetched.  One primary sample per full-disk scan file: the
stored uint16 codes of the ``HT`` variable (1086 x 1086, C order, row = y,
column = x), unchanged (no scale_factor applied, 65535 fill kept in place),
written little-endian.

The HDF5 reader is imported from the accepted recipe
datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py (not copied).
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import html
import json
import math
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
REPO_ROOT = SCRIPT_DIR.parents[2]
H5LITE_DIR = REPO_ROOT / "datasets" / "noaa_goes16_glm_lcfa_event_energy_u16" / "scripts"
sys.path.insert(0, str(H5LITE_DIR))
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16"
SERIES_ID = "g18_abi_acha_fd_cloud_top_height_u16"
VARIABLE = "HT"
NATURAL_RECORD_KIND = "goes18_abi_l2_achaf_fulldisk_scan_ht_grid"

# Scope: GOES-18 (GOES-West) ABI Mode 6 ACHAF files, calendar year 2025,
# every odd day of year (001, 003, ..., 365), first scan starting at or
# after 20:00:00 UTC (taken from the hour-20 prefix).
YEAR = 2025
DAYS = list(range(1, 366, 2))
HOUR = 20
# Day-of-year values whose hour-20 prefix holds no ACHAF file (pinned by
# discover.sh; resolved 2026-12-20: the bucket has no ACHAF object at all
# for DOY 313-318 and only 12 hours of DOY 319, i.e. 2025-11-09..15).
EXPECTED_MISSING_DAYS: set[int] = {313, 315, 317, 319}
INVENTORY_PATH = SCRIPT_DIR / "inventory.tsv"
INVENTORY_HEADER = "doy\tstart\tkey\tsize_bytes\tetag\n"
# Pinned from discover.sh output; any upstream change to a selected file
# (size or MD5 ETag) changes this digest and stops the run.
INVENTORY_SHA256 = "8df48e58142091956712f2a5c9c36fddf7445ba42ac66a4ed9b59aefb68234ba"
EXPECTED_SOURCE_BYTES = 281_758_601
KEY_RE = re.compile(
    r"^ABI-L2-ACHAF/(\d{4})/(\d{3})/(\d{2})/OR_ABI-L2-ACHAF-M6_G18_s(\d{14})_e(\d{14})_c(\d{14})\.nc$"
)

ROWS = COLS = 1086
CHUNK = 181
N_CHUNKS_SIDE = ROWS // CHUNK  # 6, exact tiling
ELEMENT_BYTES = 2
GRID_VALUES = ROWS * COLS
GRID_BYTES = GRID_VALUES * ELEMENT_BYTES
CHUNK_VALUES = CHUNK * CHUNK
FILL_CODE = 65535
VALID_MAX = 65530
SCALE = 0.30520370602607727
# HDF5 datatype message: fixed-point class v1, little-endian, unsigned,
# size 2, bit offset 0, precision 16.
U16_DATATYPE = bytes.fromhex("100000000200000000001000")
# Filter pipeline: shuffle (id 2, element size 2) then deflate (id 1, level 4).
EXPECTED_FILTERS = [(2, 1, (2,)), (1, 1, (4,))]

MAX_FILL_FRACTION = 0.80
MIN_DISTINCT_CODES = 1000
MIN_MAX_CODE = 26215  # about 8 km: a full disk always holds deep convection

EXPECTED_VARIABLE_ATTRS = {
    "long_name": "ABI L2+ Cloud Top Height",
    "standard_name": "geopotential_height_at_cloud_top",
    "units": "m",
    "_FillValue": [FILL_CODE],
    "scale_factor": [SCALE],
    "add_offset": [0.0],
    "valid_range": [0, VALID_MAX],
}
EXPECTED_GLOBAL_ATTRS = {
    "title": "ABI L2 Cloud Top Height",
    "platform_ID": "G18",
    "orbital_slot": "GOES-West",
    "instrument_ID": "FM3",
    "scene_id": "Full Disk",
    "timeline_id": "ABI Mode 6",
    "spatial_resolution": "10.0km at nadir",
    "production_site": "NSOF",
    "production_environment": "OE",
    "production_data_source": "Realtime",
    "Conventions": "CF-1.7",
}
EXPECTED_VERSION_ATTRS = {
    "algorithm_version": "OR_ABI-L2-ALG-ACH_v02r00.zip",
    "product_version": "v02r00",
}
# Global attributes whose value census is printed by check-downloads.
CENSUS_ATTRS = list(EXPECTED_GLOBAL_ATTRS) + ["license"]
LICENSE_ATTR = "Unclassified data.  Access is restricted to approved users only."


# --------------------------------------------------------------------------
# helpers
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def coverage_start(code: str) -> str:
    """'YYYYDDDHHMMSSt' -> 'YYYY-MM-DDTHH:MM:SS.tZ' (GOES-R convention)."""
    day = dt.date(int(code[:4]), 1, 1) + dt.timedelta(days=int(code[4:7]) - 1)
    return f"{day:%Y-%m-%d}T{code[7:9]}:{code[9:11]}:{code[11:13]}.{code[13]}Z"


def hour_prefixes() -> list[str]:
    return [f"ABI-L2-ACHAF/{YEAR:04d}/{d:03d}/{HOUR:02d}/" for d in DAYS]


def source_path(downloads: Path, row: dict) -> Path:
    return downloads / "nc" / Path(row["key"]).name


def h5lite_sha256() -> str:
    return sha256_hex((H5LITE_DIR / "h5lite.py").read_bytes())


# --------------------------------------------------------------------------
# inventory (discover.sh)
def parse_listing(path: Path, prefix: str) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    if "<ListBucketResult" not in text:
        fail(f"{path.name}: not an S3 ListBucketResult document")
    truncated = re.search(r"<IsTruncated>(\w+)</IsTruncated>", text)
    if not truncated or truncated.group(1) != "false":
        fail(f"{path.name}: listing is truncated or lacks IsTruncated")
    prefix_match = re.search(r"<Prefix>([^<]*)</Prefix>", text)
    if not prefix_match or html.unescape(prefix_match.group(1)) != prefix:
        fail(f"{path.name}: listing prefix mismatch")
    items = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, flags=re.S):
        key = re.search(r"<Key>([^<]+)</Key>", block)
        etag = re.search(r"<ETag>([^<]+)</ETag>", block)
        size = re.search(r"<Size>(\d+)</Size>", block)
        if not (key and etag and size):
            fail(f"{path.name}: malformed Contents element")
        items.append(
            {
                "key": html.unescape(key.group(1)),
                "etag": html.unescape(etag.group(1)).strip('"'),
                "size": int(size.group(1)),
            }
        )
    return items


def build_inventory(listings: Path) -> tuple[str, list[int]]:
    lines = []
    empty = []
    for doy, prefix in zip(DAYS, hour_prefixes()):
        name = prefix.rstrip("/").replace("/", "_") + ".xml"
        best = None
        for item in parse_listing(listings / name, prefix):
            match = KEY_RE.match(item["key"])
            if not item["key"].startswith(prefix) or not match:
                fail(f"unexpected object {item['key']}")
            start = match.group(4)
            if (match.group(1), match.group(2), match.group(3)) != (start[:4], start[4:7], start[7:9]):
                fail(f"{item['key']}: start time does not match its year/day/hour prefix")
            if start < f"{YEAR:04d}{doy:03d}{HOUR:02d}00000":
                fail(f"{item['key']}: starts before {HOUR}:00")
            if best is None or start < best[0]:
                best = (start, item)
        if best is None:
            empty.append(doy)
            continue
        start, item = best
        if not re.fullmatch(r"[0-9a-f]{32}", item["etag"]):
            fail(f"{item['key']}: ETag is not a single-part MD5: {item['etag']}")
        if not 500_000 <= item["size"] <= 5_000_000:
            fail(f"{item['key']}: implausible size {item['size']}")
        lines.append(f"{doy:03d}\t{start}\t{item['key']}\t{item['size']}\t{item['etag']}\n")
    return INVENTORY_HEADER + "".join(lines), empty


def cmd_inventory(args: argparse.Namespace) -> None:
    text, empty = build_inventory(args.listings)
    total = sum(int(line.split("\t")[3]) for line in text.splitlines()[1:])
    print(
        f"inventory_files={len(text.splitlines()) - 1} inventory_bytes={total} "
        f"inventory_sha256={sha256_hex(text.encode())} empty_days={empty}"
    )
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
        doy, start, key, size, etag = line.split("\t")
        match = KEY_RE.match(key)
        if not match or match.group(4) != start or start[4:7] != doy or start[:4] != str(YEAR):
            fail(f"inventory key {key} does not match day {doy} / start {start}")
        if start[7:9] != f"{HOUR:02d}":
            fail(f"inventory key {key} is not in hour {HOUR}")
        rows.append({"doy": int(doy), "start": start, "key": key, "size": int(size), "md5": etag})
    expected_days = [d for d in DAYS if d not in EXPECTED_MISSING_DAYS]
    if [r["doy"] for r in rows] != expected_days:
        fail("inventory days differ from the declared odd-day 2025 schedule")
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
    digest = hashlib.md5(data).hexdigest()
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
        pending.append((args.base_url.rstrip("/") + "/" + row["key"], part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan pending={len(pending)} promoted={promoted} rejected={rejected}")


# --------------------------------------------------------------------------
# decoding: two independent assembly routes
def inflate_chunk(raw: bytes, size: int, mask: int, addr: int) -> bytes:
    if mask != 0:
        raise h5lite.H5Error(f"chunk filter mask {mask} != 0")
    if addr + size > len(raw):
        raise h5lite.H5Error("chunk extends past end of file")
    data = zlib.decompress(raw[addr:addr + size])
    if len(data) != CHUNK_VALUES * ELEMENT_BYTES:
        raise h5lite.H5Error(f"inflated chunk has {len(data)} bytes")
    return data


def assemble_build(raw: bytes, chunks: list) -> bytes:
    """Build route: chunks in B-tree order, byte-plane un-shuffle by slice
    assignment, rows copied into a C-order little-endian buffer."""
    out = bytearray(GRID_BYTES)
    seen = set()
    row_bytes = CHUNK * ELEMENT_BYTES
    for size, mask, offsets, addr in chunks:
        r0, c0, z = offsets
        if z != 0 or r0 % CHUNK or c0 % CHUNK or not (0 <= r0 < ROWS and 0 <= c0 < COLS):
            raise h5lite.H5Error(f"bad chunk offsets {offsets}")
        if (r0, c0) in seen:
            raise h5lite.H5Error(f"duplicate chunk {offsets}")
        seen.add((r0, c0))
        data = inflate_chunk(raw, size, mask, addr)
        plain = bytearray(CHUNK_VALUES * ELEMENT_BYTES)
        plain[0::2] = data[:CHUNK_VALUES]
        plain[1::2] = data[CHUNK_VALUES:]
        for r in range(CHUNK):
            dst = ((r0 + r) * COLS + c0) * ELEMENT_BYTES
            out[dst:dst + row_bytes] = plain[r * row_bytes:(r + 1) * row_bytes]
    if len(seen) != N_CHUNKS_SIDE * N_CHUNKS_SIDE:
        raise h5lite.H5Error(f"{len(seen)} chunks, expected {N_CHUNKS_SIDE ** 2}")
    return bytes(out)


def assemble_verify(raw: bytes, chunks: list) -> bytes:
    """Verify route: place every chunk into a 6x6 slot table by its own
    offset key (each slot exactly once), un-shuffle arithmetically
    (lo | hi << 8) into integer rows, then pack the grid with struct."""
    slots: list[list[list[int] | None]] = [[None] * N_CHUNKS_SIDE for _ in range(N_CHUNKS_SIDE)]
    for size, mask, offsets, addr in chunks:
        r0, c0, z = offsets
        sr, rr = divmod(r0, CHUNK)
        sc, rc = divmod(c0, CHUNK)
        if z or rr or rc or not (0 <= sr < N_CHUNKS_SIDE and 0 <= sc < N_CHUNKS_SIDE):
            raise h5lite.H5Error(f"bad chunk offsets {offsets}")
        if slots[sr][sc] is not None:
            raise h5lite.H5Error(f"duplicate chunk {offsets}")
        data = inflate_chunk(raw, size, mask, addr)
        lo = data[:CHUNK_VALUES]
        hi = data[CHUNK_VALUES:]
        slots[sr][sc] = [a | (b << 8) for a, b in zip(lo, hi)]
    grid: list[int] = []
    for sr in range(N_CHUNKS_SIDE):
        if any(slot is None for slot in slots[sr]):
            raise h5lite.H5Error("chunk slots left unfilled")
        for r in range(CHUNK):
            for sc in range(N_CHUNKS_SIDE):
                grid.extend(slots[sr][sc][r * CHUNK:(r + 1) * CHUNK])
    return struct.pack(f"<{GRID_VALUES}H", *grid)


def read_scalar(h5: h5lite.H5File, addr: int, fmt: str) -> float | int:
    info = h5.dataset(addr)
    layout = info["layout_raw"]
    if info["shape"] != () or info["layout_class"] != 1 or len(layout) != 18:
        raise h5lite.H5Error("statistic is not a contiguous scalar")
    data_addr, data_size = struct.unpack_from("<QQ", layout, 2)
    if data_size != struct.calcsize(fmt) or data_addr + data_size > len(h5.raw):
        raise h5lite.H5Error("statistic storage size mismatch")
    return struct.unpack_from(fmt, h5.raw, data_addr)[0]


def decode_ht(raw: bytes, row: dict, link_index: str, assemble) -> tuple[bytes, dict]:
    """Decode and validate HT of one ACHAF file; returns the stored uint16
    grid little-endian in C order plus file metadata."""
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    needed = (VARIABLE, "algorithm_product_version_container", "cloud_pixels",
              "maximum_cloud_top_height", "mean_cloud_top_height")
    for name in needed:
        if name not in links:
            raise h5lite.H5Error(f"no root link named {name!r}")
    attrs_global = h5.attributes(h5.root_addr)
    if attrs_global.get("dataset_name") != Path(row["key"]).name:
        raise h5lite.H5Error(f"global dataset_name {attrs_global.get('dataset_name')!r} != file name")
    if attrs_global.get("time_coverage_start") != coverage_start(row["start"]):
        raise h5lite.H5Error(
            f"time_coverage_start {attrs_global.get('time_coverage_start')!r} != {coverage_start(row['start'])}"
        )
    versions = h5.attributes(links["algorithm_product_version_container"])
    addr = links[VARIABLE]
    attrs = h5.attributes(addr)
    for key, expected in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    info = h5.dataset(addr)
    if info["shape"] != (ROWS, COLS):
        raise h5lite.H5Error(f"dataspace {info['shape']} != ({ROWS}, {COLS})")
    if info["datatype"] != U16_DATATYPE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian uint16")
    if info["filters"] != EXPECTED_FILTERS:
        raise h5lite.H5Error(f"filter pipeline {info['filters']} != {EXPECTED_FILTERS}")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (CHUNK, CHUNK, ELEMENT_BYTES):
        raise h5lite.H5Error(f"layout is not {CHUNK}x{CHUNK} chunks: {info['layout_raw'].hex()}")
    chunks, _final = h5.chunk_index(info["chunk_btree"], 3)
    if len(chunks) != N_CHUNKS_SIDE * N_CHUNKS_SIDE:
        raise h5lite.H5Error(f"{len(chunks)} chunks, expected {N_CHUNKS_SIDE ** 2}")
    payload = assemble(raw, chunks)
    if len(payload) != GRID_BYTES:
        raise h5lite.H5Error("decoded payload length mismatch")
    meta = {
        "globals": {k: attrs_global.get(k) for k in CENSUS_ATTRS},
        "versions": {k: versions.get(k) for k in EXPECTED_VERSION_ATTRS},
        "date_created": attrs_global.get("date_created"),
        "cloud_pixels": read_scalar(h5, links["cloud_pixels"], "<i"),
        "file_max_m": read_scalar(h5, links["maximum_cloud_top_height"], "<f"),
        "file_mean_m": read_scalar(h5, links["mean_cloud_top_height"], "<f"),
        "checked_metadata_blocks": h5.checked_blocks,
    }
    return payload, meta


def check_identity(meta: dict) -> str | None:
    """Fixed producer identity and algorithm version (fatal in build/verify)."""
    for key, expected in EXPECTED_GLOBAL_ATTRS.items():
        if meta["globals"].get(key) != expected:
            return f"global attribute {key}={meta['globals'].get(key)!r} != {expected!r}"
    for key, expected in EXPECTED_VERSION_ATTRS.items():
        if meta["versions"].get(key) != expected:
            return f"algorithm_product_version_container.{key}={meta['versions'].get(key)!r} != {expected!r}"
    return None


def codes_profile(payload: bytes, reader: str) -> dict:
    """Value statistics of one stored uint16 grid (two readers)."""
    if reader == "array":
        values = array.array("H")
        values.frombytes(payload)
        if sys.byteorder == "big":
            values.byteswap()
    else:
        values = struct.unpack(f"<{len(payload) // ELEMENT_BYTES}H", payload)
    counts = collections.Counter(values)
    fill = counts.pop(FILL_CODE, 0)
    n = len(values)
    valid = n - fill
    top_value, top_count = max(counts.items(), key=lambda item: (item[1], -item[0])) if counts else (None, 0)
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 6),
        "valid_count": valid,
        "distinct_codes": len(counts),
        "min": min(counts) if counts else None,
        "max": max(counts) if counts else None,
        "code_sum": sum(v * c for v, c in counts.items()),
        "most_common_code": top_value,
        "most_common_fraction": round(top_count / n, 6),
        "sha256": sha256_hex(payload),
    }


def check_policy(profile: dict, meta: dict) -> str | None:
    """None when the grid is kept; otherwise a fatal problem string."""
    if profile["fill_count"] > MAX_FILL_FRACTION * profile["value_count"]:
        return f"fill fraction {profile['fill_fraction']} above {MAX_FILL_FRACTION}"
    if profile["distinct_codes"] < MIN_DISTINCT_CODES:
        return f"only {profile['distinct_codes']} distinct codes (degenerate)"
    if profile["max"] > VALID_MAX:
        return f"code {profile['max']} outside valid_range 0..{VALID_MAX}"
    if profile["max"] < MIN_MAX_CODE:
        return f"maximum code {profile['max']} implausibly low (< {MIN_MAX_CODE})"
    # Cross-checks against the file's own statistics, which are computed over
    # the good-quality (DQF 0) cloudy pixels; every non-fill HT pixel is such a
    # pixel, so the counts must agree exactly.
    if meta["cloud_pixels"] != profile["valid_count"]:
        return f"non-fill count {profile['valid_count']} != file cloud_pixels {meta['cloud_pixels']}"
    if abs(profile["max"] * SCALE - meta["file_max_m"]) > SCALE:
        return f"max code {profile['max']} * scale disagrees with file maximum {meta['file_max_m']} m"
    mean_m = profile["code_sum"] / profile["valid_count"] * SCALE
    if abs(mean_m - meta["file_mean_m"]) > 1.0:
        return f"mean {mean_m:.3f} m disagrees with file mean {meta['file_mean_m']} m"
    return None


def scan(args: argparse.Namespace, link_index: str, assemble, reader: str, consumer) -> dict:
    rows = load_inventory()
    aggregate = hashlib.sha256()
    vmin = vmax = None
    code_sum = fill_total = values_total = 0
    fills = []
    created = []
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_ht(raw, row, link_index, assemble)
        except (h5lite.H5Error, struct.error, zlib.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: {error}")
        problem = check_identity(meta)
        if problem:
            fail(f"{path.name}: {problem}")
        profile = codes_profile(payload, reader)
        problem = check_policy(profile, meta)
        if problem:
            fail(f"{path.name}: {problem}")
        vmin = profile["min"] if vmin is None else min(vmin, profile["min"])
        vmax = profile["max"] if vmax is None else max(vmax, profile["max"])
        code_sum += profile["code_sum"]
        fill_total += profile["fill_count"]
        values_total += profile["value_count"]
        fills.append(profile["fill_fraction"])
        created.append(meta["date_created"])
        aggregate.update(payload)
        consumer(row, payload, meta, profile)
        if number % 25 == 0:
            print(f"processed={number}/{len(rows)}", flush=True)
    if not rows:
        fail("no files")
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_sha256": INVENTORY_SHA256,
        "inventory_files": len(rows),
        "missing_days": sorted(EXPECTED_MISSING_DAYS),
        "h5lite_sha256": h5lite_sha256(),
        "sample_count": len(rows),
        "value_count": values_total,
        "total_size_bytes": ELEMENT_BYTES * values_total,
        "values_per_sample": GRID_VALUES,
        "first_start": coverage_start(rows[0]["start"]),
        "last_start": coverage_start(rows[-1]["start"]),
        "code_min": vmin,
        "code_max": vmax,
        "code_mean_valid": round(code_sum / max(values_total - fill_total, 1), 4),
        "fill_codes_total": fill_total,
        "fill_fraction_total": round(fill_total / values_total, 6),
        "fill_fraction_min": min(fills),
        "fill_fraction_median": statistics.median(fills),
        "fill_fraction_max": max(fills),
        "packing": {k: EXPECTED_VARIABLE_ATTRS[k] for k in ("scale_factor", "add_offset", "_FillValue", "valid_range")},
        "identity": dict(EXPECTED_GLOBAL_ATTRS, **EXPECTED_VERSION_ATTRS),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/g18_achaf_ht_s{row['start']}.bin"


def index_row(row: dict, meta: dict, profile: dict) -> dict:
    n = profile["value_count"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": ELEMENT_BYTES,
        "sample_size_bytes": ELEMENT_BYTES * n,
        "value_count": n,
        "sample_shape": [ROWS, COLS],
        "sample_axes": ["y", "x"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_key": row["key"],
        "source_md5": row["md5"],
        "source_size_bytes": row["size"],
        "start_time": coverage_start(row["start"]),
        "date_created": meta["date_created"],
        "min": profile["min"],
        "max": profile["max"],
        "fill_value": FILL_CODE,
        "fill_count": profile["fill_count"],
        "fill_fraction": profile["fill_fraction"],
        "distinct_codes": profile["distinct_codes"],
        "most_common_code": profile["most_common_code"],
        "most_common_fraction": profile["most_common_fraction"],
        "file_cloud_pixels": meta["cloud_pixels"],
        "sha256": profile["sha256"],
    }


def run_selftest() -> None:
    import selftest_acha

    selftest_acha.main(quiet=True)


def cmd_build(args: argparse.Namespace) -> None:
    run_selftest()
    out_dir = args.data_root / "samples" / DATASET_ID
    tmp_dir = args.data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    rows_out: list[dict] = []

    def emit(row: dict, payload: bytes, meta: dict, profile: dict) -> None:
        target = tmp_dir / Path(sample_rel(row)).relative_to(f"samples/{DATASET_ID}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        rows_out.append(index_row(row, meta, profile))

    try:
        summary = scan(args, "name", assemble_build, "array", emit)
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

    def compare(row: dict, payload: bytes, meta: dict, profile: dict) -> None:
        nonlocal position
        if position >= len(indexed):
            fail("index has fewer rows than the inventory")
        entry = indexed[position]
        position += 1
        expected = index_row(row, meta, profile)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            fail(f"index row for {row['start']} differs from fresh decode: {diff}")
        sample = args.data_root / entry["sample_path"]
        if not sample.is_file() or sample.read_bytes() != payload:
            fail(f"sample {sample} differs from fresh independent decode")
        seen.add(sample.resolve())

    # Independent route: creation-order link index (build uses the name
    # index), offset-slot chunk placement with arithmetic un-shuffle and a
    # struct-based value reader.
    summary = scan(args, "creation_order", assemble_verify, "struct", compare)
    if position != len(indexed):
        fail("index has extra rows")
    on_disk = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk - seen)} stale and {len(seen - on_disk)} missing files")
    if json.loads(stats.read_text(encoding="utf-8")) != summary:
        fail("ingest stats differ from fresh scan")
    if summary["value_count"] < 10_000:
        fail("primary floor not met")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0].get("sample_count") != summary["sample_count"] or series[0].get("total_size_bytes") != summary["total_size_bytes"]:
        fail(
            f"manifest sample_count/total_size_bytes disagree with realized output "
            f"({summary['sample_count']} samples, {summary['total_size_bytes']} bytes)"
        )
    if len({e["sha256"] for e in indexed}) != len(indexed):
        fail("duplicate sample payloads")
    print(
        f"verified samples={summary['sample_count']} values={summary['value_count']} "
        f"bytes={summary['total_size_bytes']} fill_total={summary['fill_fraction_total']} "
        f"aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: every file is a pinned, intact HDF5 file whose
    HT variable decodes to a 1086x1086 uint16 grid with the pinned packing.
    Producer identity / version attributes are printed as a census here and
    enforced by build and verify."""
    rows = load_inventory()
    total = 0
    census: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    bad_policy = []
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        raw = path.read_bytes() if path.is_file() else b""
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_ht(raw, row, "name", assemble_build)
        except (h5lite.H5Error, struct.error, zlib.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: semantically invalid: {error}")
        for key, value in list(meta["globals"].items()) + list(meta["versions"].items()):
            census[key][str(value)] += 1
        problem = check_identity(meta) or check_policy(codes_profile(payload, "array"), meta)
        if problem:
            bad_policy.append(f"{path.name}: {problem}")
        total += len(raw)
        if number % 25 == 0:
            print(f"checked={number}/{len(rows)}", flush=True)
    for key in sorted(census):
        print(f"census {key}: {dict(census[key])}")
    for line in bad_policy:
        print(f"WARNING (enforced by build): {line}")
    print(f"download_check=ok files={len(rows)} bytes={total} policy_warnings={len(bad_policy)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prefixes")
    p.set_defaults(func=lambda _a: print("\n".join(hour_prefixes())))
    p = sub.add_parser("inventory")
    p.add_argument("--listings", type=Path, required=True)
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
    p = sub.add_parser("selftest")
    p.set_defaults(func=lambda _a: run_selftest() or print("selftest ok"))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
