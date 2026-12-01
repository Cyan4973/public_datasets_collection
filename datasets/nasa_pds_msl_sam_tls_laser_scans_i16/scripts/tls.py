"""Shared parsing and validation for nasa_pds_msl_sam_tls_laser_scans_i16.

Used by download.sh (payload validation) and build.sh (sample emission).
verify.sh uses the independent scripts/verify_tls.py instead.
Pure standard library.
"""
from __future__ import annotations

import csv
import xml.etree.ElementTree as ET
from array import array
from collections import Counter
from pathlib import Path
import sys

DATASET_ID = "nasa_pds_msl_sam_tls_laser_scans_i16"
NS = {"pds": "http://pds.nasa.gov/pds4/pds/v1", "msl": "http://pds.nasa.gov/pds4/mission/msl/v1"}
LID_PREFIX = "urn:nasa:pds:msl_sam:data_level0:"
TAB_BYTES = 288025
HEADER_BYTES = 281
ROWS = 1024
# Field names exactly as in the PDS4 labels (the 'ABSOPRTION' typo is upstream).
FIELDS = [
    "SCAN INDEX",
    "SCIENCE DIRECT ABSOPRTION",
    "SCIENCE LOW GAIN HARMONIC ABSORPTION SPECTRA",
    "SCIENCE HIGH GAIN HARMONIC ABSORPTION SPECTRA",
    "REFERENCE CELL DIRECT ABSOPRTION",
    "REFERENCE CELL LOW GAIN HARMONIC ABSORPTION SPECTRA",
    "REFERENCE CELL HIGH GAIN HARMONIC ABSORPTION SPECTRA",
]
# channel key -> 0-based field position in the table row
CHANNELS = {
    "science_direct": 1,
    "science_harm_lowgain": 2,
    "science_harm_highgain": 3,
    "reference_direct": 4,
    "reference_harm_lowgain": 5,
    "reference_harm_highgain": 6,
}
# CH4 (3.27 um laser) reference-cell harmonic channels are a flat ADC floor
# (about 157-176 counts, 6-12 distinct values per scan) and are not emitted.
GAS_CHANNELS = {
    "co2": list(CHANNELS),
    "h2o": list(CHANNELS),
    "ch4": ["science_direct", "science_harm_lowgain", "science_harm_highgain", "reference_direct"],
}
LASER_UM = {"co2": 2.78, "h2o": 2.78, "ch4": 3.27}
MIN_DISTINCT = 16
MAX_DOMINANT_FRACTION = 0.5
MAX_CONTENT_REJECT_FRACTION = 0.01
# Whole products whose .tab bytes repeat an earlier product (sources.tsv order)
# are dropped; first occurrence kept. Upstream: eid25574 stores every CO2 scan
# twice (002=001, 004=003, ... 120=119) and eid25698's 59 CO2 tables are byte
# copies of eid25692's (labels say sol 3542 vs 3508). Pinned so an upstream
# change is noticed.
EXPECTED_DUPLICATE_PRODUCTS = 119


def series_id(gas: str, channel: str) -> str:
    return f"tls_{gas}_{channel}_i16"


def all_series() -> list[tuple[str, str, str]]:
    return [(series_id(g, c), g, c) for g in ("co2", "h2o", "ch4") for c in GAS_CHANNELS[g]]


def read_sources(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def local_paths(download_dir: Path, row: dict) -> tuple[Path, Path]:
    d = download_dir / f"eid{row['eid']}"
    return d / f"{row['file_stem']}.tab", d / f"{row['file_stem']}.xml"


def check_label(xml_bytes: bytes, row: dict) -> dict:
    """Structural checks of the PDS4 label; raises ValueError (fatal)."""
    root = ET.fromstring(xml_bytes)

    def text(path: str) -> str:
        el = root.find(path, NS)
        if el is None or el.text is None:
            raise ValueError(f"label lacks {path}")
        return el.text.strip()

    lid = text("pds:Identification_Area/pds:logical_identifier")
    if lid != LID_PREFIX + row["product"]:
        raise ValueError(f"LID {lid}")
    if text("pds:Identification_Area/pds:version_id") != row["version_id"]:
        raise ValueError("version_id differs from inventory")
    fa = "pds:File_Area_Observational/"
    if text(fa + "pds:File/pds:file_name") != row["file_stem"] + ".tab":
        raise ValueError("file_name differs")
    if text(fa + "pds:Header/pds:offset") != "0" or text(fa + "pds:Header/pds:object_length") != str(HEADER_BYTES):
        raise ValueError("header geometry")
    t = fa + "pds:Table_Delimited/"
    if text(t + "pds:offset") != str(HEADER_BYTES) or text(t + "pds:records") != str(ROWS):
        raise ValueError("table offset/records")
    if text(t + "pds:field_delimiter") != "Comma" or text(t + "pds:record_delimiter") != "Carriage-Return Line-Feed":
        raise ValueError("delimiters")
    if text(t + "pds:Record_Delimited/pds:fields") != str(len(FIELDS)):
        raise ValueError("field count")
    fields = root.findall(t + "pds:Record_Delimited/pds:Field_Delimited", NS)
    names = [f.find("pds:name", NS).text.strip() for f in fields]
    if names != FIELDS:
        raise ValueError(f"field names {names}")
    for i, f in enumerate(fields, 1):
        if f.find("pds:field_number", NS).text.strip() != str(i) or f.find("pds:data_type", NS).text.strip() != "ASCII_Real":
            raise ValueError("field number/type")
    desc = root.find(".//msl:sam_experiment_description", NS)
    return {
        "sam_experiment_description": (desc.text or "").strip() if desc is not None else "",
        "sol": text("pds:Observation_Area/pds:Mission_Area/msl:MSL_Parameters/msl:Observation_Information/msl:sol_number"),
        "start_date_time": text("pds:Observation_Area/pds:Time_Coordinates/pds:start_date_time"),
    }


def expected_header() -> bytes:
    return (",".join(f'"{n}"' for n in FIELDS) + "\r\n").encode("ascii")


def check_header(raw: bytes) -> None:
    """Fatal checks: size and header row (wrong payload otherwise)."""
    if len(raw) != TAB_BYTES:
        raise ValueError(f"size {len(raw)}")
    if raw[:HEADER_BYTES] != expected_header():
        raise ValueError("header row differs from label field list")


def parse_body(raw: bytes) -> list[list[int]]:
    """Content checks; raises ContentError for a non-conforming table body.

    Returns the six ADC columns (SCAN INDEX validated, then discarded)."""
    body = raw[HEADER_BYTES:]
    if not body.endswith(b"\r\n"):
        raise ContentError("body not CRLF terminated")
    lines = body[:-2].split(b"\r\n")
    if len(lines) != ROWS:
        raise ContentError(f"{len(lines)} rows")
    cols: list[list[int]] = [[] for _ in range(6)]
    for i, line in enumerate(lines):
        toks = line.split(b",")
        if len(toks) != len(FIELDS):
            raise ContentError(f"row {i}: {len(toks)} fields")
        vals = []
        for tok in toks:
            s = tok.strip(b" ")
            digits = s[1:] if s[:1] == b"-" else s
            if not digits or not digits.isdigit():
                raise ContentError(f"row {i}: non-integer token {tok!r}")
            vals.append(int(s))
        if vals[0] != i:
            raise ContentError(f"row {i}: SCAN INDEX {vals[0]}")
        for k in range(6):
            v = vals[k + 1]
            if v < -32768 or v > 32767:
                raise ContentError(f"row {i}: value {v} outside int16")
            cols[k].append(v)
    return cols


class ContentError(ValueError):
    pass


def quality(values: list[int]) -> tuple[bool, dict]:
    c = Counter(values)
    dom = c.most_common(1)[0][1] / len(values)
    stats = {"distinct": len(c), "dominant_fraction": round(dom, 6), "min": min(values), "max": max(values)}
    ok = len(c) >= MIN_DISTINCT and dom <= MAX_DOMINANT_FRACTION
    return ok, stats


def to_le_int16(values: list[int]) -> bytes:
    a = array("h", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()
