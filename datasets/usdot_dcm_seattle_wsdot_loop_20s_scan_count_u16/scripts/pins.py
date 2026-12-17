"""Pinned upstream resources for usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16.

All values were read on 2026-12-16 from the data.transportation.gov view
ixg2-6cni ("Seattle 20 Second Freeway", viewType blobby) and from the ZIP
central directories (one-range GETs on the end of each attachment).
"""

DATASET_ID = "usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16"
SERIES_ID = "wsdot_mainline_loop_scan_count_u16"
VIEW_ID = "ixg2-6cni"
HOST = "https://data.transportation.gov"
LICENSE_ID = "CC_30_BY_SA"
LICENSE_NAME = "Creative Commons Attribution | Share Alike 3.0 Unported"

CSV_HEADER = "LOOPID,HHMMSS,YYYYMMDD,has_data,scan_count,flag,volume"


def attachment_url(asset_id, filename):
    return "%s/api/views/%s/files/%s?download=true&filename=%s" % (
        HOST, VIEW_ID, asset_id, filename)


# key -> (assetId, filename, size_bytes, sha256 ("" = recorded at download time))
ARCHIVES = {
    "loops_info": ("e7e27c3d-3550-422b-9ff0-388d373da0db",
                   "CabinetsInfo_and_LoopsInfo.zip", 29347,
                   "160fdb5a755659440539ba1653bafe392dd17809494f9089142f0f79ad9956c8"),
    "raw_2011_10_11_to_25": ("74e3e96d-5d41-4b37-9fc2-eb1d88dc9277",
                             "2011-10-11_to_2011-10-25.zip", 813243060,
                             "69a7c258d7b8c064898458e693d1e0cde253646d365669e4dcaaabdcfdad8f1b"),
    "raw_2011_10_26_to_31": ("b1aa4df1-e668-4fb2-827b-3fb2832baec6",
                             "2011-10-26_to_2011-10-31.zip", 325487542,
                             "86d3fbb58ff2b23d77af973d2795c8b98f8e7136fc7aca733a9e68902084df0a"),
}

RAW_KEYS = ["raw_2011_10_11_to_25", "raw_2011_10_26_to_31"]

# key -> [(member name, method, compressed size, uncompressed size, crc32, local header offset)]
MEMBERS = {
    "loops_info": [
        ("CabinetsInfo.csv", 8, 3810, 11415, 0x750688DA, None),
        ("LoopsInfo.csv", 8, 25201, 205344, 0x92619742, None),
    ],
    "raw_2011_10_11_to_25": [
        ("WSDOT_20Sec-2011-10-11.csv", 9, 54497454, 400347330, 0x593BB0B7, 0),
        ("WSDOT_20Sec-2011-10-12.csv", 9, 54832282, 402930199, 0xDB683119, 54497510),
        ("WSDOT_20Sec-2011-10-13.csv", 9, 55052542, 404007660, 0x01C31D79, 109329848),
        ("WSDOT_20Sec-2011-10-14.csv", 9, 55229762, 400990210, 0x0BBF1F1C, 164382446),
        ("WSDOT_20Sec-2011-10-15.csv", 9, 53598625, 399148865, 0x2A70C3CE, 219612264),
        ("WSDOT_20Sec-2011-10-16.csv", 9, 52052140, 397877261, 0x0FAE458C, 273210945),
        ("WSDOT_20Sec-2011-10-17.csv", 9, 54144166, 399891094, 0x35AE1183, 325263141),
        ("WSDOT_20Sec-2011-10-18.csv", 9, 54575370, 400331562, 0xB434EF7D, 379407363),
        ("WSDOT_20Sec-2011-10-19.csv", 9, 54528311, 400288719, 0x6A61AA6A, 433982789),
        ("WSDOT_20Sec-2011-10-20.csv", 9, 54728656, 400348150, 0xD843456E, 488511156),
        ("WSDOT_20Sec-2011-10-21.csv", 9, 55378213, 401134780, 0x72FA2A1F, 543239868),
        ("WSDOT_20Sec-2011-10-22.csv", 9, 53534132, 399065627, 0x93FD3D51, 598618137),
        ("WSDOT_20Sec-2011-10-23.csv", 9, 52251366, 398087507, 0xFD6FFEE8, 652152325),
        ("WSDOT_20Sec-2011-10-24.csv", 9, 54216649, 400003815, 0x1D9EEE00, 704403747),
        ("WSDOT_20Sec-2011-10-25.csv", 9, 54621450, 401284372, 0x9751D388, 758620452),
    ],
    "raw_2011_10_26_to_31": [
        ("WSDOT_20Sec-2011-10-26.csv", 9, 54547689, 401775013, 0xAE61B713, 0),
        ("WSDOT_20Sec-2011-10-27.csv", 9, 55181808, 402129595, 0x81265A04, 54547745),
        ("WSDOT_20Sec-2011-10-28.csv", 9, 55450344, 402292009, 0x30C7764B, 109729609),
        ("WSDOT_20Sec-2011-10-29.csv", 9, 53677141, 400411299, 0x8A18BBAB, 165180009),
        ("WSDOT_20Sec-2011-10-30.csv", 9, 52354292, 399254451, 0x1A1F0C44, 218857206),
        ("WSDOT_20Sec-2011-10-31.csv", 9, 54275478, 401231176, 0xB11ABACF, 271211554),
    ],
}

# Loop selection (LoopsInfo.csv): WSDOT general-purpose mainline loops only.
MAINLINE_LOOPTYPE = "main"
MAINLINE_TYPE = "main"
MAINLINE_ISHOV = "0"
EXPECTED_MAINLINE_LOOPS = 1069

# Per loop-day QC thresholds (identical in build and verify).
ROWS_PER_DAY = 4320                 # 24 h / 20 s
SCANS_PER_INTERVAL = 1200           # 60 Hz x 20 s
SOFT_FLAGS = ("0", "1", "2", "3")   # 0 good; 1-3 per-interval plausibility marks
MAX_FLAGGED_ROWS = 43               # 1 % of 4,320
MAX_TOP_VALUE_SHARE = 0.8           # fill limit, one value (usually 0) < 80 %
MAX_NONZERO_RUN = 180               # identical non-zero value for 1 h = stuck
MIN_DISTINCT = 64
MAX_MULT3_SHARE = 0.5               # 60 Hz class without a 3-scan lattice (lattice-3 class is ~0.8)
# Coarse-lattice controllers (21-scan or 7-scan quantisation; loops 1318, 1172,
# and 2 days of 456 in this scope). Loop-days without a coarse lattice sit near 1/21 and
# 2/7 respectively; loop 546 (max 0.492 on the mod-7 test) stays.
MAX_MULT21_SHARE = 0.10             # share of non-zero values with v % 21 == 0
MAX_MOD7_01_SHARE = 0.50            # share of non-zero values with v % 7 in {0, 1}
# Lattice-agnostic coarse-lattice test ("dip fraction", integer arithmetic).
# c[v] = # rows with scan_count == v. For v in DIP_V_MIN..DIP_V_MAX,
# s(v) = sum of c[u] for u in v-DIP_HALF_WINDOW..v+DIP_HALF_WINDOW, u != v.
# v is eligible if s(v) >= DIP_MIN_WINDOW_SUM; an eligible v is a dip if
# DIP_RATIO_DEN * c[v] < s(v). Reject as coarse_lattice when eligible > 0 and
# MAX_DIP_DEN * dips > MAX_DIP_NUM * eligible. Catches the ~11.5-scan lattice
# of loops 1316, 1317 (cabinet 005es17025 S) and 1777, 1778 (005es17927 N),
# dip fraction 0.368-0.762; every other loop-day in scope is <= 0.234.
DIP_V_MIN = 10
DIP_V_MAX = 60
DIP_HALF_WINDOW = 3
DIP_MIN_WINDOW_SUM = 48
DIP_RATIO_DEN = 40
MAX_DIP_NUM = 3
MAX_DIP_DEN = 10
# Partial copies within a cabinet/direction (loop 1162 lane 5 copying 1161
# lane 4): (# positions both non-zero and equal) / (# positions either
# non-zero), against each already kept lower-LOOPID loop-day of the same
# WSDOTCAB and DIRECTION on the same day. Genuine neighbours are <= 0.03.
MAX_NEAR_DUP_SHARE = 0.20


def member_date(name):
    """'WSDOT_20Sec-2011-10-26.csv' -> '20111026'."""
    stem = name[len("WSDOT_20Sec-"):-len(".csv")]
    return stem.replace("-", "")


def time_grid():
    out = []
    for i in range(ROWS_PER_DAY):
        s = i * 20
        out.append("%02d%02d%02d" % (s // 3600, (s // 60) % 60, s % 60))
    return out
