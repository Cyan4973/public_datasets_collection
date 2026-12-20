#!/usr/bin/env python3
"""Validate one downloaded eis_l0_*.fits.gz against its sources.tsv pin.

Usage: check_payload.py <file> <sources.tsv> <filename>
Checks exact size, MD5 (= single-part ETag), SHA-1 (= x-amz-checksum-sha1), then
streams the whole gzip member through eis_fits.iter_window_rows (CRC, single member,
headers, pinned regime, exact table length, zero padding) and compares the pinned
window name, TDIM, column offset, NAXIS1/NAXIS2, DATE_OBS and study acronym.
Prints the file's sha256 on success; exits non-zero with a reason otherwise.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eis_fits  # noqa: E402


def main() -> int:
    path, sources, filename = sys.argv[1], sys.argv[2], sys.argv[3]
    rows = [r for r in csv.DictReader(open(sources, newline=""), delimiter="\t") if r["filename"] == filename]
    if len(rows) != 1:
        print(f"no unique pin for {filename}", file=sys.stderr)
        return 2
    pin = rows[0]
    if os.path.getsize(path) != int(pin["size_bytes"]):
        print(f"size {os.path.getsize(path)} != pinned {pin['size_bytes']}", file=sys.stderr)
        return 1
    md5, sha1, sha256 = hashlib.md5(), hashlib.sha1(), hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
            sha1.update(chunk)
            sha256.update(chunk)
    if "-" not in pin["etag"] and md5.hexdigest() != pin["etag"]:
        print(f"md5 {md5.hexdigest()} != pinned ETag {pin['etag']}", file=sys.stderr)
        return 1
    if base64.b64encode(sha1.digest()).decode() != pin["sha1_b64"]:
        print("sha1 mismatch", file=sys.stderr)
        return 1
    try:
        it = eis_fits.iter_window_rows(path)
        _primary, _table, info = next(it)
        want = {"ttype": pin["ttype"], "tdim": pin["tdim"], "col_offset": int(pin["col_offset"]),
                "naxis1": int(pin["naxis1"]), "naxis2": int(pin["naxis2"]), "date_obs": pin["date_obs"],
                "stud_acr": pin["stud_acr"]}
        for k, v in want.items():
            if info[k] != v:
                raise ValueError(f"{k}={info[k]!r} != pinned {v!r}")
        nrows = 0
        for row in it:
            if len(row) != info["col_bytes"]:
                raise ValueError("short window row")
            nrows += 1
        if nrows != info["naxis2"]:
            raise ValueError(f"{nrows} rows != NAXIS2 {info['naxis2']}")
    except (ValueError, StopIteration, OSError) as exc:
        print(f"semantic check failed: {exc}", file=sys.stderr)
        return 1
    print(sha256.hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
