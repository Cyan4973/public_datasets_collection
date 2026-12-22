#!/usr/bin/env python3
"""Build scripts/members.tsv from the data_raw.zip central directory and a multipart
range response holding the first 600 bytes of every zone member (see discover.sh).

For each data_raw/zones/{train,test}/*_zones.png member it records the CD fields
(offset, sizes, CRC32), the LOCAL header length (30 + name + local extra), and the PNG
IHDR width/height obtained by partially inflating the member prefix. Rows are sorted
by basename and every 8th row (index % 8 == 0) is marked selected.
"""
import os
import re
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import caffe_zones as cz  # noqa: E402


def main():
    tail_path, out_path = sys.argv[1], sys.argv[2]
    multipart_paths = sys.argv[3:]
    tail = open(tail_path, "rb").read()
    cd = cz.parse_eocd_cd(tail, cz.CD_OFFSET)
    assert (cd["n_total"], cd["cd_size"]) == (cz.CD_ENTRIES, cz.CD_SIZE)
    zones = {n: e for n, e in cd["entries"].items()
             if n.startswith("data_raw/zones/") and n.endswith("_zones.png")}
    assert len(zones) == cz.ZONE_COUNT, len(zones)
    by_off = {e["local_header_offset"]: n for n, e in zones.items()}
    info = {}
    for mp in multipart_paths:
        d = open(mp, "rb").read()
        for m in re.finditer(rb"Content-Range: bytes (\d+)-(\d+)/(\d+)\r\n\r\n", d, re.I):
            a, b, total = map(int, m.groups())
            assert total == cz.ZIP_SIZE
            chunk = d[m.end():m.end() + (b - a + 1)]
            name = by_off[a]
            lname, hdr, off = cz.parse_local_member(chunk, name)
            png = zlib.decompressobj(-15).decompress(chunk[off:])
            assert png[:8] == cz.PNG_SIG and png[12:16] == b"IHDR", name
            w, h, bd, ct, cm, fm, il = struct.unpack(">IIBBBBB", png[16:29])
            assert (bd, ct, il) == (8, 0, 0), name
            info[name] = (off, w, h)
    assert len(info) == cz.ZONE_COUNT, len(info)
    rows = []
    for name, e in zones.items():
        base = name.rsplit("/", 1)[1]
        parts = base[:-len("_zones.png")].split("_")
        assert len(parts) == 6, base
        glacier, date, mission, spacing, quality, orbit = parts
        off, w, h = info[name]
        rows.append([base, name, name.split("/")[2], glacier, date, mission, spacing, quality, orbit,
                     e["local_header_offset"], off, e["compressed_size"], e["uncompressed_size"],
                     e["crc32"], w, h])
    rows.sort(key=lambda r: r[0])
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cz.TABLE_FIELDS) + "\n")
        for i, r in enumerate(rows):
            fh.write("\t".join(str(x) for x in r + [1 if i % 8 == 0 else 0]) + "\n")
    sel = rows[::8]
    print("zone maps: %d, total px %d; selected %d, selected px %d"
          % (len(rows), sum(r[14] * r[15] for r in rows), len(sel), sum(r[14] * r[15] for r in sel)))


if __name__ == "__main__":
    main()
