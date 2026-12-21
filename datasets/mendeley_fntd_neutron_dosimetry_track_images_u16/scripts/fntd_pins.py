"""Pinned facts about Mendeley Data pwh8tph424 version 3 (bulk zip) used by
download/build/verify. Resolved on 2026-12-20 by range requests against
https://data.mendeley.com/public-api/zip/pwh8tph424/download/3 (302 to a
presigned S3 object pwh8tph424-3.zip, Last-Modified 2026-03-02T15:40:02Z)."""

DATASET_ID = "mendeley_fntd_neutron_dosimetry_track_images_u16"
SERIES_ID = "fntd_readout_intensity_u16"
MENDELEY_ID = "pwh8tph424"
VERSION = 3

# Whole zip object.
ZIP_SIZE = 1080829436
ZIP_ENTRIES = 7800

# Central directory + end-of-central-directory record (no zip comment):
# bytes [CD_OFFSET, ZIP_SIZE) of the zip.
CD_OFFSET = 1079689714
CD_SIZE = 1139700
CD_TAIL_SIZE = ZIP_SIZE - CD_OFFSET  # 1,139,722 = CD + 22-byte EOCD
CD_TAIL_SHA256 = "e66a321f8578a5d0377d8254c23d878b35279d4a775b298589b3ab50d7a2d3ce"

# The 1,800 imagesTr members are stored contiguously at the start of the
# zip; the first non-imagesTr local header starts at PREFIX_LEN.
PREFIX_LEN = 494510150
# sha256 of bytes [0, PREFIX_LEN), pinned from the first fetch (2026-12-20);
# every member is also CRC32/size checked against the pinned central directory.
PREFIX_SHA256 = "0cd0b8baa69a3f7f33ed559428945b39f7c8bd288e1c330e2043dd7f5a5cce02"

ZIP_TOP = "Dataset of Fluorescent Nuclear Track Detector imag/"
MEMBER_PREFIX = ZIP_TOP + "imagesTr/PTB_all_energies_1mm_no_background_"
MEMBER_SUFFIX = "_0000.png"
N_FRAMES = 1800
WIDTH = 504
HEIGHT = 504
FRAME_BYTES = WIDTH * HEIGHT * 2
TOTAL_BYTES = N_FRAMES * FRAME_BYTES  # 914,457,600


def member_index(name: str):
    """Return the 4-digit case index of an imagesTr raw-image member, else None."""
    if not (name.startswith(MEMBER_PREFIX) and name.endswith(MEMBER_SUFFIX)):
        return None
    mid = name[len(MEMBER_PREFIX):-len(MEMBER_SUFFIX)]
    if len(mid) != 4 or not mid.isdigit():
        return None
    return int(mid)
