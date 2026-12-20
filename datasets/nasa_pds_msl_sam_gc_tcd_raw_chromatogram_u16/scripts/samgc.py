"""Shared helpers for nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16 (download validation and build).

verify_gc.py deliberately does not import this module.
"""
from __future__ import annotations

import array
import csv
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16"
SERIES_ID = "gc1_tcd_low_gain_u16"
LID_PREFIX = "urn:nasa:pds:msl_sam:data_level0:"
RECORD_BYTES = 46
HEADER = b'         TIME,  GC1,  GC2,  GC3,"TCD OFFSET"\r\n'
# Byte layout of one 46-byte record (PDS3 label START_BYTE/BYTES, 0-based here):
# TIME [0:13], ',' 13, GC1 [14:19], ',' 19, GC2 [20:25], ',' 25, GC3 [26:31],
# ',' 31, TCD OFFSET [32:44], CRLF [44:46].
COMMAS = (13, 19, 25, 31)
GC1_SLICE = slice(14, 19)
TIME_SLICE = slice(0, 13)
# Quality rule (drop the whole run, listed in build_summary.json): a run whose
# most frequent GC1 value covers more than half of its records (TCD disabled,
# all-zero or pinned at ADC saturation) or which has fewer than MIN_DISTINCT
# distinct GC1 values carries no chromatogram.
MAX_DOMINANT_FRACTION = 0.5
MIN_DISTINCT = 64
_INT = re.compile(rb"^ *\d{1,5}$")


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
    checks = {
        "PDS_VERSION_ID": "PDS3",
        "DATA_SET_ID": "MSL-M-SAM-2-RDR-L0-V1.0",
        "PRODUCT_ID": r["file_stem"].upper(),
        "MSL:SAM_EXPERIMENT_ID": r["eid"],
        "PLANET_DAY_NUMBER": r["sol"],
        "MSL:SAM_GC_COLUMN_NUMBER": r["gc_column"],
        "MSL:SAM_GC_COLUMN_DESCRIPTION": r["gc_column_description"],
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
    names = re.findall(r"^\s*NAME\s*=\s*(\"[^\"]*\"|\S+)", t, re.M)
    if [n.strip('"') for n in names] != ["TIME", "GC1", "GC2", "GC3", "TCD OFFSET"]:
        raise TableError(f"label column names {names}")
    gc1 = re.search(r"NAME\s*=\s*GC1\s.*?START_BYTE\s*=\s*(\d+)\s.*?BYTES\s*=\s*(\d+)", t, re.S)
    if not gc1 or gc1.groups() != ("15", "5"):
        raise TableError("GC1 column geometry differs from START_BYTE 15 / BYTES 5")
    return {
        "sam_experiment_description": k("MSL:SAM_EXPERIMENT_DESCRIPTION"),
        "start_time": k("START_TIME"),
        "stop_time": k("STOP_TIME"),
        "spacecraft_clock_start": k("SPACECRAFT_CLOCK_START_COUNT"),
    }


def parse_table(raw: bytes, file_records: int) -> tuple[array.array, list[float]]:
    """Parse a whole gc__rawxxxx table; return (GC1 uint16 array, TIME list).

    Any structural or value defect raises TableError (fatal upstream)."""
    if len(raw) != file_records * RECORD_BYTES:
        raise TableError(f"size {len(raw)} != FILE_RECORDS {file_records} x {RECORD_BYTES} (truncated?)")
    if raw[:RECORD_BYTES] != HEADER:
        raise TableError(f"header {raw[:RECORD_BYTES]!r}")
    gc1 = array.array("H")
    times: list[float] = []
    mv = memoryview(raw)
    for i in range(1, file_records):
        rec = bytes(mv[i * RECORD_BYTES:(i + 1) * RECORD_BYTES])
        if rec[44:46] != b"\r\n" or any(rec[c] != 0x2C for c in COMMAS):
            raise TableError(f"record {i}: bad layout {rec!r}")
        tok = rec[GC1_SLICE]
        if not _INT.match(tok):
            raise TableError(f"record {i}: GC1 token {tok!r} is not an unsigned integer")
        v = int(tok)
        if v > 65535:
            raise TableError(f"record {i}: GC1 {v} outside uint16")
        gc1.append(v)
        times.append(float(rec[TIME_SLICE]))
    return gc1, times


def cadence(times: list[float]) -> dict:
    out = {"dt_0.01s": 0, "dt_0.1s": 0, "dt_1s": 0, "dt_other": 0, "non_increasing": 0}
    for a, b in zip(times, times[1:]):
        d = round(b - a, 3)
        if d <= 0:
            out["non_increasing"] += 1
        if d == 0.01:
            out["dt_0.01s"] += 1
        elif d == 0.1:
            out["dt_0.1s"] += 1
        elif d == 1.0:
            out["dt_1s"] += 1
        else:
            out["dt_other"] += 1
    return out


def quality(values: array.array) -> tuple[bool, dict]:
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    dom_v, dom_c = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    stats = {
        "min": min(values),
        "max": max(values),
        "distinct": len(counts),
        "dominant_value": dom_v,
        "dominant_fraction": round(dom_c / len(values), 6),
        "zero_count": counts.get(0, 0),
        "saturated_count": counts.get(65535, 0),
    }
    ok = dom_c / len(values) <= MAX_DOMINANT_FRACTION and len(counts) >= MIN_DISTINCT
    return ok, stats


def to_le_u16(values: array.array) -> bytes:
    out = array.array("H", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()
