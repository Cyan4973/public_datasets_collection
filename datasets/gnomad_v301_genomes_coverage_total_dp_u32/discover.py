#!/usr/bin/env python3
"""Re-derive windows.tsv byte bounds with small HTTP range probes (documentation).

Not called by download.sh/build.sh. Run manually from a scratch directory
(needs curl and network):

    python3 -I discover.py > /tmp/windows.tsv

The gnomAD v3.0.1 genome coverage summary is one 80.9 GB BGZF TSV without a
tabix index. Rows are sorted chr1..chr22, chrX, chrY, one row per reference
base. For every target chromosome the window is the fixed GRCh38 interval
WIN_START..WIN_END (1-based, inclusive), identical on every chromosome.

Method:
1. Interpolation search on a linear genome coordinate (cumulative GRCh38
   chromosome lengths) for the byte offset of the first row >= (chrom,
   WIN_START) and the first row >= (chrom, WIN_END + 1). Each probe fetches
   PROBE bytes, resyncs on the BGZF magic (1f 8b 08 04, XLEN=6, 'BC'
   subfield, the next block must start BSIZE+1 bytes later), inflates the
   blocks (CRC32/ISIZE checked) and reads the first complete row.
2. When the bracket is narrower than PROBE bytes, fetch it, walk the blocks and
   find the block whose text holds the start of the first row >= target.
3. Range = [start of the block before the block holding the first window row,
            end of the block after the block holding the first row past the
            window). The edge rows on both sides (last row before the window,
            first and last window row, first row after it) are pinned.
sha256 and row counts are added only after a full driver download.
"""
from __future__ import annotations

import struct
import subprocess
import sys
import zlib

URL = ("https://gnomad-public-us-east-1.s3.amazonaws.com/release/3.0.1/coverage/genomes/"
       "gnomad.genomes.r3.0.1.coverage.summary.tsv.bgz")
SIZE = 80942872512
WIN_START = 31_000_001
WIN_END = 32_250_000
PROBE = 96_000
LEN = [248956422, 242193529, 198295559, 190214555, 181538259, 170805979, 159345973,
       145138636, 138394717, 133797422, 135086622, 133275309, 114364328, 107043718,
       101991189, 90338345, 83257441, 80373285, 58617616, 64444167, 46709983, 50818468,
       156040895, 57227415]
ORDER = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
RANK = {c: i for i, c in enumerate(ORDER)}
CUM = [0]
for n in LEN:
    CUM.append(CUM[-1] + n)
TARGETS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
fetched = 0


def fetch(off: int, n: int) -> bytes:
    global fetched
    end = min(off + n, SIZE) - 1
    b = subprocess.run(["curl", "-sSf", "--retry", "5", "--max-time", "120", "-r", f"{off}-{end}", URL],
                       capture_output=True, check=True).stdout
    fetched += len(b)
    return b


def bsize(b: bytes, i: int):
    if b[i:i + 4] != b"\x1f\x8b\x08\x04" or len(b) < i + 18:
        return None
    if struct.unpack_from("<H", b, i + 10)[0] != 6 or b[i + 12:i + 16] != b"BC\x02\x00":
        return None
    return struct.unpack_from("<H", b, i + 16)[0] + 1


def inflate(b: bytes, i: int, s: int) -> bytes:
    d = zlib.decompress(b[i + 18:i + s - 8], -15)
    crc, isize = struct.unpack_from("<II", b, i + s - 8)
    if len(d) != isize or zlib.crc32(d) != crc:
        raise ValueError("crc")
    return d


def blocks(b: bytes, base: int, aligned: bool = False):
    """Yield (abs_offset, size, text) of consecutive complete blocks."""
    i = 0
    if not aligned:
        while True:
            i = b.find(b"\x1f\x8b\x08\x04", i)
            if i < 0:
                return
            s = bsize(b, i)
            if s and i + s + 18 <= len(b) and bsize(b, i + s):
                break
            i += 1
    while i + 18 <= len(b):
        s = bsize(b, i)
        if s is None or i + s > len(b):
            return
        yield base + i, s, inflate(b, i, s)
        i += s


def key(locus: str) -> tuple[int, int]:
    c, p = locus.split(":")
    return RANK[c], int(p)


def lin(k: tuple[int, int]) -> int:
    return CUM[k[0]] + k[1]


def probe(off: int) -> tuple[int, tuple[int, int]]:
    """Return (block_offset, key of first complete row in that block)."""
    for o, _s, t in blocks(fetch(off, PROBE), off):
        lines = t.split(b"\n")
        if len(lines) > 2:
            return o, key(lines[1].split(b"\t", 1)[0].decode())
    raise RuntimeError(f"no row near {off}")


def locate(target: tuple[int, int], lo: tuple[int, tuple[int, int]], hi: tuple[int, tuple[int, int]]):
    """lo/hi = (offset, key) with key(lo) < target <= key(hi)."""
    while hi[0] - lo[0] > PROBE // 2:
        lo_l, hi_l, t_l = lin(lo[1]), lin(hi[1]), lin(target)
        frac = (t_l - lo_l) / max(1, hi_l - lo_l)
        frac = min(0.95, max(0.05, frac))
        guess = lo[0] + int(frac * (hi[0] - lo[0])) - 20_000  # aim slightly low
        guess = min(max(guess, lo[0] + 1), hi[0] - PROBE // 4)
        o, k = probe(guess)
        if o >= hi[0]:
            # no block start between guess and hi: bracket is effectively tight
            break
        if k < target:
            lo = (o, k)
        else:
            hi = (o, k)
    return lo, hi


def edge(target: tuple[int, int], lo_off: int, hi_off: int):
    """Walk blocks from lo_off; return (prev_block_off, block_off, block_end, next_block_end,
    row_before, row_at) where row_at is the first row >= target."""
    base = max(0, lo_off - PROBE // 2)
    buf = fetch(base, hi_off - base + 3 * PROBE)
    bl = list(blocks(buf, base, aligned=(base == 0)))
    text = b""
    starts = []  # (text_offset, block_index)
    for idx, (_o, _s, t) in enumerate(bl):
        starts.append((len(text), idx))
        text += t
    lines_pos = []
    p = text.find(b"\n") + 1  # skip partial first line
    while True:
        q = text.find(b"\n", p)
        if q < 0:
            break
        lines_pos.append((p, text[p:q].split(b"\t", 1)[0].decode()))
        p = q + 1
    for j in range(1, len(lines_pos)):
        if key(lines_pos[j][1]) >= target:
            tp = lines_pos[j][0]
            bi = max(idx for so, idx in starts if so <= tp)
            if bi == 0 or bi + 1 >= len(bl):
                raise RuntimeError("edge block not inside fetched window")
            return (bl[bi - 1][0], bl[bi][0], bl[bi][0] + bl[bi][1], bl[bi + 1][0] + bl[bi + 1][1],
                    lines_pos[j - 1][1], lines_pos[j][1])
    raise RuntimeError(f"target {target} not in window {lo_off}..{hi_off}")


def main() -> None:
    lo = (0, (0, 10001))
    o, k = probe(SIZE - 200_000)
    hi = (o, k)
    print("chrom\trange_start\trange_end\tbefore_locus\tfirst_locus\tlast_locus\tafter_locus\tsha256\trows")
    for c in TARGETS:
        r = RANK[c]
        out = []
        for tgt in ((r, WIN_START), (r, WIN_END + 1)):
            a, b = locate(tgt, lo, hi)
            e = edge(tgt, a[0], b[0])
            out.append(e)
            lo = (e[1], key(e[4]))  # block of the row before target: key < target
        s, e = out
        print(f"{c}\t{s[0]}\t{e[3]}\t{s[4]}\t{s[5]}\t{e[4]}\t{e[5]}\t-\t-", flush=True)
        print(f"# {c} range_bytes={e[3] - s[0]} fetched_so_far={fetched}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
