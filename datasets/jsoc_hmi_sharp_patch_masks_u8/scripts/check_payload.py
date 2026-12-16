#!/usr/bin/env python3
"""Semantic check of one downloaded SHARP segment file (used by download.sh).

usage: check_payload.py FILE SEGMENT NX NY
Decodes the RICE_1 tile-compressed image (header regime, DATASUM, HDU
CHECKSUM, full Rice decode), checks the image dims against the pin and the
physical codes (stored - 128) against the documented set plus BLANK.
Prints "sha256 blank_pixels" on success; exits non-zero on any violation.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharp_fits  # noqa: E402


def main() -> None:
    path, seg, nx, ny = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    blob = Path(path).read_bytes()
    if not blob.startswith(b"SIMPLE  =                    T"):
        raise SystemExit(f"{path}: not a FITS file")
    stored, dx, dy, _ = sharp_fits.decode_segment(blob)
    if (dx, dy) != (nx, ny):
        raise SystemExit(f"{path}: dims {dx}x{dy} != pinned {nx}x{ny}")
    hist = sharp_fits.physical_histogram(stored)
    allowed = set(sharp_fits.SEGMENT_CODES[seg]) | {sharp_fits.BLANK_STORED + sharp_fits.BZERO}
    if not set(hist) <= allowed:
        raise SystemExit(f"{path}: unexpected codes {sorted(set(hist) - allowed)}")
    print(hashlib.sha256(blob).hexdigest(), hist.get(sharp_fits.BZERO, 0))


if __name__ == "__main__":
    main()
