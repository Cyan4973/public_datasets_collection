#!/usr/bin/env python3
"""Semantic validation of one downloaded Hinode SOT/FG FITS file against its sources.tsv pin.

usage: check_payload.py <file> <sources.tsv> <filename>
Checks exact size, MD5 == pinned single-part S3 ETag, the whole-file layout (5-block primary
header, 2048x1024 int16 data, zero padding, DUMP extension closing the file), the header
regime, key/DATE_OBS agreement and the pinned DATE_OBS/EXPTIME/BYTECNTI. Prints the SHA-256.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hinode_fg as F  # noqa: E402


def main() -> None:
    path, sources, filename = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    pins = {r["filename"]: r for r in csv.DictReader(open(sources, newline=""), delimiter="\t")}
    pin = pins.get(filename)
    if pin is None:
        raise SystemExit(f"{filename}: not pinned")
    blob = path.read_bytes()
    if len(blob) != int(pin["size_bytes"]):
        raise SystemExit(f"{filename}: size {len(blob)} != {pin['size_bytes']}")
    md5 = hashlib.md5(blob).hexdigest()
    if md5 != pin["md5_etag"]:
        raise SystemExit(f"{filename}: md5 {md5} != pinned ETag {pin['md5_etag']}")
    try:
        h = F.check_layout(blob)
    except ValueError as e:
        raise SystemExit(f"{filename}: layout: {e}")
    problems = F.regime_problems(h)
    if not F.key_matches_header(pin["key"], h):
        problems.append("key timestamp != DATE_OBS")
    for field, key in (("date_obs", "DATE_OBS"), ("exptime", "EXPTIME"), ("bytecnti", "BYTECNTI")):
        if str(h.get(key, "")) != pin[field]:
            problems.append(f"{key}={h.get(key)!r} != pinned {pin[field]!r}")
    if problems:
        raise SystemExit(f"{filename}: header regime/pin problems: {problems}")
    print(hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
