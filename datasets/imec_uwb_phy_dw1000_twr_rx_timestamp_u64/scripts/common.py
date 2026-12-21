"""Shared constants and the T4 row policy for the imec UWB PHY-settings recipe.

Used by download.sh (semantic checks), build_samples.py and selftest.py.
verify_samples.py deliberately re-implements the parsing with csv.DictReader
and its own regular expressions; it imports only the pinned constants.
"""

from __future__ import annotations

import re

DATASET_ID = "imec_uwb_phy_dw1000_twr_rx_timestamp_u64"
SERIES_ID = "dw1000_twr_tag_rx_response_t4_u64"
SHARE_ID = "rFWMHfD5WaD6HWy"
DAV_DIR = "Processed files (csv)"

# Tag-node files: name -> (size_bytes, sha256). The share exposes no checksum;
# sha256 values are recorded from the first complete download and pinned here
# (pinned from the 2026-12-21 download; download.sh rejects any mismatch).
SHORT_FILES: dict[str, tuple[int, str]] = {
    "office_lab_node_01_short.csv": (10187766, "8d65247e77f6fa453c51a2c81ff86ffc22fab841a14b46349f925abf9f817410"),
    "office_lab_node_02_short.csv": (15567387, "87b02f41037373e1e05e99e109edc47a2559b7c19b6a5dfc630a855db8c6f96b"),
    "office_lab_node_03_short.csv": (31232207, "0f4aa8358954dd913cbe3fdd513ec247b32f9aea48206d2e5db1a217c9b8ad02"),
    "office_lab_node_04_short.csv": (6547561, "b28ea22709b2e7242c89ad97f78678b1e682b309185bbeafa8c82c379e6bc36a"),
    "office_lab_node_05_short.csv": (20266506, "a223ae3a3487e164eb64aba69e8ad9faa22fb23e27dc6bd3e5518fab45fab90a"),
    "office_lab_node_06_short.csv": (27614448, "da612c8b12fa64af1d34d76b5d7b1ac6ef3174cbeb9e146740c80bb306f18f81"),
    "office_lab_node_07_short.csv": (17132109, "809c21db0003722629cfc76280756bd35ef2e5d2df82f40f0e450a33f176c2ce"),
    "office_lab_node_08_short.csv": (15108703, "8c57534ee3fc513e610d98d5fbd98a66d5cc1209d0943f99482f0d7e5943f16d"),
    "office_lab_node_09_short.csv": (29455562, "5f6779de8be7811e9217c291230c80f878b867ae4d0c111508c4379709db14cf"),
    "office_lab_node_10_short.csv": (22538528, "b033ef59bedbad4fba05dcba625aedd96256ff78ba7a16e6e3e292dc8f52d8b7"),
    "office_lab_node_11_short.csv": (15235719, "2fe81ee6044770be84ffd017e2d3ffa3a7b5f590ec38f4c9b8e6967b6f12f9fa"),
    "office_lab_node_12_short.csv": (12520217, "a6c1199123efe5685b00e58f33f8a5c0e59845a146f7c86c5b6f6121dfaa0d22"),
    "office_lab_node_13_short.csv": (11810226, "ec458559955481e1afba7f40e66b2708016abc6402bcfe27fc1bf5dd444ab83a"),
    "office_lab_node_14_short.csv": (11162769, "82f575b8bfee794a9cb293efd86e3934833a3e756a39d9e581b0673d3b596451"),
    "office_lab_node_15_short.csv": (6765958, "0f0a15ef3c2ec8e56fe97fdfabc105c61f998d381c0b6e05fd6bb9832d10abbf"),
}

# Exact 31-field header shared by all 15 *_short.csv files (first field is the
# unnamed pandas index column). Probed 2026-12-21 on nodes 01, 03, 09, 15.
EXPECTED_HEADER = [
    "", "slot_ID_tag", "anchor_ID_tag", "Attenuation", "channel", "bitrate",
    "preamble", "prf", "txpower_tag", "rxtofs_tag", "rxpower_tag", "fppower_tag",
    "RAWT1", "RAWT4", "RAWT5", "T1", "slot_ID_anchor", "anchor_ID_anchor",
    "distance", "txpower_anchor", "rxtofs_anchor", "rxpower_anchor",
    "fppower_anchor", "RAWT2", "RAWT3", "RAWT6", "T2", "T3", "T4", "T5", "T6",
]
COL = {name: i for i, name in enumerate(EXPECTED_HEADER)}
T4_COLUMN = "T4"
# A configuration block is a maximal run of rows with identical values of these
# columns (one anchor at one PHY setting; at most maximumtries = 505 tries).
CONFIG_BLOCK_COLUMNS = ("anchor_ID_tag", "channel", "bitrate", "preamble", "prf", "txpower_tag")

TICK_SECONDS = 1.0 / (128 * 499.2e6)  # DW1000 system-time tick, ~15.65 ps
COUNTER_MODULUS = 1 << 40             # 40-bit system time counter
SPEED_OF_LIGHT = 299792458.0

# Policy thresholds (identical in build and verify).
MAX_DROP_FRACTION = 0.01      # empty / non-integer / malformed T4 rows per file
MIN_SLOT_DELTA_FRACTION = 0.50  # share of modular T4 steps inside SLOT_DELTA_BAND
SLOT_DELTA_BAND = (25_000_000_000, 30_000_000_000)  # ~0.39..0.47 s; realized slots 26.77e9..27.87e9
MIN_TOF_MATCH_FRACTION = 0.50   # rows whose ADS-TWR ToF reproduces `distance`
MIN_ROWS_PER_FILE = 1000

_INT_RE = re.compile(r"^[0-9]+$")
_INT_FLOAT_RE = re.compile(r"^([0-9]+)\.0+$")


def parse_tick(token: str) -> tuple[int | None, str]:
    """Return (value, kind) where kind is 'int', 'int_float', 'empty', 'nonint'."""
    tok = token.strip()
    if tok == "":
        return None, "empty"
    if _INT_RE.match(tok):
        return int(tok), "int"
    m = _INT_FLOAT_RE.match(tok)
    if m:
        return int(m.group(1)), "int_float"
    return None, "nonint"


def ads_twr_tof_mm(t1: int, t2: int, t3: int, t4: int, t5: int, t6: int) -> float:
    """Asymmetric double-sided TWR time of flight (Neirynck formula) in mm."""
    m = COUNTER_MODULUS
    ra = (t4 - t1) % m
    db = (t3 - t2) % m
    rb = (t6 - t3) % m
    da = (t5 - t4) % m
    denom = ra + rb + da + db
    if denom == 0:
        return float("nan")
    tof_ticks = (ra * rb - da * db) / denom
    return tof_ticks * TICK_SECONDS * SPEED_OF_LIGHT * 1000.0


def node_of(name: str) -> str:
    m = re.match(r"^office_lab_node_(\d\d)_short\.csv$", name)
    if not m:
        raise ValueError(name)
    return m.group(1)
