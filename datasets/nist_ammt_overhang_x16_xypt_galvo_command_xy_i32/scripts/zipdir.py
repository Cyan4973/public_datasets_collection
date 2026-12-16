#!/usr/bin/env python3
"""ZIP end-of-central-directory / central-directory reader for a zip tail.

The ten NIST mds2-2309 XYPT_Lxxx-yyy.zip archives are 150-175 MB each; the
recipe fetches only their last 65,536 bytes (EOCD + central directory) and
then the selected members by byte range.  This module parses the EOCD (and the
zip64 EOCD locator/record when present), then every central-directory entry
(resolving zip64 extra fields), and checks that the directory lies in the tail.

CLI:
  zipdir.py rows ZIP_NAME ZIP_SIZE ZIP_SHA256 TAIL_FILE
      print members.tsv rows (without header) for the XYPT_L####.csv members
  zipdir.py check MEMBERS_TSV ZIP_NAME ZIP_SIZE TAIL_FILE
      assert the tail's directory equals the pinned rows for that zip
"""

import re
import struct
import sys

MEMBER_RE = re.compile(r"^XYPT_L(\d{4})\.csv$")
HEADER = ["layer", "member_name", "zip_name", "zip_size", "zip_sha256",
          "local_header_offset", "compressed_size", "uncompressed_size", "crc32", "method"]


class ZipError(ValueError):
    pass


def parse_tail(tail, zip_size):
    base = zip_size - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise ZipError("EOCD not found in tail")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, _clen = struct.unpack_from("<IHHHHIIH", tail, i)
    if disk or cd_disk or n_disk != n_total:
        raise ZipError("multi-disk archive")
    j = tail.rfind(b"PK\x06\x07", 0, i)
    if j >= 0 and j + 20 == i:
        _, _, z64_off, _ = struct.unpack_from("<IIQI", tail, j)
        q = z64_off - base
        if q < 0:
            raise ZipError("zip64 EOCD record outside tail")
        (sig, _rs, _vm, _vn, _dn, _dcd, _n1, n_total, cd_size, cd_off) = struct.unpack_from("<IQHHIIQQQQ", tail, q)
        if sig != 0x06064B50:
            raise ZipError("bad zip64 EOCD signature")
    p = cd_off - base
    if p < 0 or cd_off + cd_size > zip_size:
        raise ZipError("central directory outside tail")
    entries = []
    for _ in range(n_total):
        (sig, _vm, _vn, flags, method, _mt, _md, crc, cs, us, nl, el, cl,
         _dn, _ia, _ea, lo) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if sig != 0x02014B50:
            raise ZipError("bad central directory signature")
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        extra = tail[p + 46 + nl:p + 46 + nl + el]
        e = 0
        while e + 4 <= len(extra):
            hid, hl = struct.unpack_from("<HH", extra, e)
            if hid == 1:
                vals = list(struct.unpack_from("<%dQ" % (hl // 8), extra, e + 4))
                if us == 0xFFFFFFFF:
                    us = vals.pop(0)
                if cs == 0xFFFFFFFF:
                    cs = vals.pop(0)
                if lo == 0xFFFFFFFF:
                    lo = vals.pop(0)
            e += 4 + hl
        if flags & 1:
            raise ZipError("encrypted member %s" % name)
        entries.append({"name": name, "method": method, "flags": flags, "crc32": crc,
                        "compressed_size": cs, "uncompressed_size": us,
                        "local_header_offset": lo})
        p += 46 + nl + el + cl
    if p != cd_off - base + cd_size:
        raise ZipError("central directory size mismatch")
    return entries


def member_rows(zip_name, zip_size, zip_sha, tail):
    rows = []
    for ent in parse_tail(tail, zip_size):
        m = MEMBER_RE.match(ent["name"])
        if not m:
            raise ZipError("unexpected member %r in %s" % (ent["name"], zip_name))
        rows.append([str(int(m.group(1))), ent["name"], zip_name, str(zip_size), zip_sha,
                     str(ent["local_header_offset"]), str(ent["compressed_size"]),
                     str(ent["uncompressed_size"]), "%08x" % ent["crc32"], str(ent["method"])])
    return rows


def main(argv):
    if len(argv) >= 6 and argv[1] == "rows":
        zip_name, zip_size, zip_sha, tail_file = argv[2], int(argv[3]), argv[4], argv[5]
        with open(tail_file, "rb") as f:
            tail = f.read()
        for row in member_rows(zip_name, zip_size, zip_sha, tail):
            print("\t".join(row))
        return 0
    if len(argv) >= 6 and argv[1] == "check":
        members_tsv, zip_name, zip_size, tail_file = argv[2], argv[3], int(argv[4]), argv[5]
        with open(tail_file, "rb") as f:
            tail = f.read()
        pinned = []
        with open(members_tsv) as f:
            head = f.readline().rstrip("\n").split("\t")
            if head != HEADER:
                raise ZipError("members.tsv header changed")
            for line in f:
                row = line.rstrip("\n").split("\t")
                if row[2] == zip_name:
                    pinned.append(row)
        if not pinned:
            raise ZipError("no pinned rows for %s" % zip_name)
        live = member_rows(zip_name, zip_size, pinned[0][4], tail)
        if live != pinned:
            raise ZipError("central directory of %s differs from members.tsv" % zip_name)
        print("%s: central directory matches %d pinned members" % (zip_name, len(live)))
        return 0
    raise SystemExit("usage: zipdir.py rows|check ...")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
