"""Pins and shared helpers for the FIVES fundus green-channel recipe."""

from __future__ import annotations

import collections
import hashlib
import re
from pathlib import Path

DATASET_ID = "hf_tyluan_fives_topcon_fundus_green_channel_u8"
SERIES_ID = "fives_test_fundus_green_u8"

HF_REPO = "tyluan/FIVES"
HF_REVISION = "78b64b74f6ed9baa533fcacbbe99bb7dcd41d517"
PARQUET_NAME = "test-00000-of-00001.parquet"
PARQUET_URL = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{HF_REVISION}/data/{PARQUET_NAME}"
PARQUET_BYTES = 427_415_248
PARQUET_SHA256 = "6d2cfff93b642b0cf2baa79e5bdd048e32277540a27633b6191de6dd989dba4f"

NUM_ROWS = 200
# Upstream defect: in the FIVES test split, test_48_A's image PNG is
# byte-identical to test_32_A's (sha256 below; the two vessel masks differ).
# The later row in stored order is dropped; any OTHER duplicate stays fatal.
KNOWN_DUPLICATE_DROPS = {"test_48_A": "test_32_A"}
KNOWN_DUPLICATE_PNG_SHA256 = "b0ccc9bc7f7e4f8db6ad4c3288dea7acbf6954a566578ff0bea1907db7614d46"
NUM_SAMPLES = NUM_ROWS - len(KNOWN_DUPLICATE_DROPS)
ROW_GROUP_ROWS = [46, 46, 46, 46, 16]
WIDTH = 2048
HEIGHT = 2048
SAMPLE_BYTES = WIDTH * HEIGHT

EXPECTED_LEAVES = {
    "image.bytes": 2,
    "image.path": 2,
    "mask.bytes": 2,
    "mask.path": 2,
    "image_id": 1,
}
IMAGE_ID_RE = re.compile(r"^test_([0-9]{1,3})_([ADGN])$")
CLASS_NAMES = {"A": "AMD", "D": "diabetic_retinopathy", "G": "glaucoma", "N": "normal"}

# Burned-in camera text redaction (de-identification). 174 of the 199 source
# frames carry the trailing, crop-truncated character of the camera's Chinese
# text overlay (apparently the patient-name field) in rows 0-105, cols 0-52.
# The fixed box below is set to the frame's own aperture background in every
# frame. Guard (fatal): every pixel of the strip below the box and of the
# right-hand 8 columns of the box must be <= OVERLAY_GUARD_MAX, so neither the
# retinal field nor a glyph reaches the box edge. Fill = modal value of the
# strip below the box (smaller value on ties), fatal if > OVERLAY_FILL_MAX.
# Regions are (y0, y1, x0, x1), half-open. The verify path re-declares these
# literals independently and cross-checks them.
OVERLAY_BOX = (0, 112, 0, 64)
OVERLAY_FILL_REGION = (112, 176, 0, 64)
OVERLAY_GUARD_REGIONS = ((112, 176, 0, 64), (0, 112, 56, 64))
OVERLAY_GUARD_MAX = 8
OVERLAY_FILL_MAX = 4

# Degeneracy thresholds (build and verify alike).
# 32, not 64: after the overlay redaction the darkest genuine photograph
# (test_113_G, mean ~10.8, 81 % non-zero, smooth histogram 0-59) keeps 60
# distinct values; its earlier 188 included ~128 anti-aliased glyph levels.
MIN_DISTINCT = 32
MAX_MODAL_FRACTION = 0.60
MIN_NONZERO_FRACTION = 0.40


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def sample_name(row: int, image_id: str) -> str:
    return f"row{row:03d}_{image_id}.bin"


def plane_stats(plane: bytes) -> dict:
    counts = collections.Counter(plane)
    n = len(plane)
    modal_value, modal_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    total = sum(v * c for v, c in counts.items())
    return {
        "min_value": min(counts),
        "max_value": max(counts),
        "distinct_values": len(counts),
        "zero_fraction": round(counts.get(0, 0) / n, 6),
        "modal_value": modal_value,
        "modal_fraction": round(modal_count / n, 6),
        "mean_value": round(total / n, 4),
    }


def degenerate_reason(stats: dict) -> str | None:
    if stats["min_value"] == stats["max_value"]:
        return "constant plane"
    if stats["distinct_values"] < MIN_DISTINCT:
        return f"only {stats['distinct_values']} distinct values (< {MIN_DISTINCT})"
    if stats["modal_fraction"] > MAX_MODAL_FRACTION:
        return f"modal value {stats['modal_value']} covers {stats['modal_fraction']:.3f} of the plane (> {MAX_MODAL_FRACTION})"
    if 1.0 - stats["zero_fraction"] < MIN_NONZERO_FRACTION:
        return f"zero fraction {stats['zero_fraction']:.3f} leaves less than {MIN_NONZERO_FRACTION} of the plane non-zero"
    return None
