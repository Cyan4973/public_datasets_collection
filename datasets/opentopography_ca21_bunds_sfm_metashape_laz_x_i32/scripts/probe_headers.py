#!/usr/bin/env python3
"""Turn selected tiles + their 4 KiB header prefixes into sources.tsv.

Usage: probe_headers.py SELECTED.tsv HEADER_DIR BASE_URL > sources.tsv
HEADER_DIR/<file>.head holds bytes 0..4095 of each tile (ranged GET).
Pins per tile: legacy point count, X offset, header X min/max, and checks
the survey-wide constants (LAS 1.2, compressed PDRF 2, 29-byte records,
scale 0.001, generating software 'Agisoft Metashape').
"""
import os
import struct
import sys


def main():
    sel, hdir, base = sys.argv[1], sys.argv[2], sys.argv[3]
    print("tile\tsize_bytes\tlast_modified\turl\tpoint_count\tx_offset\tx_min\tx_max")
    for line in open(sel, encoding="utf-8"):
        tile, size, lm = line.rstrip("\n").split("\t")
        h = open(os.path.join(hdir, tile + ".head"), "rb").read()
        if h[:4] != b"LASF" or (h[24], h[25]) != (1, 2):
            raise SystemExit(f"{tile}: not LAS 1.2")
        software = h[58:90].rstrip(b"\0").decode("ascii", "replace")
        pf, = struct.unpack_from("<B", h, 104)
        rlen, = struct.unpack_from("<H", h, 105)
        count, = struct.unpack_from("<I", h, 107)
        scale = struct.unpack_from("<3d", h, 131)
        offset = struct.unpack_from("<3d", h, 155)
        max_x, min_x = struct.unpack_from("<2d", h, 179)
        if pf != 0x82 or rlen != 29 or scale != (0.001, 0.001, 0.001) or software != "Agisoft Metashape":
            raise SystemExit(f"{tile}: unexpected pf={pf} rlen={rlen} scale={scale} sw={software!r}")
        print(f"{tile}\t{size}\t{lm}\t{base}{tile}\t{count}\t{offset[0]!r}\t{min_x!r}\t{max_x!r}")


if __name__ == "__main__":
    main()
