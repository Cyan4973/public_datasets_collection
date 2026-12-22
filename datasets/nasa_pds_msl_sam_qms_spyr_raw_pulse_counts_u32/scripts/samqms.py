"""Shared helpers for nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32 (download validation and build).

verify_qms.py deliberately does not import this module.
"""
from __future__ import annotations

import array
import csv
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32"
SERIES_ID = "qms_pulse_counter_u32"
LID_PREFIX = "urn:nasa:pds:msl_sam:data_level0:"
RECORD_BYTES = 65
HEADER = b'         TIME,"DAC ID","DAC VALUE","PULSE COUNTER","RF COUNTER"\r\n'
# Byte layout of one 65-byte record (PDS3 label START_BYTE/BYTES, 0-based here):
# TIME [0:13] ',' 13, DAC ID [14:22] ',' 22, DAC VALUE [23:34] ',' 34,
# PULSE COUNTER [35:50] ',' 50, RF COUNTER [51:63], CRLF [63:65].
TIME_SLICE = (0, 13)
DAC_ID_SLICE = (14, 22)
PULSE_SLICE = (35, 50)
# Every record: fixed comma/CRLF positions; PULSE COUNTER right-aligned
# unsigned decimal digits filling exactly 15 bytes. Other columns may hold any
# non-separator text here (they are not emitted), DAC ID is parsed separately.
_RECORD = rb"[^,\r\n]{13},[^,\r\n]{8},[^,\r\n]{11},(?= *\d+,)[ \d]{15},[^,\r\n]{12}\r\n"
_BODY = re.compile(rb"(?:" + _RECORD + rb")*")
U32_LIMIT = 1 << 32
U32_TYPECODE = "I" if array.array("I").itemsize == 4 else "L"
# Dead-run rule (drop the whole experiment, listed in build_summary.json): a
# run whose PULSE COUNTER is zero in more than MAX_ZERO_FRACTION of its records
# or which has fewer than MIN_DISTINCT distinct values never recorded a mass
# scan (QMS idle / not used for that run).
MAX_ZERO_FRACTION = 0.95
MIN_DISTINCT = 100


class TableError(ValueError):
    pass


def read_sources(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def local_paths(ddir: Path, r: dict) -> tuple[Path, Path]:
    d = ddir / f"eid{r['eid']}"
    return d / f"{r['file_stem']}.tab", d / f"{r['file_stem']}.lbl"


def label_keyword(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(\"[^\"]*\"|\S+)", text, re.M)
    if not m:
        raise TableError(f"label keyword {key} missing")
    return re.sub(r"\s+", " ", m.group(1).strip('"')).strip()


def check_label(raw: bytes, r: dict) -> dict:
    """Validate a PDS3 label against the pinned source row; return metadata."""
    t = raw.decode("ascii")
    k = lambda key: label_keyword(t, key)  # noqa: E731
    # Two recently regenerated labels (eid25117 v2.0, eid25839 v1.0; created
    # 2026-10/11) say PDS_VERSION_ID = PDS4 although they are ODL (PDS3-syntax)
    # labels with the same keywords; accept either value, everything else
    # below is still enforced.
    if k("PDS_VERSION_ID") not in ("PDS3", "PDS4"):
        raise TableError(f"label PDS_VERSION_ID={k('PDS_VERSION_ID')!r}, expected 'PDS3' (or mis-tagged 'PDS4')")
    checks = {
        "DATA_SET_ID": "MSL-M-SAM-2-RDR-L0-V1.0",
        "INSTRUMENT_ID": "SAM",
        "PRODUCT_ID": r["file_stem"].upper(),
        "MSL:SAM_EXPERIMENT_ID": r["eid"],
        "PLANET_DAY_NUMBER": r["sol"],
        "MSL:SAM_EXPERIMENT_DESCRIPTION": r["experiment_description"],
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": str(RECORD_BYTES),
        "FILE_RECORDS": r["file_records"],
        "ROWS": str(int(r["file_records"]) - 1),
        "ROW_BYTES": str(RECORD_BYTES),
        "COLUMNS": "5",
    }
    for key, want in checks.items():
        if k(key) != want:
            raise TableError(f"label {key}={k(key)!r}, expected {want!r}")
    names = [n.strip('"') for n in re.findall(r"^\s*NAME\s*=\s*(\"[^\"]*\"|\S+)", t, re.M)]
    if names != ["TIME", "DAC ID", "DAC VALUE", "PULSE COUNTER", "RF COUNTER"]:
        raise TableError(f"label column names {names}")
    pc = re.search(r'NAME\s*=\s*"PULSE COUNTER"\s.*?DATA_TYPE\s*=\s*(\S+)\s.*?START_BYTE\s*=\s*(\d+)\s.*?BYTES\s*=\s*(\d+)', t, re.S)
    if not pc or pc.groups() != ("ASCII_INTEGER", "36", "15"):
        raise TableError("PULSE COUNTER column differs from ASCII_INTEGER START_BYTE 36 / BYTES 15")
    return {
        "sam_experiment_description": k("MSL:SAM_EXPERIMENT_DESCRIPTION"),
        "start_time": k("START_TIME"),
        "stop_time": k("STOP_TIME"),
        "spacecraft_clock_start": k("SPACECRAFT_CLOCK_START_COUNT"),
        "spacecraft_clock_stop": k("SPACECRAFT_CLOCK_STOP_COUNT"),
    }


def parse_table(raw: bytes, file_records: int) -> tuple[array.array, dict]:
    """Parse a whole rawqmsx table; return (PULSE COUNTER uint32 array, info).

    Any structural or value defect raises TableError (fatal upstream)."""
    if len(raw) != file_records * RECORD_BYTES:
        raise TableError(f"size {len(raw)} != FILE_RECORDS {file_records} x {RECORD_BYTES} (truncated?)")
    if raw[:RECORD_BYTES] != HEADER:
        raise TableError(f"header {raw[:RECORD_BYTES]!r}")
    m = _BODY.match(raw, RECORD_BYTES)
    if m is None or m.end() != len(raw):
        bad = ((m.end() if m else RECORD_BYTES) - RECORD_BYTES) // RECORD_BYTES + 1
        rec = raw[bad * RECORD_BYTES:(bad + 1) * RECORD_BYTES]
        raise TableError(f"record {bad}: bad layout or non-integer PULSE COUNTER {rec!r}")
    n = file_records - 1
    body = raw
    offsets = range(RECORD_BYTES, file_records * RECORD_BYTES, RECORD_BYTES)
    a, b = PULSE_SLICE
    pulse = array.array(U32_TYPECODE)
    vals = [int(body[o + a:o + b]) for o in offsets]
    big = [v for v in vals if v >= U32_LIMIT]
    if big:
        raise TableError(f"PULSE COUNTER {big[0]} does not fit uint32")
    pulse.extend(vals)
    da, db = DAC_ID_SLICE
    dac: dict[int, int] = {}
    try:
        for o in offsets:
            d = int(body[o + da:o + db])
            dac[d] = dac.get(d, 0) + 1
    except ValueError as e:
        raise TableError(f"non-integer DAC ID: {e}")
    ta, tb = TIME_SLICE
    info = {
        "first_sclk_time": float(body[RECORD_BYTES + ta:RECORD_BYTES + tb]) if n else None,
        "last_sclk_time": float(body[n * RECORD_BYTES + ta:n * RECORD_BYTES + tb]) if n else None,
        "dac_id_counts": {str(key): dac[key] for key in sorted(dac)},
    }
    return pulse, info


def quality(values: array.array) -> tuple[bool, dict]:
    n = len(values)
    distinct = set(values)
    zeros = values.count(0)
    gt16 = sum(1 for v in values if v > 65535)
    stats = {
        "min": min(values) if n else None,
        "max": max(values) if n else None,
        "distinct": len(distinct),
        "zero_count": zeros,
        "zero_fraction": round(zeros / n, 6) if n else 1.0,
        "gt_65535_count": gt16,
        "gt_65535_fraction": round(gt16 / n, 6) if n else 0.0,
    }
    ok = n > 0 and zeros / n <= MAX_ZERO_FRACTION and len(distinct) >= MIN_DISTINCT
    return ok, stats


def to_le_u32(values: array.array) -> bytes:
    out = array.array(values.typecode, values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()
