#!/usr/bin/env python3
"""Semantic validation of one downloaded HMI Br FITS file against its sources.tsv pin.

Usage: check_payload.py <file> <sources.tsv> <filename>
Checks: exact size, S3 ETag (single-part MD5 or 8 MiB multipart), empty primary
HDU + RICE_1 BINTABLE layout, the header regime (CONTENT='HMI vector component Br',
ZBITPIX 32, BYTEPIX 4, BSCALE 0.01, BLANK -2147483648, SOURCE hmi.B_720s[...],
LICENSE comment CC0, ...), FILENAME (case-insensitive), QUALITY == 0, the pinned
header facts, zero data padding and the FITS DATASUM. Prints the file's SHA-256.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits as H  # noqa: E402

PIN_KEYS = {  # sources.tsv column -> header keyword
    "hdr_filename": "FILENAME", "t_rec": "T_REC", "t_obs": "T_OBS", "instrume": "INSTRUME",
    "quality": "QUALITY", "qual_me": "QUAL_ME", "rsun_obs": "RSUN_OBS", "invnprcs": "INVNPRCS",
    "datamedn": "DATAMEDN", "datamin": "DATAMIN", "datamax": "DATAMAX",
    "datasum": "DATASUM", "checksum": "CHECKSUM",
}


def same(pin: str, got) -> bool:
    if isinstance(got, float):
        return float(pin) == got
    return pin == str(got).strip()


def main() -> None:
    path, sources, filename = sys.argv[1], sys.argv[2], sys.argv[3]
    rows = [r for r in csv.DictReader(open(sources, newline=""), delimiter="\t") if r["filename"] == filename]
    if len(rows) != 1:
        raise SystemExit(f"{filename}: not pinned exactly once")
    pin = rows[0]
    blob = Path(path).read_bytes()
    if len(blob) != int(pin["size_bytes"]):
        raise SystemExit(f"{filename}: size {len(blob)} != {pin['size_bytes']}")
    if not H.etag_matches(blob, pin["etag"]):
        raise SystemExit(f"{filename}: ETag mismatch (pinned {pin['etag']})")
    try:
        table, dups, _, _ = H.check_container(blob)
    except H.FitsError as exc:
        raise SystemExit(f"{filename}: {exc}") from exc
    if dups:
        raise SystemExit(f"{filename}: unexpected duplicate keywords {dups}")
    if table["FILENAME"].strip().lower() != filename.lower() or table["QUALITY"] != 0:
        raise SystemExit(f"{filename}: FILENAME/QUALITY mismatch")
    for col, key in PIN_KEYS.items():
        if not same(pin[col], table[key]):
            raise SystemExit(f"{filename}: {key}={table[key]!r} != pinned {pin[col]!r}")
    print(hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
