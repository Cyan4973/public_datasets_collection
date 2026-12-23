"""Pins for the PhysioNet MICRO standstill releases music-motion-2012 1.0 and
music-motion-2015 1.0 (University of Oslo fourMs/RITMO).

Sizes come from the PhysioNet directory listings and SHA-256 digests from the
release SHA256SUMS.txt files (both fetched 2026-12-23). Marker lists come from
the MARKER_NAMES header line of every TSV (range probe of the first 2 KB of
each file, 2026-12-23); build and verify re-read MARKER_NAMES from the files
and require it to equal the pin.
"""
from __future__ import annotations

import re

DATASET_ID = "physionet_micro_standstill_qualisys_head_marker_z_f64"
SERIES_ID = "micro_head_marker_z_mm_f64"

RELEASES = {
    "2012": {
        "base_url": "https://physionet.org/files/music-motion-2012/1.0",
        "landing_url": "https://physionet.org/content/music-motion-2012/1.0/",
        "doi": "10.13026/4h9d-gf10",
        "sums_bytes": 3458,
        "sums_sha256": "983c8f2f46a2e98e5b8f553647b24df63848e28ac221914ff8261527bb0f6eeb",
        "data_dir": "mocap_data",
    },
    "2015": {
        "base_url": "https://physionet.org/files/music-motion-2015/1.0",
        "landing_url": "https://physionet.org/content/music-motion-2015/1.0/",
        "doi": "10.13026/dfv0-sb95",
        "sums_bytes": 1855,
        "sums_sha256": "74f00f884861c97b5db3ee492b9191dc131e50c913d0be68ad0ace75ae9c61d2",
        "data_dir": "movement_data",
    },
}

LICENSE_BYTES = 14842
LICENSE_SHA256 = "9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2"

# (year, session stem, size_bytes, sha256, NO_OF_FRAMES, MARKER_NAMES)
TSV_PINS = [
    ("2012", "nmA", 8432197, "9483b0360a19623530f9bcad0d623174590233285eb8afbc7909d32da681a213", 36001,
     "static s1 s2 s3 s4 s9 s10 s11 s12"),
    ("2012", "nmB", 10159896, "8d09fe80a851d7a82adb7d08137180c82b9f4a1f3af11bd501f32dc0728e74f6", 35601,
     "static s1 s2 s3 s4 s5 s6 s7 s8 s11 s12"),
    ("2012", "nmC", 12185956, "ff191946cddfbfc62ea5d40bf22ddd93f17276a9aa298ded2fa9c1597be8c42c", 35901,
     "static s1 s2 s3 s4 s5 s6 s7 s8 s9 s10 s11 s12"),
    ("2012", "nmD", 11086010, "5b00ca6e6daa86de18759cebe64de8bcac7d7a70095b00a1dc4051e9d05c3d99", 35901,
     "static s1 s2 s3 s4 s5 s7 s8 s9 s10 s11 s12"),
    ("2012", "nmE", 8449410, "96cf95f9eb56b8e7af857564fd5f908a90f2f3022822cba6f9c8356ea4bb4c4b", 35801,
     "s3 s4 s5 s6 s7 s8 s9 s10 s12"),
    ("2012", "nmF", 6462319, "1597580e5d0943bd2e9c4c0d22e5a2a8bf6276c71c4698e35636ec7c1807a3a6", 35901,
     "static s1 s5 s8 s9 s11 s12"),
    ("2012", "nmG", 11263056, "aec6f09b5ef51d61a7f23c47f44d901d52f7c49f344c9a5daf055a10736a606e", 35901,
     "static s1 s2 s3 s4 s5 s7 s8 s9 s10 s11 s12"),
    ("2012", "nmH", 10375820, "4c1fa3fdf5d54e1443914c7cf0eb18046627e8d2240c9a022506b33c06a3a7c3", 35901,
     "static s1 s2 s3 s4 s7 s8 s9 s10 s11 s12"),
    ("2015", "NM0001", 15553723, "6409e9a74fb2b2ae7ddb20e9114f231a5a5a8eecee0175b802aaa89379dd1e30", 36000,
     "S1 S2 S3 S4 S5 S6 S7 S8 S9 S10 S11 S12 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0002", 10693305, "6a562910e7a5c8507e69cc9527f234786880e4e7ea41fae23996a6aaa0a5809f", 36000,
     "S2 S5 S6 S8 S9 S10 S11 S12 Corner1 Corner2 Corner3"),
    ("2015", "NM0003", 12636150, "6eb42826294e1b9fc836e86b832d24b5fce24978a73bdc5a55f0d986fad1ff35", 36000,
     "S1 S2 S3 S4 S5 S6 S9 S10 S11 S12 Corner1 Corner2 Corner3"),
    ("2015", "NM0004", 14393481, "8b08d76f38d83f4e05a0c9211b62f0741724c6108732ba48751ca3bd67ea0bc0", 36000,
     "S1 S2 S3 S4 S5 S6 S7 S8 S9 S10 S11 S12 Corner1 Corner2 Corner3"),
    ("2015", "NM0005", 14472569, "ae2e1c95664d53a8cc8a39816888bfb1fa775d1aae707735fe1ee72652d689cd", 36000,
     "S1 S2 S3 S4 S5 S6 S7 S8 S10 S11 S12 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0006", 11592270, "4ac6e85422fb50cc511ddc7466df7a153e25ee2a29f6dde05b7c54c3e7224a2c", 36000,
     "S1 S2 S3 S4 S5 S6 S7 S8 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0007", 13581838, "e8ddd6ff7591e5a4658c3e1cbdbe444f4c31fd803336f213812172b253ca4b92", 36000,
     "S2 S3 S4 S5 S7 S8 S9 S10 S11 S12 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0008", 6741060, "1eb63db718bbbebbb52cbb3ecf1b3dcacd57ef65b214343ecb82c093ef27c8f7", 36000,
     "S5 S6 S8 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0009", 14434501, "4fe1b28e9d6ecb153a06b7be9bb4ac6ba2b939f4396f362c755023ed1188f63e", 36000,
     "S1 S2 S3 S5 S6 S7 S8 S9 S10 S11 S12 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0010", 11634107, "a61221c508a69ce30ba01a8dd0ae72088b6d14402a01f0e7b3648619aa96a3bd", 36000,
     "S1 S2 S4 S5 S6 S7 S8 S9 Corner1 Corner2 Corner3 Corner4"),
    ("2015", "NM0011", 13316734, "51b073eb247e819bdd776fe7f0f1bdc489ab54586ce72f47c7cb750e7ebbce91", 36000,
     "S1 S2 S3 S4 S5 S6 S7 S8 S9 S10 S11 S12 Corner2 Corner3"),
    ("2015", "NM0012", 4860336, "6001784843060d667fd18b676c8fc99782fb8f6978480f89cea790405ac0430a", 36000,
     "S5 S6 S7 Corner2 Corner3"),
]

# Participant head markers: s1..s12 (2012) / S1..S12 (2015). Reference markers
# ('static' tripod marker in 2012, 'Corner1'..'Corner4' room markers in 2015)
# are excluded. Any other marker name is fatal.
PARTICIPANT_RE = re.compile(r"^[sS](?:[1-9]|1[0-2])$")
REFERENCE_MARKERS = {"static", "Corner1", "Corner2", "Corner3", "Corner4"}

# QTM header keys expected before the column-name row, in order.
HEADER_KEYS = [
    "NO_OF_FRAMES", "NO_OF_CAMERAS", "NO_OF_MARKERS", "FREQUENCY", "NO_OF_ANALOG",
    "ANALOG_FREQUENCY", "DESCRIPTION", "TIME_STAMP", "DATA_INCLUDED", "MARKER_NAMES",
]
FREQUENCY_VALUES = {"2012": "100", "2015": "100.0"}
SAMPLING_HZ = 100


def tsv_rows():
    for year, stem, size, sha, frames, markers in TSV_PINS:
        rel = RELEASES[year]
        yield {
            "year": year,
            "stem": stem,
            "file": f"{year}/{stem}.tsv",
            "url": f"{rel['base_url']}/{rel['data_dir']}/{stem}.tsv",
            "sums_path": f"{rel['data_dir']}/{stem}.tsv",
            "size": size,
            "sha256": sha,
            "frames": frames,
            "markers": markers.split(),
        }


def participant_markers(markers: list[str]) -> list[str]:
    out = []
    for m in markers:
        if PARTICIPANT_RE.match(m):
            out.append(m)
        elif m not in REFERENCE_MARKERS:
            raise ValueError(f"unexpected marker name {m!r}")
    return out


TOTAL_TSV_BYTES = sum(p[2] for p in TSV_PINS)
TOTAL_PARTICIPANT_MARKERS = sum(len(participant_markers(p[5].split())) for p in TSV_PINS)
