#!/usr/bin/env python3
"""Inventory, download planning, build and verify for the NOAA National Water
Model v3.0 CONUS retrospective hourly channel output (CHRTOUT_DOMAIN1),
variable ``streamflow`` only.

Network I/O is done by discover.sh / download.sh with curl; this script only
parses what curl fetched.  One primary sample per pinned hourly file: the
stored (packed) int32 ``streamflow`` values of every channel reach in stored
``feature_id`` order (ascending NHDPlus v2 ComID), with the 67,154 reaches
that carry the -999900 _FillValue in every file removed.  Values stay in the
native packed unit of 0.01 m3/s (scale_factor 0.01, add_offset 0); they are
never unpacked to float.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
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

DATASET_ID = "noaa_nwm_v3_retro_chrtout_streamflow_i32"
SERIES_ID = "nwm_v3_retro_conus_chrtout_streamflow_packed_i32"
VARIABLE = "streamflow"
NATURAL_RECORD_KIND = "nwm_v3_retro_conus_hourly_chrtout_streamflow_snapshot_valid_reaches"
BUCKET_URL = "https://noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com"
KEY_PREFIX = "CONUS/netcdf/CHRTOUT"

# Scope: 40 hourly valid times spread over the 1979-02..2023-01 record.
# Pick i (0..39): month index 10 + 13*i counted from 1979-02 (so consecutive
# picks advance the calendar month by one and every month appears 3-4 times),
# day 1 + (11*i mod 28), hour 7*i mod 24 (all 24 hours appear).
SAMPLE_COUNT = 40
INVENTORY_PATH = SCRIPT_DIR / "inventory.tsv"
INVENTORY_HEADER = "valid_time\tkey\tsize_bytes\tetag\tlast_modified\n"
# Pinned by discover.sh on 2026-11-30 from per-key S3 ListObjectsV2 responses.
INVENTORY_SHA256 = "012c5a8d56aa5fa51bb531e816da445e65be327fd6188d9b0adf5b4fd22ba6ed"
EXPECTED_SOURCE_BYTES = 1_874_689_147
S3_PART_SIZE = 8 * 1024 * 1024  # multipart part size, confirmed on a 2-part object

# Registry yaml (license evidence) fetched by download.sh.
REGISTRY_NAME = "nwm-archive.yaml"
REGISTRY_NEEDLES = (
    "License: Open Data. There are no restrictions on the use of this data.",
    "arn:aws:s3:::noaa-nwm-retrospective-3-0-pds",
    "Version 3.0 - A 44-year (February 1979 through January 2023) retrospective simulation",
)

# Datatype messages: fixed-point class v1, little-endian, signed, offset 0.
I32_DATATYPE = bytes.fromhex("100800000400000000002000")
I64_DATATYPE = bytes.fromhex("100800000800000000004000")
FILTER_DEFLATE = 1
FILL = -999900
FILL_WORD = 0xFFF0BE24  # -999900 as a little-endian uint32 word
VALID_MIN, VALID_MAX = 0, 5_000_000  # the variable's declared valid_range attribute
# The valid_range attribute is nominal: the model writes routed flows above it
# (2011-05-12T11 holds 182 lower-Mississippi reaches at 52,370..84,644 m3/s,
# the May 2011 flood). Such values are kept and counted. Accepted kept values
# lie in [0, HARD_MAX] (2,000,000 m3/s is 10x the Amazon's mean discharge),
# and at most max_over_valid_fraction of a sample may exceed VALID_MAX.
HARD_MAX = 200_000_000
SCALE_FACTOR_F32 = struct.unpack("<f", struct.pack("<f", 0.01))[0]

# Structural invariants measured on 1979-02-01T01, 1995-07-15T06, 2011-04-20T18,
# 2018-01-01T00 and 2023-02-01T00 (identical in all five).
SPEC = {
    "reaches": 2_776_734,
    "fill_count": 67_154,
    "fill_mask_sha256": "bb27ecad3206f024f62641f4e3dd636c3c36ac7394cbbf5010d6a750848f00e6",
    "feature_id_sha256": "ef516914c81d657c55a49e238a122e98c5dc02883533fc3ab65278718561890c",
    "min_distinct": 1000,
    "min_above_u16": 100,
    "max_zero_fraction": 0.9,
    "max_over_valid_fraction": 0.001,
}

EXPECTED_VARIABLE_ATTRS = {
    "long_name": "River Flow",
    "units": "m3 s-1",
    "_FillValue": [FILL],
    "missing_value": [FILL],
    "scale_factor": [SCALE_FACTOR_F32],
    "add_offset": [0.0],
    "valid_range": [VALID_MIN, VALID_MAX],
    "grid_mapping": "crs",
    "coordinates": "latitude longitude",
}
EXPECTED_GLOBAL_ATTRS = {
    "model_configuration": "retrospective",
    "model_output_type": "channel_rt",
    "station_dimension": "feature_id",
    "featureType": "timeSeries",
    "dev_NOAH_TIMESTEP": [3600],
}
HISTORY_PACK_TOKEN = "streamflow=pack_int(streamflow,0.01,0.0)"
TIME_UNITS = "minutes since 1970-01-01 00:00:00 UTC"


# --------------------------------------------------------------------------
# helpers
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def selected_times() -> list[dt.datetime]:
    out = []
    for i in range(SAMPLE_COUNT):
        year, month0 = divmod(1979 * 12 + 1 + 10 + 13 * i, 12)
        out.append(dt.datetime(year, month0 + 1, 1 + (11 * i) % 28, (7 * i) % 24))
    return out


def object_key(t: dt.datetime) -> str:
    return f"{KEY_PREFIX}/{t:%Y}/{t:%Y%m%d%H}00.CHRTOUT_DOMAIN1"


def source_path(downloads: Path, row: dict) -> Path:
    return downloads / "chrtout" / row["key"].rsplit("/", 1)[1]


def s3_etag(data: bytes, parts: int) -> str:
    """S3 ETag of an object: plain MD5, or MD5 of the concatenated binary part
    MD5s followed by '-<parts>' for multipart uploads with S3_PART_SIZE parts."""
    if parts == 0:
        return hashlib.md5(data).hexdigest()
    digests = b"".join(hashlib.md5(data[i:i + S3_PART_SIZE]).digest()
                       for i in range(0, len(data), S3_PART_SIZE))
    return f"{hashlib.md5(digests).hexdigest()}-{parts}"


def expected_parts(size: int, etag: str) -> int:
    if "-" not in etag:
        return 0
    parts = int(etag.rsplit("-", 1)[1])
    if parts != -(-size // S3_PART_SIZE):
        raise ValueError(f"multipart ETag {etag} part count does not match {S3_PART_SIZE}-byte parts for size {size}")
    return parts


# --------------------------------------------------------------------------
# inventory (discover.sh)
def cmd_keys(_args: argparse.Namespace) -> None:
    for t in selected_times():
        print(object_key(t))


def parse_listing(text: str, key: str) -> tuple[int, str, str]:
    def one(tag: str) -> str:
        found = re.findall(rf"<{tag}>([^<]*)</{tag}>", text)
        if len(found) != 1:
            fail(f"{key}: listing has {len(found)} <{tag}> elements")
        return found[0]

    if one("KeyCount") != "1" or one("Key") != key:
        fail(f"listing for {key} does not return exactly that key")
    size = int(one("Size"))
    etag = one("ETag").replace("&quot;", "").strip('"')
    if not re.fullmatch(r"[0-9a-f]{32}(-[0-9]+)?", etag):
        fail(f"{key}: unexpected ETag {etag!r}")
    if not 30_000_000 <= size <= 80_000_000:
        fail(f"{key}: implausible size {size}")
    try:
        expected_parts(size, etag)
    except ValueError as error:
        fail(f"{key}: {error}")
    return size, etag, one("LastModified")


def cmd_inventory(args: argparse.Namespace) -> None:
    rows = []
    for number, t in enumerate(selected_times()):
        key = object_key(t)
        text = (args.listing_dir / f"{number:02d}.xml").read_text(encoding="utf-8")
        size, etag, modified = parse_listing(text, key)
        rows.append(f"{t:%Y-%m-%dT%H:00:00}\t{key}\t{size}\t{etag}\t{modified}\n")
    text = INVENTORY_HEADER + "".join(rows)
    total = sum(int(r.split("\t")[2]) for r in rows)
    args.out.write_text(text, encoding="utf-8")
    print(f"inventory_files={len(rows)} inventory_bytes={total} inventory_sha256={sha256_hex(text.encode())}")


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
        valid_time, key, size, etag, modified = line.split("\t")
        rows.append({"valid_time": valid_time, "key": key, "size": int(size), "etag": etag,
                     "last_modified": modified})
    expected = [(f"{t:%Y-%m-%dT%H:00:00}", object_key(t)) for t in selected_times()]
    if [(r["valid_time"], r["key"]) for r in rows] != expected:
        fail("inventory times/keys differ from the declared selection rule")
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
    try:
        etag = s3_etag(data, expected_parts(row["size"], row["etag"]))
    except ValueError as error:
        return str(error)
    if etag != row["etag"]:
        return f"S3 ETag {etag} != {row['etag']}"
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
            size = part.stat().st_size
            if size == row["size"]:
                problem = check_source_bytes(part.read_bytes(), row)
                if problem is None:
                    part.replace(final)
                    promoted += 1
                    continue
                print(f"rejecting partial {part.name}: {problem}")
                part.unlink()
                rejected += 1
            elif size > row["size"]:
                print(f"rejecting oversized partial {part.name}: {size} > {row['size']}")
                part.unlink()
                rejected += 1
        final.parent.mkdir(parents=True, exist_ok=True)
        pending.append((f"{BUCKET_URL}/{row['key']}", part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan pending={len(pending)} promoted={promoted} rejected={rejected}")


def check_registry(downloads: Path) -> None:
    path = downloads / REGISTRY_NAME
    if not path.is_file():
        fail("registry yaml (license evidence) missing")
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in REGISTRY_NEEDLES:
        if needle not in text:
            fail(f"registry yaml no longer contains {needle!r}; re-review the license")
    print(f"license_evidence=ok registry_yaml_sha256={sha256_hex(path.read_bytes())}")


# --------------------------------------------------------------------------
# decoding
def inflate_oneshot(stored: bytes, expected: int) -> bytes:
    """Build route: one decompressobj call with a length bound."""
    inflater = zlib.decompressobj()
    out = inflater.decompress(stored, expected + 1)
    if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail or len(out) != expected:
        raise h5lite.H5Error(f"chunk does not inflate to exactly {expected} bytes")
    return out


def inflate_streaming(stored: bytes, expected: int) -> bytes:
    """Verify route: feed the stream in 64 KiB pieces."""
    inflater = zlib.decompressobj()
    pieces = []
    total = 0
    for pos in range(0, len(stored), 65536):
        piece = inflater.decompress(stored[pos:pos + 65536])
        total += len(piece)
        if total > expected:
            raise h5lite.H5Error("chunk inflates past its expected size")
        pieces.append(piece)
    pieces.append(inflater.flush())
    out = b"".join(pieces)
    if not inflater.eof or inflater.unused_data or len(out) != expected:
        raise h5lite.H5Error(f"chunk does not inflate to exactly {expected} bytes")
    return out


def read_chunked_1d(h5: h5lite.H5File, addr: int, count: int, datatype: bytes, inflate) -> tuple[bytes, dict]:
    """Read a deflate-only chunked 1-D dataset; returns stored LE bytes."""
    info = h5.dataset(addr)
    element = struct.unpack_from("<I", datatype, 4)[0]
    if info["shape"] != (count,):
        raise h5lite.H5Error(f"dataspace {info['shape']} != ({count},)")
    if info["datatype"] != datatype:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} != {datatype.hex()}")
    if info["layout_class"] != 2 or len(info["chunk_dims"]) != 2 or info["chunk_dims"][1] != element:
        raise h5lite.H5Error(f"layout is not 1-D chunked: {info['layout_raw'].hex()}")
    filters = info["filters"]
    if len(filters) != 1 or filters[0][0] != FILTER_DEFLATE or len(filters[0][2]) != 1 or not 0 <= filters[0][2][0] <= 9:
        raise h5lite.H5Error(f"filter pipeline {filters} is not deflate only")
    chunk = info["chunk_dims"][0]
    entries, _final = h5.chunk_index(info["chunk_btree"], 2)
    entries.sort(key=lambda e: e[2])
    if len(entries) != -(-count // chunk):
        raise h5lite.H5Error(f"{len(entries)} chunks do not tile {count} elements of chunk {chunk}")
    parts = []
    stored_total = 0
    for k, (stored_size, mask, offsets, chunk_addr) in enumerate(entries):
        if mask != 0 or offsets != (k * chunk, 0):
            raise h5lite.H5Error(f"unexpected chunk key mask={mask} offsets={offsets}")
        if stored_size <= 0 or chunk_addr + stored_size > len(h5.raw):
            raise h5lite.H5Error("chunk extent exceeds file")
        parts.append(inflate(h5.raw[chunk_addr:chunk_addr + stored_size], chunk * element))
        stored_total += stored_size
    data = b"".join(parts)[:count * element]
    return data, {"chunk_elements": chunk, "chunks": len(entries), "deflate_level": filters[0][2][0],
                  "stored_bytes": stored_total}


def minutes_since_epoch(valid_time: str) -> int:
    t = dt.datetime.strptime(valid_time, "%Y-%m-%dT%H:%M:%S")
    return int((t - dt.datetime(1970, 1, 1)).total_seconds()) // 60


def decode_file(raw: bytes, row: dict, link_index: str, inflate, spec: dict = SPEC) -> tuple[bytes, dict]:
    """Decode and validate one CHRTOUT_DOMAIN1 file; returns the stored
    little-endian int32 streamflow bytes (all reaches, stored order)."""
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    for name in (VARIABLE, "feature_id", "time"):
        if name not in links:
            raise h5lite.H5Error(f"no root link named {name!r}")
    attrs_global = h5.attributes(h5.root_addr)
    for key, expected in EXPECTED_GLOBAL_ATTRS.items():
        if attrs_global.get(key) != expected:
            raise h5lite.H5Error(f"global attribute {key}={attrs_global.get(key)!r} != {expected!r}")
    valid = row["valid_time"].replace("T", "_")
    if attrs_global.get("model_output_valid_time") != valid:
        raise h5lite.H5Error(f"model_output_valid_time {attrs_global.get('model_output_valid_time')!r} != {valid}")
    if HISTORY_PACK_TOKEN not in str(attrs_global.get("history", "")):
        raise h5lite.H5Error("history lacks the streamflow pack_int(0.01, 0.0) step")
    code_version = attrs_global.get("code_version")
    if not isinstance(code_version, str) or not code_version.startswith("v5."):
        raise h5lite.H5Error(f"unexpected WRF-Hydro code_version {code_version!r}")

    time_attrs = h5.attributes(links["time"])
    if time_attrs.get("units") != TIME_UNITS:
        raise h5lite.H5Error(f"time units {time_attrs.get('units')!r}")
    time_bytes, _ = read_chunked_1d(h5, links["time"], 1, I32_DATATYPE, inflate)
    minutes = struct.unpack("<i", time_bytes)[0]
    if minutes != minutes_since_epoch(row["valid_time"]):
        raise h5lite.H5Error(f"time value {minutes} != valid time {row['valid_time']}")

    ids, _ = read_chunked_1d(h5, links["feature_id"], spec["reaches"], I64_DATATYPE, inflate)
    if sha256_hex(ids) != spec["feature_id_sha256"]:
        raise h5lite.H5Error("feature_id array differs from the pinned reach list/order")

    attrs = h5.attributes(links[VARIABLE])
    for key, expected in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    payload, layout = read_chunked_1d(h5, links[VARIABLE], spec["reaches"], I32_DATATYPE, inflate)
    meta = {
        "writer": attrs_global.get("_NCProperties"),
        "code_version": code_version,
        "model_initialization_time": attrs_global.get("model_initialization_time"),
        "superblock_version": h5.superblock_version,
        "deflate_level": layout["deflate_level"],
        "chunk_elements": layout["chunk_elements"],
        "stored_chunk_bytes": layout["stored_bytes"],
        "checked_metadata_blocks": h5.checked_blocks,
    }
    return payload, meta


# ------------------------------------------------------- missing-value policy
def extract_array(payload: bytes, spec: dict = SPEC) -> tuple[bytes, int, str]:
    """Build route: typed-array comparison against the integer fill value.
    Returns kept stored ints, fill count and SHA-256 of fill positions."""
    if len(payload) != 4 * spec["reaches"]:
        raise h5lite.H5Error("streamflow has the wrong byte length")
    values = array.array("i")
    if values.itemsize != 4:
        raise h5lite.H5Error("platform int is not 32-bit")
    values.frombytes(payload)
    if sys.byteorder == "big":
        values.byteswap()
    positions = array.array("I", [i for i, v in enumerate(values) if v == FILL])
    kept = array.array("i", [v for v in values if v != FILL])
    if sys.byteorder == "big":
        kept.byteswap()
        positions.byteswap()
    return kept.tobytes(), len(positions), sha256_hex(positions.tobytes())


def extract_words(payload: bytes, spec: dict = SPEC) -> tuple[bytes, int, str]:
    """Verify route: classify each little-endian 32-bit word by bit pattern."""
    if len(payload) != 4 * spec["reaches"]:
        raise h5lite.H5Error("streamflow has the wrong byte length")
    out = bytearray()
    mask = hashlib.sha256()
    fill = 0
    for i, (word,) in enumerate(struct.iter_unpack("<I", payload)):
        if word == FILL_WORD:
            fill += 1
            mask.update(struct.pack("<I", i))
        else:
            out += struct.pack("<I", word)
    return bytes(out), fill, mask.hexdigest()


def sample_profile(sample: bytes, fill: int, mask_sha: str, spec: dict = SPEC) -> dict:
    """Missing-value policy, range and degeneracy checks on one sample."""
    if fill != spec["fill_count"] or mask_sha != spec["fill_mask_sha256"]:
        raise h5lite.H5Error(f"fill cells ({fill}, mask {mask_sha[:16]}) differ from the pinned structural fill mask")
    count = len(sample) // 4
    if count != spec["reaches"] - spec["fill_count"]:
        raise h5lite.H5Error("kept + fill != reach count")
    values = struct.unpack(f"<{count}i", sample)
    lo, hi = min(values), max(values)
    if not (VALID_MIN <= lo and hi <= HARD_MAX):
        raise h5lite.H5Error(f"values {lo}..{hi} outside accepted range {VALID_MIN}..{HARD_MAX}")
    over_valid = sum(1 for v in values if v > VALID_MAX)
    if over_valid > spec["max_over_valid_fraction"] * count:
        raise h5lite.H5Error(f"{over_valid} values above valid_range max {VALID_MAX} (more than "
                             f"{spec['max_over_valid_fraction']} of the sample)")
    counts = collections.Counter(values)
    if len(counts) < spec["min_distinct"]:
        raise h5lite.H5Error(f"only {len(counts)} distinct values (degenerate)")
    above = sum(1 for v in values if v > 0xFFFF)
    if above < spec["min_above_u16"]:
        raise h5lite.H5Error(f"only {above} values above 65535 (hollow 32-bit sample)")
    zeros = counts.get(0, 0)
    if zeros / count > spec["max_zero_fraction"]:
        raise h5lite.H5Error(f"zero fraction {zeros / count:.3f} above {spec['max_zero_fraction']}")
    top_value, top_count = counts.most_common(1)[0]
    ordered = sorted(values)
    return {
        "value_count": count,
        "fill_cells": fill,
        "min": lo,
        "max": hi,
        "mean": round(sum(values) / count, 3),
        "median": ordered[count // 2],
        "p99": ordered[int(0.99 * count)],
        "distinct_values": len(counts),
        "most_common_value": top_value,
        "most_common_fraction": round(top_count / count, 6),
        "zero_fraction": round(zeros / count, 6),
        "values_above_65535": above,
        "values_above_valid_range": over_valid,
        "sha256": sha256_hex(sample),
    }


def scan(args: argparse.Namespace, link_index: str, inflate, extract, consumer) -> dict:
    rows = load_inventory()
    writers = collections.Counter()
    versions = collections.Counter()
    aggregate = hashlib.sha256()
    total_bytes = total_values = 0
    lo = hi = None
    zero_fractions = []
    distinct = []
    above = []
    over_valid = 0
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_file(raw, row, link_index, inflate)
            sample, fill, mask_sha = extract(payload)
            profile = sample_profile(sample, fill, mask_sha)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: {error}")
        writers[str(meta["writer"])] += 1
        versions[str(meta["code_version"])] += 1
        total_values += profile["value_count"]
        total_bytes += len(sample)
        zero_fractions.append(profile["zero_fraction"])
        distinct.append(profile["distinct_values"])
        above.append(profile["values_above_65535"])
        over_valid += profile["values_above_valid_range"]
        lo = profile["min"] if lo is None else min(lo, profile["min"])
        hi = profile["max"] if hi is None else max(hi, profile["max"])
        aggregate.update(sample)
        consumer(row, sample, meta, profile)
        print(f"processed={number}/{len(rows)} {row['valid_time']} max={profile['max']} "
              f"zero_fraction={profile['zero_fraction']} distinct={profile['distinct_values']}", flush=True)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_sha256": INVENTORY_SHA256,
        "sample_count": len(rows),
        "value_count": total_values,
        "total_size_bytes": total_bytes,
        "reaches_per_file": SPEC["reaches"],
        "fill_reaches_dropped_per_file": SPEC["fill_count"],
        "zero_fraction_min": min(zero_fractions),
        "zero_fraction_median": statistics.median(zero_fractions),
        "zero_fraction_max": max(zero_fractions),
        "distinct_values_min": min(distinct),
        "distinct_values_median": statistics.median(distinct),
        "values_above_65535_min": min(above),
        "values_above_65535_median": statistics.median(above),
        "values_above_valid_range_total": over_valid,
        "value_min": lo,
        "value_max": hi,
        "writers": dict(sorted(writers.items())),
        "code_versions": dict(sorted(versions.items())),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def sample_rel(row: dict) -> str:
    stamp = row["valid_time"][:13].replace("-", "").replace("T", "")
    return f"samples/{DATASET_ID}/{SERIES_ID}/nwm_v3_chrtout_streamflow_{stamp}.bin"


def index_row(row: dict, meta: dict, profile: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(row),
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * profile["value_count"],
        "value_count": profile["value_count"],
        "sample_shape": [profile["value_count"]],
        "sample_axes": ["valid_reach_in_feature_id_order"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": VARIABLE,
        "source_key": row["key"],
        "source_etag": row["etag"],
        "source_size_bytes": row["size"],
        "valid_time": row["valid_time"],
        "units": "0.01 m3 s-1 (packed; physical = 0.01 * value)",
        "writer": meta["writer"],
        "code_version": meta["code_version"],
        "model_initialization_time": meta["model_initialization_time"],
        "reaches_in_file": SPEC["reaches"],
        "fill_cells": profile["fill_cells"],
        "min": profile["min"],
        "max": profile["max"],
        "mean": profile["mean"],
        "median": profile["median"],
        "p99": profile["p99"],
        "distinct_values": profile["distinct_values"],
        "most_common_value": profile["most_common_value"],
        "most_common_fraction": profile["most_common_fraction"],
        "zero_fraction": profile["zero_fraction"],
        "values_above_65535": profile["values_above_65535"],
        "values_above_valid_range": profile["values_above_valid_range"],
        "sha256": profile["sha256"],
    }


def run_selftest() -> None:
    import selftest_nwm_chrtout

    selftest_nwm_chrtout.main(quiet=True)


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
        summary = scan(args, "name", inflate_oneshot, extract_array, emit)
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
            fail(f"index row for {row['valid_time']} differs from fresh decode: {diff}")
        path = args.data_root / entry["sample_path"]
        if not path.is_file() or path.read_bytes() != sample:
            fail(f"sample {path} differs from fresh independent decode")
        seen.add(path.resolve())

    # Independent route: creation-order link index (build uses the name index),
    # streaming inflate and bit-pattern fill classification.
    summary = scan(args, "creation_order", inflate_streaming, extract_words, compare)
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
        f"bytes={summary['total_size_bytes']} value_range={summary['value_min']}..{summary['value_max']} "
        f"aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: license evidence and every file decodes to a
    valid streamflow snapshot under the missing-value policy."""
    check_registry(args.downloads)
    rows = load_inventory()
    total = 0
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        raw = path.read_bytes() if path.is_file() else b""
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, _meta = decode_file(raw, row, "name", inflate_oneshot)
            sample_profile(*extract_array(payload))
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: semantically invalid: {error}")
        total += len(raw)
        print(f"checked={number}/{len(rows)} {path.name}", flush=True)
    print(f"download_check=ok files={len(rows)} bytes={total}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("keys")
    p.set_defaults(func=cmd_keys)
    p = sub.add_parser("inventory")
    p.add_argument("--listing-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_inventory)
    p = sub.add_parser("plan")
    p.add_argument("--downloads", type=Path, required=True)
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
