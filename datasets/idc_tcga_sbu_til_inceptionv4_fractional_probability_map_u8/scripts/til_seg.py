#!/usr/bin/env python3
"""Pure-stdlib DICOM walker and pixel extractor for the pinned TCGA-SBU-TIL-Maps
Inception-V4 2022 FRACTIONAL (probability) Segmentation objects on IDC.

Subcommands:
  selftest  exercise the walker and the regime checks on synthetic DICOM streams
  validate-all  check every downloaded object against its pinned row (download.sh)
  build     emit one raw uint8 probability map (row-major) per pinned object
  verify    independently re-derive every sample, index row and statistic
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import sys

DATASET_ID = "idc_tcga_sbu_til_inceptionv4_fractional_probability_map_u8"
SERIES_ID = "til_probability_map_u8"
TRANSFER_SYNTAX = "1.2.840.10008.1.2.1"
SEG_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.66.4"
ALGORITHM_NAME = "Stony Brook TIL Segmentation Inception-V4 2022"
PIXEL_SPACING_MM = 0.05
EXPECTED_OBJECTS = 1936
# Build/verify fill rule: a map is degenerate (fatal) when it holds fewer than
# MIN_DISTINCT distinct codes. Zero background is natural and never removed.
MIN_DISTINCT = 3
PIN_COLUMNS = [
    "ordinal",
    "rank_in_population",
    "collection_id",
    "patient_id",
    "series_instance_uid",
    "crdc_series_uuid",
    "s3_key",
    "file_size",
    "md5",
    "series_size_mb",
]

ITEM = (0xFFFE, 0xE000)
ITEM_DELIMITER = (0xFFFE, 0xE00D)
SEQUENCE_DELIMITER = (0xFFFE, 0xE0DD)
PIXEL_DATA = (0x7FE0, 0x0010)
UNDEFINED = 0xFFFFFFFF
LONG_VR = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UR", b"UT", b"UN", b"UV"}
MAX_DEPTH = 16

SHARED_FG = (0x5200, 0x9229)
PER_FRAME_FG = (0x5200, 0x9230)
PIXEL_MEASURES = (0x0028, 0x9110)
PIXEL_SPACING = (0x0028, 0x0030)
SEGMENT_SEQUENCE = (0x0062, 0x0002)
SEGMENT_ALGORITHM_NAME = (0x0062, 0x0009)
SEGMENT_LABEL = (0x0062, 0x0005)


class DicomError(ValueError):
    pass


# --------------------------------------------------------------------------
# Walker (explicit VR little endian). Records every element with its path:
# path = tuple of (sequence_tag, item_index) pairs; () for the top level.
# --------------------------------------------------------------------------

def _element_header(data: bytes, offset: int):
    if offset + 8 > len(data):
        raise DicomError(f"truncated element header at {offset}")
    group, element = struct.unpack_from("<HH", data, offset)
    vr = data[offset + 4:offset + 6]
    if len(vr) != 2 or not all(65 <= byte <= 90 for byte in vr):
        raise DicomError(f"invalid explicit VR {vr!r} at {offset} for tag ({group:04X},{element:04X})")
    if vr in LONG_VR:
        if offset + 12 > len(data):
            raise DicomError(f"truncated long element header at {offset}")
        if data[offset + 6:offset + 8] != b"\0\0":
            raise DicomError(f"nonzero reserved bytes at {offset}")
        return (group, element), vr, struct.unpack_from("<I", data, offset + 8)[0], offset + 12
    return (group, element), vr, struct.unpack_from("<H", data, offset + 6)[0], offset + 8


def _walk_items(data: bytes, value_offset: int, length: int, path: tuple, out: list) -> int:
    """Walk a sequence value (defined or undefined length); return its end offset."""
    if len(path) > MAX_DEPTH:
        raise DicomError("sequence nesting too deep")
    seq_tag = path[-1][0]
    position = value_offset
    end = value_offset + length if length != UNDEFINED else None
    if end is not None and end > len(data):
        raise DicomError("sequence extends past available data")
    index = 0
    while True:
        if end is not None and position == end:
            break
        if end is not None and position > end:
            raise DicomError("sequence items overrun the sequence length")
        if position + 8 > len(data):
            raise DicomError("truncated sequence")
        tag = struct.unpack_from("<HH", data, position)
        item_length = struct.unpack_from("<I", data, position + 4)[0]
        if tag == SEQUENCE_DELIMITER:
            if end is not None or item_length != 0:
                raise DicomError("unexpected sequence delimiter")
            position += 8
            break
        if tag != ITEM:
            raise DicomError(f"expected item tag in sequence at {position}, got {tag}")
        position += 8
        item_path = path[:-1] + ((seq_tag, index),)
        if item_length == UNDEFINED:
            position, reason = _walk(data, position, len(data), item_path, out, False)
            if reason != "item_end":
                raise DicomError("undefined-length item without delimiter")
        else:
            item_end = position + item_length
            if item_end > len(data):
                raise DicomError("item extends past available data")
            stop, reason = _walk(data, position, item_end, item_path, out, False)
            if reason != "end" or stop != item_end:
                raise DicomError("defined-length item does not end at its boundary")
            position = item_end
        index += 1
    out.append((path[:-1], ("items", seq_tag), b"", index))
    return position


def _walk(data: bytes, offset: int, end: int, path: tuple, out: list, top: bool):
    previous = None
    while offset < end:
        if offset + 8 > len(data):
            raise DicomError(f"truncated element at {offset}")
        tag = struct.unpack_from("<HH", data, offset)
        if tag == ITEM_DELIMITER:
            if top or struct.unpack_from("<I", data, offset + 4)[0] != 0:
                raise DicomError("unexpected item delimiter")
            return offset + 8, "item_end"
        if tag in (ITEM, SEQUENCE_DELIMITER):
            raise DicomError(f"unexpected delimiter tag {tag} at {offset}")
        tag, vr, length, value_offset = _element_header(data, offset)
        if previous is not None and tag <= previous:
            raise DicomError(f"tags out of order at {offset}: {tag} after {previous}")
        previous = tag
        if tag == PIXEL_DATA:
            if not top:
                raise DicomError("Pixel Data nested inside a sequence")
            out.append(((), PIXEL_DATA, vr, (offset, length, value_offset)))
            return offset, "pixel"
        if vr == b"SQ":
            offset = _walk_items(data, value_offset, length, path + ((tag, -1),), out)
            continue
        if length == UNDEFINED:
            raise DicomError(f"undefined length on non-sequence element {tag}")
        if value_offset + length > end:
            raise DicomError(f"element {tag} extends past its container")
        out.append((path, tag, vr, data[value_offset:value_offset + length]))
        offset = value_offset + length
    if offset != end:
        raise DicomError("element overran container end")
    return offset, "end"


class Parsed:
    def __init__(self, elements: list):
        self.top: dict = {}
        self.nested: dict = {}
        self.item_counts: dict = {}
        self.pixel = None
        for path, tag, vr, value in elements:
            if tag == PIXEL_DATA:
                self.pixel = (vr, *value)
            elif isinstance(tag[0], str):
                key = tuple(t for t, _ in path) + (tag[1],)
                self.item_counts.setdefault(key, []).append(value)
            elif path == ():
                self.top[tag] = (vr, value)
            else:
                key = tuple(t for t, _ in path) + (tag,)
                self.nested.setdefault(key, []).append((vr, value))


def parse(data: bytes) -> Parsed:
    """Walk a DICOM Part 10 stream (or a prefix that contains the Pixel Data
    element header) and stop at the top-level (7FE0,0010)."""
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomError("DICOM preamble missing")
    out: list = []
    _, reason = _walk(data, 132, len(data), (), out, True)
    if reason != "pixel":
        raise DicomError("top-level Pixel Data element not found")
    return Parsed(out)


def _text(raw: bytes) -> str:
    if not all(byte in (0, 9, 10, 13, 27) or 32 <= byte <= 126 for byte in raw):
        raise DicomError("non-ASCII text value")
    return raw.decode("ascii").rstrip("\0 ").lstrip(" ")


def text(p: Parsed, tag) -> str | None:
    return None if tag not in p.top else _text(p.top[tag][1])


def uint(p: Parsed, tag, vr_expected: bytes) -> int | None:
    if tag not in p.top:
        return None
    vr, raw = p.top[tag]
    fmt = {b"US": "<H", b"UL": "<I"}[vr_expected]
    if vr != vr_expected or len(raw) != struct.calcsize(fmt):
        raise DicomError(f"tag {tag} is not a single {vr_expected.decode()} value")
    return struct.unpack(fmt, raw)[0]


def validate_header(p: Parsed, file_size: int | None, series_uid: str | None) -> dict:
    """Assert the single FRACTIONAL/PROBABILITY regime; return facts."""
    def require(tag, expected):
        actual = text(p, tag)
        if actual != expected:
            raise DicomError(f"tag ({tag[0]:04X},{tag[1]:04X}) = {actual!r}, expected {expected!r}")

    require((0x0002, 0x0010), TRANSFER_SYNTAX)
    require((0x0008, 0x0016), SEG_SOP_CLASS)
    require((0x0008, 0x0060), "SEG")
    require((0x0062, 0x0001), "FRACTIONAL")
    require((0x0062, 0x0010), "PROBABILITY")
    require((0x0028, 0x0004), "MONOCHROME2")
    require((0x0028, 0x0008), "1")
    if series_uid is not None:
        require((0x0020, 0x000E), series_uid)
    for tag, expected in (((0x0028, 0x0002), 1), ((0x0028, 0x0100), 8), ((0x0028, 0x0101), 8),
                          ((0x0028, 0x0102), 7), ((0x0028, 0x0103), 0), ((0x0062, 0x000E), 255)):
        actual = uint(p, tag, b"US")
        if actual != expected:
            raise DicomError(f"tag ({tag[0]:04X},{tag[1]:04X}) = {actual!r}, expected {expected}")
    rows = uint(p, (0x0028, 0x0010), b"US")
    cols = uint(p, (0x0028, 0x0011), b"US")
    if not rows or not cols:
        raise DicomError("missing Rows/Columns")
    total_cols = uint(p, (0x0048, 0x0006), b"UL")
    total_rows = uint(p, (0x0048, 0x0007), b"UL")
    if (total_rows, total_cols) != (rows, cols):
        raise DicomError(f"TotalPixelMatrix {total_rows}x{total_cols} != frame {rows}x{cols}")
    # exactly one segment, produced by the pinned algorithm
    if p.item_counts.get((SEGMENT_SEQUENCE,)) != [1]:
        raise DicomError(f"SegmentSequence item counts {p.item_counts.get((SEGMENT_SEQUENCE,))}, expected one item")
    algo = p.nested.get((SEGMENT_SEQUENCE, SEGMENT_ALGORITHM_NAME))
    if not algo or len(algo) != 1 or _text(algo[0][1]) != ALGORITHM_NAME:
        raise DicomError(f"SegmentAlgorithmName {algo!r} != {ALGORITHM_NAME!r}")
    label = p.nested.get((SEGMENT_SEQUENCE, SEGMENT_LABEL))
    if not label or len(label) != 1 or _text(label[0][1]) != "TILs Present":
        raise DicomError(f"SegmentLabel {label!r} != 'TILs Present'")
    # pixel spacing 0.05 mm in the shared functional groups, nowhere else different
    spacing = p.nested.get((SHARED_FG, PIXEL_MEASURES, PIXEL_SPACING))
    if not spacing or len(spacing) != 1:
        raise DicomError("shared PixelMeasures PixelSpacing missing")
    values = [float(v) for v in _text(spacing[0][1]).split("\\")]
    if len(values) != 2 or any(abs(v - PIXEL_SPACING_MM) > 1e-9 for v in values):
        raise DicomError(f"PixelSpacing {values} != 0.05\\0.05")
    for key, entries in p.nested.items():
        if key[-1] == PIXEL_SPACING:
            for _, raw in entries:
                if [float(v) for v in _text(raw).split("\\")] != values:
                    raise DicomError("conflicting PixelSpacing in functional groups")
    if p.pixel is None:
        raise DicomError("no Pixel Data")
    vr, _elem_offset, length, value_offset = p.pixel
    if vr not in (b"OB", b"OW"):
        raise DicomError(f"Pixel Data VR {vr!r}")
    count = rows * cols
    if length != count + (count & 1):
        raise DicomError(f"Pixel Data length {length} != Rows*Columns {count} (+even pad)")
    if file_size is not None and value_offset + length != file_size:
        raise DicomError("Pixel Data does not end the object")
    return {"rows": rows, "cols": cols, "value_count": count, "pixel_offset": value_offset,
            "pixel_length": length}


def extract(data: bytes, series_uid: str | None) -> tuple[dict, bytes]:
    p = parse(data)
    facts = validate_header(p, len(data), series_uid)
    start = facts["pixel_offset"]
    pixels = data[start:start + facts["value_count"]]
    # Odd Rows*Columns: the single even-length pad byte (observed as 0x00 or
    # ASCII '0' in the IDC conversions) is not a pixel and is dropped.
    return facts, pixels


# --------------------------------------------------------------------------
# Pins
# --------------------------------------------------------------------------

def read_pins(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != PIN_COLUMNS:
        raise DicomError("sources.tsv columns changed")
    if len(rows) != EXPECTED_OBJECTS:
        raise DicomError(f"expected {EXPECTED_OBJECTS} pinned objects, found {len(rows)}")
    if [int(r["ordinal"]) for r in rows] != list(range(1, EXPECTED_OBJECTS + 1)):
        raise DicomError("pinned ordinals are not 1..N")
    for key in ("series_instance_uid", "crdc_series_uuid", "s3_key"):
        if len({r[key] for r in rows}) != len(rows):
            raise DicomError(f"pinned {key} values are not unique")
    for r in rows:
        if not r["s3_key"].startswith(r["crdc_series_uuid"] + "/") or not r["s3_key"].endswith(".dcm"):
            raise DicomError(f"pinned key outside its series prefix: {r['s3_key']}")
    return rows


def local_name(pin: dict) -> str:
    return f"{int(pin['ordinal']):04d}_{pin['crdc_series_uuid']}.dcm"


def sample_name(pin: dict) -> str:
    return f"{int(pin['ordinal']):04d}_{pin['collection_id']}_{pin['crdc_series_uuid']}.u8"


def map_stats(pixels: bytes) -> dict:
    hist = [0] * 256
    counts = {}
    for value in set(pixels):
        counts[value] = pixels.count(bytes([value]))
    for value, n in counts.items():
        hist[value] = n
    total = len(pixels)
    top_value = max(range(256), key=lambda v: hist[v])
    return {"distinct": sum(1 for n in hist if n), "zero_fraction": hist[0] / total,
            "top_value": top_value, "top_share": hist[top_value] / total,
            "min": min(counts), "max": max(counts), "hist": hist}


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_validate_all(args) -> int:
    """download.sh: exact object set, size, MD5 (= pinned S3 ETag), full regime."""
    pins = read_pins(Path(args.pins))
    download_dir = Path(args.download_dir)
    objects = download_dir / "objects"
    expected = {local_name(pin): pin for pin in pins}
    present = {p.name for p in objects.iterdir() if p.suffix == ".dcm"}
    if present != set(expected):
        raise DicomError(f"object set differs: extra={sorted(present - set(expected))[:5]} "
                         f"missing={sorted(set(expected) - present)[:5]}")
    records = []
    for name in sorted(expected):
        pin = expected[name]
        data = (objects / name).read_bytes()
        if len(data) != int(pin["file_size"]):
            raise DicomError(f"{name}: size {len(data)} != pinned {pin['file_size']}")
        md5 = hashlib.md5(data).hexdigest()
        if md5 != pin["md5"]:
            raise DicomError(f"{name}: MD5 differs from pinned S3 ETag")
        try:
            facts, _ = extract(data, pin["series_instance_uid"])
        except DicomError as exc:
            raise DicomError(f"{name}: {exc}") from None
        records.append({"file": name, "bytes": len(data), "md5": md5, "s3_key": pin["s3_key"],
                        "sha256": hashlib.sha256(data).hexdigest(), "rows": facts["rows"], "cols": facts["cols"]})
    inventory = {"dataset_id": DATASET_ID, "files": len(records), "total_bytes": sum(r["bytes"] for r in records),
                 "records": records}
    (download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=1, sort_keys=True) + "\n",
                                                          encoding="utf-8")
    print(f"validate_all=ok files={inventory['files']} total_bytes={inventory['total_bytes']}")
    return 0


def cmd_build(args) -> int:
    pins = read_pins(Path(args.pins))
    download_dir = Path(args.download_dir)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root)
    samples_dir.mkdir(parents=True, exist_ok=True)
    expected = {sample_name(pin) for pin in pins}
    for stale in samples_dir.iterdir():
        if stale.name not in expected:
            stale.unlink()
    index_rows = []
    total_hist = [0] * 256
    digests = {}
    stats_rows = []
    for pin in pins:
        data = (download_dir / "objects" / local_name(pin)).read_bytes()
        if len(data) != int(pin["file_size"]) or hashlib.md5(data).hexdigest() != pin["md5"]:
            raise DicomError(f"{local_name(pin)} differs from its pin")
        facts, pixels = extract(data, pin["series_instance_uid"])
        st = map_stats(pixels)
        if st["distinct"] < MIN_DISTINCT:
            raise DicomError(f"{local_name(pin)}: degenerate map ({st['distinct']} distinct codes)")
        digest = hashlib.sha256(pixels).hexdigest()
        if digest in digests:
            raise DicomError(f"{local_name(pin)} duplicates {digests[digest]}")
        digests[digest] = local_name(pin)
        out = samples_dir / sample_name(pin)
        out.write_bytes(pixels)
        for v in range(256):
            total_hist[v] += st["hist"][v]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pixels),
            "value_count": len(pixels),
            "rows": facts["rows"],
            "cols": facts["cols"],
            "sample_shape": [facts["rows"], facts["cols"]],
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "top_value": st["top_value"],
            "top_value_share": round(st["top_share"], 6),
            "sha256": digest,
            "collection_id": pin["collection_id"],
            "patient_id": pin["patient_id"],
            "series_instance_uid": pin["series_instance_uid"],
            "crdc_series_uuid": pin["crdc_series_uuid"],
            "source_s3_key": pin["s3_key"],
        })
        stats_rows.append((st["zero_fraction"], st["top_share"], len(pixels)))
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    total = sum(sizes)
    n = len(sizes)
    zero_fracs = sorted(z for z, _, _ in stats_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": n,
        "total_values": total,
        "median_values": sizes[n // 2] if n % 2 else (sizes[n // 2 - 1] + sizes[n // 2]) // 2,
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "pooled_zero_fraction": total_hist[0] / total,
        "pooled_255_fraction": total_hist[255] / total,
        "median_map_zero_fraction": zero_fracs[n // 2],
        "maps_with_top_value_share_ge_0_80": sum(1 for _, t, _ in stats_rows if t >= 0.80),
        "collections": len({r["collection_id"] for r in index_rows}),
        "patients": len({r["patient_id"] for r in index_rows}),
        "pooled_histogram": total_hist,
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    brief = {k: v for k, v in summary.items() if k != "pooled_histogram"}
    print(json.dumps(brief, indent=1))
    return 0


def cmd_verify(args) -> int:
    pins = read_pins(Path(args.pins))
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    samples_dir = Path(args.samples_dir)
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        raise DicomError(f"index has {len(rows)} rows, expected {len(pins)}")
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if on_disk != sorted(sample_name(pin) for pin in pins):
        raise DicomError("sample file set differs from the pinned set")
    seen = set()
    total_bytes = 0
    for pin, row in zip(pins, rows):
        path = samples_dir / sample_name(pin)
        if row["sample_path"] != str(path.relative_to(data_root)):
            raise DicomError(f"index order/path mismatch at ordinal {pin['ordinal']}")
        for key, value in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                           ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if row[key] != value:
                raise DicomError(f"{path.name}: index {key}={row[key]!r}")
        sample = path.read_bytes()
        # independent re-derivation: locate Pixel Data from the raw object again
        raw = (download_dir / "objects" / local_name(pin)).read_bytes()
        if hashlib.md5(raw).hexdigest() != pin["md5"]:
            raise DicomError(f"{local_name(pin)} MD5 changed")
        p = parse(raw)
        facts = validate_header(p, len(raw), pin["series_instance_uid"])
        expect = raw[facts["pixel_offset"]:facts["pixel_offset"] + facts["value_count"]]
        if sample != expect:
            raise DicomError(f"{path.name}: bytes differ from the source Pixel Data")
        if len(sample) != row["sample_size_bytes"] or len(sample) != row["value_count"] \
                or row["rows"] * row["cols"] != len(sample) or (row["rows"], row["cols"]) != (facts["rows"], facts["cols"]):
            raise DicomError(f"{path.name}: size/shape fields inconsistent")
        st = map_stats(sample)
        if st["distinct"] < MIN_DISTINCT:
            raise DicomError(f"{path.name}: degenerate map")
        if (st["min"], st["max"], st["distinct"]) != (row["min"], row["max"], row["distinct_values"]):
            raise DicomError(f"{path.name}: min/max/distinct mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sha256"] or digest in seen:
            raise DicomError(f"{path.name}: digest mismatch or duplicate")
        seen.add(digest)
        total_bytes += len(sample)
    print(json.dumps({"verify": "ok", "samples": len(rows), "total_bytes": total_bytes}))
    return 0


# --------------------------------------------------------------------------
# Self-test on synthetic streams
# --------------------------------------------------------------------------

def _el(group: int, element: int, vr: bytes, value: bytes, undefined: bool = False) -> bytes:
    if vr in LONG_VR:
        length = UNDEFINED if undefined else len(value)
        return struct.pack("<HH", group, element) + vr + b"\0\0" + struct.pack("<I", length) + value
    return struct.pack("<HH", group, element) + vr + struct.pack("<H", len(value)) + value


def _pad(s: str, uid: bool = False) -> bytes:
    raw = s.encode()
    return raw + (b"\0" if uid else b" ") if len(raw) % 2 else raw


def _item(content: bytes, undefined: bool) -> bytes:
    if undefined:
        return struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + content + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
    return struct.pack("<HHI", 0xFFFE, 0xE000, len(content)) + content


def _seq(group: int, element: int, items: list[bytes], undefined: bool) -> bytes:
    body = b"".join(items)
    if undefined:
        return _el(group, element, b"SQ", body + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0), undefined=True)
    return _el(group, element, b"SQ", body)


def synthetic(rows: int, cols: int, undefined: bool, *, spacing="0.05\\0.05", seg_type="FRACTIONAL",
              frames="1", bits=8, max_frac=255, ts=TRANSFER_SYNTAX, segments=1, nested_pixel=False,
              pixel_len_delta=0, algo=ALGORITHM_NAME) -> tuple[bytes, bytes]:
    count = rows * cols
    pixels = bytes((i * 37 + i // cols) % 256 for i in range(count))
    meta_body = _el(0x0002, 0x0010, b"UI", _pad(ts, True))
    meta = _el(0x0002, 0x0000, b"UL", struct.pack("<I", len(meta_body))) + meta_body
    us = lambda v: struct.pack("<H", v)
    seg_item = (_el(0x0062, 0x0004, b"US", us(1)) + _el(0x0062, 0x0005, b"LO", _pad("TILs Present"))
                + _el(0x0062, 0x0008, b"CS", _pad("AUTOMATIC")) + _el(0x0062, 0x0009, b"LO", _pad(algo))
                + _seq(0x0062, 0x000F, [_item(_el(0x0008, 0x0100, b"SH", _pad("C1")), undefined)], undefined))
    pm_item = _el(0x0018, 0x0050, b"DS", _pad("1")) + _el(0x0028, 0x0030, b"DS", _pad(spacing))
    shared = _item(_seq(0x0028, 0x9110, [_item(pm_item, undefined)], undefined), undefined)
    body = b"".join([
        _el(0x0008, 0x0016, b"UI", _pad(SEG_SOP_CLASS, True)),
        _el(0x0008, 0x0060, b"CS", _pad("SEG")),
        _el(0x0020, 0x000E, b"UI", _pad("1.2.3.4", True)),
        _el(0x0028, 0x0002, b"US", us(1)),
        _el(0x0028, 0x0004, b"CS", _pad("MONOCHROME2")),
        _el(0x0028, 0x0008, b"IS", _pad(frames)),
        _el(0x0028, 0x0010, b"US", us(rows)),
        _el(0x0028, 0x0011, b"US", us(cols)),
        _el(0x0028, 0x0100, b"US", us(bits)),
        _el(0x0028, 0x0101, b"US", us(bits)),
        _el(0x0028, 0x0102, b"US", us(bits - 1)),
        _el(0x0028, 0x0103, b"US", us(0)),
        _el(0x0048, 0x0006, b"UL", struct.pack("<I", cols)),
        _el(0x0048, 0x0007, b"UL", struct.pack("<I", rows)),
        _el(0x0062, 0x0001, b"CS", _pad(seg_type)),
        _seq(0x0062, 0x0002, [_item(seg_item, undefined) for _ in range(segments)], undefined),
        _el(0x0062, 0x000E, b"US", us(max_frac)),
        _el(0x0062, 0x0010, b"CS", _pad("PROBABILITY")),
        _seq(0x5200, 0x9229, [shared], undefined),
    ])
    if nested_pixel:
        body += _seq(0x5200, 0x9230, [_item(_el(0x7FE0, 0x0010, b"OB", b"\x01\x02"), undefined)], undefined)
    value = pixels + (b"\0" if count & 1 else b"")
    if pixel_len_delta:
        value = value + b"\0" * pixel_len_delta
    pixel_el = _el(0x7FE0, 0x0010, b"OB", value)
    return b"\0" * 128 + b"DICM" + meta + body + pixel_el, pixels


def cmd_selftest(_args) -> int:
    checks = 0
    for undefined in (False, True):
        for rows, cols in ((7, 9), (6, 8), (31, 64)):
            data, pixels = synthetic(rows, cols, undefined)
            facts, got = extract(data, "1.2.3.4")
            assert got == pixels and (facts["rows"], facts["cols"]) == (rows, cols), (rows, cols, undefined)
            checks += 1
        bad_cases = {
            "binary": dict(seg_type="BINARY"),
            "frames": dict(frames="2"),
            "bits": dict(bits=16),
            "maxfrac": dict(max_frac=100),
            "ts": dict(ts="1.2.840.10008.1.2.5"),
            "spacing": dict(spacing="0.1\\0.1"),
            "segments": dict(segments=2),
            "algo": dict(algo="Stony Brook TIL Segmentation CNN 2018"),
            "nested_pixel": dict(nested_pixel=True),
            "pixel_len": dict(pixel_len_delta=2),
        }
        for label, kwargs in bad_cases.items():
            data, _ = synthetic(7, 9, undefined, **kwargs)
            try:
                extract(data, "1.2.3.4")
            except DicomError:
                checks += 1
                continue
            raise AssertionError(f"selftest: {label} (undefined={undefined}) was not rejected")
        data, _ = synthetic(7, 9, undefined)
        for bad in (data[:-1], data[:200]):
            try:
                extract(bad, "1.2.3.4")
            except (DicomError, IndexError):
                checks += 1
                continue
            raise AssertionError("selftest: truncated stream was not rejected")
        try:
            extract(data, "9.9.9")
        except DicomError:
            checks += 1
        else:
            raise AssertionError("selftest: series UID mismatch not rejected")
    st = map_stats(bytes([0, 0, 0, 255, 7]))
    assert st["distinct"] == 3 and st["zero_fraction"] == 0.6 and st["top_value"] == 0 and st["max"] == 255
    print(f"selftest ok checks={checks + 1}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("validate-all")
    p.add_argument("--pins", required=True)
    p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--pins", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
    args = parser.parse_args()
    try:
        return {"selftest": cmd_selftest, "validate-all": cmd_validate_all, "build": cmd_build, "verify": cmd_verify}[args.command](args)
    except DicomError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
