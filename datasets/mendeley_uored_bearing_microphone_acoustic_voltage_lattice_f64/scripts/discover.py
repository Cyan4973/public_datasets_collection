"""Documents how scripts/members.tsv was resolved (run once, offline, from a
scratch directory; not used by download/build/verify).

Inputs (fetched with curl during authoring, 2026-12-25):
  api.json  = https://data.mendeley.com/public-api/datasets/y2px5tg92h
  tail.bin  = last 65,536 bytes of y2px5tg92h-5.zip (3,237,699,953 bytes), via
              the 302 target of https://data.mendeley.com/public-api/zip/y2px5tg92h/download/5
Usage: python3 -I discover.py api.json tail.bin > members.tsv

The zip is a plain (non-zip64) archive of 182 entries: two spectrogram zips, the
60 CSV, 60 XLSX and 60 MAT copies of the raw data. The MAT members are the last
60 entries by local-header offset, stored contiguously from byte 2,937,095,533
up to the central directory (3,237,657,069), so one byte suffix holds them all.
"""
import json
import struct
import sys

ZIP_SIZE = 3237699953
MAT_DIR = "/3_MatLab_Raw_Data_Files (.mat)/"


def main(api_path, tail_path):
    api = json.load(open(api_path, encoding="utf-8"))
    files = {f["filename"]: f for f in api["files"]}
    t = open(tail_path, "rb").read()
    base = ZIP_SIZE - len(t)
    i = t.rfind(b"PK\x05\x06")
    _d, _dcd, _n1, n, cdsz, cdoff, _cl = struct.unpack_from("<HHHHIIH", t, i + 4)
    assert cdoff + cdsz == base + i and cdoff != 0xFFFFFFFF
    p = cdoff - base
    rows, others = [], []
    for _ in range(n):
        (sig, _vm, _vn, fl, meth, _mt, _md, crc, cs, us, nl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", t, p)
        assert sig == 0x02014B50
        name = t[p + 46:p + 46 + nl].decode("utf-8")
        p += 46 + nl + el + cl
        if MAT_DIR not in name or not name.endswith(".mat"):
            others.append(lho)
            continue
        fn = name.rsplit("/", 1)[1]
        cd = files[fn]["content_details"]
        assert cd["size"] == us and meth == 8
        rows.append((fn, name, lho, us, cs, f"{crc:08x}", cd["sha256_hash"]))
    first = min(r[2] for r in rows)
    assert max(others) < first, "a non-MAT member lies inside the MAT range"
    rows.sort()
    print("# Pinned from public-api/datasets/y2px5tg92h (version 5: filename, size, sha256) and the central "
          "directory of public-api/zip/y2px5tg92h/download/5 (member path, local-header offset, deflate size, "
          f"CRC-32), probed 2026-12-25. First MAT local header at {first}.")
    print("filename\tzip_member\tlocal_header_offset\tsize\tcompressed_size\tcrc32\tsha256")
    for r in rows:
        print("\t".join(map(str, r)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
