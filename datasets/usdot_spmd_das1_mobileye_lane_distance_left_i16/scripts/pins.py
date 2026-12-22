"""Pinned constants for usdot_spmd_das1_mobileye_lane_distance_left_i16.

Every value below was resolved on 2026-12-21 from the ZIP64 central directory
of SPMD.zip (data.transportation.gov view deww-aa3r, blob
9a19fca6-465a-4247-ad4c-28c67cf7ef8b, 117,346,016,961 bytes) and re-checked by
download.sh on every run (scripts/dlcheck.py cd).
"""

DATASET_ID = "usdot_spmd_das1_mobileye_lane_distance_left_i16"
SERIES_ID = "lane_distance_left_i16"

URL = ("https://data.transportation.gov/api/views/deww-aa3r/files/"
       "9a19fca6-465a-4247-ad4c-28c67cf7ef8b?download=true&filename=SPMD.zip")
ARCHIVE_SIZE = 117_346_016_961

# ZIP64 end-of-central-directory facts.
CD_OFFSET = 117_346_011_940
CD_SIZE = 4_923
CD_ENTRIES = 46
TAIL_FIRST = CD_OFFSET               # tail range = central directory + zip64 EOCD + locator + EOCD
TAIL_LAST = ARCHIVE_SIZE - 1

# Outer member SPMD/DataLane.csv.zip (deflated, general-purpose flag 0x8 =>
# sizes in a 16-byte data descriptor after the data).
LANE_NAME = "SPMD/DataLane.csv.zip"
LANE_OFFSET = 77_108_188_316
LANE_CSIZE = 468_775_915
LANE_USIZE = 543_415_057
LANE_CRC = 0xF6C62834
LANE_NEXT_OFFSET = 77_576_964_330    # local header of SPMD/DataRv.csv.zip
LANE_FIRST = LANE_OFFSET
LANE_LAST = LANE_NEXT_OFFSET - 1     # local header + data + data descriptor
LANE_RANGE_BYTES = LANE_LAST - LANE_FIRST + 1   # 468,776,014
LANE_FILE = "DataLane.csv.zip.member"

# Inner zip (the inflated outer member) holds exactly one deflated member.
INNER_NAME = "DataLane.csv"
INNER_CSIZE = 543_414_883
INNER_USIZE = 4_067_271_933
INNER_CRC = 0xA474E248

# Licence member SPMD/copyright_and_version document.zip.
LIC_NAME = "SPMD/copyright_and_version document.zip"
LIC_OFFSET = 72_497_398_044
LIC_CSIZE = 1_066
LIC_CRC = 0xFE225118
LIC_NEXT_OFFSET = 72_497_399_227
LIC_FIRST = LIC_OFFSET
LIC_LAST = LIC_NEXT_OFFSET - 1
LIC_FILE = "copyright_and_version_document.zip.member"
LIC_INNER_NAME = "license and copyright(two months safety pilot).txt"
LIC_REQUIRED_BLOCK = (
    'Data Set: "Data Acquisition System 1"\n'
    "Original Data Source: University of Michigan Transportation Research Institute (UMTRI)\n"
    "Copyright owner: UMTRI\n"
    "License: Creative Commons Attribution-ShareAlike 3.0 Unported license "
    "(http://creativecommons.org/licenses/by-sa/3.0/legalcode)"
)

CSV_HEADER = ("Device,Trip,Time,LaneDistanceLeft,LaneDistanceRight,LaneHeading,"
              "LaneQualityRight,LaneQualityLeft")
N_FIELDS = 8

# Conversion / selection rules.
SCALE = 256                 # native resolution 1/256 m
LATTICE_TOL = 2e-6          # |k/256 - x| must stay below this (6-decimal prints)
NOMINAL_MIN = -2559         # documented tracker range +-9.996 m; values beyond are kept but counted
NOMINAL_MAX = 2559          # (full DataLane: exactly one row, code 2621 = 10.238281 m, trip 17103/832)
CODE_MIN = -32768           # hard limit: the native code must fit int16 (fatal otherwise)
CODE_MAX = 32767
HOLD_CODE = -480            # -1.875 m default/hold value while the lane is not tracked
MIN_VALUES = 1000           # trips with fewer kept values are dropped, never merged
MAX_HOLD_PCT = 80           # trips with >= 80 % hold code are dropped (lane mostly untracked)
MAX_MODE_PCT = 80           # trips whose most common code covers >= 80 % are dropped
# (both compared in exact integers: count * 100 >= pct * n)
MIN_DISTINCT = 64           # trips with < 64 distinct codes are dropped
