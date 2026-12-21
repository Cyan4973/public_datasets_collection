#!/usr/bin/env python3
"""Semantic check of one downloaded hmi.B_720s segment file (used by download.sh).

usage: check_payload.py FILE SEGMENT
Decodes the RICE_1 tile-compressed image (header regime, DATASUM, HDU
CHECKSUM, full Rice decode), requires 4096x4096, physical codes (stored - 128)
inside the documented set plus BLANK, and the documented off-disk code at the
four image corners. Prints "sha256 blank_pixels" on success; exits non-zero on
any violation.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits  # noqa: E402


def main() -> None:
    path, seg = sys.argv[1], sys.argv[2]
    blob = Path(path).read_bytes()
    if not blob.startswith(b"SIMPLE  =                    T"):
        raise SystemExit(f"{path}: not a FITS file")
    stored, nx, ny, _ = hmi_fits.decode_segment(blob)
    if (nx, ny) != (hmi_fits.NX, hmi_fits.NY):
        raise SystemExit(f"{path}: dims {nx}x{ny} != 4096x4096")
    hist = hmi_fits.physical_histogram(stored)
    allowed = set(hmi_fits.SEGMENT_CODES[seg]) | {hmi_fits.BLANK_STORED + hmi_fits.BZERO}
    if not set(hist) <= allowed:
        raise SystemExit(f"{path}: undocumented codes {sorted(set(hist) - allowed)}")
    corners = hmi_fits.corner_values(hmi_fits.to_physical_u8(stored), nx, ny)
    if corners != {hmi_fits.OFF_DISK_CODE[seg]}:
        raise SystemExit(f"{path}: corner (off-disk) codes {sorted(corners)} != {hmi_fits.OFF_DISK_CODE[seg]}")
    print(hashlib.sha256(blob).hexdigest(), hist.get(hmi_fits.BZERO, 0))


if __name__ == "__main__":
    main()
