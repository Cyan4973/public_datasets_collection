"""Pinned facts about Mendeley Data fr9t5fkkvz version 3 (Olive oil geography
by GC-IMS analysis, CC BY 4.0) and the deterministic run selection.

All numbers were read from the central directory of the version-3 bulk zip on
2026-12-21 (see README "Source resolution").
"""

DATASET_ID = "mendeley_gcims_olive_oil_flavourspec_drift_spectra_i16"
SERIES_ID = "gcims_drift_spectra_i16"

MENDELEY_ID = "fr9t5fkkvz"
VERSION = 3
DOI = "10.17632/fr9t5fkkvz.3"
NAME = "Olive oil geography by GC-IMS analysis"
LICENCE_SHORT = "CC BY 4.0"
LICENCE_URL = "http://creativecommons.org/licenses/by/4.0"

ZIP_SIZE = 3339745846
ZIP_ENTRIES = 157
CD_OFFSET = 3339724110
CD_SIZE = 21714
# bytes [CD_OFFSET, ZIP_SIZE): central directory (21,714) + EOCD (22)
CD_TAIL_LEN = ZIP_SIZE - CD_OFFSET
CD_TAIL_SHA256 = "f45857f551a22123b7200df3859ae2daef977f2b8c9258badcb1eb36fff81e50"

MEMBER_PREFIX = "Olive oil geography by GC-IMS analysis/IMS_Olive_Oil_Geography/"
ZIP_FLAGS = 0x0808  # bit 3 data descriptor + bit 11 UTF-8 names
ZIP_METHOD = 8  # deflate
DD_LEN = 16  # PK\x07\x08 + crc32 + csize + usize

# .mea geometry and acquisition settings every selected run must carry.
CHUNKS = 6939
SAMPLES_PER_CHUNK = 3150
PAYLOAD_BYTES = CHUNKS * SAMPLES_PER_CHUNK * 2  # 43,715,700
EXPECTED_HEADER = {
    "Chunks count": "0000006939",
    "Chunk averages": "6",
    "Chunk sample count": "3150",
    "Chunk sample rate": "150 [kHz]",
    "Chunk trigger duration": "150 [\u00b5s]",
    "Chunk trigger repetition": "21 [ms]",
    "Chunk voltrange": "10 [V]",
    "Class": '"manual/pos"',
    "Machine serial": '"OEM-100005"',
    "OEM Software Version": '"01.02"',
    "Machine type": '"OEM Module"',
}
HEADER_KEYS = [
    "Chunks count", "Chunk averages", "Chunk sample count", "Chunk sample rate",
    "Chunk trigger duration", "Chunk trigger repetition", "Chunk voltrange",
    "Class", "Machine serial", "Timestamp", "OEM Software Version",
    "Machine type", "Sample",
]

# Selection rule (re-derived from the central directory by
# gcims_download_check.py and gcims_verify.py): per country, sort the oil
# folders lexically, take the 7 folders at indices floor(k*(N-1)/6 + 0.5),
# k = 0..6, and within each folder the run with the earliest timestamp
# (lexically smallest YYMMDD_HHMMSS file name).
PER_COUNTRY = 7
COUNTRIES = ("Greece", "Italy", "Spain")

# (country, oil folder, file, local header offset, span to next local header
#  [= 30 + name + csize + 16-byte data descriptor], csize, usize, crc32)
SELECTION = [
    ("Greece", "O-034", "151207_144657.mea", 2554002130, 21400383, 21400244, 43716175, 0x50542EA3),
    ("Greece", "O-040", "151207_222501.mea", 2639242952, 21258743, 21258604, 43716176, 0x196C8E08),
    ("Greece", "O-046", "151209_211154.mea", 2765975198, 21065119, 21064980, 43716176, 0x2EBEEB9F),
    ("Greece", "O-055", "151210_192049.mea", 2892875125, 21708615, 21708476, 43716176, 0x7DC0DADE),
    ("Greece", "O-102", "151210_235154.mea", 3021266895, 21560421, 21560282, 43716176, 0x5949B42C),
    ("Greece", "O-104a", "151211_023435.mea", 3170517240, 21595419, 21595279, 43716176, 0x3E2EA197),
    ("Greece", "O-109", "151211_225401.mea", 3318671404, 21052706, 21052567, 43716176, 0x431F5215),
    ("Italy", "O-017", "151204_224012.mea", 21590716, 21223839, 21223701, 43716176, 0x270C1AAE),
    ("Italy", "O-020", "151205_031140.mea", 190490297, 21025018, 21024880, 43716176, 0xCBD9740A),
    ("Italy", "O-024", "151205_183600.mea", 427613434, 21282631, 21282493, 43716175, 0xF35F8F3B),
    ("Italy", "O-028", "151206_002507.mea", 638904448, 21043041, 21042903, 43716176, 0x917EE192),
    ("Italy", "O-031", "151206_045353.mea", 871565314, 21040261, 21040123, 43716176, 0x5423FBE9),
    ("Italy", "O-038", "151207_210409.mea", 1020753905, 21244334, 21244196, 43716176, 0x398D1503),
    ("Italy", "O-052", "151210_144931.mea", 1212467638, 21312945, 21312807, 43716175, 0xCD9BE3C0),
    ("Spain", "O-002", "151204_165119.mea", 1255136530, 21309879, 21309741, 43716175, 0x47D96B4D),
    ("Spain", "O-016", "151204_211947.mea", 1468322976, 21279086, 21278948, 43716176, 0xA86776D4),
    ("Spain", "O-042", "151209_152032.mea", 1681240741, 21010473, 21010335, 43716175, 0x3FD7815C),
    ("Spain", "O-049", "151209_223255.mea", 1895630319, 21874129, 21873991, 43716176, 0x15FA20B5),
    ("Spain", "O-105", "151211_172925.mea", 2089093930, 21967131, 21966993, 43716175, 0xB78219EC),
    ("Spain", "O-110a", "151212_001459.mea", 2280172165, 21040109, 21039970, 43716176, 0xF68A2043),
    ("Spain", "O-112", "151212_044506.mea", 2469366934, 20979824, 20979686, 43716176, 0xB42EB36A),
]

SAMPLE_COUNT = len(SELECTION)
TOTAL_SAMPLE_BYTES = SAMPLE_COUNT * PAYLOAD_BYTES  # 918,029,700
TOTAL_SPAN_BYTES = sum(row[4] for row in SELECTION)  # 447,274,106

# Degeneracy / alignment thresholds (shared by build and verify).
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.25
RIP_WINDOW = (900, 1200)  # drift-sample index window of the reactant-ion peak
MIN_RIP_ROW_SHARE = 0.95  # share of spectra whose maximum lies in RIP_WINDOW
MIN_RIP_MEDIAN = 1500  # median over spectra of the per-spectrum maximum


def member_name(country: str, oil: str, fname: str) -> str:
    return f"{MEMBER_PREFIX}{country}/{oil}/{fname}"


def span_filename(country: str, oil: str, fname: str) -> str:
    return f"{country}_{oil}_{fname[:-4]}.zipspan"


def sample_stem(country: str, oil: str, fname: str) -> str:
    return f"{country}_{oil}_{fname[:-4]}"


def timestamp_from_fname(fname: str) -> str:
    s = fname[:-4]
    return f"20{s[0:2]}-{s[2:4]}-{s[4:6]}T{s[7:9]}:{s[9:11]}:{s[11:13]}"


# The instrument names the file when the run starts and writes the header
# Timestamp a moment later: Italy/O-024/151205_183600.mea carries
# "2015-12-05T18:36:01". Accept a header timestamp within this many seconds of
# the file name; a different run would be minutes away (one run ~ 20+ min).
TIMESTAMP_TOLERANCE_S = 10


def timestamp_matches(header_value: str, fname: str) -> bool:
    """True if the quoted header Timestamp is within TIMESTAMP_TOLERANCE_S of
    the YYMMDD_HHMMSS file name."""
    from datetime import datetime
    v = header_value.strip()
    if len(v) < 2 or v[0] != '"' or v[-1] != '"':
        return False
    try:
        hdr = datetime.strptime(v[1:-1], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    ref = datetime.strptime(timestamp_from_fname(fname), "%Y-%m-%dT%H:%M:%S")
    return abs((hdr - ref).total_seconds()) <= TIMESTAMP_TOLERANCE_S
