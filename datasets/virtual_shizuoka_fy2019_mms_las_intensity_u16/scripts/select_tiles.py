#!/usr/bin/env python3
"""Deterministic tile selection for virtual_shizuoka_fy2019_mms_las_intensity_u16.

Used by discover.sh (provenance only; download/build never call it).

  listing  parse S3 ListObjectsV2 XML pages into a TSV (key, size, etag, last_modified)
  band     print the keys of FY2019 MMS Ground zips inside the size band
  select   apply the selection rule to the band, read the probed zip head/tail
           ranges, and write sources.tsv

Selection rule: all 2019/MMS/Ground/08/*/*/<tile>.zip objects with
40,000,000 <= size <= 110,000,000 bytes (52 objects at the 2026-12-23 listing),
sorted by key; take K=30 indices round(i*(N-1)/(K-1)), i = 0..K-1 (integer
rounding, half up). Every selected zip must be a single deflated member
<tile>.las holding LAS 1.2, point format 3, 34-byte records, with
uncompressed_size - offset_to_point_data == header_point_count * 34.
"""
import os
import re
import struct
import sys
import zlib

BAND_MIN = 40_000_000
BAND_MAX = 110_000_000
K = 30
BASE = "https://virtual-shizuoka.s3.ap-northeast-1.amazonaws.com/"
KEY_RE = re.compile(r"^2019/MMS/Ground/08/([A-Z]{2})/(\d{2})/(08[A-Z]{2}\d{4})\.zip$")


def cmd_listing(pages, out):
    rows = []
    pat = re.compile(r"<Contents><Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>"
                     r"<ETag>&quot;([^&]*)&quot;</ETag><Size>(\d+)</Size>")
    for p in pages:
        for m in pat.finditer(open(p, encoding="utf-8").read()):
            rows.append((m.group(1), m.group(4), m.group(3), m.group(2)))
    rows.sort()
    with open(out, "w", encoding="utf-8") as f:
        f.write("key\tsize_bytes\tetag\tlast_modified\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(f"listing rows={len(rows)}")


def read_listing(path):
    lines = open(path, encoding="utf-8").read().splitlines()[1:]
    return [line.split("\t") for line in lines if line.strip()]


def band(rows):
    out = [r for r in rows if KEY_RE.match(r[0]) and BAND_MIN <= int(r[1]) <= BAND_MAX]
    out.sort()
    return out


def selected(rows):
    b = band(rows)
    n = len(b)
    if n < K:
        raise SystemExit(f"band has only {n} objects")
    idx = [(i * (n - 1) * 2 + (K - 1)) // (2 * (K - 1)) for i in range(K)]
    return [b[i] for i in idx], n


def probe(head_path, tail_path, size):
    h = open(head_path, "rb").read()
    tl = open(tail_path, "rb").read()
    if h[:4] != b"PK\x03\x04":
        raise ValueError("no local file header")
    flag, meth = struct.unpack("<HH", h[6:10])
    nl, el = struct.unpack("<HH", h[26:30])
    lname = h[30:30 + nl].decode()
    e = tl.rfind(b"PK\x05\x06")
    nent, cdsz, cdoff = struct.unpack("<HII", tl[e + 10:e + 20])
    cdpos = cdoff - (size - len(tl))
    c = tl[cdpos:cdpos + 46]
    if c[:4] != b"PK\x01\x02":
        raise ValueError("central directory not found")
    (cmeth,) = struct.unpack("<H", c[10:12])
    crc, csz, usz = struct.unpack("<III", c[16:28])
    cnl = struct.unpack("<H", c[28:30])[0]
    cname = tl[cdpos + 46:cdpos + 46 + cnl].decode()
    d = zlib.decompressobj(-15).decompress(h[30 + nl + el:])
    if d[:4] != b"LASF":
        raise ValueError("member is not LAS")
    software = d[58:90].rstrip(b"\0").decode("latin1")
    opd, = struct.unpack("<I", d[96:100])
    pf, rl, npts = struct.unpack("<BHI", d[104:111])
    return dict(members=nent, method=meth, cmethod=cmeth, lname=lname, cname=cname, crc=crc,
                csize=csz, usize=usz, version=(d[24], d[25]), opd=opd, pf=pf, rl=rl, npts=npts,
                software=software)


def cmd_select(listing, probe_dir, out):
    rows = read_listing(listing)
    sel, n = selected(rows)
    with open(out, "w", encoding="utf-8") as f:
        f.write("tile\tkey\turl\tsize_bytes\tetag\tzip_crc32\tlas_bytes\toffset_to_point_data\t"
                "header_point_count\tlas_software\tsha256\n")
        for key, size, etag, _ in sel:
            tile = KEY_RE.match(key).group(3)
            p = probe(os.path.join(probe_dir, tile + ".head"), os.path.join(probe_dir, tile + ".tail"), int(size))
            ok = (p["members"] == 1 and p["method"] == 8 and p["cmethod"] == 8 and p["lname"] == p["cname"] == tile + ".las"
                  and p["version"] == (1, 2) and p["pf"] == 3 and p["rl"] == 34
                  and p["usize"] - p["opd"] == p["npts"] * 34)
            if not ok:
                raise SystemExit(f"{tile}: unexpected layout {p}")
            f.write("\t".join([tile, key, BASE + key, size, etag, f"{p['crc']:08x}", str(p["usize"]),
                               str(p["opd"]), str(p["npts"]), p["software"], "-"]) + "\n")
    print(f"band={n} selected={len(sel)} -> {out}")


def main():
    cmd = sys.argv[1]
    if cmd == "listing":
        cmd_listing(sys.argv[3:], sys.argv[2])
    elif cmd == "band":
        for key, size, _, _ in band(read_listing(sys.argv[2])):
            print(f"{key}\t{size}")
    elif cmd == "select":
        cmd_select(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
