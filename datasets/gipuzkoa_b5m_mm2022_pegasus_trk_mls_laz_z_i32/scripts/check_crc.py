#!/usr/bin/env python3
"""Exit 0 if FILE's CRC32 equals the pinned hex value (used for cached LAZ files).
Usage: check_crc.py FILE CRC32_HEX
"""
import sys
import zlib


def main():
    path, crc_hex = sys.argv[1], sys.argv[2]
    crc = 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            crc = zlib.crc32(block, crc)
    sys.exit(0 if f"{crc:08x}" == crc_hex else 1)


if __name__ == "__main__":
    main()
