#!/usr/bin/env python3
"""Shared constants and pin loading for the CANOE Ouster OS1-128 ambient recipe."""
from __future__ import annotations

import csv
import re
from pathlib import Path

DATASET_ID = "canoe_ouster_os1_128_ambient_nir_u16"
SERIES_ID = "ouster_os1_128_ambient_nir_u16"
BUCKET_URL = "https://canoe-data.s3.us-west-2.amazonaws.com/"
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"

# CANOE lidar .bin = packed numpy structured array, one record per point
# (pycanoe DATA_REFERENCE.md load_lidar): x, y, z float64; intensity uint16;
# timestamp uint64 (microseconds); reflectivity uint16; ambient uint16.
RECORD_FMT = "<dddHQHH"
RECORD_SIZE = 38
OFF_TIMESTAMP = 26
OFF_AMBIENT = 36
ROWS = 128      # beams
COLS = 1024     # measurement columns per revolution (10 Hz, 1024 mode)
POINTS = ROWS * COLS            # 131,072
FILE_SIZE = POINTS * RECORD_SIZE  # 4,980,736
SAMPLE_BYTES = POINTS * 2         # 262,144

# Stored order (established from the data, checked on every scan): beam-major,
# point index = row * 1024 + column; every row carries the same 1024 column
# timestamps (strictly increasing over one ~0.1 s revolution), i.e. staggered
# measurement-block order, not destaggered. The file name timestamp equals the
# column timestamp of column floor(1024 / 2) - 1 = 511.
NAME_COLUMN = COLS // 2 - 1
REV_SPAN_MIN_US = 95_000
REV_SPAN_MAX_US = 105_000

PINNED_SCANS = 427
PINNED_SEQUENCES = 8
PINNED_DOWNLOAD_BYTES = PINNED_SCANS * FILE_SIZE  # 2,126,774,272
MIN_GAP_US = 10 * 10**6

# Deterministic degenerate-scan rule (shared by build and verify): a scan is
# skipped if it has fewer than MIN_DISTINCT distinct ambient values or its
# modal value covers more than MAX_MODAL_FRACTION of the 131,072 values. More
# than MAX_SKIP_FRACTION skipped scans is fatal.
MIN_DISTINCT = 512
MAX_MODAL_FRACTION = 0.50
MAX_SKIP_FRACTION = 0.05

KEY_RE = re.compile(r"^(canoe-\d{4}-\d{2}-\d{2}-\d{2}-\d{2})/lidar/(\d{16})\.bin$")


def load_pins(path: Path = PINS_PATH) -> list[dict]:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    out = []
    for r in rows:
        m = KEY_RE.match(r["key"])
        if not m or m.group(1) != r["sequence"]:
            raise SystemExit(f"FATAL: malformed pin row {r}")
        if not re.fullmatch(r"[0-9a-f]{32}", r["md5"]):
            raise SystemExit(f"FATAL: malformed md5 in pin row {r}")
        if int(r["size_bytes"]) != FILE_SIZE:
            raise SystemExit(f"FATAL: pin row size {r['size_bytes']} != {FILE_SIZE}: {r['key']}")
        out.append({
            "sequence": r["sequence"],
            "key": r["key"],
            "timestamp_us": int(m.group(2)),
            "size_bytes": int(r["size_bytes"]),
            "md5": r["md5"],
        })
    if len(out) != PINNED_SCANS:
        raise SystemExit(f"FATAL: pins.tsv has {len(out)} rows, expected {PINNED_SCANS}")
    if len({p["sequence"] for p in out}) != PINNED_SEQUENCES:
        raise SystemExit("FATAL: pins.tsv sequence count changed")
    if sum(p["size_bytes"] for p in out) != PINNED_DOWNLOAD_BYTES:
        raise SystemExit("FATAL: pins.tsv byte total changed")
    if len({p["key"] for p in out}) != len(out) or len({p["md5"] for p in out}) != len(out):
        raise SystemExit("FATAL: duplicate key or md5 in pins.tsv")
    last: dict[str, int] = {}
    for p in out:
        prev = last.get(p["sequence"])
        if prev is not None and p["timestamp_us"] - prev < MIN_GAP_US:
            raise SystemExit(f"FATAL: pinned scans closer than 10 s: {p['key']}")
        last[p["sequence"]] = p["timestamp_us"]
    return out


def local_bin(download_dir: Path, pin: dict) -> Path:
    return download_dir / pin["sequence"] / f"{pin['timestamp_us']}.bin"


def sample_name(pin: dict) -> str:
    return f"{pin['sequence']}_{pin['timestamp_us']}.u16"
