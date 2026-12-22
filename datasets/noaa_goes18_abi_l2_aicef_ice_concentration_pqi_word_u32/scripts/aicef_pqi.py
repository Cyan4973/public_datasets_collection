#!/usr/bin/env python3
"""Inventory, download planning, build and verify for the GOES-18 ABI L2
Cryosphere Ice Concentration and Extent full-disk product (ABI-L2-AICEF)
per-pixel product quality indicator word ``PQI`` (native uint32).

Network I/O is done by discover.sh / download.sh with curl; this script only
parses what curl fetched.  One primary sample per full-disk product file: the
stored uint32 words of the ``PQI`` variable (5424 x 5424, C order, row = y,
column = x), unchanged, written little-endian.  HDF5 chunks that the writer
never allocated (all over space) are filled with the dataset fill value,
which is checked to be 0 (= the ``_FillValue`` attribute).

The HDF5 reader is imported from the accepted recipe
datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py (not copied),
the same reader the accepted noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16
recipe uses on GOES-R ABI L2 files.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import html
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
REPO_ROOT = SCRIPT_DIR.parents[2]
H5LITE_DIR = REPO_ROOT / "datasets" / "noaa_goes16_glm_lcfa_event_energy_u16" / "scripts"
sys.path.insert(0, str(H5LITE_DIR))
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32"
SERIES_ID = "g18_abi_aicef_fd_pqi_word_u32"
VARIABLE = "PQI"
NATURAL_RECORD_KIND = "goes18_abi_l2_aicef_fulldisk_product_pqi_grid"

# Scope: GOES-18 (GOES-West) ABI Mode 6 AICEF files of calendar 2025 (hourly
# cadence era), the first scan starting at or after 18:00 UTC on eight days
# spaced 45 days apart (DOY 001, 046, ..., 316) to span the seasonal cycle.
YEAR = 2025
DAYS = [1, 46, 91, 136, 181, 226, 271, 316]
HOUR = 18
INVENTORY_PATH = SCRIPT_DIR / "inventory.tsv"
INVENTORY_HEADER = "doy\tstart\tkey\tsize_bytes\tetag\n"
# Pinned from discover.sh output; any upstream change to a selected file
# (size or MD5 ETag) changes this digest and stops the run.
INVENTORY_SHA256 = "62040bdc3b773d5dc5b4b4976d6c58bb39aea1e2b4f494a5116dec240e6456cf"
EXPECTED_SOURCE_BYTES = 50_954_441
KEY_RE = re.compile(
    r"^ABI-L2-AICEF/(\d{4})/(\d{3})/(\d{2})/OR_ABI-L2-AICEF-M6_G18_s(\d{14})_e(\d{14})_c(\d{14})\.nc$"
)


class Geometry:
    """Grid geometry; the real product is 5424 x 5424 in 226 x 226 chunks
    (24 x 24 chunks, exact tiling).  The self-test uses a small geometry."""

    def __init__(self, rows: int, cols: int, chunk: int):
        if rows % chunk or cols % chunk:
            raise ValueError("chunks must tile the grid exactly")
        self.rows, self.cols, self.chunk = rows, cols, chunk
        self.side_r, self.side_c = rows // chunk, cols // chunk
        self.values = rows * cols
        self.chunk_values = chunk * chunk


GEOM = Geometry(5424, 5424, 226)
ELEMENT_BYTES = 4
GRID_BYTES = GEOM.values * ELEMENT_BYTES
FILL_WORD = 0
# Word written over off-earth pixels (bits 1..22 and 24 set); a fixed mask
# of the full-disk grid (2,959,900 pixels in every probed file).
OFF_EARTH_WORD = 0x017FFFFE
# Bits named Unused_Bit_23 and Unused_Bit_25..31 in flag_meanings: never set.
UNUSED_BITS_MASK = 0xFE800000
# HDF5 datatype message: fixed-point class v1, little-endian, unsigned,
# size 4, bit offset 0, precision 32.
U32_DATATYPE = bytes.fromhex("100000000400000000002000")
# Same, signed (the number_of_* statistics scalars).
I32_DATATYPE = bytes.fromhex("100800000400000000002000")
# Filter pipeline: shuffle (id 2, element size 4) then deflate (id 1, level 4).
EXPECTED_FILTERS = [(2, 1, (4,)), (1, 1, (4,))]
MSG_FILL_VALUE = 0x05
MIN_ALLOCATED_CHUNKS = 400

MAX_FILL_FRACTION = 0.80
MIN_DISTINCT_WORDS = 100

FLAG_MEANINGS = (
    "normal nonretrievable uncertain bad_data cloud_mask_clear cloud_mask_probably_clear "
    "cloud_mask_probably_cloudy cloud_mask_cloudy day_night_qf sunglint_qf cloud_shadow_qf "
    "off_earth_qf solar_zenith_angle_qf satellite_zenith_angle_qf reflectance_band_2_qf "
    "reflectance_band_3_qf reflectance_band_5_qf brightness_temp_band_14_qf "
    "brightness_temp_band_15_qf Unused_Bit_15 surface_in-land_water surface_land "
    "surface_sea_water surface_other reflectance_test_ice_cover_detection_qf "
    "NDSI_test_ice_cover_detection_qf skin_temp_test_ice_cover_detection_qf "
    "visable_band_tie-pont_qf Unused_Bit_23 read_input_qf Unused_Bit_25 Unused_Bit_26 "
    "Unused_Bit_27 Unused_Bit_28 Unused_Bit_29 Unused_Bit_30 Unused_Bit_31"
)
EXPECTED_VARIABLE_ATTRS = {
    "long_name": "ABI L2 Cryosphere Ice Concentration product quality indicator",
    "_FillValue": [FILL_WORD],
    "units": "1",
    "number_of_qf_values": [37],
    "flag_meanings": FLAG_MEANINGS,
    "grid_mapping": "goes_imager_projection",
    "coordinates": "y x",
}
EXPECTED_GLOBAL_ATTRS = {
    "title": "ABI L2 Cryosphere Ice Concentration",
    "platform_ID": "G18",
    "orbital_slot": "GOES-West",
    "instrument_ID": "FM3",
    "scene_id": "Full Disk",
    "timeline_id": "ABI Mode 6",
    "spatial_resolution": "2.0km at nadir",
    "production_site": "NSOF",
    "production_environment": "OE",
    "production_data_source": "Realtime",
    "Conventions": "CF-1.7",
}
EXPECTED_VERSION_ATTRS = {
    "algorithm_version": "OR_ABI-L2-ALG-AICE_v02r00.zip",
    "product_version": "v02r00",
}
# The file's own pixel statistics, cross-checked against the PQI quality
# field (bits 0-1: 0 normal, 1 nonretrievable, 2 uncertain, 3 bad_data).
STAT_SCALARS = (
    "number_of_normal_pixels",
    "number_of_nonretrievable_pixels",
    "number_of_uncertain_pixels",
    "number_of_bad_data_pixels",
)
CENSUS_ATTRS = list(EXPECTED_GLOBAL_ATTRS) + ["license"]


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
    return [f"ABI-L2-AICEF/{YEAR:04d}/{d:03d}/{HOUR:02d}/" for d in DAYS]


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
            if best is None or start < best[0]:
                best = (start, item)
        if best is None:
            empty.append(doy)
            continue
        start, item = best
        if not re.fullmatch(r"[0-9a-f]{32}", item["etag"]):
            fail(f"{item['key']}: ETag is not a single-part MD5: {item['etag']}")
        if not 2_000_000 <= item["size"] <= 20_000_000:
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
    if empty:
        fail(f"days without an hour-{HOUR} AICEF file: {empty}")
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
    if [r["doy"] for r in rows] != DAYS:
        fail("inventory days differ from the declared 2025 schedule")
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
def inflate_chunk(raw: bytes, size: int, mask: int, addr: int, geom: Geometry) -> bytes:
    if mask != 0:
        raise h5lite.H5Error(f"chunk filter mask {mask} != 0")
    if addr + size > len(raw):
        raise h5lite.H5Error("chunk extends past end of file")
    data = zlib.decompress(raw[addr:addr + size])
    if len(data) != geom.chunk_values * ELEMENT_BYTES:
        raise h5lite.H5Error(f"inflated chunk has {len(data)} bytes")
    return data


def assemble_build(raw: bytes, chunks: list, geom: Geometry = GEOM) -> tuple[bytes, int]:
    """Build route: chunks in B-tree order, byte-plane un-shuffle by slice
    assignment, rows copied into a zero-initialised (fill 0) C-order buffer.
    Returns (grid bytes, allocated chunk count)."""
    c = geom.chunk
    n = geom.chunk_values
    out = bytearray(geom.values * ELEMENT_BYTES)
    seen = set()
    row_bytes = c * ELEMENT_BYTES
    for size, mask, offsets, addr in chunks:
        r0, c0, z = offsets
        if z != 0 or r0 % c or c0 % c or not (0 <= r0 < geom.rows and 0 <= c0 < geom.cols):
            raise h5lite.H5Error(f"bad chunk offsets {offsets}")
        if (r0, c0) in seen:
            raise h5lite.H5Error(f"duplicate chunk {offsets}")
        seen.add((r0, c0))
        data = inflate_chunk(raw, size, mask, addr, geom)
        plain = bytearray(n * ELEMENT_BYTES)
        for k in range(ELEMENT_BYTES):
            plain[k::ELEMENT_BYTES] = data[k * n:(k + 1) * n]
        for r in range(c):
            dst = ((r0 + r) * geom.cols + c0) * ELEMENT_BYTES
            out[dst:dst + row_bytes] = plain[r * row_bytes:(r + 1) * row_bytes]
    if not seen:
        raise h5lite.H5Error("no allocated chunks")
    return bytes(out), len(seen)


def assemble_verify(raw: bytes, chunks: list, geom: Geometry = GEOM) -> tuple[bytes, int]:
    """Verify route: place every chunk into a slot table by its own offset key
    (each slot at most once), un-shuffle arithmetically
    (b0 | b1 << 8 | b2 << 16 | b3 << 24) into integers, then pack each chunk
    row with struct into the grid; empty slots are packed as the fill word."""
    c = geom.chunk
    n = geom.chunk_values
    slots: dict[tuple[int, int], tuple] = {}
    for entry in chunks:
        size, mask, offsets, addr = entry
        r0, c0, z = offsets
        sr, rr = divmod(r0, c)
        sc, rc = divmod(c0, c)
        if z or rr or rc or not (0 <= sr < geom.side_r and 0 <= sc < geom.side_c):
            raise h5lite.H5Error(f"bad chunk offsets {offsets}")
        if (sr, sc) in slots:
            raise h5lite.H5Error(f"duplicate chunk {offsets}")
        slots[(sr, sc)] = entry
    if not slots:
        raise h5lite.H5Error("no allocated chunks")
    out = bytearray(geom.values * ELEMENT_BYTES)
    row_fmt = f"<{c}I"
    fill_row = [FILL_WORD] * c
    for sr in range(geom.side_r):
        for sc in range(geom.side_c):
            entry = slots.get((sr, sc))
            if entry is None:
                for r in range(c):
                    struct.pack_into(row_fmt, out, ((sr * c + r) * geom.cols + sc * c) * ELEMENT_BYTES, *fill_row)
                continue
            size, mask, _offsets, addr = entry
            data = inflate_chunk(raw, size, mask, addr, geom)
            b0, b1, b2, b3 = (data[k * n:(k + 1) * n] for k in range(4))
            values = [a | (b << 8) | (d << 16) | (e << 24) for a, b, d, e in zip(b0, b1, b2, b3)]
            for r in range(c):
                struct.pack_into(
                    row_fmt, out, ((sr * c + r) * geom.cols + sc * c) * ELEMENT_BYTES, *values[r * c:(r + 1) * c]
                )
    return bytes(out), len(slots)


def read_scalar_i32(h5: h5lite.H5File, addr: int) -> int:
    info = h5.dataset(addr)
    layout = info["layout_raw"]
    if info["shape"] != () or info["layout_class"] != 1 or len(layout) != 18:
        raise h5lite.H5Error("statistic is not a contiguous scalar")
    if info["datatype"] != I32_DATATYPE:
        raise h5lite.H5Error(f"statistic datatype {info['datatype'].hex()} is not int32")
    data_addr, data_size = struct.unpack_from("<QQ", layout, 2)
    if data_size != 4 or data_addr + data_size > len(h5.raw):
        raise h5lite.H5Error("statistic storage size mismatch")
    return struct.unpack_from("<i", h5.raw, data_addr)[0]


def check_fill_message(h5: h5lite.H5File, addr: int) -> None:
    """The dataset Fill Value message (v3) must define a 4-byte fill of 0,
    which is what unallocated chunks read as."""
    found = [payload for kind, _flags, payload in h5.messages(addr) if kind == MSG_FILL_VALUE]
    if len(found) != 1:
        raise h5lite.H5Error(f"{len(found)} fill value messages")
    payload = found[0]
    if payload[0] != 3 or not payload[1] & 0x20 or len(payload) != 10:
        raise h5lite.H5Error(f"unexpected fill value message {payload.hex()}")
    size, value = struct.unpack_from("<II", payload, 2)
    if size != 4 or value != FILL_WORD:
        raise h5lite.H5Error(f"fill value message defines size {size} value {value}")


def decode_pqi(raw: bytes, row: dict, link_index: str, assemble) -> tuple[bytes, dict]:
    """Decode and validate PQI of one AICEF file; returns the stored uint32
    grid little-endian in C order plus file metadata."""
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    for name in (VARIABLE, "algorithm_product_version_container") + STAT_SCALARS:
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
    for key in ("scale_factor", "add_offset", "valid_range", "flag_masks", "flag_values"):
        if key in attrs:
            raise h5lite.H5Error(f"{VARIABLE} unexpectedly carries {key}")
    info = h5.dataset(addr)
    if info["shape"] != (GEOM.rows, GEOM.cols):
        raise h5lite.H5Error(f"dataspace {info['shape']} != ({GEOM.rows}, {GEOM.cols})")
    if info["datatype"] != U32_DATATYPE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian uint32")
    if info["filters"] != EXPECTED_FILTERS:
        raise h5lite.H5Error(f"filter pipeline {info['filters']} != {EXPECTED_FILTERS}")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (GEOM.chunk, GEOM.chunk, ELEMENT_BYTES):
        raise h5lite.H5Error(f"layout is not {GEOM.chunk}x{GEOM.chunk} chunks: {info['layout_raw'].hex()}")
    check_fill_message(h5, addr)
    chunks, _final = h5.chunk_index(info["chunk_btree"], 3)
    if not MIN_ALLOCATED_CHUNKS <= len(chunks) <= GEOM.side_r * GEOM.side_c:
        raise h5lite.H5Error(f"{len(chunks)} allocated chunks outside {MIN_ALLOCATED_CHUNKS}..{GEOM.side_r * GEOM.side_c}")
    payload, allocated = assemble(raw, chunks)
    if len(payload) != GRID_BYTES or allocated != len(chunks):
        raise h5lite.H5Error("decoded payload length / chunk count mismatch")
    meta = {
        "globals": {k: attrs_global.get(k) for k in CENSUS_ATTRS},
        "versions": {k: versions.get(k) for k in EXPECTED_VERSION_ATTRS},
        "date_created": attrs_global.get("date_created"),
        "stats": {name: read_scalar_i32(h5, links[name]) for name in STAT_SCALARS},
        "allocated_chunks": allocated,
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


def word_counts(payload: bytes, reader: str, cols: int = GEOM.cols) -> collections.Counter:
    if reader == "array":
        values = array.array("I")
        if values.itemsize != 4:
            fail("array('I') is not 4 bytes on this platform")
        values.frombytes(payload)
        if sys.byteorder == "big":
            values.byteswap()
        return collections.Counter(values)
    counts: collections.Counter = collections.Counter()
    fmt = f"<{cols}I"
    step = cols * ELEMENT_BYTES
    for off in range(0, len(payload), step):
        counts.update(struct.unpack_from(fmt, payload, off))
    return counts


def words_profile(payload: bytes, reader: str, cols: int = GEOM.cols) -> dict:
    """Value statistics of one stored uint32 grid (two readers)."""
    counts = word_counts(payload, reader, cols)
    n = len(payload) // ELEMENT_BYTES
    if sum(counts.values()) != n:
        fail("word count mismatch")
    fill = counts.get(FILL_WORD, 0)
    off_earth = counts.get(OFF_EARTH_WORD, 0)
    nonfill = {w: c for w, c in counts.items() if w != FILL_WORD}
    top_word, top_count = max(counts.items(), key=lambda item: (item[1], -item[0]))
    quality = [0, 0, 0, 0]
    bits = [0] * 32
    for w, c in nonfill.items():
        quality[w & 3] += c
        for b in range(32):
            if w >> b & 1:
                bits[b] += c
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 6),
        "off_earth_count": off_earth,
        "fill_or_off_earth_fraction": round((fill + off_earth) / n, 6),
        "distinct_words": len(counts),
        "distinct_nonfill_words": len(nonfill),
        "min": min(counts),
        "max": max(counts),
        "min_nonfill": min(nonfill) if nonfill else None,
        "most_common_word": top_word,
        "most_common_fraction": round(top_count / n, 6),
        "quality_field_counts": quality,
        "bit_set_counts": bits,
        "sha256": sha256_hex(payload),
    }


def check_policy(profile: dict, meta: dict) -> str | None:
    """None when the grid is kept; otherwise a fatal problem string."""
    n = profile["value_count"]
    if profile["fill_count"] > MAX_FILL_FRACTION * n:
        return f"fill fraction {profile['fill_fraction']} above {MAX_FILL_FRACTION}"
    if profile["fill_count"] + profile["off_earth_count"] > MAX_FILL_FRACTION * n:
        return f"fill + off-earth fraction {profile['fill_or_off_earth_fraction']} above {MAX_FILL_FRACTION}"
    if profile["most_common_fraction"] > MAX_FILL_FRACTION:
        return f"one word covers {profile['most_common_fraction']} of the grid"
    if profile["distinct_nonfill_words"] < MIN_DISTINCT_WORDS:
        return f"only {profile['distinct_nonfill_words']} distinct words (degenerate)"
    unused = [b for b in range(32) if (UNUSED_BITS_MASK >> b) & 1 and profile["bit_set_counts"][b]]
    if unused:
        return f"bits named unused are set: {unused}"
    # Cross-check against the file's own pixel statistics: the quality field
    # (bits 0-1) of the non-fill words must reproduce the normal /
    # nonretrievable / bad_data counts exactly, and the uncertain count once
    # the off-earth word (quality field 2) is excluded.
    q = profile["quality_field_counts"]
    stats = meta["stats"]
    expected = {
        "number_of_normal_pixels": q[0],
        "number_of_nonretrievable_pixels": q[1],
        "number_of_uncertain_pixels": q[2] - (profile["off_earth_count"] if OFF_EARTH_WORD & 3 == 2 else 0),
        "number_of_bad_data_pixels": q[3],
    }
    for name, value in expected.items():
        if stats[name] != value:
            return f"PQI-derived {name} {value} != file statistic {stats[name]}"
    return None


def scan(args: argparse.Namespace, link_index: str, assemble, reader: str, consumer) -> dict:
    rows = load_inventory()
    aggregate = hashlib.sha256()
    fill_total = off_total = values_total = 0
    fills = []
    tops = []
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_pqi(raw, row, link_index, assemble)
        except (h5lite.H5Error, struct.error, zlib.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: {error}")
        problem = check_identity(meta)
        if problem:
            fail(f"{path.name}: {problem}")
        profile = words_profile(payload, reader)
        problem = check_policy(profile, meta)
        if problem:
            fail(f"{path.name}: {problem}")
        fill_total += profile["fill_count"]
        off_total += profile["off_earth_count"]
        values_total += profile["value_count"]
        fills.append(profile["fill_or_off_earth_fraction"])
        tops.append(profile["most_common_fraction"])
        aggregate.update(payload)
        consumer(row, payload, meta, profile)
        print(
            f"processed={number}/{len(rows)} {path.name} distinct={profile['distinct_words']} "
            f"fill={profile['fill_fraction']} fill+off_earth={profile['fill_or_off_earth_fraction']} "
            f"top={profile['most_common_word']:#x}:{profile['most_common_fraction']}",
            flush=True,
        )
    if not rows:
        fail("no files")
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_sha256": INVENTORY_SHA256,
        "inventory_files": len(rows),
        "h5lite_sha256": h5lite_sha256(),
        "sample_count": len(rows),
        "value_count": values_total,
        "total_size_bytes": ELEMENT_BYTES * values_total,
        "values_per_sample": GEOM.values,
        "first_start": coverage_start(rows[0]["start"]),
        "last_start": coverage_start(rows[-1]["start"]),
        "fill_words_total": fill_total,
        "fill_fraction_total": round(fill_total / values_total, 6),
        "off_earth_words_total": off_total,
        "fill_or_off_earth_fraction_total": round((fill_total + off_total) / values_total, 6),
        "fill_or_off_earth_fraction_min": min(fills),
        "fill_or_off_earth_fraction_median": statistics.median(fills),
        "fill_or_off_earth_fraction_max": max(fills),
        "most_common_fraction_max": max(tops),
        "identity": dict(EXPECTED_GLOBAL_ATTRS, **EXPECTED_VERSION_ATTRS),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/g18_aicef_pqi_s{row['start']}.bin"


def index_row(row: dict, meta: dict, profile: dict) -> dict:
    n = profile["value_count"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": ELEMENT_BYTES,
        "sample_size_bytes": ELEMENT_BYTES * n,
        "value_count": n,
        "sample_shape": [GEOM.rows, GEOM.cols],
        "sample_axes": ["y", "x"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_key": row["key"],
        "source_md5": row["md5"],
        "source_size_bytes": row["size"],
        "start_time": coverage_start(row["start"]),
        "date_created": meta["date_created"],
        "allocated_chunks": meta["allocated_chunks"],
        "min": profile["min"],
        "max": profile["max"],
        "min_nonfill": profile["min_nonfill"],
        "fill_value": FILL_WORD,
        "fill_count": profile["fill_count"],
        "fill_fraction": profile["fill_fraction"],
        "off_earth_word": OFF_EARTH_WORD,
        "off_earth_count": profile["off_earth_count"],
        "fill_or_off_earth_fraction": profile["fill_or_off_earth_fraction"],
        "distinct_words": profile["distinct_words"],
        "most_common_word": profile["most_common_word"],
        "most_common_fraction": profile["most_common_fraction"],
        "quality_field_counts": profile["quality_field_counts"],
        "bit_set_counts": profile["bit_set_counts"],
        "file_stats": meta["stats"],
        "sha256": profile["sha256"],
    }


def run_selftest() -> None:
    import selftest_aicef_pqi

    selftest_aicef_pqi.main(quiet=True)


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
    # index), offset-slot chunk placement with arithmetic un-shuffle and
    # struct packing, and a struct-based value reader.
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
        f"bytes={summary['total_size_bytes']} fill+off_earth_total={summary['fill_or_off_earth_fraction_total']} "
        f"aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: every file is a pinned, intact HDF5 file whose
    PQI variable decodes to a 5424x5424 uint32 grid with the pinned
    attributes.  Producer identity / version are printed as a census here and
    enforced by build and verify."""
    rows = load_inventory()
    total = 0
    census: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    bad_policy = []
    for row in rows:
        path = source_path(args.downloads, row)
        raw = path.read_bytes() if path.is_file() else b""
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_pqi(raw, row, "name", assemble_build)
        except (h5lite.H5Error, struct.error, zlib.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: semantically invalid: {error}")
        for key, value in list(meta["globals"].items()) + list(meta["versions"].items()):
            census[key][str(value)] += 1
        profile = words_profile(payload, "array")
        problem = check_identity(meta) or check_policy(profile, meta)
        if problem:
            bad_policy.append(f"{path.name}: {problem}")
        total += len(raw)
        print(
            f"checked {path.name} chunks={meta['allocated_chunks']} distinct={profile['distinct_words']} "
            f"fill+off_earth={profile['fill_or_off_earth_fraction']}",
            flush=True,
        )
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
