#!/usr/bin/env python3
"""Document how members.tsv and its keep/exclude split were resolved (not run by the pipeline).

1. Range-GET the Data.zip central-directory tail (tar bytes 17920+44584004712 ..
   17920+44584069152) and print the hfdata member table (scripts/zipcd.py).
2. Range-GET the first 64 KiB of every hfdata member, inflate that prefix, and
   report the header width, the ENC_POS|1 column index and the data-row field
   counts.  On 2026-12-22 all 33 headers had 61 names; 31 members had 61-field
   rows, while IM-01R-A03 and IM-01R-A04 had 49-field rows (the ENC2_POS,
   ENC_POS and LOAD groups are missing), so ENC_POS|1 is unavailable there.
Total transfer about 2.2 MB.  The server answers bursts with HTTP 429, hence
the pause between requests.

Usage: probe.py SCRATCH_DIR RECIPE_DIR
"""
import collections
import os
import struct
import subprocess
import sys
import time
import zlib

URL = "https://radar.kit.edu/radar-backend/archives/hvvwn1kfwf7qt48z/versions/1/content"


def get(start, end, out):
    time.sleep(2)
    subprocess.run(["curl", "-sSLf", "--retry", "5", "--retry-all-errors", "--retry-delay", "10",
                    "-r", "%d-%d" % (start, end), "-o", out, URL], check=True)


def main():
    scratch, recipe = sys.argv[1], sys.argv[2]
    sys.path.insert(0, os.path.join(recipe, "scripts"))
    import zipcd
    os.makedirs(scratch, exist_ok=True)
    tail = os.path.join(scratch, "cd_tail.bin")
    get(zipcd.ZIP_BASE + zipcd.CD_OFFSET, zipcd.ZIP_BASE + zipcd.ZIP_SIZE - 1, tail)
    table = zipcd.hfdata_table(zipcd.parse_tail(open(tail, "rb").read()))
    for r in table:
        exp, lho = r[0], int(r[7])
        out = os.path.join(scratch, exp + ".prefix")
        get(zipcd.ZIP_BASE + lho, zipcd.ZIP_BASE + lho + 65535, out)
        b = open(out, "rb").read()
        nl, el = struct.unpack("<HH", b[26:30])
        lines = zlib.decompressobj(-15).decompress(b[30 + nl + el:]).split(b"\r\n")[:-1]
        header = lines[0].decode().split(",")
        widths = collections.Counter(len(x.split(b",")) for x in lines[1:])
        print("%-12s header=%d ENC_POS|1_idx=%d row_field_counts=%s status=%s"
              % (exp, len(header), header.index("ENC_POS|1"), dict(widths), r[8]))


if __name__ == "__main__":
    main()
