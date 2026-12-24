#!/usr/bin/env python3
"""Shared helpers for the LCROSS NIR1 RAW frame recipe (pure standard library).

Used by discover.py, check_payload.py and build.py. verify.py deliberately does
NOT import this module; it re-implements index parsing (csv module), label
parsing and the exclusion rule independently.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

DATASET_ID = "nasa_pds_lcross_nir1_raw_video_frames_u8"
SERIES_ID = "nir1_raw_dn_u8"
BASE_URL = "https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001"

LINES = 486
LINE_SAMPLES = 720
FRAME_BYTES = LINES * LINE_SAMPLES  # 349,920

# Pinned volume-level resources (probed 2026-12-24; Last-Modified 2010-06-09).
INDEX_TAB = {"name": "NIR1_RAW_INDEX.TAB", "size": 691476,
             "sha256": "934990e5f435c04a8960b36bca54a08f8d12fc324ce5f6dc2e8eabc7c316907d"}
INDEX_LBL = {"name": "NIR1_RAW_INDEX.LBL", "size": 4413,
             "sha256": "173d0f8b50649595478a45b78320d0b486d8e2db65da3006d1128530b37af244"}
DS_CAT = {"name": "NIR1_RAW_DS.CAT", "size": 11289,
          "sha256": "d99e09328924f713e9619d5ecb208a7209cf79c20d02fb90c2780827396da9f7"}

INDEX_ROWS = 1987
EXCLUDED_TARGETS = {"TEST_IMAGE"}
KEPT_TARGETS = {"MOON", "EARTH"}
THIN_STRIDE = 2  # keep positions 0, 2, 4, ... of the time-ordered science rows
EXPECTED_SCIENCE_ROWS = 1899
EXPECTED_SELECTED = 950

# Exclusion rule (build.py; re-implemented in verify.py).
DOMINANT_LIMIT = 0.80   # drop a frame when one DN value covers >= 80% of its pixels
MIN_DISTINCT = 8        # drop a frame with fewer than 8 distinct DN values

SOURCES_COLUMNS = ["seq", "start_time", "mission_phase", "target_name", "product_id",
                   "img_url", "img_size", "img_sha256", "lbl_url", "lbl_sha256"]


def parse_index_label(lbl_path: Path) -> dict[str, tuple[int, int]]:
    """Return {column NAME: (start_byte 1-based, bytes)} from the PDS3 index label."""
    text = lbl_path.read_text(encoding="ascii")
    cols = {}
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        name = re.search(r"\bNAME\s*=\s*(\S+)", block).group(1)
        start = int(re.search(r"START_BYTE\s*=\s*(\d+)", block).group(1))
        nbytes = int(re.search(r"\bBYTES\s*=\s*(\d+)", block).group(1))
        cols[name] = (start, nbytes)
    row_bytes = int(re.search(r"ROW_BYTES\s*=\s*(\d+)", text).group(1))
    rows = int(re.search(r"\bROWS\s*=\s*(\d+)", text).group(1))
    if row_bytes != 348 or rows != INDEX_ROWS or len(cols) != 13:
        raise SystemExit(f"unexpected index label layout row_bytes={row_bytes} rows={rows} cols={len(cols)}")
    return cols


def parse_index(tab_path: Path, lbl_path: Path) -> list[dict]:
    """Fixed-width parse of NIR1_RAW_INDEX.TAB using the label's START_BYTE/BYTES."""
    cols = parse_index_label(lbl_path)
    raw = tab_path.read_bytes()
    if len(raw) != INDEX_ROWS * 348:
        raise SystemExit(f"index size {len(raw)} != {INDEX_ROWS} x 348")
    rows = []
    for i in range(INDEX_ROWS):
        rec = raw[i * 348:(i + 1) * 348].decode("ascii")
        if not rec.endswith("\r\n"):
            raise SystemExit(f"index row {i} does not end with CRLF")
        row = {}
        for name, (start, nbytes) in cols.items():
            row[name] = rec[start - 1:start - 1 + nbytes].strip()
        rows.append(row)
    return rows


def select(rows: list[dict]) -> list[dict]:
    """Deterministic selection: drop TEST_IMAGE rows, time-order, keep every 2nd."""
    sci = [r for r in rows if r["TARGET_NAME"] not in EXCLUDED_TARGETS]
    for r in sci:
        if r["TARGET_NAME"] not in KEPT_TARGETS or r["INSTRUMENT_ID"] != "NIR1" \
                or r["DATA_SET_ID"] != "LCROSS-E/L-NIR1-2-RAW-V1.0" or not r["FILE_NAME"].endswith(".LBL"):
            raise SystemExit(f"unexpected science index row {r}")
    sci.sort(key=lambda r: (r["START_TIME"], r["PRODUCT_ID"]))
    if len(sci) != EXPECTED_SCIENCE_ROWS:
        raise SystemExit(f"expected {EXPECTED_SCIENCE_ROWS} science rows, found {len(sci)}")
    if len({r["PRODUCT_ID"] for r in sci}) != len(sci):
        raise SystemExit("duplicate PRODUCT_ID among science rows")
    chosen = sci[::THIN_STRIDE]
    if len(chosen) != EXPECTED_SELECTED:
        raise SystemExit(f"expected {EXPECTED_SELECTED} selected rows, found {len(chosen)}")
    out = []
    for seq, r in enumerate(chosen):
        stem = r["FILE_NAME"][:-4]
        if stem != r["PRODUCT_ID"]:
            raise SystemExit(f"FILE_NAME/PRODUCT_ID mismatch {r}")
        path = r["PATH_NAME"].rstrip("/")
        out.append({
            "seq": str(seq),
            "start_time": r["START_TIME"],
            "mission_phase": r["MISSION_PHASE_NAME"],
            "target_name": r["TARGET_NAME"],
            "product_id": stem,
            "img_url": f"{BASE_URL}/{path}/{stem}.IMG",
            "img_size": str(FRAME_BYTES),
            "img_sha256": "",
            "lbl_url": f"{BASE_URL}/{path}/{stem}.LBL",
            "lbl_sha256": "",
        })
    return out


def read_sources(path: Path) -> list[dict]:
    with open(path, newline="", encoding="ascii") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCES_COLUMNS:
        raise SystemExit(f"bad sources.tsv header in {path}")
    return rows


def write_sources(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="ascii") as fh:
        w = csv.DictWriter(fh, fieldnames=SOURCES_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def parse_frame_label(text: str) -> dict[str, str]:
    """Flat KEY = VALUE parse of a detached PDS3 frame label (no nested objects needed)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*\^?([A-Z0-9_:]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) not in out:
            out[m.group(1)] = m.group(2).strip('"')
        if line.strip() == "END":
            break
    return out


def check_frame_label(lab: dict[str, str], src: dict) -> dict:
    """Validate a frame label against the pinned layout and the index row; return label metadata."""
    expect = {
        "PDS_VERSION_ID": "PDS3",
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": "720",
        "FILE_RECORDS": "486",
        "IMAGE": f"{src['product_id']}.IMG",
        "DATA_SET_ID": "LCROSS-E/L-NIR1-2-RAW-V1.0",
        "PRODUCT_ID": src["product_id"],
        "PRODUCT_TYPE": "RAW_IMAGE",
        "INSTRUMENT_ID": "NIR1",
        "INSTRUMENT_NAME": "NEAR INFRARED CAMERA 1",
        "MISSION_PHASE_NAME": src["mission_phase"],
        "TARGET_NAME": src["target_name"],
        "LCROSS:NIR_ENHANCEMENT_MODE": "OFF",
        "BANDS": "1",
        "LINES": str(LINES),
        "LINE_SAMPLES": str(LINE_SAMPLES),
        "SAMPLE_TYPE": "MSB_UNSIGNED_INTEGER",
        "SAMPLE_BITS": "8",
        "OFFSET": "0",
        "SCALING_FACTOR": "1",
    }
    for key, val in expect.items():
        if lab.get(key) != val:
            raise SystemExit(f"{src['product_id']}.LBL: {key}={lab.get(key)!r}, expected {val!r}")
    if lab.get("START_TIME", "")[:19] != src["start_time"][:19]:
        raise SystemExit(f"{src['product_id']}.LBL: START_TIME {lab.get('START_TIME')} vs index {src['start_time']}")
    return {
        "nir_opr": int(lab["LCROSS:NIR_OPR"]),
        "nir_integration_time_us": int(lab["LCROSS:NIR_INTEGRATION_TIME"]),
        "nir_gain_e_per_dn": int(lab["LCROSS:NIR_GAIN"]),
        "instrument_temperature_c": float(lab["INSTRUMENT_TEMPERATURE"]),
    }


def frame_stats(data: bytes) -> dict:
    hist = [0] * 256
    for v, n in _counts(data).items():
        hist[v] = n
    nz = [v for v in range(256) if hist[v]]
    top = max(range(256), key=lambda v: (hist[v], -v))
    return {
        "min": nz[0],
        "max": nz[-1],
        "distinct_values": len(nz),
        "dominant_value": top,
        "dominant_fraction": hist[top] / len(data),
        "histogram": hist,
    }


def _counts(data: bytes) -> dict[int, int]:
    import collections
    return collections.Counter(data)


def excluded_reason(stats: dict) -> str:
    if stats["dominant_fraction"] >= DOMINANT_LIMIT:
        return f"dominant_value_{stats['dominant_value']}_fraction_{stats['dominant_fraction']:.4f}"
    if stats["distinct_values"] < MIN_DISTINCT:
        return f"distinct_values_{stats['distinct_values']}"
    return ""
