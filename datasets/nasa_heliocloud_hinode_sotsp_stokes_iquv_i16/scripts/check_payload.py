#!/usr/bin/env python3
"""Download-time semantic check of one pinned Hinode SOT/SP level-1 slit FITS file.

usage: check_payload.py <path> <sources.tsv> <filename>

Checks exact size, MD5 (= S3 ETag), SHA-1 (= x-amz-checksum-sha1), the HDU chain
(primary int16 cube + trailing DUMP extension, nothing else), the header regime
(sp_fits.REGIME), and that SLITINDX / NSLITPOS / DATE_OBS match the pinned row.
Prints the SHA-256 on success; exits non-zero with a reason otherwise.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sp_fits  # noqa: E402


def main() -> int:
    path, sources, filename = sys.argv[1:4]
    rows = [r for r in csv.DictReader(open(sources, newline=""), delimiter="\t") if r["filename"] == filename]
    if len(rows) != 1:
        print(f"{filename}: not pinned exactly once", file=sys.stderr)
        return 2
    pin = rows[0]
    blob = Path(path).read_bytes()
    problems = []
    if len(blob) != int(pin["size_bytes"]):
        problems.append(f"size {len(blob)} != {pin['size_bytes']}")
    if hashlib.md5(blob).hexdigest() != pin["md5_etag"]:
        problems.append("MD5 mismatch")
    if base64.b64encode(hashlib.sha1(blob).digest()).decode() != pin["sha1_b64"]:
        problems.append("SHA-1 mismatch")
    if not problems:
        try:
            prim, data_start, _ext = sp_fits.walk(blob)
            problems += sp_fits.regime_problems(prim)
            if data_start + sp_fits.DATA_BYTES > len(blob):
                problems.append("data truncated")
            if str(prim.get("SLITINDX")) != pin["slitindx"]:
                problems.append(f"SLITINDX {prim.get('SLITINDX')} != pin {pin['slitindx']}")
            if str(prim.get("NSLITPOS")) != pin["nslitpos"]:
                problems.append(f"NSLITPOS {prim.get('NSLITPOS')} != pin {pin['nslitpos']}")
            if prim.get("DATE_OBS") != pin["date_obs"]:
                problems.append(f"DATE_OBS {prim.get('DATE_OBS')} != pin {pin['date_obs']}")
        except (ValueError, KeyError) as exc:
            problems.append(f"FITS structure: {exc}")
    if problems:
        print(f"{filename}: " + "; ".join(problems), file=sys.stderr)
        return 1
    print(hashlib.sha256(blob).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
