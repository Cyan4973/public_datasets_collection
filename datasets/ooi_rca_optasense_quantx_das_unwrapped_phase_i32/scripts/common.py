"""Shared constants for ooi_rca_optasense_quantx_das_unwrapped_phase_i32.

Everything that defines the selection lives here so build.py, verify.py,
validate_download.py and selftest.py agree on it.
"""
from __future__ import annotations

DATASET_ID = "ooi_rca_optasense_quantx_das_unwrapped_phase_i32"
SERIES_ID = "das_optical_phase_i32"

RUN_DIR = "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-03T15_06_51-0700"
BASE_URL = ("http://piweb.ooirsn.uw.edu/das/data/Optasense/NorthCable/TransmitFiber/"
            + RUN_DIR + "/")
RUN_FILE_COUNT = 2399  # files in the run directory listing (2021-11-03T22:08Z .. 2021-11-05T14:06Z)

# Five files at the centres of five equal bins of the 2,399-file listing
# (listing index (2k+1)*2399//10, k = 0..4), i.e. one 60-s file every 8 h.
# (listing index, file name, Content-Length).  SHA-256 digests are pinned in
# download.sh and manifest.toml (from the first download, 2026-12-23).
FILES = [
    (239, "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T020702Z.h5", 817119474),
    (719, "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T100702Z.h5", 810871132),
    (1199, "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T180702Z.h5", 832490323),
    (1679, "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-05T020702Z.h5", 829969333),
    (2159, "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-05T100702Z.h5", 823416537),
]

GEOMETRY_FILE = "north_DAS_latlondepth.txt"

# HDF5 layout of every file (checked, never assumed)
DATA_PATH = ("Acquisition", "Raw[0]", "RawData")
TIME_PATH = ("Acquisition", "Raw[0]", "RawDataTime")
NLOCI = 32600
NTIME = 12000
CHUNK = (510, 128)
SAMPLE_PERIOD_US = 5000  # 200 Hz

# Locus window: the channels of the published North-cable channel-location
# table (E. Williams, Caltech; processed/metadata/Geometry/...with_depth/
# north_DAS_latlondepth.txt), i.e. from the beach landing (locus 942, 1,884 m)
# to the repeater / offshore limit of interrogation (locus 32459, 64,918 m).
# Inside the window every 32nd locus (65.3 m > 51 m gauge length) is kept.
LOCUS_FIRST = 942
LOCUS_LAST = 32459
LOCUS_STRIDE = 32
SELECTED_LOCI = tuple(range(LOCUS_FIRST, LOCUS_LAST + 1, LOCUS_STRIDE))  # 985 loci, 942 .. 32430

# Degenerate-trace rule (build and verify): a trace with fewer than this many
# distinct values is dropped and recorded (none expected).
MIN_DISTINCT = 16

# Attribute pins checked by validate_download.py and build.py
EXPECTED_ACQ_ATTRS = {
    "NumberOfLoci": 32600,
    "StartLocusIndex": 0,
    "PulseRate": 1000.0,
    "SpatialSamplingIntervalUnit": "m",
    "GaugeLengthUnit": "m",
}
EXPECTED_ACQ_APPROX = {
    "SpatialSamplingInterval": 2.0419046878814697,
    "GaugeLength": 51.0476188659668,
}
EXPECTED_RAW_ATTRS = {
    "NumberOfLoci": 32600,
    "StartLocusIndex": 0,
    "OutputDataRate": 200.0,
    "RawDataUnit": "rad * 2PI/2^16",
    "RawDescription": "Diversity Processed Phase Dual Pulse Balanced. Ocp 20",
}
VENDOR_PREFIX = "OptaSense IU Setup 1.7.3"
