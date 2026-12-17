#!/usr/bin/env python3
"""Shared helpers: Viking Lander camera catalog selection and PDS4 image-label decoding."""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "nasa_pds_viking_lander_camera_broadband_highres_u8"
SERIES_ID = "vl_broadband_highres_dn_u8"
BASE_URL = "https://pds-geosciences.wustl.edu/viking/urn-nasa-pds-vl_image_raw"
BB_DIODES = ("bb1", "bb2", "bb3", "bb4")
PRODUCT_TYPE = "high_resolution_singlet"
SAMPLING_INTERVAL = "0.04"
LINES = 512
# Selection thresholds (catalog-level, applied before download).
MAX_RESCAN_FRACTION = 0.25   # rescan_total_samples / expected samples
MAX_MISSING_FRACTION = 0.50  # missing_scans / commanded azimuth steps
# Build-time exclusion (applied identically by build and verify).
MAX_DOMINANT_FRACTION = 0.80
MIN_DISTINCT_VALUES = 8

CATALOG_FIELDS = [
    "image_event", "logical_identifier", "file_name", "lander", "camera", "start_time",
    "target_name", "mission_phase", "sol_number", "local_hour", "diode", "product_type_name",
    "scan_start_azimuth", "scan_stop_azimuth", "mirror_center_elevation", "sampling_interval",
    "rescan_start_sample", "rescan_total_samples", "missing_scans", "dust_flag", "observation_name",
]

SOURCE_COLUMNS = [
    "lander", "file_name", "logical_identifier", "camera", "diode", "start_time", "sol_number",
    "catalog_expected_samples", "rescan_total_samples", "missing_scans",
    "img_url", "img_size", "img_md5", "xml_url", "xml_size", "xml_md5",
]

PDS = "{http://pds.nasa.gov/pds4/pds/v1}"
VL = "{http://pds.nasa.gov/pds4/mission/vikinglander/v1}"


def parse_catalog(path: Path) -> list[dict]:
    """vlN_catalog.csv: CRLF records, 21 comma(+space)-separated fields; last field free text."""
    rows = []
    with open(path, "r", encoding="ascii", newline="") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            parts = [p.strip() for p in line.split(",", len(CATALOG_FIELDS) - 1)]
            if len(parts) != len(CATALOG_FIELDS):
                raise ValueError(f"{path}: bad field count {len(parts)}: {line[:80]}")
            rows.append(dict(zip(CATALOG_FIELDS, parts)))
    return rows


def commanded_steps(row: dict) -> int:
    span = float(row["scan_stop_azimuth"]) - float(row["scan_start_azimuth"])
    return int(round(span / float(row["sampling_interval"]))) + 1


def expected_samples(row: dict) -> int:
    rescan = int(row["rescan_total_samples"])
    return commanded_steps(row) + (rescan - 1 if rescan > 0 else 0)


def classify(row: dict) -> str:
    """Return 'keep', 'other' (not broadband high-res singlet), or an exclusion reason."""
    if row["diode"] not in BB_DIODES or row["product_type_name"] != PRODUCT_TYPE:
        return "other"
    if row["target_name"] != "Mars" or row["sampling_interval"] != SAMPLING_INTERVAL:
        return "other"
    n = expected_samples(row)
    if int(row["rescan_total_samples"]) > MAX_RESCAN_FRACTION * n:
        return "rescan_dominated"
    if int(row["missing_scans"]) > MAX_MISSING_FRACTION * commanded_steps(row):
        return "missing_dominated"
    return "keep"


def image_url(lander: str, file_name: str, ext: str) -> str:
    stem = file_name[: -len(".img")]
    return f"{BASE_URL}/data_raw/lander_{lander}/{stem[2]}xxx/{stem}.{ext}"


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    if header != SOURCE_COLUMNS:
        raise ValueError(f"unexpected sources.tsv header {header}")
    return [dict(zip(header, ln.split("\t"))) for ln in lines[1:] if ln]


def parse_label(path: Path) -> dict:
    """Extract the attached-header, histogram and Array_2D_Image layout from a PDS4 label."""
    root = ET.parse(path).getroot()
    fao = root.find(f"{PDS}File_Area_Observational")
    out: dict = {}
    out["file_name"] = fao.find(f"{PDS}File/{PDS}file_name").text.strip()
    hdr = fao.find(f"{PDS}Header")
    out["header_offset"] = int(hdr.find(f"{PDS}offset").text)
    out["header_length"] = int(hdr.find(f"{PDS}object_length").text)
    tab = fao.find(f"{PDS}Table_Binary")
    out["hist_offset"] = int(tab.find(f"{PDS}offset").text)
    out["hist_records"] = int(tab.find(f"{PDS}records").text)
    fld = tab.find(f"{PDS}Record_Binary/{PDS}Field_Binary")
    out["hist_type"] = fld.find(f"{PDS}data_type").text.strip()
    arr = fao.find(f"{PDS}Array_2D_Image")
    out["image_offset"] = int(arr.find(f"{PDS}offset").text)
    out["axis_order"] = arr.find(f"{PDS}axis_index_order").text.strip()
    out["data_type"] = arr.find(f"{PDS}Element_Array/{PDS}data_type").text.strip()
    axes = {}
    for ax in arr.findall(f"{PDS}Axis_Array"):
        axes[ax.find(f"{PDS}axis_name").text.strip()] = int(ax.find(f"{PDS}elements").text)
    out["lines"] = axes.get("Line")
    out["samples"] = axes.get("Sample")
    ip = root.find(f".//{VL}Image_Parameters")
    oi = root.find(f".//{VL}Observation_Information")
    out["diode"] = ip.find(f"{VL}diode_name").text.strip()
    out["product_type_name"] = oi.find(f"{VL}product_type_name").text.strip()
    out["rescan_total_samples"] = int(ip.find(f"{VL}rescan_total_samples").text)
    out["missing_scans"] = int(ip.find(f"{VL}missing_scans").text)
    out["gain_number"] = int(ip.find(f"{VL}gain_number").text)
    out["offset_number"] = int(ip.find(f"{VL}offset_number").text)
    return out


def extract(img_bytes: bytes, label: dict, source: dict) -> tuple[bytes, dict]:
    """Validate layout and return (image bytes, stats). Raises ValueError on structural problems."""
    if label["file_name"] != source["file_name"]:
        raise ValueError(f"label file_name {label['file_name']} != {source['file_name']}")
    if label["data_type"] != "UnsignedByte" or label["axis_order"] != "Last Index Fastest":
        raise ValueError(f"unexpected array type/order {label['data_type']} {label['axis_order']}")
    if label["lines"] != LINES:
        raise ValueError(f"expected {LINES} lines, label has {label['lines']}")
    n = label["samples"]
    if not n or n < 2:
        raise ValueError(f"implausible Sample axis {n}")
    if label["diode"] != source["diode"] or label["product_type_name"] != PRODUCT_TYPE:
        raise ValueError("label diode/product type disagree with catalog")
    if label["hist_type"] != "SignedMSB4" or label["hist_records"] != 256:
        raise ValueError("unexpected histogram table")
    if label["header_offset"] != 0 or label["hist_offset"] < label["header_length"]:
        raise ValueError("unexpected header layout")
    if label["image_offset"] < label["hist_offset"] + 1024:
        raise ValueError("image overlaps histogram")
    end = label["image_offset"] + LINES * n
    if end != len(img_bytes):
        raise ValueError(f"image end {end} != file size {len(img_bytes)}")
    if not img_bytes.startswith(b"PDS_VERSION_ID"):
        raise ValueError("attached PDS3 label missing")
    data = img_bytes[label["image_offset"]:end]
    hist_counts = _histogram(data)
    hist = struct.unpack(">256i", img_bytes[label["hist_offset"]:label["hist_offset"] + 1024])
    stats = {
        "samples": n,
        "catalog_expected_samples": int(source["catalog_expected_samples"]),
        "value_count": len(data),
        "histogram_match": list(hist) == hist_counts,
        "non_multiple_of_4": sum(c for v, c in enumerate(hist_counts) if v % 4),
        "zero_fraction": hist_counts[0] / len(data),
        "dominant_fraction": max(hist_counts) / len(data),
        "distinct_values": sum(1 for c in hist_counts if c),
        "min": min(v for v, c in enumerate(hist_counts) if c),
        "max": max(v for v, c in enumerate(hist_counts) if c),
    }
    return data, stats


def _histogram(data: bytes) -> list[int]:
    return [data.count(bytes([v])) for v in range(256)]


def excluded_reason(stats: dict) -> str | None:
    if stats["dominant_fraction"] > MAX_DOMINANT_FRACTION:
        return f"dominant_value_fraction_{stats['dominant_fraction']:.3f}"
    if stats["distinct_values"] < MIN_DISTINCT_VALUES:
        return f"distinct_values_{stats['distinct_values']}"
    return None
