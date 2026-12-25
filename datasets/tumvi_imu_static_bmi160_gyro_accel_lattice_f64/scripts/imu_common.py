"""Shared constants and the chunked .npy row reader for the TUM VI imu-static recipe.

Pure standard library. The source is dataset-calib-imu-static2.npy (NumPy
format v1.0, '<f8', C order, shape (79964381, 8)); each row is
[timestamp, gyro_x, gyro_y, gyro_z, accel_x, accel_y, accel_z, temperature].
The recipe range-downloads the leading PREFIX_ROWS whole rows.
"""
from __future__ import annotations

import hashlib
import math
import sys
from array import array

DATASET_ID = "tumvi_imu_static_bmi160_gyro_accel_lattice_f64"
SOURCE_NAME = "dataset-calib-imu-static2.npy"
SOURCE_URL = "https://cdn3.vision.in.tum.de/tumvi/imu_static/dataset-calib-imu-static2.npy"
FULL_SIZE = 5_117_720_464
FULL_ROWS = 79_964_381
FULL_MD5 = "a1c62269c620a77b7c4b902887a26f54"

NCOLS = 8
ROW_BYTES = 64
HEADER = (b"\x93NUMPY\x01\x00F\x00"
          b"{'descr': '<f8', 'fortran_order': False, 'shape': (79964381, 8), }   \n")
HEADER_LEN = 80
HEADER_SHA256 = "746652fc82000f2f54bc4cfb1766892fc581a34d850963309277aaa38b8acb39"

PREFIX_ROWS = 15_000_000
PREFIX_BYTES = HEADER_LEN + PREFIX_ROWS * ROW_BYTES  # 960,000,080
PREFIX_NAME = "dataset-calib-imu-static2.npy.prefix_rows15000000"

# Full-prefix sha256, pinned from the first driver download on 2026-12-25
# (the published md5 covers only the full 5.1 GB file); check_prefix.py and
# verify.py enforce it. The sparse window pins below were taken from
# author-phase range GETs and are always enforced too.
PREFIX_SHA256 = "82cabcdf0b8ccce59e46d90eec05791618034c369388d48de5f26cd2c2b222dc"

# (offset, length, sha256) windows inside the prefix, from range GETs on 2026-12-25.
WINDOW_PINS = [
    (0, 65536, "58d8f0cdeed36ef792ac083972524c26ba61d10340927c6cf46c981714d46174"),
    (240_000_080, 65536, "9c7ace14f23be5f2a10d7ff71e5864f7adcd13739a262a7a1d1ff5e49a9b0dc2"),
    (384_000_080, 8_000_000, "2ed5e5be8a9696ee1c3531f05ababe4ec3efe86af7a5f3c3dc4748a0ca998bd5"),
    (480_000_080, 65536, "30760686af8b5bbcd05403daca884291c993ad71310df8429d7fe905f4c3fb84"),
    (720_000_080, 65536, "3c2a16fef924fecf30ee4877504b45d16257badfaac4b81efaf1f363e4f8a7e2"),
    (959_934_544, 65536, "6dcf720e0bcce25c7c2d146660cf2b538f3eb5b96442ac333a4a39e903f22c8d"),
]

# BMI160 ranges: gyro +-500 deg/s on int16 (65.6 LSB per deg/s) published in rad/s;
# accelerometer +-4 g on int16 (8192 LSB per g) with g = 9.81 m/s^2.
GYRO_STEP = math.radians(500.0 / 32768.0)   # 2.6631610900792384e-4 rad/s
ACCEL_STEP = 9.81 / 8192.0                  # 1.19750976562e-3 m/s^2
LATTICE_TOL = 1e-9                          # max |x/step - round(x/step)|
K_MAX = 32768

# Emitted series: (series_id, column, role, lattice step or None)
SERIES = [
    ("gyro_x", 1, "primary", GYRO_STEP),
    ("accel_z", 6, "primary", ACCEL_STEP),
    ("timestamp", 0, "auxiliary", None),
]
SAMPLE_NAME = "dataset-calib-imu-static2_rows00000000-14999999.bin"

CHUNK_ROWS = 65536


class ValidationError(Exception):
    pass


def check_header(head: bytes) -> None:
    if head[:6] != b"\x93NUMPY":
        raise ValidationError("not a .npy file (bad magic)")
    if head[6:8] != b"\x01\x00":
        raise ValidationError(f"unexpected .npy version {head[6]}.{head[7]}")
    hlen = int.from_bytes(head[8:10], "little")
    if 10 + hlen != HEADER_LEN:
        raise ValidationError(f"unexpected header length {hlen}")
    if head[:HEADER_LEN] != HEADER:
        raise ValidationError(f"header differs from pin: {head[:HEADER_LEN]!r}")
    if hashlib.sha256(head[:HEADER_LEN]).hexdigest() != HEADER_SHA256:
        raise ValidationError("header sha256 differs from pin")


def iter_row_chunks(path: str, rows: int, chunk_rows: int = CHUNK_ROWS):
    """Yield (first_row, array('d')) chunks of whole rows (native little-endian doubles)."""
    with open(path, "rb") as fh:
        check_header(fh.read(HEADER_LEN))
        done = 0
        while done < rows:
            n = min(chunk_rows, rows - done)
            buf = fh.read(n * ROW_BYTES)
            if len(buf) != n * ROW_BYTES:
                raise ValidationError(f"short read at row {done}: {len(buf)} bytes")
            a = array("d")
            a.frombytes(buf)
            if sys.byteorder != "little":
                a.byteswap()
            yield done, a
            done += n


def lattice_failures(values, step: float, tol: float = LATTICE_TOL, kmax: int = K_MAX) -> list:
    """Return the values that are non-finite or not within tol of an integer multiple of step."""
    isfinite = math.isfinite
    bad = []
    for x in values:
        if not isfinite(x):
            bad.append(x)
            continue
        q = x / step
        k = round(q)
        if not (abs(q - k) < tol) or abs(k) > kmax:
            bad.append(x)
    return bad


def f32_exact(x: float, _a=array("f", [0.0])) -> bool:
    _a[0] = x
    return _a[0] == x
