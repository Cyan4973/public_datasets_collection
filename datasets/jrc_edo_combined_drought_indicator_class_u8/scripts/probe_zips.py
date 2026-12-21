#!/usr/bin/env python3
"""Discovery probe (documentation only, not run by download/build/verify).

For each yearly v4.1.0 zip (2012..2025) it issues a HEAD request for the size
and a ranged GET for the last 64 KiB, parses the ZIP end-of-central-directory
record and central directory, and prints one TSV row per member:
year, zip_name, zip_size, member, crc32, compressed_size, uncompressed_size.
This is how sources.tsv was resolved. Network I/O is done with curl.
Usage: python3 -I probe_zips.py > members.tsv
"""
import struct
import subprocess
import sys

BASE = ("https://drought.emergency.copernicus.eu/data/Drought_Observatories_datasets/"
        "EDO_Combined_Drought_Indicator/ver4-1-1/")


def curl(args):
    return subprocess.run(["curl", "-fsSL", "--max-time", "120", "--retry", "5"] + args,
                          check=True, capture_output=True).stdout


def zip_size(url):
    head = curl(["-I", url]).decode("latin-1").lower()
    sizes = [int(l.split(":", 1)[1]) for l in head.splitlines() if l.startswith("content-length:")]
    return sizes[-1]


def main():
    print("year\tzip_name\tzip_size\tmember\tcrc32\tcompressed_size\tuncompressed_size")
    for year in range(2012, 2026):
        name = f"cdinx_m_edo_{year}0101_{year}1221_t.zip"
        url = BASE + name
        size = zip_size(url)
        tail_len = min(65536, size)
        tail = curl(["-r", f"{size - tail_len}-{size - 1}", url])
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            sys.exit(f"{name}: no EOCD in tail")
        _, _, _, n_total, cd_size, cd_off, _ = struct.unpack_from("<HHHHIIH", tail, eocd + 4)
        start = cd_off - (size - tail_len)
        if start < 0:
            sys.exit(f"{name}: central directory not in tail")
        p = start
        for _ in range(n_total):
            sig, = struct.unpack_from("<I", tail, p)
            assert sig == 0x02014B50, name
            (crc, csize, usize, nlen, elen, clen) = struct.unpack_from("<IIIHHH", tail, p + 16)
            member = tail[p + 46:p + 46 + nlen].decode()
            print(f"{year}\t{name}\t{size}\t{member}\t{crc:08x}\t{csize}\t{usize}")
            p += 46 + nlen + elen + clen


if __name__ == "__main__":
    main()
