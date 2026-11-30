#!/usr/bin/env python3
"""Inventory, download planning, build and verify for GOES-16 GLM L2 LCFA
per-event radiant energy codes (``event_energy``), one sample per 20-s file.

Network I/O is done by discover.sh / download.sh with curl; this script only
parses what curl fetched.  Primary samples are the stored 16-bit codes of the
``event_energy`` variable of each LCFA NetCDF4 file, in stored (file) order,
written as little-endian uint16 (the variable is declared ``_Unsigned =
"true"``; no scale_factor/add_offset is applied).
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
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "noaa_goes16_glm_lcfa_event_energy_u16"
SERIES_ID = "glm_g16_lcfa_event_energy_u16"
VARIABLE = "event_energy"
NATURAL_RECORD_KIND = "glm_l2_lcfa_20s_file_event_energy_vector"

# Scope: one contiguous 24-hour window of GOES-16 (GOES-East) GLM L2 LCFA
# files, file start times 2024-05-19 17:00:00 UTC (DOY 140) through
# 2024-05-20 16:59:40 UTC (DOY 141), i.e. one full diurnal cycle starting
# right after the 15:00-16:59 UTC DOY 140 distribution gap.
WINDOW_START = dt.datetime(2024, 5, 19, 17, 0, 0)
WINDOW_HOURS = 24
FILE_SECONDS = 20
SLOTS = WINDOW_HOURS * 3600 // FILE_SECONDS
# Start slots absent from the bucket listing (resolved 2026-11-29).
EXPECTED_MISSING = {"20241410321400"}
EXPECTED_FILES = SLOTS - len(EXPECTED_MISSING)
INVENTORY_PATH = SCRIPT_DIR / "inventory.tsv"
INVENTORY_HEADER = "start\tkey\tsize_bytes\tetag\n"
# Pinned by discover.sh on 2026-11-29; any upstream change to a selected file
# (size or MD5 ETag) changes this digest and stops the download.
INVENTORY_SHA256 = "8be5e1cb26423ca7da7f7efc1ba73cdf62d17897b35e08f22adae8b67eddc9fa"
EXPECTED_SOURCE_BYTES = 2_137_521_948
KEY_RE = re.compile(
    r"^GLM-L2-LCFA/(\d{4})/(\d{3})/(\d{2})/OR_GLM-L2-LCFA_G16_s(\d{14})_e(\d{14})_c(\d{14})\.nc$"
)

# Files with fewer events than this are decoded and validated but not emitted.
MIN_EVENTS = 1000
MIN_DISTINCT_CODES = 64
MAX_FILL_FRACTION = 0.001
CHUNK_ELEMENTS = 256
ELEMENT_BYTES = 2
CHUNK_BYTES = CHUNK_ELEMENTS * ELEMENT_BYTES
FILL_CODE = 0xFFFF  # _FillValue -1 read through _Unsigned = "true"
# HDF5 datatype messages: fixed-point class v1, little-endian, signed, size 2
# (event_energy) / size 4 (event_count, event_id); bit offset 0, full precision.
I16_DATATYPE = bytes.fromhex("100800000200000000001000")
I32_DATATYPE = bytes.fromhex("100800000400000000002000")

EXPECTED_VARIABLE_ATTRS = {
    "long_name": "GLM L2+ Lightning Detection: event radiant energy",
    "standard_name": "lightning_radiant_energy",
    "units": "J",
    "_Unsigned": "true",
    "_FillValue": [-1],
    "scale_factor": [1.9023999344584512e-17],
    "add_offset": [2.8514998886357517e-16],
}
EXPECTED_GLOBAL_ATTRS = {
    "title": "GLM L2 Lightning Detections: Events, Groups, and Flashes",
    "platform_ID": "G16",
    "orbital_slot": "GOES-East",
    "instrument_ID": "FM1",
    "production_environment": "OE",
    "Conventions": "CF-1.7",
}


# --------------------------------------------------------------------------
# helpers
def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def slot_code(moment: dt.datetime) -> str:
    """GOES-R start-time code YYYYDDDHHMMSSt (tenths of a second)."""
    return f"{moment.year:04d}{moment.timetuple().tm_yday:03d}{moment:%H%M%S}0"


def slot_moment(code: str) -> dt.datetime:
    base = dt.datetime(int(code[:4]), 1, 1) + dt.timedelta(days=int(code[4:7]) - 1)
    return base.replace(hour=int(code[7:9]), minute=int(code[9:11]), second=int(code[11:13]))


def window_slots() -> list[str]:
    return [slot_code(WINDOW_START + dt.timedelta(seconds=FILE_SECONDS * i)) for i in range(SLOTS)]


def hour_prefixes() -> list[str]:
    out = []
    for h in range(WINDOW_HOURS):
        moment = WINDOW_START + dt.timedelta(hours=h)
        out.append(f"GLM-L2-LCFA/{moment.year:04d}/{moment.timetuple().tm_yday:03d}/{moment:%H}/")
    return out


def coverage_start(code: str) -> str:
    moment = slot_moment(code)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{code[13]}Z"


def source_path(downloads: Path, row: dict) -> Path:
    parts = row["key"].split("/")
    return downloads / "nc" / parts[2] / parts[3] / parts[4]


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


def build_inventory(listings: Path) -> str:
    slots = set(window_slots())
    rows: dict[str, tuple[str, int, str]] = {}
    for prefix in hour_prefixes():
        name = prefix.rstrip("/").replace("/", "_") + ".xml"
        for item in parse_listing(listings / name, prefix):
            match = KEY_RE.match(item["key"])
            if not item["key"].startswith(prefix) or not match:
                fail(f"unexpected object {item['key']}")
            start = match.group(4)
            if start not in slots:
                fail(f"{item['key']}: start time is not on the 20-s window lattice")
            if (match.group(1), match.group(2), match.group(3)) != (start[:4], start[4:7], start[7:9]):
                fail(f"{item['key']}: start time does not match its year/day/hour prefix")
            if start in rows:
                fail(f"duplicate start slot {start}")
            if not re.fullmatch(r"[0-9a-f]{32}", item["etag"]):
                fail(f"{item['key']}: ETag is not a single-part MD5: {item['etag']}")
            if not 100_000 <= item["size"] <= 5_000_000:
                fail(f"{item['key']}: implausible size {item['size']}")
            rows[start] = (item["key"], item["size"], item["etag"])
    missing = slots - set(rows)
    if missing != EXPECTED_MISSING:
        fail(f"missing start slots {sorted(missing)} != expected {sorted(EXPECTED_MISSING)}")
    ordered = sorted(rows.items())
    return INVENTORY_HEADER + "".join(f"{s}\t{k}\t{z}\t{e}\n" for s, (k, z, e) in ordered)


def cmd_inventory(args: argparse.Namespace) -> None:
    text = build_inventory(args.listings)
    total = sum(int(line.split("\t")[2]) for line in text.splitlines()[1:])
    print(f"inventory_files={len(text.splitlines()) - 1} inventory_bytes={total} inventory_sha256={sha256_hex(text.encode())}")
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
        start, key, size, etag = line.split("\t")
        match = KEY_RE.match(key)
        if not match or match.group(4) != start:
            fail(f"inventory key {key} does not match start {start}")
        rows.append({"start": start, "key": key, "size": int(size), "md5": etag})
    expected = [s for s in window_slots() if s not in EXPECTED_MISSING]
    if [r["start"] for r in rows] != expected or len(rows) != EXPECTED_FILES:
        fail("inventory start slots differ from the declared 24-hour window")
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
        pending.append((args.base_url.rstrip("/") + "/" + row["key"], part))
    with args.config.open("w", encoding="utf-8") as handle:
        for url, part in pending:
            handle.write(f'url = "{url}"\noutput = "{part}"\n')
    print(f"plan pending={len(pending)} promoted={promoted} rejected={rejected}")


# --------------------------------------------------------------------------
# decoding
def assemble_concat(raw: bytes, chunks: list, n: int) -> bytes:
    """Build route: chunks in B-tree order, each must sit at the next
    256-element offset; concatenate and trim to the dataspace length."""
    parts = []
    for k, (size, mask, offsets, addr) in enumerate(chunks):
        if offsets != (k * CHUNK_ELEMENTS, 0):
            raise h5lite.H5Error(f"chunk {k} has offsets {offsets}")
        parts.append(raw[addr:addr + size])
    joined = b"".join(parts)
    return joined[:ELEMENT_BYTES * n]


def assemble_place(raw: bytes, chunks: list, n: int) -> bytes:
    """Verify route: place every chunk into a zeroed buffer by its own
    offset key, require every slot to be filled exactly once, then trim."""
    count = len(chunks)
    buf = bytearray(count * CHUNK_BYTES)
    filled = [False] * count
    for size, mask, offsets, addr in chunks:
        start, element = offsets
        slot, rem = divmod(start, CHUNK_ELEMENTS)
        if rem or element != 0 or not 0 <= slot < count or filled[slot]:
            raise h5lite.H5Error(f"bad or duplicate chunk offsets {offsets}")
        filled[slot] = True
        buf[slot * CHUNK_BYTES:(slot + 1) * CHUNK_BYTES] = raw[addr:addr + size]
    if not all(filled):
        raise h5lite.H5Error("chunk slots left unfilled")
    return bytes(buf[:ELEMENT_BYTES * n])


def read_event_count(h5: h5lite.H5File, addr: int) -> int:
    info = h5.dataset(addr)
    if info["shape"] != () or info["datatype"] != I32_DATATYPE or info["filters"]:
        raise h5lite.H5Error("event_count is not a scalar little-endian int32")
    layout = info["layout_raw"]
    if info["layout_class"] != 1 or len(layout) != 18:
        raise h5lite.H5Error(f"event_count layout is not contiguous: {layout.hex()}")
    data_addr, data_size = struct.unpack_from("<QQ", layout, 2)
    if data_size != 4 or data_addr + 4 > len(h5.raw):
        raise h5lite.H5Error("event_count storage is not 4 in-file bytes")
    return struct.unpack_from("<i", h5.raw, data_addr)[0]


def decode_energy(raw: bytes, row: dict, link_index: str, assemble) -> tuple[bytes, dict]:
    """Decode and validate event_energy of one LCFA file; returns the stored
    16-bit codes little-endian in file order."""
    h5 = h5lite.H5File(raw)
    links = h5.links(h5.root_addr, index=link_index)
    for name in (VARIABLE, "event_id", "event_count"):
        if name not in links:
            raise h5lite.H5Error(f"no root link named {name!r}")
    attrs_global = h5.attributes(h5.root_addr)
    for key, expected in EXPECTED_GLOBAL_ATTRS.items():
        if attrs_global.get(key) != expected:
            raise h5lite.H5Error(f"global attribute {key}={attrs_global.get(key)!r} != {expected!r}")
    if attrs_global.get("dataset_name") != Path(row["key"]).name:
        raise h5lite.H5Error(f"global dataset_name {attrs_global.get('dataset_name')!r} != file name")
    if attrs_global.get("time_coverage_start") != coverage_start(row["start"]):
        raise h5lite.H5Error(
            f"time_coverage_start {attrs_global.get('time_coverage_start')!r} != {coverage_start(row['start'])}"
        )
    addr = links[VARIABLE]
    attrs = h5.attributes(addr)
    for key, expected in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != expected:
            raise h5lite.H5Error(f"{VARIABLE}.{key}={attrs.get(key)!r} != {expected!r}")
    info = h5.dataset(addr)
    if len(info["shape"]) != 1:
        raise h5lite.H5Error(f"dataspace {info['shape']} is not 1-D")
    n = info["shape"][0]
    if info["datatype"] != I16_DATATYPE:
        raise h5lite.H5Error(f"datatype {info['datatype'].hex()} is not little-endian 16-bit fixed point")
    if info["filters"]:
        raise h5lite.H5Error(f"unexpected filter pipeline {info['filters']}")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (CHUNK_ELEMENTS, ELEMENT_BYTES):
        raise h5lite.H5Error(f"layout is not {CHUNK_ELEMENTS}-element chunks: {info['layout_raw'].hex()}")
    id_info = h5.dataset(links["event_id"])
    if id_info["shape"] != (n,):
        raise h5lite.H5Error(f"event_id shape {id_info['shape']} != ({n},)")
    count = read_event_count(h5, links["event_count"])
    if count != n:
        raise h5lite.H5Error(f"event_count {count} != event_energy length {n}")
    n_chunks = -(-n // CHUNK_ELEMENTS)
    if n == 0:
        payload = b""
    else:
        chunks, _final = h5.chunk_index(info["chunk_btree"], 2)
        if len(chunks) != n_chunks:
            raise h5lite.H5Error(f"{len(chunks)} chunks, expected {n_chunks}")
        for size, mask, _offsets, chunk_addr in chunks:
            if size != CHUNK_BYTES or mask != 0 or chunk_addr + size > len(raw):
                raise h5lite.H5Error(f"bad chunk entry size={size} mask={mask} addr={chunk_addr}")
        payload = assemble(raw, chunks, n)
    if len(payload) != ELEMENT_BYTES * n:
        raise h5lite.H5Error("decoded payload length mismatch")
    meta = {
        "event_count": n,
        "chunks": n_chunks,
        "date_created": attrs_global.get("date_created"),
        "checked_metadata_blocks": h5.checked_blocks,
    }
    return payload, meta


def codes_profile(payload: bytes, reader: str) -> dict:
    """Value statistics of one stored uint16 code vector (two readers)."""
    n = len(payload) // ELEMENT_BYTES
    if reader == "array":
        values = array.array("H")
        values.frombytes(payload)
        if sys.byteorder == "big":
            values.byteswap()
    else:
        values = struct.unpack(f"<{n}H", payload)
    counts = collections.Counter(values)
    fill = counts.pop(FILL_CODE, 0)
    profile = {
        "value_count": n,
        "fill_count": fill,
        "distinct_codes": len(counts),
        "min": min(counts) if counts else None,
        "max": max(counts) if counts else None,
        "code_sum": sum(v * c for v, c in counts.items()),
        "sha256": sha256_hex(payload),
    }
    if counts:
        top_value, top_count = max(counts.items(), key=lambda item: (item[1], -item[0]))
        profile["most_common_code"] = top_value
        profile["most_common_fraction"] = round(top_count / n, 6)
    return profile


def keep_policy(profile: dict) -> str | None:
    """None to keep, 'drop' for a sparse file, or a fatal problem string."""
    n = profile["value_count"]
    if n < MIN_EVENTS:
        return "drop"
    if profile["fill_count"] > MAX_FILL_FRACTION * n:
        return f"{profile['fill_count']} fill codes in {n} events"
    if profile["distinct_codes"] < MIN_DISTINCT_CODES:
        return f"only {profile['distinct_codes']} distinct codes (degenerate)"
    return None


def scan(args: argparse.Namespace, link_index: str, assemble, reader: str, consumer) -> dict:
    rows = load_inventory()
    per_hour = collections.Counter()
    dropped = []
    kept_counts = []
    aggregate = hashlib.sha256()
    vmin = vmax = None
    code_sum = fill_total = 0
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        if not path.is_file():
            fail(f"missing source file {path}")
        raw = path.read_bytes()
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, meta = decode_energy(raw, row, link_index, assemble)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: {error}")
        profile = codes_profile(payload, reader)
        verdict = keep_policy(profile)
        if verdict == "drop":
            dropped.append({"start": row["start"], "events": profile["value_count"]})
            continue
        if verdict is not None:
            fail(f"{path.name}: {verdict}")
        per_hour[row["start"][:9]] += 1
        kept_counts.append(profile["value_count"])
        vmin = profile["min"] if vmin is None else min(vmin, profile["min"])
        vmax = profile["max"] if vmax is None else max(vmax, profile["max"])
        code_sum += profile["code_sum"]
        fill_total += profile["fill_count"]
        aggregate.update(payload)
        consumer(row, payload, meta, profile)
        if number % 500 == 0:
            print(f"processed={number}/{len(rows)} kept={len(kept_counts)} dropped={len(dropped)}", flush=True)
    if not kept_counts:
        fail("no files kept")
    median = statistics.median(kept_counts)
    values = sum(kept_counts)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_sha256": INVENTORY_SHA256,
        "inventory_files": len(rows),
        "missing_upstream_slots": sorted(EXPECTED_MISSING),
        "min_events_per_kept_file": MIN_EVENTS,
        "dropped_files": dropped,
        "sample_count": len(kept_counts),
        "value_count": values,
        "total_size_bytes": ELEMENT_BYTES * values,
        "median_values_per_sample": int(median) if median == int(median) else median,
        "min_values_per_sample": min(kept_counts),
        "max_values_per_sample": max(kept_counts),
        "samples_per_hour": dict(sorted(per_hour.items())),
        "code_min": vmin,
        "code_max": vmax,
        "code_mean": round(code_sum / max(values - fill_total, 1), 4),
        "fill_codes_total": fill_total,
        "packing": {k: EXPECTED_VARIABLE_ATTRS[k] for k in ("scale_factor", "add_offset", "_Unsigned", "_FillValue")},
        "aggregate_sha256": aggregate.hexdigest(),
    }


def sample_rel(row: dict) -> str:
    start = row["start"]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{start[:7]}/{start[7:9]}/glm_g16_event_energy_s{start}.bin"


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
        "sample_shape": [n],
        "sample_axes": ["event"],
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
        "distinct_codes": profile["distinct_codes"],
        "most_common_code": profile["most_common_code"],
        "most_common_fraction": profile["most_common_fraction"],
        "sha256": profile["sha256"],
    }


def run_selftest() -> None:
    import selftest_glm

    selftest_glm.main(quiet=True)


def cmd_build(args: argparse.Namespace) -> None:
    run_selftest()
    out_dir = args.data_root / "samples" / DATASET_ID
    tmp_dir = args.data_root / "samples" / f".{DATASET_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    rows_out: list[dict] = []

    def emit(row: dict, payload: bytes, meta: dict, profile: dict) -> None:
        rel = sample_rel(row)
        target = tmp_dir / Path(rel).relative_to(f"samples/{DATASET_ID}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        rows_out.append(index_row(row, meta, profile))

    try:
        summary = scan(args, "name", assemble_concat, "array", emit)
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
    shown = dict(summary)
    shown["dropped_files"] = f"{len(summary['dropped_files'])} files (see ingest_stats.json)"
    print(json.dumps(shown, indent=2, sort_keys=True))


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
            fail("index has fewer rows than the kept files")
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
    # index), offset-placed chunk assembly and a struct-based value reader.
    summary = scan(args, "creation_order", assemble_place, "struct", compare)
    if position != len(indexed):
        fail("index has extra rows")
    on_disk = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk - seen)} stale and {len(seen - on_disk)} missing files")
    if json.loads(stats.read_text(encoding="utf-8")) != summary:
        fail("ingest stats differ from fresh scan")
    if summary["median_values_per_sample"] < 1000 or summary["value_count"] < 10_000:
        fail("primary floors not met")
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
        f"bytes={summary['total_size_bytes']} median_values={summary['median_values_per_sample']} "
        f"dropped={len(summary['dropped_files'])} aggregate_sha256={summary['aggregate_sha256']}"
    )


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic download check: every file decodes to a valid event_energy
    vector with the pinned packing attributes."""
    rows = load_inventory()
    total = kept = 0
    for number, row in enumerate(rows, 1):
        path = source_path(args.downloads, row)
        raw = path.read_bytes() if path.is_file() else b""
        problem = check_source_bytes(raw, row)
        if problem:
            fail(f"{path.name}: {problem}")
        try:
            payload, _meta = decode_energy(raw, row, "name", assemble_concat)
        except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError) as error:
            fail(f"{path.name}: semantically invalid: {error}")
        verdict = keep_policy(codes_profile(payload, "array"))
        if verdict not in (None, "drop"):
            fail(f"{path.name}: {verdict}")
        kept += verdict is None
        total += len(raw)
        if number % 500 == 0:
            print(f"checked={number}/{len(rows)}", flush=True)
    print(f"download_check=ok files={len(rows)} kept={kept} bytes={total}")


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
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
