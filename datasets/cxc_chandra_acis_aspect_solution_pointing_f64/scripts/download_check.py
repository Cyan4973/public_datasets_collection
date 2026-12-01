#!/usr/bin/env python3
"""Semantic validation of one downloaded pcadf*_asol1.fits.gz.

Usage:
  download_check.py names  SOURCES                 -> "obsid file_name url size" lines
  download_check.py check  SOURCES FILE_NAME PATH  -> prints sha256 on success

check: pinned gzip size, full gzip decode (CRC), primary + ASPSOL header
layout and regime keywords, pinned NAXIS2 and DATASUM, recomputed DATASUM of
the ASPSOL data unit, structural completeness of every HDU, and the pinned
SHA-256 when sources.tsv carries one.
"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asol_fits as A  # noqa: E402


def load(sources: str):
    with open(sources, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def fail(msg: str) -> None:
    print(f"INVALID: {msg}", file=sys.stderr)
    raise SystemExit(2)


def check(row: dict, path: Path) -> str:
    blob = path.read_bytes()
    if len(blob) != int(row["size_bytes"]):
        fail(f"{path.name}: size {len(blob)} != pinned {row['size_bytes']}")
    if blob[:2] != b"\x1f\x8b":
        fail(f"{path.name}: not gzip")
    sha = hashlib.sha256(blob).hexdigest()
    pin = row.get("sha256", "").strip().strip("-")
    if pin and pin != sha:
        fail(f"{path.name}: sha256 {sha} != pinned {pin}")
    try:
        raw = A.read_fits_gz(path)
    except (OSError, EOFError) as exc:
        fail(f"{path.name}: gzip decode failed: {exc}")
    try:
        primary, cards, data_off, nrows = A.open_asol(raw)
    except (A.FitsError, KeyError, ValueError, UnicodeDecodeError) as exc:
        fail(f"{path.name}: FITS header parse failed: {exc}")
    probs = A.check_aspsol_header(cards) + A.regime_problems(cards, int(row["obsid"]))
    if probs:
        fail(f"{path.name}: {'; '.join(probs)}")
    if nrows != int(row["naxis2"]):
        fail(f"{path.name}: NAXIS2 {nrows} != pinned {row['naxis2']}")
    if cards.get("DATASUM") != row["datasum"]:
        fail(f"{path.name}: DATASUM keyword {cards.get('DATASUM')} != pinned {row['datasum']}")
    size, padded = A.data_unit_span(cards)
    if data_off + padded > len(raw):
        fail(f"{path.name}: truncated ASPSOL data unit")
    computed = A.fits_datasum(raw[data_off : data_off + padded])
    if str(computed) != cards["DATASUM"]:
        fail(f"{path.name}: recomputed DATASUM {computed} != header {cards['DATASUM']}")
    # Walk any further HDUs so trailing content is structurally accounted for.
    off = data_off + padded
    while off < len(raw):
        if not raw[off:].strip(b"\x00 "):
            break  # trailing zero/blank padding only
        try:
            extra, d_off = A.parse_header(raw, off)
        except (A.FitsError, UnicodeDecodeError) as exc:
            fail(f"{path.name}: unparsable trailing content at {off}: {exc}")
        _s, pad = A.data_unit_span(extra)
        if d_off + pad > len(raw):
            fail(f"{path.name}: truncated trailing HDU {extra.get('EXTNAME')}")
        off = d_off + pad
    return sha


def main() -> None:
    cmd = sys.argv[1]
    rows = load(sys.argv[2])
    if cmd == "names":
        for r in rows:
            print(r["obsid"], r["file_name"], r["url"], r["size_bytes"])
    elif cmd == "check":
        name, path = sys.argv[3], Path(sys.argv[4])
        match = [r for r in rows if r["file_name"] == name]
        if len(match) != 1:
            fail(f"{name} not pinned exactly once")
        print(check(match[0], path))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
