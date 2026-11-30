#!/usr/bin/env python3
"""Shared constants and pin loading for the CANOE Oculus M3000d sonar recipe."""
from __future__ import annotations

import csv
import re
from pathlib import Path

DATASET_ID = "canoe_oculus_m3000d_imaging_sonar_polar_u8"
SERIES_ID = "oculus_m3000d_polar_frame_u8"
BUCKET_URL = "https://canoe-data.s3.us-west-2.amazonaws.com/"
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"

FRAME_WIDTH = 512   # beams
FRAME_HEIGHT = 380  # 2 bearing rows + 378 range bins
HEADER_ROWS = 2
RANGE_BINS = 378
SAMPLE_VALUES = RANGE_BINS * FRAME_WIDTH  # 193,536

# Bearing table carried in PNG rows 0-1 (int16 little-endian per column, units
# of 0.01 degree). Identical in every probed frame of all 8 sequences:
# -6500 .. +6500 (130 degree fan, 1.2 MHz mode), non-uniform spacing.
BEARING_TABLE_SHA256 = "8d9829b38aa3586e06739654d0c5e22fd81576f893eeba0d580d6490eaf597b6"
BEARING_FIRST, BEARING_LAST = -6500, 6500

PINNED_FRAMES = 567
PINNED_SEQUENCES = 8
PINNED_DOWNLOAD_BYTES = 55350785
MIN_GAP_US = 10 * 10**6

# Deterministic degenerate-frame rule (shared by build and verify): a frame is
# skipped if it has fewer than MIN_DISTINCT distinct codes or its modal code
# covers more than MAX_MODAL_FRACTION of the payload. More than
# MAX_SKIP_FRACTION skipped frames is fatal.
MIN_DISTINCT = 16
MAX_MODAL_FRACTION = 0.90
MAX_SKIP_FRACTION = 0.05

KEY_RE = re.compile(r"^(canoe-\d{4}-\d{2}-\d{2}-\d{2}-\d{2})/sonar/(\d{16})\.png$")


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
        out.append({
            "sequence": r["sequence"],
            "key": r["key"],
            "timestamp_us": int(m.group(2)),
            "size_bytes": int(r["size_bytes"]),
            "md5": r["md5"],
        })
    if len(out) != PINNED_FRAMES:
        raise SystemExit(f"FATAL: pins.tsv has {len(out)} rows, expected {PINNED_FRAMES}")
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
            raise SystemExit(f"FATAL: pinned frames closer than 10 s: {p['key']}")
        last[p["sequence"]] = p["timestamp_us"]
    return out


def local_png(download_dir: Path, pin: dict) -> Path:
    return download_dir / pin["sequence"] / f"{pin['timestamp_us']}.png"


def sample_name(pin: dict) -> str:
    return f"{pin['sequence']}_{pin['timestamp_us']}.u8"
