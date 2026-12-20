#!/usr/bin/env python3
"""Semantic validation of one downloaded GOLD L1A CHA file (used by download.sh).

usage: check_payload.py <file> <sources.tsv> <filename>
Checks pinned size and MD5 (= single-part S3 ETag), the HDF5 signature, that the
netCDF4 structure parses, that the global attributes identify this exact GOLD
L1A Channel-A photon list, and that Event_X is a chunked little-endian uint16
variable with the shuffle+deflate pipeline and Valid_Range 0..4095.
Prints the file SHA-256 on success; exits non-zero otherwise.
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gold_l1a  # noqa: E402


def main() -> int:
    path, sources, filename = sys.argv[1:4]
    rows = {r["filename"]: r for r in csv.DictReader(open(sources, newline=""), delimiter="\t")}
    row = rows.get(filename)
    if row is None:
        raise SystemExit(f"{filename} is not pinned")
    raw = open(path, "rb").read()
    if len(raw) != int(row["size_bytes"]):
        raise SystemExit(f"size {len(raw)} != pinned {row['size_bytes']}")
    if hashlib.md5(raw).hexdigest() != row["md5_etag"]:
        raise SystemExit("MD5 does not match the pinned ETag")
    gf = gold_l1a.GoldFile(raw)
    ga = gf.attrs()
    stem = filename[:-3]
    if ga.get("Logical_File_ID") != stem or ga.get("File") != filename:
        raise SystemExit(f"global attributes name another file: {ga.get('Logical_File_ID')!r}")
    if ga.get("Instrument") != "CHA" or ga.get("Data_Level") != "L1A" or ga.get("Description") != "GOLD L1A photon list":
        raise SystemExit("not a GOLD L1A Channel-A photon list")
    info = gf.info("Event_X")
    code, elem = gold_l1a.datatype_info(info["datatype"])
    if (code, elem) != ("H", 2) or info["layout_class"] != 2:
        raise SystemExit(f"Event_X is not a chunked uint16 variable ({code}, {elem}, layout {info['layout_class']})")
    if [f[0] for f in info["filters"]] != [gold_l1a.FILTER_SHUFFLE, gold_l1a.FILTER_DEFLATE]:
        raise SystemExit(f"unexpected Event_X filter pipeline {info['filters']}")
    xa = gf.attrs("Event_X")
    if xa.get("Valid_Range") != [0, 4095] or xa.get("_FillValue") != [65535]:
        raise SystemExit("unexpected Event_X Valid_Range/_FillValue")
    print(hashlib.sha256(raw).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
