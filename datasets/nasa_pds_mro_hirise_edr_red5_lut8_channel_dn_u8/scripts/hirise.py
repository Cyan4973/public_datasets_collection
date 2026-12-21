#!/usr/bin/env python3
"""Shared HiRISE EDR label parsing and IMAGE-object extraction (used by check_payload.py and build.py).

verify.py deliberately does not import this module.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

DATASET_ID = "nasa_pds_mro_hirise_edr_red5_lut8_channel_dn_u8"
SERIES_ID = "hirise_red5_ch0_bin2_lut8_dn_u8"
LABEL_BYTES = 32768
LINE_SAMPLES = 512
PREFIX = 18
SUFFIX = 16
RECORD = PREFIX + LINE_SAMPLES + SUFFIX
MISSING = 255
MAX_MISSING_FRACTION = 0.20
MIN_DISTINCT = 8
MIN_LINES = 2000
MAX_LINES = 50000

REQUIRED_KEYS = {
    "PDS_VERSION_ID": "PDS3",
    "LABEL_RECORDS": "32768 <BYTES>",
    "DATA_SET_ID": '"MRO-M-HIRISE-2-EDR-V1.0"',
    "INSTRUMENT_ID": '"HIRISE"',
    "TARGET_NAME": '"MARS"',
    "FILTER_NAME": '"RED"',
    "MRO:CHANNEL_NUMBER": "0",
    "MRO:BINNING": "2",
    "MRO:LOOKUP_TABLE_TYPE": '"STORED"',
    "MRO:STIMULATION_LAMP_FLAG": "(OFF, OFF, OFF)",
}
REQUIRED_IMAGE = {
    "LINE_SAMPLES": str(LINE_SAMPLES),
    "SAMPLE_BITS": "8",
    "SAMPLE_TYPE": "MSB_UNSIGNED_INTEGER",
    "MISSING_CONSTANT": "16#FF#",
    "LINE_PREFIX_BYTES": str(PREFIX),
    "LINE_SUFFIX_BYTES": str(SUFFIX),
}


class LabelError(ValueError):
    pass


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def label_text(raw: bytes) -> str:
    head = raw[:LABEL_BYTES]
    end = head.find(b"\r\nEND\r\n")
    if end < 0:
        raise LabelError("attached PDS3 label has no END statement within LABEL_RECORDS")
    return head[: end + 7].decode("ascii")


def _value(text: str, key: str) -> str | None:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    return m.group(1) if m else None


def _object(text: str, name: str) -> str:
    m = re.search(r"^OBJECT\s*=\s*" + name + r"\s*$(.*?)^END_OBJECT\s*=\s*" + name + r"\s*$",
                  text, re.M | re.S)
    if not m:
        raise LabelError(f"label has no OBJECT = {name}")
    return m.group(1)


def _pointer(text: str, key: str) -> int:
    v = _value(text, key)
    m = re.fullmatch(r"(\d+) <BYTES>", v or "")
    if not m:
        raise LabelError(f"{key} is not a byte pointer: {v!r}")
    return int(m.group(1))


def parse_label(raw: bytes, product_id: str) -> dict:
    text = label_text(raw)
    if _value(text, "PRODUCT_ID") != f'"{product_id}"':
        raise LabelError(f"PRODUCT_ID {_value(text, 'PRODUCT_ID')!r} != {product_id}")
    for key, want in REQUIRED_KEYS.items():
        if _value(text, key) != want:
            raise LabelError(f"{key} = {_value(text, key)!r}, required {want}")
    image = _object(text, "IMAGE")
    for key, want in REQUIRED_IMAGE.items():
        if _value(image, key) != want:
            raise LabelError(f"IMAGE.{key} = {_value(image, key)!r}, required {want}")
    lines = int(_value(image, "LINES") or "0")
    if not MIN_LINES <= lines <= MAX_LINES:
        raise LabelError(f"IMAGE.LINES = {lines} outside [{MIN_LINES}, {MAX_LINES}]")
    gap_rows = int(_value(_object(text, "GAP_TABLE"), "ROWS") or "-1")
    if gap_rows < 0:
        raise LabelError("GAP_TABLE ROWS missing")
    image_ptr = _pointer(text, "^IMAGE")
    gap_ptr = _pointer(text, "^GAP_TABLE")
    if image_ptr <= LABEL_BYTES or gap_ptr != image_ptr + lines * RECORD:
        raise LabelError(f"inconsistent pointers ^IMAGE={image_ptr} ^GAP_TABLE={gap_ptr} LINES={lines}")
    return {
        "lines": lines,
        "image_offset": image_ptr,
        "gap_offset": gap_ptr,
        "gap_rows": gap_rows,
        "expected_size": (image_ptr - 1) + lines * RECORD + gap_rows * 8,
        "observation_id": (_value(text, "OBSERVATION_ID") or "").strip('"'),
        "tdi": int(_value(text, "MRO:TDI") or "0"),
        "lut_number": int(_value(text, "MRO:LOOKUP_TABLE_NUMBER") or "-1"),
        "start_time": _value(text, "START_TIME") or "",
        "orbit_number": int(_value(text, "ORBIT_NUMBER") or "0"),
        "rationale": (_value(text, "RATIONALE_DESC") or "").strip('"'),
    }


def pixel_bytes_before(x: int, lines: int) -> int:
    """Number of IMAGE pixel bytes in the first x bytes of the IMAGE record area."""
    x = max(0, min(x, lines * RECORD))
    full, rem = divmod(x, RECORD)
    return full * LINE_SAMPLES + max(0, min(rem - PREFIX, LINE_SAMPLES))


def decode(raw: bytes, product_id: str) -> tuple[bytes, dict]:
    """Return (row-major uint8 IMAGE pixels, stats). Raises LabelError on any structural deviation."""
    info = parse_label(raw, product_id)
    if len(raw) != info["expected_size"]:
        raise LabelError(f"file size {len(raw)} != label layout {info['expected_size']}")
    lines = info["lines"]
    base = info["image_offset"] - 1
    pixels = b"".join(raw[base + i * RECORD + PREFIX: base + i * RECORD + PREFIX + LINE_SAMPLES]
                      for i in range(lines))
    # Every GAP_TABLE byte range lying inside IMAGE pixel bytes must be 0xFF.
    gap_px = 0
    g0 = info["gap_offset"] - 1
    for r in range(info["gap_rows"]):
        s = int.from_bytes(raw[g0 + 8 * r: g0 + 8 * r + 4], "big")
        e = int.from_bytes(raw[g0 + 8 * r + 4: g0 + 8 * r + 8], "big")
        if not 0 <= s <= e <= len(raw):
            raise LabelError(f"GAP_TABLE row {r} out of range: [{s}, {e})")
        for pos in range(max(s, base), min(e, base + lines * RECORD)):
            rel = (pos - base) % RECORD
            if PREFIX <= rel < PREFIX + LINE_SAMPLES:
                gap_px += 1
                if raw[pos] != MISSING:
                    raise LabelError(f"GAP_TABLE byte {pos} is {raw[pos]}, not 0xFF")
    counts = [0] * 256
    for i in range(0, len(pixels), 1 << 20):
        chunk = pixels[i: i + (1 << 20)]
        for v in range(256):
            c = chunk.count(v)
            if c:
                counts[v] += c
    n = len(pixels)
    valid = [v for v in range(255) if counts[v]]
    stats = {
        **info,
        "value_count": n,
        "missing_count": counts[MISSING],
        "missing_fraction": round(counts[MISSING] / n, 6),
        "gap_table_pixels": gap_px,
        "distinct_values": sum(1 for c in counts if c),
        "minimum": min(v for v in range(256) if counts[v]),
        "maximum": max(v for v in range(256) if counts[v]),
        "valid_minimum": min(valid) if valid else None,
        "valid_maximum": max(valid) if valid else None,
        "mode_share": round(max(counts) / n, 6),
        "histogram": counts,
    }
    return pixels, stats


def excluded_reason(stats: dict) -> str | None:
    if stats["missing_fraction"] >= MAX_MISSING_FRACTION:
        return f"missing_fraction {stats['missing_fraction']} >= {MAX_MISSING_FRACTION}"
    if stats["distinct_values"] < MIN_DISTINCT:
        return f"distinct_values {stats['distinct_values']} < {MIN_DISTINCT}"
    return None
