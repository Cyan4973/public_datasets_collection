"""Shared constants and the pinned file inventory reader for the SPARC 463
UroMOCA raw-pressure-code recipe. Parsing and policy logic is deliberately NOT
shared: build and verify implement it separately."""
from __future__ import annotations

import base64
import hashlib
import os

DATASET_ID = "sparc_463_uromoca_bladder_pressure_raw_codes_u16"
SERIES_ID = "uromoca_pressure_code_u16"
PRESSURE_HEADER = "UroMOCA Pressure"
BUCKET_BASE = "https://sparc-prod-aod-discover-publish50-use1.s3.amazonaws.com/463/files/primary"

# Exact header line per layout (CRLF stripped). The headerless layout has none.
LAYOUT_HEADERS = {
    "uromoca5": [
        "Time,UroMOCA Pressure,UroMOCA Pressure Calib,UroMOCA electrode 1,UroMOCA electrode 2",
    ],
    "uromoca4_nocalib": [
        "Time,UroMOCA Pressure,UroMOCA electrode 1,UroMOCA electrode 2",
    ],
    "uromoca_colomoca12": [
        "Time,UroMOCA Pressure,UroMOCA Pressure Calib,UroMOCA electrode 1,UroMOCA electrode 2,"
        "ColoMOCA Pressure 1,ColoMOCA Pressure 1 Calib,ColoMOCA Pressure 2,ColoMOCA Pressure 2 Calib,"
        "ColoMOCA electrode 1,ColoMOCA electrode 2,ColoMOCA electrode 3",
    ],
    "uds6": [
        "Volume Infused,Reference Pressure,UroMOCA Pressure,UroMOCA Pressure Calib,UroMOCA electrode 1,UroMOCA electrode 2",
        "Infused volume,Reference Pressure,UroMOCA Pressure,UroMOCA Pressure Calib,UroMOCA electrode 1,UroMOCA electrode 2",
    ],
    "uds7_time": [
        "Time,Volume infused,Reference pressure,UroMOCA Pressure,UroMOCA Pressure Calib,UroMOCA electrode 1,UroMOCA electrode 2",
    ],
    "headerless_uromoca5_2022": [],
}

# Selection / drop policy (applied identically, but independently, by build and verify).
MIN_VALUES = 1000
MAX_MODAL_FRACTION = 0.80
MAX_MALFORMED_ROWS_PER_FILE = 10
# Headerless-file layout proof: 2022-era receiver calibration identity
# Calib == 0.05 * code - 800 (cmH2O) must hold on at least this row fraction.
HEADERLESS_CALIB_SLOPE = 0.05
HEADERLESS_CALIB_OFFSET = -800.0
HEADERLESS_CALIB_TOL = 0.01
HEADERLESS_MIN_IDENTITY_FRACTION = 0.99


def recipe_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_inventory(include_excluded: bool = False) -> list[dict]:
    path = os.path.join(recipe_dir(), "scripts", "files.tsv")
    rows = []
    with open(path, encoding="ascii") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            key, version, size, sha, layout = line.split("\t")
            row = {
                "key": key,
                "s3_version": version,
                "size_bytes": int(size),
                "composite_sha256": sha,
                "layout": layout,
                "included": not layout.startswith("EXCLUDE"),
            }
            if row["included"] or include_excluded:
                rows.append(row)
    return rows


def pennsieve_composite_sha256(path: str) -> str:
    """Pennsieve/S3 single-part COMPOSITE checksum: base64(sha256(sha256(data))) + '-1'."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return base64.b64encode(hashlib.sha256(digest.digest()).digest()).decode("ascii") + "-1"


def sample_name(key: str) -> str:
    stem = key[:-4] if key.endswith(".csv") else key
    return stem.replace("/", "__") + ".bin"
