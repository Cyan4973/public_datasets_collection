#!/usr/bin/env python3
"""Documentation of how sources.tsv was resolved (not run by download/build).

1. List https://geodesy.noaa.gov/pub/grav-d/ block directories.
2. For each block, pick the latest release zip NGS_GRAVD_Block_<B>_BETA<n>.zip
   (highest n; *_images.zip excluded).
3. Read the zip central directory with a tail range request (curl -r) and
   record zip size, the main member *_Gravity_Data_(BETA<n>|v1).txt (never the
   Supplement), its CRC32 and sizes.
4. Range-fetch and raw-inflate the head of the main member to classify cadence
   (1 s vs 50 ms steps) and the gravity lattice; deeper prefixes were inflated
   for large members.  Excluded after probing (2026-11-30):
     20 Hz blocks:            AS08, AS09, CS09, CS10, ES10 (BETA2), MS05 (BETA2)
     mixed 1 Hz + 20 Hz:      AS06 (lines 101-110 at 1 Hz, 111+ at 20 Hz),
                              ES07 (29 lines at 1 Hz, then 20 Hz), PN03
     finer gravity lattice:   CS08 (0.0001 mGal digits, e.g. 975695.518400)
Usage: discover.py [--exclude B1,B2,...] > sources.tsv   (network via curl)
"""
from __future__ import annotations

import argparse
import re
import struct
import subprocess

BASE = "https://geodesy.noaa.gov/pub/grav-d"
EXCLUDE = "AS06,AS08,AS09,CS08,CS09,CS10,ES07,ES10,MS05,PN03"


def curl(*args: str) -> bytes:
    return subprocess.run(["curl", "-sS", "--fail", "--max-time", "120", *args],
                          check=True, capture_output=True).stdout


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exclude", default=EXCLUDE)
    a = ap.parse_args()
    excl = set(a.exclude.split(",")) if a.exclude else set()
    root = curl(f"{BASE}/").decode("latin-1")
    blocks = sorted(set(re.findall(r'href="([A-Z]{2}\d{2})/"', root)))
    print("\t".join(["block", "zip_name", "zip_size_bytes", "zip_sha256", "main_member",
                     "member_crc32", "member_compressed_bytes", "member_uncompressed_bytes"]))
    for b in blocks:
        if b in excl:
            continue
        listing = curl(f"{BASE}/{b}/").decode("latin-1")
        rels = re.findall(rf'href="(NGS_GRAVD_Block_{b}_BETA(\d)\.zip)"', listing)
        if not rels:
            continue
        zname = max(rels, key=lambda x: int(x[1]))[0]
        url = f"{BASE}/{b}/{zname}"
        head = curl("-I", url).decode("latin-1")
        size = int(re.search(r"content-length:\s*(\d+)", head, re.I).group(1))
        tail = curl("-r", f"{max(0, size - 65536)}-{size - 1}", url)
        off = size - len(tail)
        i = tail.rfind(b"PK\x05\x06")
        _n, cdsize, cdoff = struct.unpack("<HII", tail[i + 10:i + 20])
        cd = tail[cdoff - off:cdoff - off + cdsize]
        p = 0
        while p < len(cd) and cd[p:p + 4] == b"PK\x01\x02":
            crc, cs, us, fl, el, cl = struct.unpack("<IIIHHH", cd[p + 16:p + 34])
            name = cd[p + 46:p + 46 + fl].decode("latin-1")
            if re.search(r"_Gravity_Data_(BETA\d|v1)\.txt$", name) and "Supplement" not in name:
                print("\t".join([b, zname, str(size), "", name, "%08x" % crc, str(cs), str(us)]))
            p += 46 + fl + el + cl


if __name__ == "__main__":
    main()
