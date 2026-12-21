#!/usr/bin/env python3
"""Pure-stdlib DICOM walker and pixel extractor for the pinned ECOG-ACRIN
EA1141 GE Senographe Pristina 3D_PROJ (raw DBT projection) objects.

Subcommands:
  selftest  exercise the walker and schema checks on synthetic DICOM streams
  validate  check one downloaded DICOM file against its pinned row (download.sh)
  build     emit one raw little-endian uint16 Pixel Data plane per pinned projection
  verify    independently re-derive every sample, index row and statistic
"""
from __future__ import annotations

import argparse
from array import array
import csv
import hashlib
import json
from pathlib import Path
import struct
import sys

DATASET_ID = "idc_ea1141_ge_pristina_dbt_raw_projection_u16"
SERIES_ID = "pristina_dbt_projection_u16"
TRANSFER_SYNTAX = "1.2.840.10008.1.2.1"
MG_FOR_PROCESSING_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.1.2.1"
IMAGE_TYPE = "ORIGINAL\\PRIMARY\\TOMO_PROJ\\PROJECTION"
ROWS = 2850
COLUMNS = 2394
VALUES_PER_IMAGE = ROWS * COLUMNS
PIXEL_BYTES = VALUES_PER_IMAGE * 2
BITS_STORED = 14
MAX_STORED_VALUE = (1 << BITS_STORED) - 1
# Build-time fill rule: any projection whose share of pixels at the 14-bit
# ceiling (16383, used both for the shuttered/collimated area and for
# saturated direct exposure) reaches this fraction is fatal for the recipe.
MAX_CEILING_SHARE = 0.80
EXPECTED_PROJECTIONS = 56
PIN_COLUMNS = [
    "ordinal",
    "round",
    "pick",
    "patient_id",
    "study_instance_uid",
    "series_instance_uid",
    "sop_instance_uid",
    "crdc_series_uuid",
    "s3_key",
    "file_size",
    "md5",
    "header_bytes",
    "header_sha256",
    "instance_number",
    "detector_secondary_angle",
    "image_laterality",
    "view_position",
    "exposed_fraction",
    "sampled_ceiling_share",
    "software_versions",
]

ITEM = (0xFFFE, 0xE000)
ITEM_DELIMITER = (0xFFFE, 0xE00D)
SEQUENCE_DELIMITER = (0xFFFE, 0xE0DD)
PIXEL_DATA = (0x7FE0, 0x0010)
UNDEFINED = 0xFFFFFFFF
LONG_VR = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UR", b"UT", b"UN", b"UV"}
MAX_DEPTH = 16


class DicomError(ValueError):
    pass


# --------------------------------------------------------------------------
# Header walker (explicit VR little endian)
# --------------------------------------------------------------------------

def _element_header(data: bytes, offset: int) -> tuple[tuple[int, int], bytes, int, int]:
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


def _walk_items(data: bytes, value_offset: int, length: int, depth: int) -> int:
    """Skip a sequence value (defined or undefined length); return its end offset."""
    if depth > MAX_DEPTH:
        raise DicomError("sequence nesting too deep")
    position = value_offset
    end = value_offset + length if length != UNDEFINED else None
    if end is not None and end > len(data):
        raise DicomError("sequence extends past available data")
    while True:
        if end is not None and position == end:
            return position
        if end is not None and position > end:
            raise DicomError("sequence items overrun the sequence length")
        if position + 8 > len(data):
            raise DicomError("truncated sequence")
        tag = struct.unpack_from("<HH", data, position)
        item_length = struct.unpack_from("<I", data, position + 4)[0]
        if tag == SEQUENCE_DELIMITER:
            if end is not None or item_length != 0:
                raise DicomError("unexpected sequence delimiter")
            return position + 8
        if tag != ITEM:
            raise DicomError(f"expected item tag in sequence at {position}, got {tag}")
        position += 8
        if item_length == UNDEFINED:
            position, reason = _walk(data, position, len(data), depth, None)
            if reason != "item_end":
                raise DicomError("undefined-length item without delimiter")
        else:
            item_end = position + item_length
            if item_end > len(data):
                raise DicomError("item extends past available data")
            stop, reason = _walk(data, position, item_end, depth, None)
            if reason != "end" or stop != item_end:
                raise DicomError("defined-length item does not end at its boundary")
            position = item_end


def _walk(data: bytes, offset: int, end: int, depth: int, top: dict | None) -> tuple[int, str]:
    previous = None
    while offset < end:
        if offset + 8 > len(data):
            raise DicomError(f"truncated element at {offset}")
        tag = struct.unpack_from("<HH", data, offset)
        if tag == ITEM_DELIMITER:
            if top is not None or struct.unpack_from("<I", data, offset + 4)[0] != 0:
                raise DicomError("unexpected item delimiter")
            return offset + 8, "item_end"
        if tag in (ITEM, SEQUENCE_DELIMITER):
            raise DicomError(f"unexpected delimiter tag {tag} at {offset}")
        tag, vr, length, value_offset = _element_header(data, offset)
        if previous is not None and tag <= previous:
            raise DicomError(f"tags out of order at {offset}: {tag} after {previous}")
        previous = tag
        if top is not None and tag == PIXEL_DATA:
            top["__pixel__"] = (offset, vr, length, value_offset)
            return offset, "pixel"
        if vr == b"SQ":
            offset = _walk_items(data, value_offset, length, depth + 1)
            continue
        if length == UNDEFINED:
            raise DicomError(f"undefined length on non-sequence element {tag}")
        if value_offset + length > end:
            raise DicomError(f"element {tag} extends past its container")
        if top is not None:
            top[tag] = (vr, data[value_offset:value_offset + length])
        offset = value_offset + length
    if offset != end:
        raise DicomError("element overran container end")
    return offset, "end"


def parse_header(data: bytes) -> dict:
    """Walk the top-level dataset of a DICOM Part 10 stream up to Pixel Data.

    `data` may be a prefix of the file as long as it contains the Pixel Data
    element header. Sequences of defined or undefined length are skipped.
    """
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomError("DICOM preamble missing")
    top: dict = {}
    _, reason = _walk(data, 132, len(data), 0, top)
    if reason != "pixel":
        raise DicomError("Pixel Data element not found")
    return top


def text(top: dict, tag: tuple[int, int]) -> str | None:
    if tag not in top:
        return None
    raw = top[tag][1]
    if not all(byte in (0, 9, 10, 13, 27) or 32 <= byte <= 126 for byte in raw):
        raise DicomError(f"non-ASCII text value for {tag}")
    return raw.decode("ascii").rstrip("\0 ").lstrip(" ")


def us(top: dict, tag: tuple[int, int]) -> int | None:
    if tag not in top:
        return None
    vr, raw = top[tag]
    if vr != b"US" or len(raw) != 2:
        raise DicomError(f"tag {tag} is not a single US value")
    return struct.unpack("<H", raw)[0]


def ds(top: dict, tag: tuple[int, int]) -> float | None:
    value = text(top, tag)
    return None if value in (None, "") else float(value)


def exposed_fraction(top: dict) -> float:
    """Fraction of the matrix inside the declared collimator/shutter.

    GE writes (0018,1600) ShutterShape = POLYGONAL with (0018,1620)
    VerticesOfThePolygonalShutter as 1-based (row, column) pairs. Only an
    axis-aligned rectangle is interpreted; anything else returns 1.0
    (unknown, treated as fully exposed for the selection heuristic).
    """
    shape = text(top, (0x0018, 0x1600)) or ""
    vertices = text(top, (0x0018, 0x1620))
    if "POLYGONAL" not in shape.split("\\") or not vertices:
        return 1.0
    numbers = [int(value) for value in vertices.split("\\")]
    if len(numbers) % 2:
        raise DicomError("odd polygonal shutter vertex count")
    points = list(zip(numbers[0::2], numbers[1::2]))
    rows_set = {row for row, _ in points}
    cols_set = {col for _, col in points}
    if len(points) != 4 or len(rows_set) != 2 or len(cols_set) != 2:
        return 1.0
    row_lo, row_hi = max(1, min(rows_set)), min(ROWS, max(rows_set))
    col_lo, col_hi = max(1, min(cols_set)), min(COLUMNS, max(cols_set))
    if row_hi < row_lo or col_hi < col_lo:
        return 0.0
    return (row_hi - row_lo + 1) * (col_hi - col_lo + 1) / VALUES_PER_IMAGE


# --------------------------------------------------------------------------
# Regime validation
# --------------------------------------------------------------------------

def read_pins(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != PIN_COLUMNS:
        raise DicomError("pinned_projections.tsv columns changed")
    if len(rows) != EXPECTED_PROJECTIONS:
        raise DicomError(f"expected {EXPECTED_PROJECTIONS} pinned projections, found {len(rows)}")
    if [int(row["ordinal"]) for row in rows] != list(range(1, EXPECTED_PROJECTIONS + 1)):
        raise DicomError("pinned ordinals are not 1..N")
    for key in ("series_instance_uid", "sop_instance_uid", "s3_key"):
        if len({row[key] for row in rows}) != len(rows):
            raise DicomError(f"pinned {key} values are not unique")
    return rows


def validate_header(top: dict, pin: dict[str, str] | None, file_size: int | None) -> dict:
    """Assert the single acquisition regime; return the facts used downstream.

    `file_size` may be None when only a header prefix is available (discovery).
    """
    def require(tag: tuple[int, int], expected: str) -> None:
        actual = text(top, tag)
        if actual != expected:
            raise DicomError(f"tag ({tag[0]:04X},{tag[1]:04X}) = {actual!r}, expected {expected!r}")

    require((0x0002, 0x0010), TRANSFER_SYNTAX)
    require((0x0002, 0x0002), MG_FOR_PROCESSING_SOP_CLASS)
    require((0x0008, 0x0016), MG_FOR_PROCESSING_SOP_CLASS)
    require((0x0008, 0x0008), IMAGE_TYPE)
    require((0x0008, 0x0060), "MG")
    require((0x0008, 0x0068), "FOR PROCESSING")
    require((0x0008, 0x0070), "GE HEALTHCARE")
    require((0x0008, 0x103E), "3D_PROJ")
    require((0x0008, 0x1090), "Senographe Pristina")
    require((0x0013, 0x1010), "EA1141")
    require((0x0018, 0x7004), "SCINTILLATOR")
    require((0x0028, 0x0004), "MONOCHROME1")
    require((0x0028, 0x1040), "LIN")
    burned = text(top, (0x0028, 0x0301))
    if burned not in (None, "NO"):
        raise DicomError(f"BurnedInAnnotation {burned!r}")
    lossy = text(top, (0x0028, 0x2110))
    if lossy not in (None, "00"):
        raise DicomError(f"LossyImageCompression {lossy!r}")
    frames = text(top, (0x0028, 0x0008))
    if frames not in (None, "1"):
        raise DicomError(f"NumberOfFrames {frames!r}")
    schema = tuple(us(top, (0x0028, element)) for element in (0x0002, 0x0010, 0x0011, 0x0100, 0x0101, 0x0102, 0x0103))
    if schema != (1, ROWS, COLUMNS, 16, BITS_STORED, BITS_STORED - 1, 0):
        raise DicomError(f"pixel schema changed: {schema}")
    if ds(top, (0x0028, 0x1052)) not in (None, 0.0) or ds(top, (0x0028, 0x1053)) not in (None, 1.0):
        raise DicomError("rescale is not identity (intercept 0, slope 1)")
    sop = text(top, (0x0008, 0x0018))
    if text(top, (0x0002, 0x0003)) != sop:
        raise DicomError("MediaStorageSOPInstanceUID differs from SOPInstanceUID")
    _, vr, length, value_offset = top["__pixel__"]
    if vr != b"OW" or length != PIXEL_BYTES:
        raise DicomError(f"Pixel Data is not native OW of {PIXEL_BYTES} bytes: {vr!r} {length}")
    if file_size is not None and value_offset + length != file_size:
        raise DicomError("Pixel Data is not the final element of the file")
    instance_number = text(top, (0x0020, 0x0013))
    angle = ds(top, (0x0018, 0x1531))
    if not instance_number or angle is None:
        raise DicomError("InstanceNumber or DetectorSecondaryAngle missing")
    facts = {
        "patient_id": text(top, (0x0010, 0x0020)),
        "study_instance_uid": text(top, (0x0020, 0x000D)),
        "series_instance_uid": text(top, (0x0020, 0x000E)),
        "sop_instance_uid": sop,
        "instance_number": str(int(instance_number)),
        "detector_secondary_angle": f"{angle:.4f}",
        "image_laterality": text(top, (0x0020, 0x0062)) or "",
        "view_position": text(top, (0x0018, 0x5101)) or "",
        "exposed_fraction": f"{exposed_fraction(top):.4f}",
        "software_versions": text(top, (0x0018, 0x1020)) or "",
        "pixel_value_offset": value_offset,
    }
    if pin is not None:
        for key in (
            "patient_id", "study_instance_uid", "series_instance_uid", "sop_instance_uid",
            "instance_number", "detector_secondary_angle", "image_laterality", "view_position",
            "exposed_fraction", "software_versions",
        ):
            if facts[key] != pin[key]:
                raise DicomError(f"{key} {facts[key]!r} differs from pin {pin[key]!r}")
        if value_offset != int(pin["header_bytes"]):
            raise DicomError("header length differs from pin")
        if file_size is not None and file_size != int(pin["file_size"]):
            raise DicomError("file size differs from pin")
    return facts


def validate_file(path: Path, pin: dict[str, str]) -> tuple[bytes, dict]:
    data = path.read_bytes()
    if len(data) != int(pin["file_size"]):
        raise DicomError(f"{path.name}: size {len(data)} != pinned {pin['file_size']}")
    top = parse_header(data)
    facts = validate_header(top, pin, len(data))
    if hashlib.sha256(data[:facts["pixel_value_offset"]]).hexdigest() != pin["header_sha256"]:
        raise DicomError(f"{path.name}: header SHA-256 differs from pin")
    return data, facts


# --------------------------------------------------------------------------
# Pixel statistics
# --------------------------------------------------------------------------

def pixel_stats(payload: bytes) -> dict:
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != VALUES_PER_IMAGE:
        raise DicomError("pixel count changed")
    maximum = max(values)
    minimum = min(values)
    if maximum > MAX_STORED_VALUE:
        raise DicomError(f"pixel value {maximum} exceeds the 14-bit BitsStored range")
    ceiling_count = values.count(MAX_STORED_VALUE)
    distinct = len(set(values))
    row_bytes = COLUMNS * 2
    distinct_rows = len({payload[offset:offset + row_bytes] for offset in range(0, len(payload), row_bytes)})
    if distinct < 512 or minimum == maximum or distinct_rows < ROWS // 4:
        raise DicomError("degenerate projection pixel plane")
    if ceiling_count >= MAX_CEILING_SHARE * VALUES_PER_IMAGE:
        raise DicomError(f"ceiling (16383) share {ceiling_count / VALUES_PER_IMAGE:.3f} reaches the {MAX_CEILING_SHARE} fill limit")
    below = [value for value in values if value < MAX_STORED_VALUE]
    below.sort()
    return {
        "ceiling_count": ceiling_count,
        "distinct_rows": distinct_rows,
        "distinct_values": distinct,
        "maximum": maximum,
        "minimum": minimum,
        "median_below_ceiling": below[len(below) // 2],
        "sha256": hashlib.sha256(payload).hexdigest(),
        "value_count": len(values),
        "value_sum": sum(values),
    }


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def dicom_name(pin: dict[str, str]) -> str:
    return f"{int(pin['ordinal']):02d}_{pin['sop_instance_uid']}.dcm"


def sample_name(pin: dict[str, str]) -> str:
    return f"dbt_proj_{int(pin['ordinal']):02d}.bin"


def load_inventory(download_dir: Path, pins: list[dict[str, str]]) -> dict[str, dict]:
    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    if inventory.get("dataset_id") != DATASET_ID:
        raise DicomError("download inventory identity changed")
    records = {record["file"]: record for record in inventory.get("records", [])}
    if set(records) != {dicom_name(pin) for pin in pins}:
        raise DicomError("download inventory differs from pinned projections")
    return records


def index_row(pin: dict[str, str], path: Path, data_root: Path, stats: dict, source: Path) -> dict:
    return {
        "bit_width": 16,
        "ceiling_count": stats["ceiling_count"],
        "dataset_id": DATASET_ID,
        "distinct_values": stats["distinct_values"],
        "element_size_bytes": 2,
        "endianness": "little",
        "maximum": stats["maximum"],
        "minimum": stats["minimum"],
        "natural_record_kind": "complete_dicom_dbt_projection_pixel_plane",
        "numeric_kind": "uint",
        "role": "primary",
        "sample_axes": ["image_row", "image_column"],
        "sample_format": "raw homogeneous little-endian unsigned-int16 DBT projection plane (14 bits stored)",
        "sample_geometry": "fixed_2850x2394_dbt_projection",
        "sample_path": path.relative_to(data_root).as_posix(),
        "sample_rank": 2,
        "sample_shape": [ROWS, COLUMNS],
        "sample_size_bytes": PIXEL_BYTES,
        "series_id": SERIES_ID,
        "sha256": stats["sha256"],
        "source_detector_secondary_angle": float(pin["detector_secondary_angle"]),
        "source_file": source.relative_to(data_root).as_posix(),
        "source_image_laterality": pin["image_laterality"],
        "source_instance_number": int(pin["instance_number"]),
        "source_series_instance_uid": pin["series_instance_uid"],
        "source_sop_instance_uid": pin["sop_instance_uid"],
        "source_variable": "Pixel Data (7FE0,0010)",
        "source_view_position": pin["view_position"],
        "value_count": stats["value_count"],
    }


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    temporary.replace(path)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def summarize(rows: list[dict], details: list[dict]) -> dict:
    total_values = sum(row["value_count"] for row in rows)
    return {
        "ceiling_share_max": max(row["ceiling_count"] / row["value_count"] for row in rows),
        "ceiling_share_min": min(row["ceiling_count"] / row["value_count"] for row in rows),
        "ceiling_share_overall": sum(row["ceiling_count"] for row in rows) / total_values,
        "dataset_id": DATASET_ID,
        "distinct_patients": len({detail["patient_id"] for detail in details}),
        "distinct_series": len({row["source_series_instance_uid"] for row in rows}),
        "global_maximum": max(row["maximum"] for row in rows),
        "global_minimum": min(row["minimum"] for row in rows),
        "projections": len(rows),
        "primary_bytes": sum(row["sample_size_bytes"] for row in rows),
        "primary_values": total_values,
        "records": details,
        "series_id": SERIES_ID,
        "values_per_image": VALUES_PER_IMAGE,
    }


def _detail(pin: dict[str, str], data: bytes, digest: str, offset: int, stats: dict, patient_id: str) -> dict:
    return {
        "ceiling_share": round(stats["ceiling_count"] / stats["value_count"], 6),
        "dicom_bytes": len(data),
        "dicom_sha256": digest,
        "distinct_rows": stats["distinct_rows"],
        "median_below_ceiling": stats["median_below_ceiling"],
        "ordinal": int(pin["ordinal"]),
        "patient_id": patient_id,
        "pixel_value_offset": offset,
        "value_sum": stats["value_sum"],
    }


def build(args: argparse.Namespace) -> None:
    pins = read_pins(args.pins)
    inventory = load_inventory(args.download_dir, pins)
    samples_dir: Path = args.samples_dir
    samples_dir.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*"):
        if stale.is_file():
            stale.unlink()
    rows, details, hashes = [], [], set()
    for pin in pins:
        source = args.download_dir / "images" / dicom_name(pin)
        data, facts = validate_file(source, pin)
        digest = hashlib.sha256(data).hexdigest()
        if digest != inventory[source.name]["sha256"]:
            raise DicomError(f"{source.name}: SHA-256 differs from download inventory")
        offset = facts["pixel_value_offset"]
        payload = data[offset:offset + PIXEL_BYTES]
        stats = pixel_stats(payload)
        if stats["sha256"] in hashes:
            raise DicomError("duplicate projection pixel plane")
        hashes.add(stats["sha256"])
        output = samples_dir / sample_name(pin)
        temporary = output.with_suffix(".tmp")
        temporary.write_bytes(payload)
        temporary.replace(output)
        rows.append(index_row(pin, output, args.data_root, stats, source))
        details.append(_detail(pin, data, digest, offset, stats, facts["patient_id"]))
        print(
            f"built {output.name} min={stats['minimum']} max={stats['maximum']} distinct={stats['distinct_values']} "
            f"ceiling_share={stats['ceiling_count'] / stats['value_count']:.3f} median_below={stats['median_below_ceiling']}"
        )
    write_jsonl(args.index, rows)
    summary = summarize(rows, details)
    write_json(args.stats, summary)
    print(
        f"mode=build projections={summary['projections']} patients={summary['distinct_patients']} "
        f"primary_values={summary['primary_values']} primary_bytes={summary['primary_bytes']}"
    )


def verify(args: argparse.Namespace) -> None:
    import tomllib

    pins = read_pins(args.pins)
    inventory = load_inventory(args.download_dir, pins)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [entry for entry in manifest["series"] if entry["id"] == SERIES_ID]
    if len(series) != 1:
        raise DicomError("manifest series missing")
    expected_names = {sample_name(pin) for pin in pins}
    present = {path.name for path in args.samples_dir.iterdir()} if args.samples_dir.is_dir() else set()
    if present != expected_names:
        raise DicomError(f"sample directory inventory differs: extra={sorted(present - expected_names)} missing={sorted(expected_names - present)}")
    rows, details, hashes = [], [], set()
    for pin in pins:
        source = args.download_dir / "images" / dicom_name(pin)
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != inventory[source.name]["sha256"]:
            raise DicomError(f"{source.name}: SHA-256 differs from download inventory")
        if hashlib.md5(data).hexdigest() != pin["md5"]:
            raise DicomError(f"{source.name}: MD5 differs from pinned S3 ETag")
        # Independent locator: native Pixel Data is the final element, so its
        # value starts exactly PIXEL_BYTES before end of file and is preceded
        # by an explicit-VR OW element header carrying that length.
        offset = len(data) - PIXEL_BYTES
        expected_element = struct.pack("<HH2sHI", 0x7FE0, 0x0010, b"OW", 0, PIXEL_BYTES)
        if data[offset - 12:offset] != expected_element:
            raise DicomError(f"{source.name}: tail locator does not find the native Pixel Data element")
        top = parse_header(data)
        facts = validate_header(top, pin, len(data))
        if facts["pixel_value_offset"] != offset:
            raise DicomError(f"{source.name}: walker and tail locator disagree")
        payload = data[offset:]
        sample = args.samples_dir / sample_name(pin)
        if sample.read_bytes() != payload:
            raise DicomError(f"{sample.name}: differs from DICOM Pixel Data")
        stats = pixel_stats(payload)
        if stats["sha256"] in hashes:
            raise DicomError("duplicate projection pixel plane")
        hashes.add(stats["sha256"])
        rows.append(index_row(pin, sample, args.data_root, stats, source))
        details.append(_detail(pin, data, digest, offset, stats, facts["patient_id"]))
    with args.index.open(encoding="utf-8") as handle:
        indexed = [json.loads(line) for line in handle if line.strip()]
    if indexed != rows:
        raise DicomError("sample index differs from independent decode")
    summary = summarize(rows, details)
    if json.loads(args.stats.read_text(encoding="utf-8")) != json.loads(json.dumps(summary)):
        raise DicomError("ingest stats differ from independent decode")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != summary["primary_bytes"]:
        raise DicomError("manifest sample_count/total_size_bytes differ from realized output")
    if summary["distinct_series"] != len(rows):
        raise DicomError("more than one projection taken from a series")
    if summary["distinct_patients"] != 35:
        raise DicomError("projections do not cover all 35 patients")
    print(
        f"mode=verify projections={summary['projections']} patients={summary['distinct_patients']} "
        f"series={summary['distinct_series']} primary_values={summary['primary_values']} "
        f"primary_bytes={summary['primary_bytes']} range={summary['global_minimum']}..{summary['global_maximum']} "
        f"ceiling_share={summary['ceiling_share_min']:.3f}..{summary['ceiling_share_max']:.3f}"
    )


def validate_cli(args: argparse.Namespace) -> None:
    pins = {row["ordinal"]: row for row in read_pins(args.pins)}
    pin = pins.get(args.ordinal)
    if pin is None:
        raise DicomError("ordinal is not pinned")
    data, facts = validate_file(args.file, pin)
    if hashlib.md5(data).hexdigest() != pin["md5"]:
        raise DicomError("MD5 differs from pinned S3 ETag")
    stats = pixel_stats(data[facts["pixel_value_offset"]:])
    print(
        f"dicom_validation=ok ordinal={pin['ordinal']} bytes={len(data)} "
        f"ceiling_share={stats['ceiling_count'] / stats['value_count']:.3f} sha256={hashlib.sha256(data).hexdigest()}"
    )


# --------------------------------------------------------------------------
# Synthetic self-test
# --------------------------------------------------------------------------

def _el(group: int, element: int, vr: bytes, value: bytes, undefined: bool = False) -> bytes:
    if vr in LONG_VR:
        return struct.pack("<HH2sHI", group, element, vr, 0, UNDEFINED if undefined else len(value)) + value
    return struct.pack("<HH2sH", group, element, vr, len(value)) + value


def _txt(value: str) -> bytes:
    raw = value.encode("ascii")
    return raw + (b" " if len(raw) % 2 else b"")


def _uid(value: str) -> bytes:
    raw = value.encode("ascii")
    return raw + (b"\0" if len(raw) % 2 else b"")


def _synthetic(rows: int, columns: int, undefined_sequences: bool, *, image_type: str = IMAGE_TYPE,
               bits_stored: int = BITS_STORED) -> tuple[bytes, bytes]:
    values = array("H", [
        MAX_STORED_VALUE if r < rows // 5 or c >= columns - columns // 5 else ((r * 37 + c * 11) % 9000) + 600
        for r in range(rows) for c in range(columns)
    ])
    if sys.byteorder != "little":
        values.byteswap()
    pixels = values.tobytes()
    item_body = _el(0x0008, 0x0100, b"SH", _txt("R-10242")) + _el(0x0008, 0x0104, b"LO", _txt("cranio-caudal"))
    nested = _el(0x0008, 0x1150, b"UI", _uid(MG_FOR_PROCESSING_SOP_CLASS))
    if undefined_sequences:
        inner_seq = _el(0x0040, 0xA730, b"SQ", struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + nested
                        + struct.pack("<HHI", 0xFFFE, 0xE00D, 0) + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0), undefined=True)
        item = struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + item_body + inner_seq + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
        sequence = _el(0x0054, 0x0220, b"SQ", item + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0), undefined=True)
    else:
        inner_seq = _el(0x0040, 0xA730, b"SQ", struct.pack("<HHI", 0xFFFE, 0xE000, len(nested)) + nested)
        body = item_body + inner_seq
        item = struct.pack("<HHI", 0xFFFE, 0xE000, len(body)) + body
        sequence = _el(0x0054, 0x0220, b"SQ", item)
    meta_body = (
        _el(0x0002, 0x0002, b"UI", _uid(MG_FOR_PROCESSING_SOP_CLASS))
        + _el(0x0002, 0x0003, b"UI", _uid("1.2.3.4"))
        + _el(0x0002, 0x0010, b"UI", _uid(TRANSFER_SYNTAX))
    )
    meta = _el(0x0002, 0x0000, b"UL", struct.pack("<I", len(meta_body))) + meta_body
    rlo, chi = rows // 5 + 1, columns - columns // 5
    dataset = (
        _el(0x0008, 0x0008, b"CS", _txt(image_type))
        + _el(0x0008, 0x0016, b"UI", _uid(MG_FOR_PROCESSING_SOP_CLASS))
        + _el(0x0008, 0x0018, b"UI", _uid("1.2.3.4"))
        + _el(0x0008, 0x0060, b"CS", _txt("MG"))
        + _el(0x0008, 0x0068, b"CS", _txt("FOR PROCESSING"))
        + _el(0x0008, 0x0070, b"LO", _txt("GE HEALTHCARE"))
        + _el(0x0008, 0x103E, b"LO", _txt("3D_PROJ"))
        + _el(0x0008, 0x1090, b"LO", _txt("Senographe Pristina"))
        + _el(0x0010, 0x0020, b"LO", _txt("EA1141-0000001"))
        + _el(0x0013, 0x1010, b"LO", _txt("EA1141"))
        + _el(0x0018, 0x1020, b"LO", _txt("2.1.11"))
        + _el(0x0018, 0x1531, b"DS", _txt("-0.0399999991059"))
        + _el(0x0018, 0x1600, b"CS", _txt("POLYGONAL"))
        + _el(0x0018, 0x1620, b"IS", _txt(f"{rlo}\\1\\{rows}\\1\\{rows}\\{chi}\\{rlo}\\{chi}"))
        + _el(0x0018, 0x5101, b"CS", _txt("CC"))
        + _el(0x0018, 0x7004, b"CS", _txt("SCINTILLATOR"))
        + _el(0x0020, 0x000D, b"UI", _uid("1.2.3"))
        + _el(0x0020, 0x000E, b"UI", _uid("1.2.3.9"))
        + _el(0x0020, 0x0013, b"IS", _txt("4"))
        + _el(0x0020, 0x0062, b"CS", _txt("L"))
        + _el(0x0028, 0x0002, b"US", struct.pack("<H", 1))
        + _el(0x0028, 0x0004, b"CS", _txt("MONOCHROME1"))
        + _el(0x0028, 0x0008, b"IS", _txt("1"))
        + _el(0x0028, 0x0010, b"US", struct.pack("<H", rows))
        + _el(0x0028, 0x0011, b"US", struct.pack("<H", columns))
        + _el(0x0028, 0x0100, b"US", struct.pack("<H", 16))
        + _el(0x0028, 0x0101, b"US", struct.pack("<H", bits_stored))
        + _el(0x0028, 0x0102, b"US", struct.pack("<H", bits_stored - 1))
        + _el(0x0028, 0x0103, b"US", struct.pack("<H", 0))
        + _el(0x0028, 0x0301, b"CS", _txt("NO"))
        + _el(0x0028, 0x1040, b"CS", _txt("LIN"))
        + _el(0x0028, 0x1052, b"DS", _txt("0"))
        + _el(0x0028, 0x1053, b"DS", _txt("1"))
        + _el(0x0028, 0x2110, b"CS", _txt("00"))
        + _el(0x0045, 0x0010, b"LO", _txt("GEMS_SENO_02"))
        + sequence
        + _el(0x2050, 0x0020, b"CS", _txt("INVERSE"))
        + _el(0x7FE0, 0x0010, b"OW", pixels)
    )
    return b"\0" * 128 + b"DICM" + meta + dataset, pixels


def _expect_failure(label: str, func) -> None:
    try:
        func()
    except DicomError:
        return
    raise AssertionError(f"{label} accepted")


def selftest(_: argparse.Namespace | None = None) -> None:
    global ROWS, COLUMNS, VALUES_PER_IMAGE, PIXEL_BYTES
    saved = (ROWS, COLUMNS, VALUES_PER_IMAGE, PIXEL_BYTES)
    try:
        ROWS, COLUMNS = 80, 60
        VALUES_PER_IMAGE = ROWS * COLUMNS
        PIXEL_BYTES = VALUES_PER_IMAGE * 2
        for undefined in (False, True):
            data, pixels = _synthetic(ROWS, COLUMNS, undefined)
            top = parse_header(data)
            facts = validate_header(top, None, len(data))
            assert facts["pixel_value_offset"] == len(data) - PIXEL_BYTES
            assert data[facts["pixel_value_offset"]:] == pixels
            assert facts["patient_id"] == "EA1141-0000001" and facts["series_instance_uid"] == "1.2.3.9"
            assert facts["instance_number"] == "4" and facts["detector_secondary_angle"] == "-0.0400"
            assert facts["image_laterality"] == "L" and facts["view_position"] == "CC"
            assert (0x0008, 0x0100) not in top, "nested item element leaked to top level"
            expected_exposed = (ROWS - ROWS // 5) * (COLUMNS - COLUMNS // 5) / VALUES_PER_IMAGE
            assert abs(float(facts["exposed_fraction"]) - expected_exposed) < 1e-4, facts["exposed_fraction"]
            stats = pixel_stats(pixels)
            assert stats["maximum"] == MAX_STORED_VALUE and stats["distinct_values"] >= 512
            ceiling_expected = VALUES_PER_IMAGE - (ROWS - ROWS // 5) * (COLUMNS - COLUMNS // 5)
            assert stats["ceiling_count"] == ceiling_expected, (stats["ceiling_count"], ceiling_expected)
            prefix_top = parse_header(data[:facts["pixel_value_offset"]])
            assert prefix_top["__pixel__"][3] == facts["pixel_value_offset"]
            assert validate_header(prefix_top, None, None)["pixel_value_offset"] == facts["pixel_value_offset"]
            _expect_failure("truncated header", lambda: parse_header(data[:400]))
        data, _ = _synthetic(ROWS, COLUMNS, True, image_type="ORIGINAL\\PRIMARY")
        _expect_failure("2D image type", lambda: validate_header(parse_header(data), None, len(data)))
        data, _ = _synthetic(ROWS, COLUMNS, True, bits_stored=12)
        _expect_failure("12-bit schema", lambda: validate_header(parse_header(data), None, len(data)))
        data, _ = _synthetic(ROWS + 1, COLUMNS, True)
        _expect_failure("wrong Rows", lambda: validate_header(parse_header(data), None, len(data)))
        data, _ = _synthetic(ROWS, COLUMNS, False)
        _expect_failure("trailing bytes", lambda: validate_header(parse_header(data + b"\0\0"), None, len(data) + 2))
        bad = array("H", [MAX_STORED_VALUE + 1] * 10 + [600 + i % 4000 for i in range(VALUES_PER_IMAGE - 10)]).tobytes()
        _expect_failure("15-bit value", lambda: pixel_stats(bad))
        _expect_failure("constant plane", lambda: pixel_stats(array("H", [7] * VALUES_PER_IMAGE).tobytes()))
        cut = int(MAX_CEILING_SHARE * VALUES_PER_IMAGE)
        filled = array("H", [MAX_STORED_VALUE] * cut + [600 + i % 4000 for i in range(VALUES_PER_IMAGE - cut)]).tobytes()
        _expect_failure("ceiling share at limit", lambda: pixel_stats(filled))
    finally:
        ROWS, COLUMNS, VALUES_PER_IMAGE, PIXEL_BYTES = saved
    print("selftest=ok")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("build", "verify"):
        p = sub.add_parser(mode)
        p.add_argument("--pins", type=Path, required=True)
        p.add_argument("--download-dir", type=Path, required=True)
        p.add_argument("--samples-dir", type=Path, required=True)
        p.add_argument("--index", type=Path, required=True)
        p.add_argument("--stats", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        if mode == "verify":
            p.add_argument("--manifest", type=Path, required=True)
    p = sub.add_parser("validate")
    p.add_argument("--pins", type=Path, required=True)
    p.add_argument("--ordinal", required=True)
    p.add_argument("--file", type=Path, required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    try:
        {"build": build, "verify": verify, "validate": validate_cli, "selftest": selftest}[args.mode](args)
    except DicomError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
