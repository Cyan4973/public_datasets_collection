"""Pinned constants for the CADICA (Mendeley Data p9bpx9ctcv v5) recipe.

Constants only; build (cadica_build.py) and verify (cadica_verify.py) each
implement their own parsing and selection logic on top of these values.
"""

DATASET_ID = "mendeley_cadica_siemens_artis_zee_coronary_angiography_cine_frames_u8"
SERIES_ID = "cadica_coronary_angiography_cine_frames_u8"

MENDELEY_ID = "p9bpx9ctcv"
VERSION = 5
DOI = "10.17632/p9bpx9ctcv.5"
TITLE = "CADICA: a new dataset for coronary artery disease"
LICENCE_SHORT = "CC BY 4.0"
LICENCE_URL = "http://creativecommons.org/licenses/by/4.0"

META_FILE = "dataset_v5.json"
FILES_FILE = "files_root_v5.json"
ZIP_FILE = "p9bpx9ctcv-5.zip"

# Outer (Mendeley bulk) zip: exactly one deflated member, no zip64.
ZIP_SIZE = 3_072_373_423
OUTER_MEMBER = "CADICA a new dataset for coronary artery disease/CADICA.zip"
OUTER_MEMBER_CRC32 = 0x015CEE5C
OUTER_MEMBER_CSIZE = 3_072_373_191
OUTER_MEMBER_USIZE = 3_076_112_179
OUTER_LOCAL_HEADER_OFFSET = 0
OUTER_CD_OFFSET = 3_072_373_296
OUTER_CD_SIZE = 105

# Inner zip (CADICA.zip): sha256 published by the Mendeley files API.
INNER_SHA256 = "ac945f946d076ac426975b9096d030df0b5a00ff5ac2c284eb5747b43dbad97b"
INNER_FILE_ID = "9088fc7c-629b-4a23-8553-5a4d3a5282e1"

# Frame raster pins (IHDR).
FRAME_WIDTH = 512
FRAME_HEIGHT = 512
FRAME_BIT_DEPTH = 8
FRAME_COLOUR_TYPE = 0
FRAME_INTERLACE = 0
FRAME_VALUES = FRAME_WIDTH * FRAME_HEIGHT

# Selection: N videos evenly spaced over all videos sorted by (patient, video):
# position k (0-based) takes sorted index floor((2k+1) * V / (2N)).
N_SELECT = 48

# Export regime. CADICA v5 was exported in patient blocks with different
# DICOM-to-PNG grey mappings (survey of the first/middle/last frame of all 668
# videos, documented in README.md):
#   p16-p24, p34-p42: a fixed native window, contiguous codes (<= 4 runs of
#     missing codes inside a frame's [min, max]), max code <= 238, never 255;
#   p1-p15: per-frame stretch to the full 0-255 range (17-127 gap runs/frame);
#   p25-p33: a stretching LUT with 65-106 gap runs per frame.
# Only the native-window block is collected (one regime, 333 videos). Every
# frame of every selected video must confirm it: code 255 unused and at most
# MAX_FRAME_CODE_GAP_RUNS runs of missing codes inside [frame min, frame max].
NATIVE_WINDOW_PATIENTS = frozenset(range(16, 25)) | frozenset(range(34, 43))
MAX_FRAME_CODE_GAP_RUNS = 8
FOLDERS = ("nonselectedVideos", "selectedVideos")

# Degeneracy thresholds (fatal in build and verify alike).
MIN_DISTINCT_PER_SAMPLE = 32
MAX_PRIMARY_BYTES = 1_000_000_000

# Known publisher stray: CADICA.zip v5 holds one frame file outside its own
# video folder. It is byte-identical (same CRC32 and size) to the twin frame
# p30/v2 #21, while p32/v10 already has its own complete frames 1-50.
# Both readers skip exactly this member after checking the CRC32/size pin and
# that its twin exists with the same CRC32/size; any other frame whose name
# does not match its directory stays fatal.
KNOWN_STRAYS = {
    # stray member name: (crc32, uncompressed size, twin member name)
    "CADICA/selectedVideos/p32/v10/input/p30_v2_00021.png":
        (0xE53AFA34, 104065, "CADICA/selectedVideos/p30/v2/input/p30_v2_00021.png"),
}
