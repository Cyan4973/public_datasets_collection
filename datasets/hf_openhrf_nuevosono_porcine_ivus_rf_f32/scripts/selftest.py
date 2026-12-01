#!/usr/bin/env python3
"""Self-test of the binary decoders in zea_h5.py on synthetic inputs.

* lookup3 against the published hashlittle test vectors
* bitshuffle against an independent bit-by-bit definition for typesize 4,
  and bitunshuffle(bitshuffle(x)) == x for random float32 bit patterns,
  smooth float32 RF-like data and int16 (typesize 2, the original use)
* a synthetic blosc1 frame (flags 0x94, typesize 4, 4 blocks: zstd, stored
  raw, zstd, zstd-compressed zero padding) built with the zstd CLI decodes
  byte-exactly, in full and as a prefix that ends inside a block and on a
  block boundary; wrong typesize, flags or nbytes are rejected
* a hand-built version-1 chunk B-tree (two levels, rank-3 coordinates like
  (frame, row, 0)) resolves every chunk, including the row-256 chunks
"""
from __future__ import annotations

import math
import random
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402


def check(cond: bool, what: str) -> None:
    if not cond:
        raise SystemExit(f"SELFTEST FAIL: {what}")
    print(f"ok  {what}")


def test_lookup3() -> None:
    check(z.lookup3(b"") == 0xDEADBEEF, "lookup3('') == 0xdeadbeef")
    check(z.lookup3(b"Four score and seven years ago") == 0x17770551, "lookup3 vector 1")
    check(z.lookup3(b"Four score and seven years ago", 1) == 0xCD628161, "lookup3 vector 2")


def rf_like(n: int, seed: int) -> bytes:
    rng = random.Random(seed)
    vals = [0.9 * math.exp(-i / 300.0) * math.sin(2 * math.pi * 0.03 * i) + rng.gauss(0, 0.01) for i in range(n)]
    return struct.pack(f"<{n}f", *vals)


def test_bitshuffle() -> None:
    rng = random.Random(1234)
    n = 8 * 61
    raw = bytes(rng.randrange(256) for _ in range(4 * n))
    shuffled = z.bitshuffle(raw, 4)
    plane = n // 8
    ok = True
    for e in range(0, n, 7):
        word = int.from_bytes(raw[4 * e:4 * e + 4], "little")
        for bitpos in range(32):
            got = (shuffled[bitpos * plane + e // 8] >> (e % 8)) & 1
            ok &= got == (word >> bitpos) & 1
    check(ok, "bitshuffle typesize 4 matches the plane layout definition (plane 8b+k = word bit 8b+k)")
    check(z.bitunshuffle(shuffled, 4) == raw, "bitunshuffle inverts bitshuffle (random 32-bit patterns)")
    smooth = rf_like(n, 5)
    check(z.bitunshuffle(z.bitshuffle(smooth, 4), 4) == smooth, "bitunshuffle inverts bitshuffle (RF-like float32)")
    i16 = struct.pack(f"<{n}h", *[rng.randint(-32768, 32767) for _ in range(n)])
    check(z.bitunshuffle(z.bitshuffle(i16, 2), 2) == i16, "bitunshuffle inverts bitshuffle (int16, typesize 2)")
    try:
        z.bitunshuffle(raw[:4 * (n - 3)], 4)
        check(False, "bitunshuffle rejects a partial 8-element group")
    except z.H5Error:
        check(True, "bitunshuffle rejects a partial 8-element group")


def zstd_compress(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-7", "-c"], input=data, capture_output=True, check=True).stdout


def make_frame(raw: bytes, blocksize: int, typesize: int, stored_raw: set[int]) -> bytes:
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    payloads = []
    for i, block in enumerate(blocks):
        shuffled = z.bitshuffle(block, typesize)
        body = shuffled if i in stored_raw else zstd_compress(shuffled)
        payloads.append(struct.pack("<I", len(body)) + body)
    starts, pos = [], 16 + 4 * len(blocks)
    for p in payloads:
        starts.append(pos)
        pos += len(p)
    # store the block payloads out of order (multi-threaded blosc does this)
    order = list(range(len(blocks)))[::-1]
    new_starts = [0] * len(blocks)
    pos = 16 + 4 * len(blocks)
    body = b""
    for i in order:
        new_starts[i] = pos
        body += payloads[i]
        pos += len(payloads[i])
    head = struct.pack("<BBBBIII", 2, 1, 0x94, typesize, len(raw), blocksize, pos)
    return head + b"".join(struct.pack("<I", s) for s in new_starts) + body


def test_blosc() -> None:
    blocksize = 4096                         # 1024 float32 = 8 "rows" of 128 values
    row = 512                                # bytes per synthetic row
    data = rf_like(3 * blocksize // 4, 7)    # 3 blocks of signal
    raw = data + bytes(blocksize)            # 4th block: zero padding (like an HDF5 edge chunk)
    frame = make_frame(raw, blocksize, 4, stored_raw={1})
    check(z.blosc_decode(frame, len(raw), 4) == raw, "blosc1 0x94 typesize-4 frame decodes byte-exactly")
    for rows in (13, 16, 24):               # inside block 1, on the block-1/2 boundary, end of block 2
        want = raw[:rows * row]
        check(z.blosc_decode(frame, len(raw), 4, prefix=rows * row) == want,
              f"blosc prefix decode of {rows} rows ({rows * row} bytes) is byte-exact")
    for bad_pos, bad_val, what in ((2, 0x95, "flags"), (3, 2, "typesize")):
        bad = bytearray(frame)
        bad[bad_pos] = bad_val
        try:
            z.blosc_decode(bytes(bad), len(raw), 4)
            check(False, f"blosc rejects unexpected {what}")
        except z.H5Error:
            check(True, f"blosc rejects unexpected {what}")
    try:
        z.blosc_decode(frame, len(raw) + 4, 4)
        check(False, "blosc rejects nbytes mismatch")
    except z.H5Error:
        check(True, "blosc rejects nbytes mismatch")
    try:
        z.blosc_decode(frame[:-5], len(raw), 4)
        check(False, "blosc rejects a truncated frame")
    except z.H5Error:
        check(True, "blosc rejects a truncated frame")


def test_btree() -> None:
    # rank-3 dataset (frames, 512, 4) chunked (1, 256, 4): chunk coordinates (f, 0|256, 0).
    def key(f: int, r: int, third: int = 0) -> bytes:
        return struct.pack("<II", 100, 0) + struct.pack("<QQQQ", f, r, third, 0)

    buf = bytearray(8192)

    def node(addr: int, level: int, keys: list[bytes], children: list[int]) -> None:
        body = b"TREE" + bytes([1, level]) + struct.pack("<H", len(children)) + struct.pack("<QQ", z.UNDEF, z.UNDEF)
        for i, child in enumerate(children):
            body += keys[i] + struct.pack("<Q", child)
        body += keys[-1]
        buf[addr:addr + len(body)] = body

    coords = [(f, r) for f in range(3) for r in (0, 256)]
    addr_of = {cr: 5000 + 10 * i for i, cr in enumerate(coords)}
    left, right = coords[:3], coords[3:]
    node(1024, 0, [key(*c) for c in left] + [key(*right[0])], [addr_of[c] for c in left])
    node(2048, 0, [key(*c) for c in right] + [key(2, 256, 4)], [addr_of[c] for c in right])
    node(128, 1, [key(*left[0]), key(*right[0]), key(2, 256, 4)], [1024, 2048])
    zf = z.ZeaFile.__new__(z.ZeaFile)
    zf.raw = z.BytesReader(bytes(buf))
    info = {"shape": (3, 512, 4), "btree": 128}
    ok = all(zf.find_chunk(info, (f, r, 0))[0] == addr_of[(f, r)] for f, r in coords)
    check(ok, "chunk B-tree v1 descent resolves all 6 (frame, row) chunks")
    try:
        zf.find_chunk(info, (1, 128, 0))
        check(False, "absent chunk raises")
    except z.H5Error:
        check(True, "absent chunk raises")


def main() -> None:
    test_lookup3()
    test_bitshuffle()
    test_blosc()
    test_btree()
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
