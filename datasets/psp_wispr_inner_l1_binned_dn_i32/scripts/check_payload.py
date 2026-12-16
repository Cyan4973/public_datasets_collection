#!/usr/bin/env python3
"""Semantic validation of one downloaded WISPR-Inner L1 FITS file.

usage: check_payload.py <fits path> <sources.tsv> <filename>

Checks: exact size, MD5 equal to the pinned single-part ETag, FITS header regime
(wispr_fits.REQUIRED: DETECTOR=1, 2x2 binning, 960x1024 BITPIX 32, BSCALE 1 / BZERO 0,
NSUMEXP 5, LOW gain, V1, lossless, ...), header END inside block 7, filename/DATE-OBS
identity, pinned header facts (DATE-OBS, XPOSURE, DATAMIN, DATAMAX, DATAP99), zero FITS
padding, and that the decoded image agrees with the header statistics (no zero pixel,
minimum nonzero value = DATAMIN, maximum = DATAMAX). Prints the SHA-256 on success;
exits non-zero with a message otherwise.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wispr_fits as W  # noqa: E402


def decode_be_i32(data: bytes) -> array:
    a = array("i")
    if a.itemsize != 4:
        raise SystemExit("platform int is not 4 bytes")
    a.frombytes(data)
    if sys.byteorder == "little":
        a.byteswap()
    return a


def check_blob(blob: bytes, row: dict | None) -> tuple[dict, array]:
    """Validate a whole file image; return (header, decoded big-endian->native pixels)."""
    if len(blob) != W.FILE_SIZE:
        raise ValueError(f"size {len(blob)} != {W.FILE_SIZE}")
    h, _hist, off = W.parse_header(blob[:W.HEADER_SIZE])
    if off != W.HEADER_SIZE:
        raise ValueError(f"data offset {off} != {W.HEADER_SIZE}")
    probs = W.regime_problems(h)
    if probs:
        raise ValueError("header regime: " + "; ".join(probs))
    if row is not None:
        if not W.key_matches_header(row["key"], h):
            raise ValueError("key/FILENAME/DATE-OBS identity mismatch")
        pins = {"date_obs": "DATE-OBS", "xposure": "XPOSURE", "datamin": "DATAMIN",
                "datamax": "DATAMAX", "datap99": "DATAP99"}
        for col, kw in pins.items():
            if str(h.get(kw)) != row[col]:
                raise ValueError(f"pinned {kw} {row[col]!r} != header {h.get(kw)!r}")
    pad = blob[W.HEADER_SIZE + W.DATA_BYTES:]
    if len(pad) != W.PAD_BYTES or pad.count(0) != len(pad):
        raise ValueError("non-zero FITS data padding")
    px = decode_be_i32(blob[W.HEADER_SIZE:W.HEADER_SIZE + W.DATA_BYTES])
    if px.count(0):
        raise ValueError(f"{px.count(0)} zero pixels (header DATAZER={h.get('DATAZER')})")
    lo, hi = min(px), max(px)
    if lo < 0 or hi > W.DSATVAL:
        raise ValueError(f"pixel range {lo}..{hi} outside 1..DSATVAL")
    if lo != int(h["DATAMIN"]) or hi != int(h["DATAMAX"]):
        raise ValueError(f"decoded min/max {lo}/{hi} != DATAMIN/DATAMAX {h['DATAMIN']}/{h['DATAMAX']}")
    return h, px


def main() -> None:
    path, sources, filename = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    rows = [r for r in csv.DictReader(open(sources, newline=""), delimiter="\t")
            if r["filename"] == filename]
    if len(rows) != 1:
        raise SystemExit(f"{filename}: not pinned exactly once in sources.tsv")
    row = rows[0]
    blob = path.read_bytes()
    if hashlib.md5(blob).hexdigest() != row["md5_etag"]:
        raise SystemExit(f"{filename}: MD5 != pinned ETag {row['md5_etag']}")
    try:
        check_blob(blob, row)
    except ValueError as e:
        raise SystemExit(f"{filename}: {e}")
    print(hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
