#!/usr/bin/env python3
"""Print members.tsv rows (zip_file, member, size_bytes, crc32) for the kept
SLOSH MOM members (*_Category[1-5]_MOM_Inundation_HIGH.tif plus its .aux.xml
and .vat.dbf) from the TAIL of a remote zip (central directory), as fetched by
scripts/discover_pins.sh with a curl range request. Discovery aid only; not
used by download/build/verify.

usage: zip_pins.py ZIP_NAME TAIL_FILE TOTAL_SIZE
"""
import re
import struct
import sys

PAT = re.compile(r"_Category[1-5]_MOM_Inundation_HIGH\.tif(\.aux\.xml|\.vat\.dbf)?$")


def main() -> None:
    zip_name, tail_path, total = sys.argv[1], sys.argv[2], int(sys.argv[3])
    d = open(tail_path, "rb").read()
    base = total - len(d)
    e = d.rfind(b"PK\x05\x06")
    if e < 0:
        raise SystemExit("no end-of-central-directory record in tail")
    n = struct.unpack_from("<H", d, e + 10)[0]
    _cdsize, cdoff = struct.unpack_from("<II", d, e + 12)
    p = cdoff - base
    if p < 0:
        raise SystemExit("tail too short for the central directory")
    for _ in range(n):
        if struct.unpack_from("<I", d, p)[0] != 0x02014B50:
            raise SystemExit("bad central directory entry")
        crc, _csz, usz = struct.unpack_from("<III", d, p + 16)
        fl, xl, cl = struct.unpack_from("<HHH", d, p + 28)
        name = d[p + 46:p + 46 + fl].decode()
        if PAT.search(name):
            print(f"{zip_name}\t{name}\t{usz}\t{crc:08x}")
        p += 46 + fl + xl + cl


if __name__ == "__main__":
    main()
