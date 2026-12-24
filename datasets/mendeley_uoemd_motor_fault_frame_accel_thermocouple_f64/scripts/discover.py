"""Documents how scripts/members.tsv was resolved (run once, offline, from a
scratch directory; not used by download/build/verify).

Inputs (fetched with curl during authoring, 2026-12-24):
  api.json  = https://data.mendeley.com/public-api/datasets/msxs4vj48g
  tail.bin  = last 65,536 bytes of msxs4vj48g-2.zip (1,386,524,669 bytes), via
              the 302 target of https://data.mendeley.com/public-api/zip/msxs4vj48g/download/2
Usage: python3 -I discover.py api.json tail.bin > members.tsv
"""
import json
import struct
import sys

ZIP_SIZE = 1386524669


def main(api_path, tail_path):
    api = json.load(open(api_path, encoding="utf-8"))
    files = {f["filename"]: f for f in api["files"]}
    t = open(tail_path, "rb").read()
    base = ZIP_SIZE - len(t)
    i = t.rfind(b"PK\x05\x06")
    _d, _dcd, _n1, n, cdsz, cdoff, _cl = struct.unpack_from("<HHHHIIH", t, i + 4)
    p = cdoff - base
    rows = []
    for _ in range(n):
        (sig, _vm, _vn, fl, meth, _mt, _md, crc, cs, us, nl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", t, p)
        assert sig == 0x02014B50
        name = t[p + 46:p + 46 + nl].decode("utf-8")
        p += 46 + nl + el + cl
        if "/3_MatLab_Data_Files/" not in name or not name.endswith(".mat"):
            continue
        fn = name.rsplit("/", 1)[1]
        cd = files[fn]["content_details"]
        assert cd["size"] == us and meth == 8
        rows.append((fn, name, lho, us, cs, f"{crc:08x}", cd["sha256_hash"]))
    rows.sort()
    print("# Pinned from public-api/datasets/msxs4vj48g (version 2: filename, size, sha256) and the central "
          "directory of public-api/zip/msxs4vj48g/download/2 (member path, local-header offset, deflate size, "
          "CRC-32), probed 2026-12-24.")
    print("filename\tzip_member\tlocal_header_offset\tsize\tcompressed_size\tcrc32\tsha256")
    for r in rows:
        print("\t".join(map(str, r)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
