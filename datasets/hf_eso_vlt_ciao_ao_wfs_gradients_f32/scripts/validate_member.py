#!/usr/bin/env python3
"""Semantic check of one downloaded CIAO .fits.gz member (used by download.sh).

Checks: gzip trailer equals the pinned CRC32/ISIZE, the stream inflates as one
complete gzip member whose CRC32/ISIZE verify, the FITS file walks cleanly in
2880-byte blocks, ARCFILE matches the member name, TELESCOP matches the label
telescope (UTn <-> ESO-VLTI-An), and a GRADIENTS IMAGE HDU with BITPIX=-32 and
axes [68, 2, 15000] exists. Usage: validate_member.py PATH CRC32_HEX ISIZE UT
"""
from __future__ import annotations

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ciao_fits import inflate_gzip_member, walk_hdus  # noqa: E402


def main() -> None:
    path, crc_hex, isize, ut = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    payload = open(path, "rb").read()
    crc, size = struct.unpack("<II", payload[-8:])
    if f"{crc:08x}" != crc_hex or size != isize:
        raise SystemExit(f"gzip trailer {crc:08x}/{size} != pinned {crc_hex}/{isize}")
    buf = inflate_gzip_member(payload)
    hdus = walk_hdus(buf)
    prim = hdus[0]["cards"]
    base = os.path.basename(path)
    if prim.get("ARCFILE") != base[: -len(".gz")]:
        raise SystemExit(f"ARCFILE {prim.get('ARCFILE')!r} != {base}")
    if prim.get("TELESCOP") != f"ESO-VLTI-A{ut[-1]}":
        raise SystemExit(f"TELESCOP {prim.get('TELESCOP')!r} != {ut}")
    grads = [h for h in hdus if h["extname"] == "GRADIENTS"]
    if len(grads) != 1 or grads[0]["bitpix"] != -32 or grads[0]["axes"] != [68, 2, 15000]:
        raise SystemExit(f"GRADIENTS HDU missing or malformed: {[(h['bitpix'], h['axes']) for h in grads]}")
    print(f"member_ok {base} crc32={crc_hex} fits_bytes={len(buf)} hdus={len(hdus)}")


if __name__ == "__main__":
    main()
