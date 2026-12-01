#!/usr/bin/env python3
"""Pinned constants shared by build and verify (no decoding logic here)."""
from __future__ import annotations

import re
from pathlib import Path

DATASET_ID = "mendeley_pv_cell_damage_electroluminescence_nir_u8"
SERIES_ID = "pv_cell_el_nir_u8"
NATURAL_RECORD_KIND = "pv_cell_electroluminescence_nir_png_image"
SAMPLE_FORMAT = "raw homogeneous uint8 near-IR electroluminescence image"
SAMPLE_GEOMETRY = "pv_cell_el_camera_raster_2d"
SAMPLE_AXES = ["image_row_y", "image_column_x"]

PINNED_FILES = 84
PINNED_VALUES = 638069544
EXPECTED_DOWNLOAD_BYTES = 204456870

# Source duplicates: pinned file -> earlier file it duplicates pixel for pixel.
# 0.2_D28 differs from 0.2_D27 only in 6 bytes of the PNG tIME chunk; the
# decoded pixels are identical (found at the first build, 2026-11-30). The
# duplicate is downloaded and decoded but not emitted; build and verify both
# require it to stay pixel-identical to its twin.
EXCLUDED_DUPLICATES = {"0.2_D28_EL_rt_cr.png": "0.2_D27_EL_rt_cr.png"}

# No-EL dark frames: acquisitions in which the cell shows no electroluminescence
# at all (dark sensor noise only, mean < 1 DN, values 0-3 almost everywhere).
# Rule shared by build and verify: a frame is dark when fewer than
# DARK_MAX_BRIGHT_FRACTION of its pixels exceed DARK_BRIGHT_THRESHOLD DN.
# Build and verify require that exactly the frames listed here meet the rule
# (measured 2026-11-30: these four have <= 0.0001 of pixels above 10 DN; every
# other frame has >= 0.38). They are decoded and checked but not emitted.
DARK_BRIGHT_THRESHOLD = 10
DARK_MAX_BRIGHT_FRACTION = 0.01
DARK_FRAMES = {
    "0.1_D33_EL_rt_cr.png",
    "0.1_D34_EL_rt_cr.png",
    "0.1_D35_EL_rt_cr.png",
    "0.2_D42_EL_rt_cr.png",
}

# Emitted output (pinned files minus excluded duplicates and dark frames).
EXPECTED_SAMPLES = 79
EXPECTED_VALUES = 599551141
EXPECTED_COLOR_TYPES = {0: 73, 6: 6}

# Degeneracy policy (identical in build and verify).
MIN_DISTINCT_VALUES = 32
MAX_MODAL_FRACTION = 0.5

NAME_RE = re.compile(r"^(0\.[12])_((D)(\d\d)|(S)(\d))_EL_rt_cr\.png$")

PINS_PATH = Path(__file__).resolve().with_name("el_pins.tsv")


def load_pins() -> list[dict]:
    rows = []
    header = None
    for line in PINS_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if header is None:
            header = fields
            continue
        row = dict(zip(header, fields))
        for key in ("size_bytes", "width", "height", "color_type"):
            row[key] = int(row[key])
        match = NAME_RE.match(row["filename"])
        if not match:
            raise SystemExit(f"FATAL: unexpected pinned file name {row['filename']!r}")
        row["cell_id"] = match.group(1)
        row["damage_id"] = match.group(2)
        row["damage_group"] = "soiling" if match.group(5) else "damage"
        row["stem"] = row["filename"][: -len(".png")]
        rows.append(row)
    if len(rows) != PINNED_FILES:
        raise SystemExit(f"FATAL: {len(rows)} pinned EL files, expected {PINNED_FILES}")
    if [r["filename"] for r in rows] != sorted(r["filename"] for r in rows):
        raise SystemExit("FATAL: pins are not sorted by file name")
    if sum(r["size_bytes"] for r in rows) != EXPECTED_DOWNLOAD_BYTES:
        raise SystemExit("FATAL: pinned EL byte total changed")
    if sum(r["width"] * r["height"] for r in rows) != PINNED_VALUES:
        raise SystemExit("FATAL: pinned pixel total changed")
    names = [r["filename"] for r in rows]
    for dup, twin in EXCLUDED_DUPLICATES.items():
        if dup not in names or twin not in names or names.index(twin) >= names.index(dup):
            raise SystemExit(f"FATAL: excluded duplicate {dup} / twin {twin} not pinned in order")
    if not DARK_FRAMES <= set(names) or DARK_FRAMES & set(EXCLUDED_DUPLICATES):
        raise SystemExit("FATAL: dark-frame pins inconsistent")
    for row in rows:
        row["duplicate_of"] = EXCLUDED_DUPLICATES.get(row["filename"])
        row["dark_frame"] = row["filename"] in DARK_FRAMES
        row["emitted"] = not row["duplicate_of"] and not row["dark_frame"]
    emitted = [r for r in rows if r["emitted"]]
    if len(emitted) != EXPECTED_SAMPLES or sum(r["width"] * r["height"] for r in emitted) != EXPECTED_VALUES:
        raise SystemExit("FATAL: emitted sample/pixel totals do not match the pins")
    return rows
