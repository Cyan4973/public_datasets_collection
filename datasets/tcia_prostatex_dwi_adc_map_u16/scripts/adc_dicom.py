#!/usr/bin/env python3
"""Pure-stdlib reader for the pinned TCIA PROSTATEx Siemens Skyra ADC series.

Each pinned series arrives as one NBIA getImage zip holding one uncompressed
Explicit VR Little Endian MR DICOM file per slice plus a LICENSE text member.

Subcommands:
  selftest      exercise the header walker and volume assembly on synthetic DICOM
  validate-zip  check one downloaded zip against its pinned row (download.sh)
  inventory     write/compare the per-member SHA-256 inventory (download.sh)
  build         emit one little-endian uint16 ADC volume per pinned series
"""
from __future__ import annotations

import argparse
from array import array
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import sys
import zipfile

DATASET_ID = "tcia_prostatex_dwi_adc_map_u16"
SERIES_ID = "prostatex_skyra_adc_map_u16"
TRANSFER_SYNTAX = "1.2.840.10008.1.2.1"
MR_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.4"
IMAGE_TYPE = "DERIVED\\PRIMARY\\DIFFUSION\\ADC\\DIS2D"
SEQUENCE_NAME = "*ep_b50_800"
DESCRIPTIONS = ("ep2d_diff_tra_DYNDIST_ADC", "ep2d_diff_tra_DYNDIST_MIX_ADC")
BITS_STORED = 12
MAX_STORED_VALUE = (1 << BITS_STORED) - 1
EXPECTED_SERIES = 288
PINS_SHA256 = "e24490876f9fc7b09e2e55f7df19602fb7122ded6b5f494c22b5aa9bb30c467d"
PIN_COLUMNS = [
    "ordinal",
    "patient_id",
    "study_instance_uid",
    "series_instance_uid",
    "series_number",
    "series_description",
    "image_count",
    "file_size",
]
SPACING_TOLERANCE_MM = 0.05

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
# Header walker (explicit VR little endian; skips defined/undefined sequences)
# --------------------------------------------------------------------------

def _element_header(data: bytes, offset: int):
    if offset + 8 > len(data):
        raise DicomError(f"truncated element header at {offset}")
    group, element = struct.unpack_from("<HH", data, offset)
    vr = data[offset + 4:offset + 6]
    if len(vr) != 2 or not all(65 <= b <= 90 for b in vr):
        raise DicomError(f"invalid explicit VR {vr!r} at {offset} for ({group:04X},{element:04X})")
    if vr in LONG_VR:
        if offset + 12 > len(data):
            raise DicomError(f"truncated long element header at {offset}")
        if data[offset + 6:offset + 8] != b"\0\0":
            raise DicomError(f"nonzero reserved bytes at {offset}")
        return (group, element), vr, struct.unpack_from("<I", data, offset + 8)[0], offset + 12
    return (group, element), vr, struct.unpack_from("<H", data, offset + 6)[0], offset + 8


def _walk_items(data: bytes, value_offset: int, length: int, depth: int) -> int:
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


def _walk(data: bytes, offset: int, end: int, depth: int, top: dict | None):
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
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomError("DICOM preamble missing")
    top: dict = {}
    _, reason = _walk(data, 132, len(data), 0, top)
    if reason != "pixel":
        raise DicomError("Pixel Data element not found")
    return top


def text(top: dict, tag) -> str | None:
    if tag not in top:
        return None
    raw = top[tag][1]
    if not all(b in (0, 9, 10, 13, 27) or 32 <= b <= 126 for b in raw):
        raise DicomError(f"non-ASCII text value for {tag}")
    return raw.decode("ascii").rstrip("\0 ").lstrip(" ")


def us(top: dict, tag) -> int | None:
    if tag not in top:
        return None
    vr, raw = top[tag]
    if vr != b"US" or len(raw) != 2:
        raise DicomError(f"tag {tag} is not a single US value")
    return struct.unpack("<H", raw)[0]


def floats(top: dict, tag, count: int) -> list[float]:
    value = text(top, tag)
    if value is None:
        raise DicomError(f"missing tag ({tag[0]:04X},{tag[1]:04X})")
    parts = [float(p) for p in value.split("\\")]
    if len(parts) != count or not all(math.isfinite(p) for p in parts):
        raise DicomError(f"tag ({tag[0]:04X},{tag[1]:04X}) has {value!r}, expected {count} numbers")
    return parts


# --------------------------------------------------------------------------
# Pins
# --------------------------------------------------------------------------

def read_pins(path: Path, expected: int | None = EXPECTED_SERIES, check_sha: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_sha and hashlib.sha256(raw).hexdigest() != PINS_SHA256:
        raise DicomError("pinned_series.tsv checksum changed")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t"))
    if not rows or list(rows[0].keys()) != PIN_COLUMNS:
        raise DicomError("pinned_series.tsv columns changed")
    if expected is not None and len(rows) != expected:
        raise DicomError(f"expected {expected} pinned series, found {len(rows)}")
    if [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
        raise DicomError("pinned ordinals are not 1..N")
    for key in ("patient_id", "series_instance_uid"):
        if len({r[key] for r in rows}) != len(rows):
            raise DicomError(f"pinned {key} values are not unique")
    for r in rows:
        if r["series_description"] not in DESCRIPTIONS:
            raise DicomError(f"unexpected pinned description {r['series_description']!r}")
    return rows


def zip_name(pin: dict) -> str:
    return f"{int(pin['ordinal']):03d}_{pin['series_instance_uid']}.zip"


def sample_name(pin: dict) -> str:
    return f"{int(pin['ordinal']):03d}_{pin['patient_id']}_s{int(pin['series_number'])}.bin"


# --------------------------------------------------------------------------
# Slice and volume validation
# --------------------------------------------------------------------------

def validate_slice(data: bytes, pin: dict) -> dict:
    top = parse_header(data)

    def require(tag, expected: str) -> None:
        actual = text(top, tag)
        if actual != expected:
            raise DicomError(f"tag ({tag[0]:04X},{tag[1]:04X}) = {actual!r}, expected {expected!r}")

    require((0x0002, 0x0010), TRANSFER_SYNTAX)
    require((0x0002, 0x0002), MR_SOP_CLASS)
    require((0x0008, 0x0016), MR_SOP_CLASS)
    require((0x0008, 0x0008), IMAGE_TYPE)
    require((0x0008, 0x0060), "MR")
    require((0x0008, 0x0070), "SIEMENS")
    require((0x0008, 0x1090), "Skyra")
    require((0x0018, 0x1020), "syngo MR D11")
    require((0x0018, 0x1030), "ep2d_diff_tra")
    require((0x0018, 0x0024), SEQUENCE_NAME)
    require((0x0028, 0x0004), "MONOCHROME2")
    require((0x0008, 0x103E), pin["series_description"])
    require((0x0010, 0x0020), pin["patient_id"])
    require((0x0020, 0x000D), pin["study_instance_uid"])
    require((0x0020, 0x000E), pin["series_instance_uid"])
    require((0x0020, 0x0011), str(int(pin["series_number"])))
    frames = text(top, (0x0028, 0x0008))
    if frames not in (None, "1"):
        raise DicomError(f"NumberOfFrames {frames!r}")
    lossy = text(top, (0x0028, 0x2110))
    if lossy not in (None, "00"):
        raise DicomError(f"LossyImageCompression {lossy!r}")
    intercept = text(top, (0x0028, 0x1052))
    slope = text(top, (0x0028, 0x1053))
    if (intercept is not None and float(intercept) != 0.0) or (slope is not None and float(slope) != 1.0):
        raise DicomError(f"non-identity rescale intercept={intercept!r} slope={slope!r}")
    schema = tuple(us(top, (0x0028, e)) for e in (0x0002, 0x0100, 0x0101, 0x0102, 0x0103))
    if schema != (1, 16, BITS_STORED, BITS_STORED - 1, 0):
        raise DicomError(f"pixel schema (spp, alloc, stored, high, repr) = {schema}")
    rows = us(top, (0x0028, 0x0010))
    cols = us(top, (0x0028, 0x0011))
    if not rows or not cols:
        raise DicomError("missing Rows/Columns")
    sop = text(top, (0x0008, 0x0018))
    if not sop or text(top, (0x0002, 0x0003)) != sop:
        raise DicomError("MediaStorageSOPInstanceUID differs from SOPInstanceUID")
    instance = text(top, (0x0020, 0x0013))
    if instance is None or not instance.isdigit():
        raise DicomError(f"InstanceNumber {instance!r}")
    _, vr, length, value_offset = top["__pixel__"]
    if vr != b"OW" or length != rows * cols * 2:
        raise DicomError(f"Pixel Data is not native OW of {rows * cols * 2} bytes: {vr!r} {length}")
    if value_offset + length != len(data):
        raise DicomError("Pixel Data is not the final element")
    pixels = data[value_offset:value_offset + length]
    values = array("H")
    values.frombytes(pixels)
    if sys.byteorder != "little":
        values.byteswap()
    if max(values) > MAX_STORED_VALUE:
        raise DicomError(f"pixel value {max(values)} exceeds 12-bit BitsStored range")
    spacing_between = text(top, (0x0018, 0x0088))
    return {
        "instance": int(instance),
        "sop": sop,
        "rows": rows,
        "cols": cols,
        "ipp": floats(top, (0x0020, 0x0032), 3),
        "iop": floats(top, (0x0020, 0x0037), 6),
        "pixel_spacing": text(top, (0x0028, 0x0030)),
        "spacing_between": None if spacing_between is None else float(spacing_between),
        "pixels": pixels,
    }


def read_volume(zip_path: Path, pin: dict, inventory: dict | None = None) -> dict:
    """Validate one getImage zip and return the assembled volume and facts."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise DicomError(f"{zip_path.name}: not a zip: {exc}") from exc
    with zf:
        bad = zf.testzip()
        if bad is not None:
            raise DicomError(f"{zip_path.name}: CRC failure in member {bad}")
        names = zf.namelist()
        if len(set(names)) != len(names):
            raise DicomError(f"{zip_path.name}: duplicate member names")
        dcm_names = sorted(n for n in names if n.lower().endswith(".dcm"))
        other = sorted(n for n in names if not n.lower().endswith(".dcm"))
        if "LICENSE" not in other:
            raise DicomError(f"{zip_path.name}: LICENSE member missing")
        license_text = zf.read("LICENSE").decode("utf-8", "replace")
        if "PROSTATEx" not in license_text or "CC BY 3.0" not in license_text:
            raise DicomError(f"{zip_path.name}: LICENSE member does not state CC BY 3.0 for PROSTATEx")
        if len(dcm_names) != int(pin["image_count"]):
            raise DicomError(f"{zip_path.name}: {len(dcm_names)} DICOM members, ImageCount {pin['image_count']}")
        members = {}
        slices = []
        total = 0
        for name in dcm_names:
            data = zf.read(name)
            total += len(data)
            members[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            try:
                info = validate_slice(data, pin)
            except DicomError as exc:
                raise DicomError(f"{zip_path.name}:{name}: {exc}") from exc
            info["member"] = name
            slices.append(info)
    if total != int(pin["file_size"]):
        raise DicomError(f"{zip_path.name}: DICOM member bytes {total} != pinned FileSize {pin['file_size']}")
    if inventory is not None and inventory != members:
        raise DicomError(f"{zip_path.name}: DICOM members differ from download_inventory.json")
    slices.sort(key=lambda s: s["instance"])
    instances = [s["instance"] for s in slices]
    if len(set(instances)) != len(instances):
        raise DicomError(f"{zip_path.name}: duplicate InstanceNumber")
    if len({s["sop"] for s in slices}) != len(slices):
        raise DicomError(f"{zip_path.name}: duplicate SOPInstanceUID")
    shape = {(s["rows"], s["cols"]) for s in slices}
    if len(shape) != 1:
        raise DicomError(f"{zip_path.name}: inconsistent Rows/Columns {sorted(shape)}")
    if len({s["pixel_spacing"] for s in slices}) != 1:
        raise DicomError(f"{zip_path.name}: inconsistent PixelSpacing")
    iop = slices[0]["iop"]
    for s in slices:
        if max(abs(a - b) for a, b in zip(s["iop"], iop)) > 1e-4:
            raise DicomError(f"{zip_path.name}: inconsistent ImageOrientationPatient")
    r, c = iop[:3], iop[3:]
    normal = (r[1] * c[2] - r[2] * c[1], r[2] * c[0] - r[0] * c[2], r[0] * c[1] - r[1] * c[0])
    positions = [sum(p * n for p, n in zip(s["ipp"], normal)) for s in slices]
    diffs = [b - a for a, b in zip(positions, positions[1:])]
    steps = [b - a for a, b in zip(instances, instances[1:])]
    spacing = None
    if diffs:
        if not (all(d > 0.1 for d in diffs) or all(d < -0.1 for d in diffs)):
            raise DicomError(f"{zip_path.name}: ImagePositionPatient not monotonic in InstanceNumber order")
        # Position must advance by one uniform spacing per InstanceNumber step;
        # an archived series with a missing instance shows an exact multiple.
        per_step = sorted(abs(d) / k for d, k in zip(diffs, steps))
        spacing = per_step[len(per_step) // 2]
        for d, k in zip(diffs, steps):
            if abs(abs(d) - spacing * k) > SPACING_TOLERANCE_MM:
                raise DicomError(f"{zip_path.name}: slice position step {abs(d):.4f} mm over {k} instance(s) "
                                 f"is not a multiple of the {spacing:.4f} mm spacing")
        sb = slices[0]["spacing_between"]
        if sb is not None and abs(spacing - sb) > SPACING_TOLERANCE_MM:
            raise DicomError(f"{zip_path.name}: slice spacing {spacing:.4f} != SpacingBetweenSlices {sb}")
    missing = sorted(set(range(instances[0], instances[-1] + 1)) - set(instances))
    if instances[0] < 1:
        raise DicomError(f"{zip_path.name}: InstanceNumber starts at {instances[0]}")
    rows, cols = shape.pop()
    payload = b"".join(s["pixels"] for s in slices)
    return {
        "payload": payload,
        "members": members,
        "shape": [len(slices), rows, cols],
        "instances": instances,
        "slice_spacing_mm": None if spacing is None else round(spacing, 4),
        "missing_instance_numbers": missing,
        "pixel_spacing": slices[0]["pixel_spacing"],
        "member_order": [s["member"] for s in slices],
    }


def volume_stats(payload: bytes) -> dict:
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    n = len(values)
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(set(values)),
        "zero_count": values.count(0),
        "zero_fraction": round(values.count(0) / n, 6),
        "saturated_4095_count": values.count(MAX_STORED_VALUE),
    }


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------

def find_pin(pins: list[dict], series: str) -> dict:
    for p in pins:
        if p["series_instance_uid"] == series:
            return p
    raise DicomError(f"series {series} is not pinned")


def cmd_validate_zip(args) -> int:
    pins = read_pins(Path(args.pins))
    pin = find_pin(pins, args.series)
    vol = read_volume(Path(args.file), pin)
    st = volume_stats(vol["payload"])
    print(f"valid ordinal={pin['ordinal']} shape={vol['shape']} max={st['max']} zero_fraction={st['zero_fraction']}")
    return 0


def cmd_inventory(args) -> int:
    pins = read_pins(Path(args.pins))
    image_dir = Path(args.image_dir)
    expected_names = {zip_name(p) for p in pins}
    extra = sorted(p.name for p in image_dir.iterdir() if p.name not in expected_names)
    if extra:
        raise DicomError(f"unexpected files in image directory: {extra[:5]}")
    series = {}
    zip_bytes = 0
    for pin in pins:
        path = image_dir / zip_name(pin)
        vol = read_volume(path, pin)
        zip_bytes += path.stat().st_size
        series[pin["series_instance_uid"]] = vol["members"]
    payload = {
        "dataset_id": DATASET_ID,
        "license": "CC-BY-3.0",
        "series_count": len(series),
        "dicom_member_bytes": sum(m["bytes"] for s in series.values() for m in s.values()),
        "dicom_members": sum(len(s) for s in series.values()),
        "series": series,
    }
    out = Path(args.out)
    if out.exists():
        previous = json.loads(out.read_text(encoding="utf-8"))
        if previous.get("series") != series:
            changed = [k for k in series if previous.get("series", {}).get(k) != series[k]]
            raise DicomError(f"DICOM members changed since the recorded inventory: {changed[:5]}")
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"inventory series={payload['series_count']} members={payload['dicom_members']} "
          f"dicom_bytes={payload['dicom_member_bytes']} zip_bytes={zip_bytes}")
    return 0


def cmd_build(args) -> int:
    data_dir = Path(args.data_dir)
    pins = read_pins(Path(args.pins))
    download_dir = data_dir / "downloads" / DATASET_ID
    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))["series"]
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filtered_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    seen = {}
    for pin in pins:
        vol = read_volume(download_dir / "images" / zip_name(pin), pin, inventory[pin["series_instance_uid"]])
        st = volume_stats(vol["payload"])
        digest = hashlib.sha256(vol["payload"]).hexdigest()
        if digest in seen:
            raise DicomError(f"volume {pin['ordinal']} duplicates volume {seen[digest]}")
        seen[digest] = pin["ordinal"]
        if st["distinct_values"] < 64 or st["max"] == 0 or st["zero_fraction"] >= 0.95:
            raise DicomError(f"degenerate volume ordinal={pin['ordinal']}: {st}")
        name = sample_name(pin)
        (out_dir / name).write_bytes(vol["payload"])
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(vol["payload"]),
            "value_count": st["value_count"],
            "shape": vol["shape"],
            "axes": ["slice", "image_row", "image_column"],
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "zero_fraction": st["zero_fraction"],
            "saturated_4095_count": st["saturated_4095_count"],
            "sha256": digest,
            "patient_id": pin["patient_id"],
            "study_instance_uid": pin["study_instance_uid"],
            "series_instance_uid": pin["series_instance_uid"],
            "series_number": int(pin["series_number"]),
            "series_description": pin["series_description"],
            "pixel_spacing_mm": vol["pixel_spacing"],
            "slice_spacing_mm": vol["slice_spacing_mm"],
            "missing_instance_numbers": vol["missing_instance_numbers"],
            "source": f"TCIA PROSTATEx (doi:10.7937/K9TCIA.2017.MURS5CL), {pin['patient_id']}, CC BY 3.0",
        })
        print(f"built {name} shape={vol['shape']} zero_fraction={st['zero_fraction']} "
              f"max={st['max']} sat4095={st['saturated_4095_count']}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    zf = sorted(r["zero_fraction"] for r in rows)
    shapes: dict[str, int] = {}
    for r in rows:
        key = "x".join(str(v) for v in r["shape"][1:])
        shapes[key] = shapes.get(key, 0) + 1
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "slices": sum(r["shape"][0] for r in rows),
        "in_plane_matrix_counts": shapes,
        "zero_fraction_min": zf[0],
        "zero_fraction_median": zf[len(zf) // 2],
        "zero_fraction_max": zf[-1],
        "overall_zero_fraction": round(
            sum(r["zero_fraction"] * r["value_count"] for r in rows) / sum(r["value_count"] for r in rows), 6),
        "volumes_with_missing_instances": {r["patient_id"]: r["missing_instance_numbers"]
                                           for r in rows if r["missing_instance_numbers"]},
        "volumes_with_4095": sum(1 for r in rows if r["saturated_4095_count"]),
        "total_4095_values": sum(r["saturated_4095_count"] for r in rows),
        "max_value": max(r["max"] for r in rows),
        "by_description": {d: sum(1 for r in rows if r["series_description"] == d) for d in DESCRIPTIONS},
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
# Self-test on synthetic DICOM
# --------------------------------------------------------------------------

def _el(group: int, element: int, vr: bytes, value: bytes) -> bytes:
    if len(value) % 2:
        value += b"\0" if vr in (b"UI", b"OB", b"OW", b"UN") else b" "
    if vr in LONG_VR:
        return struct.pack("<HH", group, element) + vr + b"\0\0" + struct.pack("<I", len(value)) + value
    return struct.pack("<HH", group, element) + vr + struct.pack("<H", len(value)) + value


def _us(group: int, element: int, value: int) -> bytes:
    return _el(group, element, b"US", struct.pack("<H", value))


def _synthetic_slice(pin: dict, instance: int, z: float, pixels: list[int], rows: int, cols: int, **over) -> bytes:
    sop = f"1.2.3.4.{instance}"
    meta = _el(0x0002, 0x0002, b"UI", MR_SOP_CLASS.encode()) + _el(0x0002, 0x0003, b"UI", sop.encode()) \
        + _el(0x0002, 0x0010, b"UI", over.get("ts", TRANSFER_SYNTAX).encode())
    # undefined-length sequence with an undefined-length item, nested defined-length sequence inside
    inner = _el(0x0008, 0x0100, b"SH", b"CODE")
    nested_sq = _el(0x0008, 0x1150, b"UI", b"1.2") + struct.pack("<HH", 0x0008, 0x1199) + b"SQ\0\0" \
        + struct.pack("<I", 8 + len(inner)) + struct.pack("<HHI", 0xFFFE, 0xE000, len(inner)) + inner
    undefined_sq = struct.pack("<HH", 0x0008, 0x1140) + b"SQ\0\0" + struct.pack("<I", UNDEFINED) \
        + struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + nested_sq \
        + struct.pack("<HHI", 0xFFFE, 0xE00D, 0) + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0)
    body = b"".join([
        _el(0x0008, 0x0008, b"CS", IMAGE_TYPE.encode()),
        _el(0x0008, 0x0016, b"UI", MR_SOP_CLASS.encode()),
        _el(0x0008, 0x0018, b"UI", sop.encode()),
        _el(0x0008, 0x0060, b"CS", b"MR"),
        _el(0x0008, 0x0070, b"LO", b"SIEMENS"),
        _el(0x0008, 0x103E, b"LO", pin["series_description"].encode()),
        _el(0x0008, 0x1090, b"LO", b"Skyra"),
        undefined_sq,
        _el(0x0010, 0x0020, b"LO", pin["patient_id"].encode()),
        _el(0x0018, 0x0024, b"SH", SEQUENCE_NAME.encode()),
        _el(0x0018, 0x0088, b"DS", b"3"),
        _el(0x0018, 0x1020, b"LO", b"syngo MR D11"),
        _el(0x0018, 0x1030, b"LO", b"ep2d_diff_tra"),
        _el(0x0019, 0x1012, b"OB", b"\x01\x02\x03"),
        _el(0x0020, 0x000D, b"UI", pin["study_instance_uid"].encode()),
        _el(0x0020, 0x000E, b"UI", pin["series_instance_uid"].encode()),
        _el(0x0020, 0x0011, b"IS", pin["series_number"].encode()),
        _el(0x0020, 0x0013, b"IS", str(instance).encode()),
        _el(0x0020, 0x0032, b"DS", f"-10.5\\-20.25\\{z!r}".encode()),
        _el(0x0020, 0x0037, b"DS", b"1\\0\\0\\0\\1\\0"),
        _us(0x0028, 0x0002, 1),
        _el(0x0028, 0x0004, b"CS", b"MONOCHROME2"),
        _us(0x0028, 0x0010, rows),
        _us(0x0028, 0x0011, over.get("cols_tag", cols)),
        _el(0x0028, 0x0030, b"DS", b"2\\2"),
        _us(0x0028, 0x0100, 16),
        _us(0x0028, 0x0101, over.get("bits_stored", 12)),
        _us(0x0028, 0x0102, over.get("bits_stored", 12) - 1),
        _us(0x0028, 0x0103, 0),
    ])
    if "slope" in over:
        body += _el(0x0028, 0x1052, b"DS", b"0") + _el(0x0028, 0x1053, b"DS", over["slope"].encode())
    body += _el(0x7FE0, 0x0010, b"OW", struct.pack(f"<{len(pixels)}H", *pixels))
    return b"\0" * 128 + b"DICM" + meta + body


def _synthetic_zip(path: Path, pin: dict, rows: int, cols: int, order: list[int], zs: list[float], **over) -> list[list[int]]:
    vols = {}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("LICENSE", "License Information. The PROSTATEx collection is distributed under the CC BY 3.0 at "
                               "http://creativecommons.org/licenses/by/3.0/")
        zf.writestr("notes.txt", "non-DICOM member that must be skipped")
        for k, inst in enumerate(order):
            pixels = [((inst * 37 + i * 11) % 4096) if i % 3 else 0 for i in range(rows * cols)]
            if over.get("overflow") and k == 0:
                pixels[1] = 4096
            vols[inst] = pixels
            zf.writestr(f"{k + 1:08d}.dcm", _synthetic_slice(pin, inst, zs[inst - 1], pixels, rows, cols, **over))
    return [vols[i] for i in sorted(vols)]


def cmd_selftest(_args) -> int:
    import tempfile

    pin = {
        "ordinal": "1", "patient_id": "ProstateX-9999", "study_instance_uid": "1.2.840.1",
        "series_instance_uid": "1.2.840.1.2", "series_number": "7",
        "series_description": DESCRIPTIONS[0], "image_count": "3", "file_size": "0",
    }
    rows, cols = 4, 3
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "s.zip"
        expected = _synthetic_zip(path, pin, rows, cols, [3, 1, 2], [0.0, 3.0, 6.0])
        with zipfile.ZipFile(path) as zf:
            pin["file_size"] = str(sum(zf.getinfo(n).file_size for n in zf.namelist() if n.endswith(".dcm")))
        vol = read_volume(path, pin)
        flat = [v for sl in expected for v in sl]
        if vol["payload"] != struct.pack(f"<{len(flat)}H", *flat):
            raise DicomError("selftest: assembled payload differs from synthetic slices")
        if vol["shape"] != [3, rows, cols] or vol["instances"] != [1, 2, 3] or vol["slice_spacing_mm"] != 3.0:
            raise DicomError(f"selftest: wrong facts {vol['shape']} {vol['instances']} {vol['slice_spacing_mm']}")
        st = volume_stats(vol["payload"])
        if st["zero_count"] != flat.count(0) or st["max"] != max(flat):
            raise DicomError("selftest: stats mismatch")
        failures = {
            "bits_stored": dict(bits_stored=16),
            "transfer_syntax": dict(ts="1.2.840.10008.1.2"),
            "rescale": dict(slope="2"),
            "overflow": dict(overflow=True),
        }
        for label, over in failures.items():
            bad = Path(tmp) / f"{label}.zip"
            _synthetic_zip(bad, pin, rows, cols, [1, 2, 3], [0.0, 3.0, 6.0], **over)
            with zipfile.ZipFile(bad) as zf:
                pin_bad = dict(pin, file_size=str(sum(zf.getinfo(n).file_size for n in zf.namelist() if n.endswith(".dcm"))))
            try:
                read_volume(bad, pin_bad)
            except DicomError:
                continue
            raise DicomError(f"selftest: {label} variant was not rejected")
        for label, zs in {"nonuniform": [0.0, 3.0, 7.0], "nonmonotonic": [0.0, 6.0, 3.0]}.items():
            bad = Path(tmp) / f"{label}.zip"
            _synthetic_zip(bad, pin, rows, cols, [1, 2, 3], zs)
            with zipfile.ZipFile(bad) as zf:
                pin_bad = dict(pin, file_size=str(sum(zf.getinfo(n).file_size for n in zf.namelist() if n.endswith(".dcm"))))
            try:
                read_volume(bad, pin_bad)
            except DicomError:
                continue
            raise DicomError(f"selftest: {label} geometry was not rejected")
        gap = Path(tmp) / "gap.zip"
        _synthetic_zip(gap, pin, rows, cols, [4, 1, 2], [0.0, 3.0, -1.0, 9.0])
        with zipfile.ZipFile(gap) as zf:
            pin_gap = dict(pin, file_size=str(sum(zf.getinfo(n).file_size for n in zf.namelist() if n.endswith(".dcm"))))
        vol_gap = read_volume(gap, pin_gap)
        if vol_gap["instances"] != [1, 2, 4] or vol_gap["missing_instance_numbers"] != [3] or vol_gap["slice_spacing_mm"] != 3.0:
            raise DicomError("selftest: archived instance gap not handled")
        wrong_count = dict(pin, image_count="4")
        try:
            read_volume(path, wrong_count)
        except DicomError:
            pass
        else:
            raise DicomError("selftest: wrong ImageCount was not rejected")
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("validate-zip")
    p.add_argument("--pins", required=True)
    p.add_argument("--series", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--pins", required=True)
    p.add_argument("--image-dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("build")
    p.add_argument("--pins", required=True)
    p.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    handler = {"selftest": cmd_selftest, "validate-zip": cmd_validate_zip,
               "inventory": cmd_inventory, "build": cmd_build}[args.cmd]
    try:
        return handler(args)
    except DicomError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
