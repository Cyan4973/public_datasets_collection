#!/usr/bin/env python3
"""Author-time header probe: pin point count and Z offset of each selected tile.

For every row of the selection TSV, fetches bytes 0..374 (the LAS 1.4 public
header block) with a curl byte-range GET, checks LAS 1.4, compressed point
data record format 6, 30-byte records and scale 0.01 on X/Y/Z, and appends the
64-bit point count and the header Z offset to the row. Writes sources.tsv.
Not part of download/build; documents how sources.tsv was resolved.
Usage: probe_headers.py SELECTED_TSV OUT_TSV
"""
import struct
import subprocess
import sys


def main():
    sel, out = sys.argv[1], sys.argv[2]
    lines = open(sel, encoding="utf-8").read().splitlines()
    res = [lines[0] + "\tpoint_count\tz_offset"]
    total = 0
    for line in lines[1:]:
        f = line.split("\t")
        head = subprocess.run(["curl", "-fsS", "--max-time", "60", "--retry", "5", "-r", "0-374", f[5]],
                              check=True, capture_output=True).stdout
        if len(head) != 375 or head[:4] != b"LASF" or head[24:26] != b"\x01\x04":
            raise SystemExit(f"{f[1]}: not a LAS 1.4 header")
        pf = head[104]
        (rlen,) = struct.unpack_from("<H", head, 105)
        scale = struct.unpack_from("<3d", head, 131)
        offset = struct.unpack_from("<3d", head, 155)
        (n,) = struct.unpack_from("<Q", head, 247)
        if pf & 0x3F != 6 or not pf & 0x80 or rlen != 30 or scale != (0.01, 0.01, 0.01):
            raise SystemExit(f"{f[1]}: unexpected pf byte {pf} rlen {rlen} scale {scale}")
        total += n
        res.append(line + f"\t{n}\t{offset[2]!r}")
        print(f"{f[1]} points={n} z_offset={offset[2]!r}", flush=True)
    open(out, "w", encoding="utf-8").write("\n".join(res) + "\n")
    print(f"tiles={len(res) - 1} points={total} primary_bytes={4 * total}")


if __name__ == "__main__":
    main()
