"""Shared constants and row policy for imec_uwb_tdoa_racks_dw1000_cir_i16.

Both build_samples.py and verify_samples.py import the *policy* (expected
header, fixed PHY configuration, thresholds) from here so the missing-value
policy is identical; each script decodes the CIR hex independently.
"""

from __future__ import annotations

import csv
import re
import sys

DATASET_ID = "imec_uwb_tdoa_racks_dw1000_cir_i16"
PRIMARY_SERIES = "dw1000_cir_superframe_iq_i16"
AUX_SERIES = "cir_row_metadata_i32"
CSV_NAME = "processed.csv"
CSV_BYTES = 254_771_020

EXPECTED_HEADER = [
    "Logtime", "UWB_time", "ts", "superframe", "anchor", "tag", "channel",
    "bitrate", "tx_power", "rxpacc", "fp_index", "pp_index", "fpampl1",
    "fpampl3", "ppampl", "cir_pwr", "cir_noise", "rx_power", "fp_power",
    "LDE_threshold", "cir",
]
COL = {name: i for i, name in enumerate(EXPECTED_HEADER)}

# Fixed PHY configuration of the Racks run (every probed row). Rows that
# deviate are dropped and counted; too many deviations are fatal.
EXPECTED_PHY = {"tag": "0", "channel": "5", "bitrate": "110", "tx_power": "30"}

CIR_HEX_CHARS = 2400          # 300 complex taps x (re, im) x 2 bytes x 2 hex chars
CIR_TAPS = 300
CIR_VALUES = 600              # interleaved re, im int16
CIR_BYTES = 1200

ANCHOR_RE = re.compile(r"^0x[0-9A-Fa-f]{1,4}$")
HEX_RE = re.compile(r"^[0-9A-Fa-f]*$")
FP_RE = re.compile(r"^\d{1,4}(\.\d{1,3})?$")

MIN_ANCHORS_PER_SUPERFRAME = 2    # a TDoA measurement needs at least one anchor pair
EXPECTED_SUPERFRAMES_README = 15505
MIN_KEPT_SUPERFRAMES = 13_950     # >= 90% of the README count
MAX_ROW_DROP_FRACTION = 0.01      # malformed / bad cir / constant cir rows
MAX_PHY_DEVIATION_FRACTION = 0.05
MAX_DUP_ANCHOR_SF_FRACTION = 0.01
MAX_SINGLE_ANCHOR_SF_FRACTION = 0.30   # realized 25.8% after row filters: NLOS coverage holes; kept count matches README 15,505
MIN_DISTINCT_PER_SAMPLE = 200
MAX_MODAL_FRACTION = 0.20
MIN_MEDIAN_VALUES = 1000


def raise_field_limit() -> None:
    limit = sys.maxsize
    while True:
        try:
            csv.field_size_limit(limit)
            return
        except OverflowError:
            limit //= 10


def fp_index_milli(text: str) -> int | None:
    """Exact integer milli-taps from the 3-decimal fp_index string."""
    text = text.strip()
    if not FP_RE.match(text):
        return None
    whole, _, frac = text.partition(".")
    return int(whole) * 1000 + int((frac + "000")[:3])


def superframe_id(text: str) -> int | None:
    text = text.strip()
    try:
        value = float(text)
    except ValueError:
        return None
    if value != value or value < 0 or value != int(value) or value >= 2**31:
        return None
    return int(value)


def anchor_id(text: str) -> int | None:
    text = text.strip()
    if not ANCHOR_RE.match(text):
        return None
    return int(text, 16)


def rxpacc_value(text: str) -> int | None:
    text = text.strip()
    if not text.isdigit():
        return None
    value = int(text)
    return value if 0 < value < 65536 else None
