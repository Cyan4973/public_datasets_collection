"""Pinned constants shared by validate_download.py, build.py and verify.py."""
from __future__ import annotations

DATASET_ID = "gdr_forge_16b_neubrex_rfs_dss_strain_change_f32"
SERIES_ID = "rfs_dss_strain_change_f32"

# Fixed scan stride: keep source rows r with r > 0 and r % STRIDE == 0 in each
# file.  Row 0 of each file is the all-zero reference acquisition.  Scans are
# about 49 s apart, so the kept scans are about 6.5 min apart.
STRIDE = 8

NCOLS = 37427           # depth points per scan (0.3332 ft = ~10.2 cm sampling)
LATTICE_STEP = 4.0 / 61.0  # micro-strain; observed value lattice k * 4/61

# (part label, local file name, byte size, rows of /data, HDF5 chunk shape of
#  /data (rows, depth, element size), first stamp us, last stamp us)
FILES = [
    ("part1",
     "Utah Forge 16B(78)-32 - strain change - smf 2 - evo 4 - part 1.h5",
     233501617, 3164, (50, 585, 4), 1723233624488974, 1723388425439953),
    ("part2",
     "Utah Forge 16B(78)-32 - strain change - smf 2 - evo 4 - part 2.h5",
     288035762, 6743, (53, 585, 4), 1723487878977624, 1723817546100298),
]

ROOT_LINKS = ["data", "depth", "stamps", "stamps_unix"]
EXPECTED_DATA_ATTRS = {
    "DataType": "strain",
    "DataUnitLabel": "micro-strain",
    "WellName": "Utah Forge 16B(78)-32",
    "TimeZoneOffset": "-00:00",
}
DEPTH_FIRST_FT = 0.009765625
DEPTH_LAST_FT = 12471.4091796875


def selected_rows(nrows: int) -> list[int]:
    return [r for r in range(STRIDE, nrows, STRIDE)]


def sample_name(part: str, row: int) -> str:
    return f"{part}_scan_r{row:05d}.bin"
