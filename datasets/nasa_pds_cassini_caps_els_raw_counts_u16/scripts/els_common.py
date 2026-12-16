#!/usr/bin/env python3
"""Shared PDS3 label / FMT parsing helpers for the Cassini CAPS ELS recipe.

Pure standard library. Used by discover.py, validate_product.py and build.py.
verify.py deliberately does NOT import this module (independent re-decode).
"""
from __future__ import annotations

import re

DATASET_ID = "nasa_pds_cassini_caps_els_raw_counts_u16"
SERIES_ID = "cassini_caps_els_anode_counts_u16"
VOLUME_URL = "https://pds-ppi.igpp.ucla.edu/data/CO-E_J_S_SW-CAPS-2-UNCALIBRATED-V1.0"
RECORD_BYTES = 40
FILL = 65535
KEEP_COLLAPSE_FLAG = 3
MIN_FLAG3_SHARE = 0.95
MIN_ROWS = 50_000
# Liveness: products where the instrument idled (kept rows whose 8 anodes are
# all 0, e.g. ELS_200501606_U1 with energy step fixed at 31) are rejected when
# such rows reach this share of the kept rows.
MAX_ZERO_ROW_SHARE = 0.5

# Column layout every referenced ELS_U<n>.FMT must declare (name, start_byte,
# bytes, data_type, items). U1/U2/U3 differ only in descriptions and
# VALID_*/MISSING_CONSTANT keywords on the housekeeping columns.
EXPECTED_LAYOUT = [
    ("B_CYCLE_NUMBER", 1, 2, "MSB_UNSIGNED_INTEGER", None),
    ("A_CYCLE_NUMBER", 3, 2, "MSB_UNSIGNED_INTEGER", None),
    ("TIME", 5, 8, "IEEE_REAL", None),
    ("TELEMETRY_MODE", 13, 1, "MSB_UNSIGNED_INTEGER", None),
    ("COLLAPSE_FLAG", 14, 1, "MSB_UNSIGNED_INTEGER", None),
    ("OFFSET_TIME", 15, 2, "MSB_UNSIGNED_INTEGER", None),
    ("FIRST_ENERGY_STEP", 17, 2, "MSB_UNSIGNED_INTEGER", None),
    ("LAST_ENERGY_STEP", 19, 2, "MSB_UNSIGNED_INTEGER", None),
    ("FIRST_AZIMUTH_VALUE", 21, 2, "MSB_UNSIGNED_INTEGER", None),
    ("LAST_AZIMUTH_VALUE", 23, 2, "MSB_UNSIGNED_INTEGER", None),
    ("DATA", 25, 16, "MSB_UNSIGNED_INTEGER", 8),
]


def _kv(text: str, key: str) -> str | None:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    if not m:
        return None
    return m.group(1).strip().strip('"').strip()


def parse_label(text: str) -> dict:
    """Return the fields of an ELS_*.LBL detached label the recipe relies on."""
    out = {
        "product_id": _kv(text, "PRODUCT_ID"),
        "record_type": _kv(text, "RECORD_TYPE"),
        "record_bytes": _kv(text, "RECORD_BYTES"),
        "file_records": _kv(text, "FILE_RECORDS"),
        "md5": _kv(text, "MD5_CHECKSUM"),
        "table": _kv(text, "^TABLE"),
        "structure": _kv(text, "^STRUCTURE"),
        "start_time": _kv(text, "START_TIME"),
        "stop_time": _kv(text, "STOP_TIME"),
        "target": _kv(text, "TARGET_NAME"),
        "dataset": _kv(text, "DATA_SET_ID"),
    }
    m = re.search(r"OBJECT\s*=\s*TABLE(.*?)END_OBJECT\s*=\s*TABLE", text, re.S)
    if not m:
        raise ValueError("label has no TABLE object")
    tbl = m.group(1)
    out["rows"] = _kv(tbl, "ROWS")
    out["row_bytes"] = _kv(tbl, "ROW_BYTES")
    out["interchange"] = _kv(tbl, "INTERCHANGE_FORMAT")
    for k in ("record_bytes", "file_records", "rows", "row_bytes"):
        if out[k] is None:
            raise ValueError(f"label lacks {k}")
        out[k] = int(out[k])
    if out["md5"] is None or not re.fullmatch(r"[0-9a-f]{32}", out["md5"]):
        raise ValueError("label lacks a valid MD5_CHECKSUM")
    return out


def check_label(lab: dict, product_id: str) -> None:
    if lab["product_id"] != product_id:
        raise ValueError(f"label PRODUCT_ID {lab['product_id']!r} != {product_id}")
    if lab["record_type"] != "FIXED_LENGTH" or lab["record_bytes"] != RECORD_BYTES or lab["row_bytes"] != RECORD_BYTES:
        raise ValueError("label is not FIXED_LENGTH 40-byte records")
    if lab["rows"] != lab["file_records"]:
        raise ValueError("label ROWS != FILE_RECORDS")
    if lab["interchange"] != "BINARY":
        raise ValueError("label TABLE is not BINARY")
    if lab["table"] != product_id + ".DAT":
        raise ValueError(f"label ^TABLE {lab['table']!r}")
    ver = product_id.rsplit("_", 1)[1]
    if lab["structure"] != f"ELS_{ver}.FMT":
        raise ValueError(f"label ^STRUCTURE {lab['structure']!r}")


def parse_fmt_layout(text: str) -> list[tuple]:
    cols = []
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        items = _kv(block, "ITEMS")
        cols.append((
            _kv(block, "NAME"),
            int(_kv(block, "START_BYTE")),
            int(_kv(block, "BYTES")),
            _kv(block, "DATA_TYPE"),
            int(items) if items is not None else None,
        ))
    return cols


def check_fmt(text: str) -> None:
    layout = parse_fmt_layout(text)
    if layout != EXPECTED_LAYOUT:
        raise ValueError(f"FMT column layout differs from expected: {layout}")
    data = re.search(r"NAME\s*=\s*DATA\b(.*?)END_OBJECT", text, re.S).group(1)
    if _kv(data, "MISSING_CONSTANT") != "65535" or _kv(data, "UNIT") != "COUNTS":
        raise ValueError("FMT DATA column lacks MISSING_CONSTANT 65535 / UNIT COUNTS")
