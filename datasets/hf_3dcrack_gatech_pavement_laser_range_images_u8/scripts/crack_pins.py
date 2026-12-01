"""Pinned constants for hf_3dcrack_gatech_pavement_laser_range_images_u8.

Shared by download/build/verify (constants only, no decoding code).
"""

DATASET_ID = "hf_3dcrack_gatech_pavement_laser_range_images_u8"
SERIES_ID = "pavement_range_image_u8"

HF_REVISION = "954cbf1c226c00f58f5a3b52fe532e0a982793c5"
HF_BASE = f"https://huggingface.co/datasets/THiNK327/3DCrack/resolve/{HF_REVISION}"

ZIP_NAME = "3DCrack_v1.zip"
ZIP_URL = f"{HF_BASE}/raw/{ZIP_NAME}"
ZIP_BYTES = 238011522
ZIP_MD5 = "62188344ebdb4a4fef2618de9471df50"  # HF README; identical to IEEE DataPort / Zenodo
ZIP_SHA256 = "cf155a803d66b62871b301f3f1b2ae5bc194d81d02d5c0be6ea2099d2b5fcf3c"  # HF LFS oid
ZIP_ENTRIES = 4536

README_NAME = "README.md"
README_URL = f"{HF_BASE}/README.md"
README_BYTES = 5474
README_SHA256 = "776305c4d8157ff254d2ab09a8c6580142d62e663712954d7a631f922831038a"
README_LICENSE_SNIPPETS = (
    "license: cc-by-4.0",
    "[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)",
    "range (depth) images of pavement surfaces",
)

ROOT = "3DCrack_v1/"
SPLITS = ("Test", "Train", "Val")  # alphabetical = sample order
SPLIT_IMAGE_COUNTS = {"Train": 1139, "Val": 245, "Test": 250}
SPLIT_CVM_COUNTS = {"Train": 870, "Val": 185, "Test": 197}
IMAGE_MEMBERS = 1634

WIDTH = 512   # PNG IHDR width  (columns)
HEIGHT = 624  # PNG IHDR height (rows)
VALUES_PER_IMAGE = WIDTH * HEIGHT  # 319,488

# Byte-identical image members published in two splits (same CRC32, size and
# pixels). The first occurrence in sorted member order (Test < Train < Val) is
# kept; the later copy is dropped. Build and verify require exactly this set.
EXPECTED_DUPLICATES = {
    "3DCrack_v1/Train/img/sample_000131.png": "3DCrack_v1/Test/img/sample_000131.png",
    "3DCrack_v1/Val/img/sample_000130.png": "3DCrack_v1/Train/img/sample_000130.png",
}
EXPECTED_SAMPLES = IMAGE_MEMBERS - len(EXPECTED_DUPLICATES)  # 1632

# Degeneracy thresholds (fatal in build and verify).
MIN_DISTINCT = 16
MAX_MODE_FRACTION = 0.90

# Aggregate SHA-256 over "<sample file name>\t<sample sha256>\n" lines in index
# order. Pinned from the first real build (2026-11-30), confirmed by verify.
AGGREGATE_SHA256 = "92e6ff31cb08540be9851df370c1028be656b8a4ac3055a4be96a1d749d91f24"
