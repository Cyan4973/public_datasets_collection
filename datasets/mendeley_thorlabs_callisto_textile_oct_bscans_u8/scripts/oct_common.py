#!/usr/bin/env python3
"""Shared pins for the textile OCT B-scan recipe (constants and member list only)."""
from __future__ import annotations

from pathlib import Path

DATASET_ID = "mendeley_thorlabs_callisto_textile_oct_bscans_u8"
SERIES_ID = "textile_oct_bscan_u8"
ZIP_NAME = "FabricOCTData.zip"
ZIP_SIZE = 347783181
ZIP_SHA256 = "59a1ebe8cde80af3b92dd2334ab5e687b43355a3d4824761490ba5197aff3cb0"
ZIP_ENTRIES = 1504

WIDTH = 512
HEIGHT = 512
VALUES_PER_SAMPLE = WIDTH * HEIGHT

# Folder -> number of B-scan PNGs (zip central directory, 2026-12-01).
FOLDER_COUNTS = {
    "Cotton1": 195, "Cotton2": 140, "Cotton3": 160,
    "Polyester1": 160, "Polyester2": 168, "Polyester3": 120,
    "Wool1": 173, "Wool2": 180, "Wool3": 180,
}
EXPECTED_SAMPLES = 1476
EXPECTED_VALUES = EXPECTED_SAMPLES * VALUES_PER_SAMPLE  # 386,924,544

# Degeneracy policy (build and verify alike).
MIN_DISTINCT_VALUES = 64
MAX_MODAL_FRACTION = 0.75

SAMPLE_FORMAT = "raw homogeneous uint8 OCT B-scan intensity raster"
SAMPLE_GEOMETRY = "oct_bscan_depth_by_lateral_2d"
SAMPLE_AXES = ["axial_depth_row", "lateral_scan_column"]
NATURAL_RECORD_KIND = "oct_bscan_png_image"


def load_members() -> list[dict]:
    """Pinned PNG members: zip name, uncompressed size, CRC-32 (sorted by name)."""
    path = Path(__file__).resolve().parent / "members.tsv"
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or line.startswith("member\t"):
            continue
        name, size, crc = line.split("\t")
        parts = name.split("/")
        if len(parts) != 4 or parts[0] != "FabricOCTData" or not parts[2].startswith(parts[1]):
            raise SystemExit(f"FATAL: unexpected pinned member path {name!r}")
        fname = parts[3]
        if not (fname.startswith("OCTImage ") and fname.endswith("_07172020.png")):
            raise SystemExit(f"FATAL: unexpected pinned member file name {name!r}")
        rows.append({
            "member": name,
            "size": int(size),
            "crc32": int(crc, 16),
            "fabric_class": parts[1],
            "fabric": parts[2],
            "stem": fname[:-4].replace(" ", "_"),
            "scan_time": fname[len("OCTImage "):len("OCTImage ") + 6],
        })
    names = [r["member"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("FATAL: members.tsv not sorted/unique")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["fabric"]] = counts.get(r["fabric"], 0) + 1
    if counts != FOLDER_COUNTS or len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: members.tsv folder counts {counts} differ from {FOLDER_COUNTS}")
    return rows


def is_ignored_entry(name: str) -> bool:
    """Directory entries, macOS resource forks and Finder metadata are not data."""
    return name.endswith("/") or name.startswith("__MACOSX/") or name.rsplit("/", 1)[-1] == ".DS_Store"
