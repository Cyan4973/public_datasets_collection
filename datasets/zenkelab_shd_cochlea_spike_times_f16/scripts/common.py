#!/usr/bin/env python3
"""Pinned constants shared by the SHD recipe scripts."""
from __future__ import annotations

DATASET_ID = "zenkelab_shd_cochlea_spike_times_f16"
SERIES_ID = "shd_spike_times_f16"
BASE_URL = "https://zenkelab.org/datasets/shd"

README_SHA256 = "4cad14db093f56080b5377d6b39e8b0b54ce5ad8ffa4c2b92fe2e5f6700507bc"
LICENSE_SENTENCE = (
    "The data sets are licensed under the [Creative Commons BY 4.0 license]"
    "(https://creativecommons.org/licenses/by/4.0/)."
)

# split -> pinned upstream facts.  gz size = HTTP Content-Length, md5 from the
# upstream md5sums.txt, isize = decompressed size (gzip trailer ISIZE, equal to
# the HDF5 superblock end-of-file address), rows = spikes/times dataspace.
SPLITS = {
    "train": {
        "gz_name": "shd_train.h5.gz",
        "gz_size": 130_839_480,
        "gz_md5": "d47c9825dee33347913e8ce0f2be08b0",
        "isize": 268_826_085,
        "rows": 8_156,
    },
    "test": {
        "gz_name": "shd_test.h5.gz",
        "gz_size": 38_137_408,
        "gz_md5": "3062a80ec0c5719404d5b02e166543b1",
        "isize": 78_719_235,
        "rows": 2_264,
    },
}
SPLIT_ORDER = ("train", "test")

TIMES_PATH = "spikes/times"
LABELS_PATH = "labels"
SPEAKER_PATH = "extra/speaker"

# Physical sanity bound for a firing time inside one spoken-digit utterance
# (seconds).  Realized maxima are ~1.4 s; anything beyond is fatal.
MAX_TIME_SECONDS = 10.0
# Rows with fewer spikes than this, or a single distinct time, are dropped as
# degenerate (recorded in build_stats.json and re-derived by verify).
MIN_ROW_VALUES = 2

MAX_PRIMARY_BYTES = 1_000_000_000
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
