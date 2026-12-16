#!/usr/bin/env python3
"""Re-derive chromosomes.tsv bounds with small HTTP range probes (documentation).

Not called by download.sh/build.sh. Run manually (needs curl and network):

    python3 -I discover.py > /tmp/chromosomes.tsv

Method (2026-12-16 run, about 25 MB fetched in total):
1. Coarse map: every 25,000,000 bytes, fetch 140 KB, resync on the BGZF magic
   (1f 8b 08 04, XLEN=6, 'BC' subfield; the next block must start BSIZE+1 bytes
   later), decode, and read the first complete row's chromosome.
2. For each target chromosome T (chr8..chr22 plus chrX as the end marker),
   bisect between the bracketing coarse offsets until the window is < 100 KB.
3. Fetch the window, walk its blocks, find the first row of T, and record the
   block holding it, the block before it, the block after it, the last row
   of the previous chromosome and T's first row.
Range for chromosome N = [block before N's first-row block,
                          end of the block after N+1's first-row block).
sha256 and row counts are added only after a full driver download.
"""
from __future__ import annotations

import struct
import subprocess
import zlib

URL = ("https://gnomad-public-us-east-1.s3.amazonaws.com/release/4.1/tsv/exomes/"
       "gnomad.exomes.v4.1.allele_number_all_sites.tsv.bgz")
SIZE = 1149738480
ORDER = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
RANK = {c: i for i, c in enumerate(ORDER)}


def fetch(off: int, n: int) -> bytes:
    end = min(off + n, SIZE) - 1
    return subprocess.run(["curl", "-sf", "--max-time", "120", "-r", f"{off}-{end}", URL],
                          capture_output=True, check=True).stdout


def bsize(b: bytes, i: int):
    if b[i:i + 4] != b"\x1f\x8b\x08\x04" or len(b) < i + 18:
        return None
    if struct.unpack_from("<H", b, i + 10)[0] != 6 or b[i + 12:i + 16] != b"BC\x02\x00":
        return None
    return struct.unpack_from("<H", b, i + 16)[0] + 1


def blocks(b: bytes, base: int):
    i = 0
    while True:
        i = b.find(b"\x1f\x8b\x08\x04", i)
        if i < 0:
            return
        s = bsize(b, i)
        if s and (i + s >= len(b) or bsize(b, i + s)):
            break
        i += 1
    while i + 18 <= len(b):
        s = bsize(b, i)
        if s is None or i + s > len(b):
            return
        d = zlib.decompress(b[i + 18:i + s - 8], -15)
        if zlib.crc32(d) != struct.unpack_from("<I", b, i + s - 8)[0]:
            raise RuntimeError(f"CRC mismatch at {base + i}")
        yield base + i, s, d
        i += s


def chrom_at(off: int) -> str:
    for _, _, d in blocks(fetch(off, 140000), off):
        lines = d.split(b"\n")
        if len(lines) > 2:
            return lines[1].split(b":")[0].decode()
    raise RuntimeError(f"no decodable block near {off}")


def main() -> None:
    coarse = [(off, chrom_at(off)) for off in range(0, SIZE, 25_000_000)]
    found = {}
    for target in [f"chr{i}" for i in range(8, 23)] + ["chrX"]:
        t = RANK[target]
        lo = max(o for o, c in coarse if RANK[c] < t)
        hi = min(o for o, c in coarse if RANK[c] >= t)
        while hi - lo > 100000:
            mid = (lo + hi) // 2
            if RANK[chrom_at(mid)] < t:
                lo = mid
            else:
                hi = mid
        bl = list(blocks(fetch(lo, hi - lo + 200000), lo))
        text = b"".join(d for _, _, d in bl)
        starts, acc = [], 0
        for _, _, d in bl:
            starts.append(acc)
            acc += len(d)
        p = text.find(b"\n" + target.encode() + b":") + 1
        if p <= 0:
            raise RuntimeError(f"{target}: first row not found")
        bi = max(i for i, st in enumerate(starts) if st <= p)
        prev = text[text.rfind(b"\n", 0, p - 1) + 1:p - 1].split(b"\t")[0].decode()
        first = text[p:text.find(b"\n", p)].split(b"\t")[0].decode()
        found[target] = dict(prev_block=bl[bi - 1][0], next_end=bl[bi + 1][0] + bl[bi + 1][1],
                             prev_line=prev, first_line=first)
    names = list(found)
    print("chrom\trange_start\trange_end\tprev_chrom\tnext_chrom\tprev_last_locus\t"
          "first_locus\tlast_locus\tnext_first_locus\tsha256\trows")
    for i, c in enumerate(names[:-1]):
        n = names[i + 1]
        a, b = found[c], found[n]
        print("\t".join([c, str(a["prev_block"]), str(b["next_end"]), a["prev_line"].split(":")[0], n,
                         a["prev_line"], a["first_line"], b["prev_line"], b["first_line"], "-", "-"]))


if __name__ == "__main__":
    main()
