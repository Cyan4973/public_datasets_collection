#!/usr/bin/env python3
"""Semantic check of one downloaded hmi.ME_720s_fd10 src_continuum file (used by download.sh).

usage: check_payload.py FILE DATASUM CHECKSUM INVNPRCS
Decodes the RICE_1 tile-compressed int32 image (header regime incl. BSCALE 0.1 /
BZERO 0 / BLANK INT_MIN, DATASUM and HDU CHECKSUM, both equal to the values
pinned in sources.tsv, full Rice decode of all 4096 rows), then applies a
deliberately loose plausibility screen: the four corners are BLANK (off-limb),
the non-BLANK count is within 1% of the record's INVNPRCS (pixels processed by
the inversion) and at least 25% of the on-disk codes exceed 65535. The full
missing-value policy (limb geometry, 0.1% tolerances) is applied by build.py and
verify.py. Prints "sha256 valid_pixels" on success; exits non-zero otherwise.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits  # noqa: E402


def main() -> None:
    path, datasum, checksum, invnprcs = sys.argv[1:5]
    invnprcs = int(invnprcs)
    blob = Path(path).read_bytes()
    if not blob.startswith(b"SIMPLE  =                    T"):
        raise SystemExit(f"{path}: not a FITS file")
    codes, table = hmi_fits.decode_codes(blob)
    if str(table["DATASUM"]).strip() != datasum or str(table["CHECKSUM"]).strip() != checksum:
        raise SystemExit(f"{path}: DATASUM/CHECKSUM {table['DATASUM']}/{table['CHECKSUM']} != pinned {datasum}/{checksum}")
    n = hmi_fits.NX
    corners = {codes[0], codes[n - 1], codes[(n - 1) * n], codes[n * n - 1]}
    if corners != {hmi_fits.BLANK}:
        raise SystemExit(f"{path}: corner pixels are not BLANK: {sorted(corners)}")
    blank = codes.count(hmi_fits.BLANK)
    valid = len(codes) - blank
    if abs(valid - invnprcs) > 0.01 * invnprcs:
        raise SystemExit(f"{path}: {valid} non-BLANK pixels vs INVNPRCS {invnprcs}")
    above = sum(1 for v in codes if v > 65535)
    if above < 0.25 * valid:
        raise SystemExit(f"{path}: only {above} of {valid} on-disk codes exceed 65535")
    print(hashlib.sha256(blob).hexdigest(), valid)


if __name__ == "__main__":
    main()
