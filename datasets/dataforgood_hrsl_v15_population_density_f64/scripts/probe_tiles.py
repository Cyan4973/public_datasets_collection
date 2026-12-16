#!/usr/bin/env python3
"""Discovery-only probe (not used by download/build/verify).

For each v1.5 file name given, range-read IFD0 and 60 random non-empty
full-resolution tiles with curl, and print: IFD0 tile counts, non-empty tile
bytes, estimated positive-cell output MB (byte-weighted), distinct values and
top-value share in the sample, and exact-zero cells seen.
"""
import collections
import os
import random
import struct
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrsl  # noqa: E402

BASE = "https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/"


def rng(url, a, b):
    return subprocess.run(["curl", "-fsS", "--retry", "3", "--max-time", "60", "-r", "%d-%d" % (a, b), url],
                          capture_output=True, check=True).stdout


def probe(name, n=60):
    url = BASE + name
    head = rng(url, 0, 393215)
    try:
        t = hrsl.parse_ifd0(head)
    except ValueError:
        head = rng(url, 0, 1048575)
        t = hrsl.parse_ifd0(head)
    w, h = t[256][0], t[257][0]
    offs, cnts = t[324], t[325]
    tiles_x = (w + 255) // 256
    nonempty = [i for i, c in enumerate(cnts) if c > 791]
    ne_bytes = sum(cnts[i] for i in nonempty)
    pick = random.Random(1).sample(nonempty, min(n, len(nonempty)))
    with ThreadPoolExecutor(12) as ex:
        blobs = list(ex.map(lambda i: (i, rng(url, offs[i], offs[i] + cnts[i] - 1)), pick))
    counter, sampled, kept, zero = collections.Counter(), 0, 0, 0
    for i, blob in blobs:
        vals = struct.unpack("<65536d", zlib.decompress(blob))
        ty, tx = divmod(i, tiles_x)
        hh, ww = min(256, h - ty * 256), min(256, w - tx * 256)
        sampled += cnts[i]
        for r in range(hh):
            for v in vals[r * 256:r * 256 + ww]:
                if v > 0:
                    counter[v] += 1
                    kept += 1
                elif v == 0:
                    zero += 1
    est = kept / sampled * ne_bytes * 8 / 1e6 if sampled else 0.0
    top = counter.most_common(1)[0][1] / kept if kept else 0.0
    return [name, w, h, len(cnts), len(nonempty), ne_bytes, round(est, 1), len(counter), round(top, 3), zero]


if __name__ == "__main__":
    print("file\twidth\theight\tifd0_tiles\tifd0_nonempty_tiles\tifd0_nonempty_bytes\test_output_mb\tdistinct\ttop\tzeros")
    for name in sys.argv[1:]:
        print("\t".join(map(str, probe(name))), flush=True)
