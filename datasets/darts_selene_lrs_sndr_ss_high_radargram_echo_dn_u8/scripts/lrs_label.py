#!/usr/bin/env python3
"""PDS3 label parsing and product-selection criteria for SELENE LRS SS-high v2.0.

Shared by discover.py (selection), lrs_ss.py (download checks and build).
verify_lrs.py deliberately does NOT import this module; it has its own parser.
"""
import re

DATASET_ID = "darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8"
SERIES_ID = "lrs_ss_high_echo_dn_u8"
BASE = "https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-5-sndr-ss-high-v2.0"
DATA_SET_ID = "SLN-L-LRS-5-SNDR-SS-HIGH-V2.0"

# Selection criteria (one regime): full 10-minute SDR-W frames, 8-bit unsigned,
# and a narrow per-product dB stretch window.
LINE_SAMPLES = 12000          # pulses per product (600 s x 20 Hz)
HEADER_BYTES_PER_PULSE = 41   # HEADER container BYTES
HEADER_RECORDS = 41           # 41 x LINE_SAMPLES bytes == 41 records of RECORD_BYTES
IMAGE_RECORD = HEADER_RECORDS + 1
PMIN_WINDOW = (-206.0, -199.0)   # dBW/m^2, inclusive
PMAX_WINDOW = (-80.0, -70.0)     # dBW/m^2, inclusive

_NOTE_RE = re.compile(r"Pmax\s*=\s*(-?\d+(?:\.\d+)?)\s*,\s*Pmin\s*=\s*(-?\d+(?:\.\d+)?)")


def _strip_quoted(text):
    """Replace every double-quoted string (possibly multi-line) with a placeholder,
    returning (text_without_strings, list_of_strings)."""
    out, strings, i = [], [], 0
    while True:
        j = text.find('"', i)
        if j < 0:
            out.append(text[i:])
            break
        k = text.find('"', j + 1)
        if k < 0:
            raise ValueError("unterminated quoted string in label")
        out.append(text[i:j])
        out.append(f"__Q{len(strings)}__")
        strings.append(text[j + 1:k])
        i = k + 1
    return "".join(out), strings


def _parse_clean(text):
    body, strings = _strip_quoted(text.replace("\r\n", "\n"))
    top, image, container = {}, {}, {}
    stack = []
    for raw in body.split("\n"):
        line = raw.strip()
        if not line or line == "END":
            continue
        m = re.match(r"^(\^?[A-Z_]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        q = re.fullmatch(r"__Q(\d+)__", val)
        if q:
            val = strings[int(q.group(1))]
        if key == "OBJECT":
            stack.append(val)
            continue
        if key == "END_OBJECT":
            if not stack or stack[-1] != val:
                raise ValueError(f"unbalanced END_OBJECT {val!r} for {stack!r}")
            stack.pop()
            continue
        if not stack:
            top[key] = val
        elif stack == ["IMAGE"]:
            image[key] = val
        elif stack == ["CONTAINER"]:
            container[key] = val
    if stack:
        raise ValueError(f"unclosed OBJECT blocks {stack!r}")
    return top, image, container, strings


def _int(d, k):
    if k not in d:
        raise ValueError(f"missing {k}")
    return int(d[k])


def label_info(text):
    """Extract the fields this recipe uses. Raises ValueError on structural problems."""
    top, image, container, strings = _parse_clean(text)
    ptr = top.get("^IMAGE", "")
    m = re.fullmatch(r"\(\s*__Q(\d+)__\s*,\s*(\d+)\s*\)", ptr)
    if not m:
        raise ValueError(f"bad ^IMAGE pointer {ptr!r}")
    img_file = strings[int(m.group(1))]
    img_rec = int(m.group(2))
    note = image.get("NOTE", "")
    nm = _NOTE_RE.search(note)
    if not nm:
        raise ValueError("IMAGE NOTE lacks Pmax/Pmin")
    info = {
        "product_id": top.get("PRODUCT_ID"),
        "data_set_id": top.get("DATA_SET_ID"),
        "instrument_mode_id": top.get("INSTRUMENT_MODE_ID"),
        "record_type": top.get("RECORD_TYPE"),
        "record_bytes": _int(top, "RECORD_BYTES"),
        "file_records": _int(top, "FILE_RECORDS"),
        "image_file": img_file,
        "image_record": img_rec,
        "start_time": top.get("START_TIME"),
        "stop_time": top.get("STOP_TIME"),
        "start_lat": float(top.get("START_SUB_SPACECRAFT_LATITUDE", "nan")),
        "stop_lat": float(top.get("STOP_SUB_SPACECRAFT_LATITUDE", "nan")),
        "start_lon": float(top.get("START_SUB_SPACECRAFT_LONGITUDE", "nan")),
        "stop_lon": float(top.get("STOP_SUB_SPACECRAFT_LONGITUDE", "nan")),
        "header_bytes": _int(container, "BYTES"),
        "header_repetitions": _int(container, "REPETITIONS"),
        "bands": _int(image, "BANDS"),
        "lines": _int(image, "LINES"),
        "line_samples": _int(image, "LINE_SAMPLES"),
        "sample_bits": _int(image, "SAMPLE_BITS"),
        "sample_type": image.get("SAMPLE_TYPE"),
        "pmax": float(nm.group(1)),
        "pmin": float(nm.group(2)),
    }
    return info


def selection_failures(info):
    """Return a list of reasons the product is outside the pinned regime (empty = keep)."""
    bad = []
    if info["data_set_id"] != DATA_SET_ID:
        bad.append("data_set_id")
    if info["instrument_mode_id"] != "SDR-W":
        bad.append("mode")
    if info["record_type"] != "FIXED_LENGTH":
        bad.append("record_type")
    if info["line_samples"] != LINE_SAMPLES:
        bad.append(f"line_samples={info['line_samples']}")
    if info["record_bytes"] != LINE_SAMPLES:
        bad.append(f"record_bytes={info['record_bytes']}")
    if info["header_repetitions"] != info["line_samples"]:
        bad.append("repetitions!=line_samples")
    if info["header_bytes"] != HEADER_BYTES_PER_PULSE:
        bad.append("header_bytes")
    if info["image_record"] != IMAGE_RECORD:
        bad.append(f"image_record={info['image_record']}")
    if info["file_records"] != HEADER_RECORDS + info["lines"]:
        bad.append("file_records!=41+lines")
    if info["bands"] != 1 or info["sample_bits"] != 8 or info["sample_type"] != "LSB_UNSIGNED_INTEGER":
        bad.append("pixel_type")
    if not (PMIN_WINDOW[0] <= info["pmin"] <= PMIN_WINDOW[1]):
        bad.append(f"pmin={info['pmin']}")
    if not (PMAX_WINDOW[0] <= info["pmax"] <= PMAX_WINDOW[1]):
        bad.append(f"pmax={info['pmax']}")
    if info["product_id"] is None or info["image_file"] != info["product_id"] + ".img":
        bad.append("image_file")
    return bad
