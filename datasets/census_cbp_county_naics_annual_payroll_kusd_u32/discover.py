#!/usr/bin/env python3
"""Regenerate scripts/resources.tsv: the pinned NAICS-era CBP county zips.

Documents how the resources were resolved (2026-12-20). For each reference
year 1998-2023 it HEADs
https://www2.census.gov/programs-surveys/cbp/datasets/<YYYY>/cbp<YY>co.zip,
range-fetches the zip tail (end-of-central-directory + central directory) and
the first 64 KiB (local header + start of the deflate stream), and records:
zip size, the single member name, its compressed/uncompressed size and CRC32,
and the exact CSV header line. Network I/O goes through curl (the repository
convention); nothing is downloaded beyond those small ranges.

Usage: python3 discover.py > scripts/resources.tsv
"""
import struct
import subprocess
import sys
import zlib

BASE = "https://www2.census.gov/programs-surveys/cbp/datasets"


def curl(*args):
    return subprocess.run(["curl", "-sfL", "--max-time", "90", *args],
                          capture_output=True, check=True).stdout


def head_size(url):
    hdr = curl("-I", url).decode("latin-1")
    size = None
    for line in hdr.splitlines():
        if line.lower().startswith("content-length:"):
            size = int(line.split(":", 1)[1])
    return size


def main():
    print("year\turl\tzip_size\tmember\tmember_compressed\tmember_size\tcrc32\theader")
    for year in range(1998, 2024):
        yy = f"{year % 100:02d}"
        url = f"{BASE}/{year}/cbp{yy}co.zip"
        n = head_size(url)
        tail = curl("-r", f"{n - 4096}-{n - 1}", url)
        i = tail.rfind(b"PK\x05\x06")
        _, _, _, _, cnt, cdsz, cdoff, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
        if cnt != 1:
            sys.exit(f"{year}: expected 1 member, found {cnt}")
        cd = curl("-r", f"{cdoff}-{cdoff + cdsz - 1}", url)
        f = struct.unpack("<IHHHHHHIIIHHHHHII", cd[:46])
        meth, crc, csz, usz, nl = f[4], f[7], f[8], f[9], f[10]
        name = cd[46:46 + nl].decode()
        if meth != 8:
            sys.exit(f"{year}: member not deflated")
        head = curl("-r", "0-65535", url)
        lnl, lel = struct.unpack("<HH", head[26:30])
        txt = zlib.decompressobj(-15).decompress(head[30 + lnl + lel:])
        header = txt.split(b"\n", 1)[0].rstrip(b"\r").decode("ascii")
        print(f"{year}\t{url}\t{n}\t{name}\t{csz}\t{usz}\t{crc:08x}\t{header}")


if __name__ == "__main__":
    main()
