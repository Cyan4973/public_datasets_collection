#!/usr/bin/env python3
"""Semantic validation of one downloaded HMI V FITS file against its sources.tsv pin.

Usage: check_payload.py <file> <sources.tsv> <filename>
Checks: exact size, S3 ETag (single-part MD5 or 8 MiB multipart), empty primary
HDU + RICE_1 BINTABLE layout, the header regime (CONTENT='DOPPLERGRAM', ZBITPIX 16,
BSCALE 0.5, BLANK -32768, ...), FILENAME, QUALITY == 0, the pinned header facts,
zero data padding and the FITS DATASUM. Prints the file's SHA-256 on success.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits as H  # noqa: E402

PIN_KEYS = {  # sources.tsv column -> header keyword
    "t_rec": "T_REC", "t_obs": "T_OBS", "instrume": "INSTRUME", "quality": "QUALITY",
    "datavals": "DATAVALS", "missvals": "MISSVALS", "totvals": "TOTVALS",
    "rsun_obs": "RSUN_OBS", "obs_vr": "OBS_VR", "datamedn": "DATAMEDN",
    "datamin": "DATAMIN", "datamax": "DATAMAX", "datasum": "DATASUM", "checksum": "CHECKSUM",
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
    _, table, dups, _, data_off, nbytes = H.hdu_layout(blob)
    probs = H.regime_problems(table)
    if probs:
        raise SystemExit(f"{filename}: header regime: {probs}")
    if any(k != "LICENSE" for k, _ in dups):
        raise SystemExit(f"{filename}: unexpected duplicate keywords {dups}")
    if table["FILENAME"].strip() != filename or table["QUALITY"] != 0:
        raise SystemExit(f"{filename}: FILENAME/QUALITY mismatch")
    for col, key in PIN_KEYS.items():
        if not same(pin[col], table[key]):
            raise SystemExit(f"{filename}: {key}={table[key]!r} != pinned {pin[col]!r}")
    if data_off + H.padded(nbytes) != len(blob) or any(blob[data_off + nbytes:]):
        raise SystemExit(f"{filename}: bad data unit length or padding")
    datasum = H.ones_complement_sum(blob[data_off:])
    if str(datasum) != pin["datasum"]:
        raise SystemExit(f"{filename}: DATASUM {datasum} != {pin['datasum']}")
    print(hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
