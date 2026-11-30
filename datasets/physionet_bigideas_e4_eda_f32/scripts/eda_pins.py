"""Pinned upstream files of PhysioNet big-ideas-glycemic-wearable 1.1.2 used by
the physionet_bigideas_e4_eda_f32 recipe.

Sizes come from the physionet-open S3 ListObjectsV2 listing and SHA-256 values
from the release SHA256SUMS.txt (probed 2026-11-30). The versioned path is
immutable. The later release 1.1.3 (2026-04-13, not yet on the S3 mirror)
lists byte-identical SHA-256 values for all 16 EDA files; it only changed food
logs.
"""

DATASET_ID = "physionet_bigideas_e4_eda_f32"
SERIES_ID = "e4_wrist_eda_us_f32"
RELEASE = "big-ideas-glycemic-wearable/1.1.2"
S3_BASE_URL = "https://physionet-open.s3.amazonaws.com/big-ideas-glycemic-wearable/1.1.2"
PROJECT_PAGE_URL = "https://physionet.org/content/big-ideas-glycemic-wearable/1.1.2/"
DOI = "10.13026/zthx-5212"

SHA256SUMS_BYTES = 10655
SHA256SUMS_SHA256 = "61ca1494b74a53160e26a4b37f0b785f14f28f7fe3427a42e354c40e658cab1a"
SHA256SUMS_ENTRIES = 130
LICENSE_BYTES = 20402
LICENSE_SHA256 = "86c0ad300f6d380591298bc03652e30b81f65954bbf22435812bcfd46812ab06"

HEADER = b"datetime, eda"
NOMINAL_RATE_HZ = 4
NOMINAL_STEP_MS = 250

# (participant, release path, size_bytes, sha256), participant ascending.
EDA_FILES = (
    (1, "001/EDA_001.csv", 93682685, "9439c791cfcf90b407ae212ad9df6370ebbc58c2fbc102f8439c4d37736a232b"),
    (2, "002/EDA_002.csv", 92532703, "3dd96c13416be9c20453d694475990ed2aff163169650ee122f5575cb9872f29"),
    (3, "003/EDA_003.csv", 60934779, "90a2bc11f0384d1fcfebc5a8f381b3739f47e1cbe43a99c17d1dcbf78e468999"),
    (4, "004/EDA_004.csv", 66534819, "a7e76580478b944d13e359826f87ba1be4b41d081be7acaa30e445fe3d57d42c"),
    (5, "005/EDA_005.csv", 106311905, "a5247d093886379bfce90e6ecfa5df4cdcc30d27206b83fdc9b72a5eabf4222d"),
    (6, "006/EDA_006.csv", 73276344, "a059b114cc4521fd6519e603c5b7a3c34f7f2f57fcfb54ec1fc31fc0d7afea2a"),
    (7, "007/EDA_007.csv", 94555190, "9d7d5dcfc7c8d5ddf8ba490e33c0a278b3ad7f4d8160176028b27e340d0f7de3"),
    (8, "008/EDA_008.csv", 98076971, "4e36a1359139425a1ae8ff75661b8f6b04db9b6006d1100316d3abe9e88cd1a4"),
    (9, "009/EDA_009.csv", 93220346, "f6d9b48e457174b5ccc8b45bf136f0716eb49de88bd89d2d37c8a554bfd0c6e6"),
    (10, "010/EDA_010.csv", 95801488, "597095bd509e67e92e19a8c2f43e7ae0e7d73b5de2d285957250e348d320ff06"),
    (11, "011/EDA_011.csv", 98068632, "e91513fb0bfe6455c03de8ddb3e1a0bfb7f0aaa22b251171ff5e8539f4c0508b"),
    (12, "012/EDA_012.csv", 87029720, "6633958de45f5bc1c519d82959f19ccc012b8bf477e703e721bc46d0bacba0be"),
    (13, "013/EDA_013.csv", 105609630, "153ae996bd33c2df0232cfb393d2cbb0d58a20edb1a0723c4adff4bf90cac0f3"),
    (14, "014/EDA_014.csv", 69146094, "57fb2574415313b0637fd74d645fe20660f398860e0ad4c2467b4f78eb1bf912"),
    (15, "015/EDA_015.csv", 63919507, "64f1d986a22a77bf8caecb5a04267d2dcfc8931f8696fe872cd6d65529c16bc7"),
    (16, "016/EDA_016.csv", 81956953, "7cd81438caf23260b3065e80940b115097215cd9df08f8811a7edae4f2183d02"),
)
EDA_TOTAL_BYTES = 1380657766

# Degenerate-sample rule shared by build and verify.
MIN_VALUES = 24 * 3600 * NOMINAL_RATE_HZ  # one day of 4 Hz samples
MIN_DISTINCT_VALUES = 256
MAX_MOST_COMMON_FRACTION = 0.5


def local_name(participant: int) -> str:
    return f"EDA_{participant:03d}.csv"


def sample_name(participant: int) -> str:
    return f"p{participant:03d}"
