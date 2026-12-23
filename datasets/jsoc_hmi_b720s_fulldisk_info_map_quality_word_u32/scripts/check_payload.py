#!/usr/bin/env python3
"""Semantic check of one downloaded hmi.B_720s info_map file (used by download.sh).

usage: check_payload.py FILE DATASUM CHECKSUM CRPIX1 CRPIX2 CDELT1 RSUN_OBS
Decodes the RICE_1 tile-compressed int32 image (header regime, DATASUM and HDU
CHECKSUM, both equal to the values pinned in sources.tsv, full Rice decode),
then applies the word semantics (hmi_fits.word_problems: documented bits only,
missing word exactly 0x80000000, low 3 bits in {0,1,3,7}, missing pixels
exactly the off-limb pixels of the pinned disk geometry). Prints
"sha256 missing_pixels" on success; exits non-zero on any violation.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits  # noqa: E402


def main() -> None:
    path, datasum, checksum = sys.argv[1:4]
    geom = tuple(float(v) for v in sys.argv[4:8])
    blob = Path(path).read_bytes()
    if not blob.startswith(b"SIMPLE  =                    T"):
        raise SystemExit(f"{path}: not a FITS file")
    words, table = hmi_fits.decode_words(blob)
    if str(table["DATASUM"]).strip() != datasum or str(table["CHECKSUM"]).strip() != checksum:
        raise SystemExit(f"{path}: DATASUM/CHECKSUM {table['DATASUM']}/{table['CHECKSUM']} != pinned {datasum}/{checksum}")
    stats = hmi_fits.word_stats(words, *geom)
    probs = hmi_fits.word_problems(stats)
    if probs:
        raise SystemExit(f"{path}: " + "; ".join(probs))
    print(hashlib.sha256(blob).hexdigest(), stats["missing"])


if __name__ == "__main__":
    main()
