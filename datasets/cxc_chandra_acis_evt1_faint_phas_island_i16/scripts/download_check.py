#!/usr/bin/env python3
"""Semantic validation of one downloaded acisf*_evt1.fits.gz.

Usage:
  download_check.py names  SOURCES                 -> "obsid file_name url size" lines
  download_check.py check  SOURCES FILE_NAME PATH  -> prints sha256 on success

check: pinned gzip size, full gzip decode (CRC), EVENTS header layout and
regime keywords (TIMED / FAINT / phas 9I (3,3) adu / GRATING NONE), pinned
NAXIS2 and DATASUM, recomputed DATASUM of the EVENTS data unit, structural
completeness of every following HDU, and the pinned SHA-256 when sources.tsv
carries one.
"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evt1_fits as F  # noqa: E402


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
    del blob
    try:
        raw = F.read_fits_gz(path)
    except (OSError, EOFError) as exc:
        fail(f"{path.name}: gzip decode failed: {exc}")
    try:
        _primary, cards, data_off, nrows = F.open_events(raw)
    except (F.FitsError, KeyError, ValueError, UnicodeDecodeError) as exc:
        fail(f"{path.name}: FITS header parse failed: {exc}")
    probs = F.events_problems(cards) + F.regime_problems(cards, int(row["obsid"]))
    if probs:
        fail(f"{path.name}: {'; '.join(probs)}")
    if nrows != int(row["naxis2"]):
        fail(f"{path.name}: NAXIS2 {nrows} != pinned {row['naxis2']}")
    if cards.get("DATASUM") != row["datasum"]:
        fail(f"{path.name}: DATASUM keyword {cards.get('DATASUM')} != pinned {row['datasum']}")
    _size, padded = F.data_unit_span(cards)
    if data_off + padded > len(raw):
        fail(f"{path.name}: truncated EVENTS data unit")
    computed = F.fits_datasum(raw[data_off:data_off + padded])
    if str(computed) != cards["DATASUM"]:
        fail(f"{path.name}: recomputed DATASUM {computed} != header {cards['DATASUM']}")
    try:
        F.trailing_hdus_ok(raw, data_off + padded)
    except (F.FitsError, KeyError, ValueError, UnicodeDecodeError) as exc:
        fail(f"{path.name}: trailing HDUs: {exc}")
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
