#!/usr/bin/env python3
"""Self-test of the binary decoders in zea_h5.py on synthetic inputs.

* lookup3 against the published hashlittle test vectors
* bitunshuffle(bitshuffle(x)) == x on random and structured int16 data, and
  bitshuffle against an independent bit-by-bit definition
* a synthetic blosc1 frame (flags 0x94, typesize 2, 3 blocks: two zstd
  compressed, one stored raw) built with the zstd CLI decodes byte-exactly
* a hand-built version-1 chunk B-tree (two levels) resolves every chunk
"""
from __future__ import annotations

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


def reference_bit(buf: bytes, n: int, element: int, byte_pos: int, bit: int) -> int:
    return (buf[element * 2 + byte_pos] >> bit) & 1


def test_bitshuffle() -> None:
    rng = random.Random(1234)
    n = 8 * 97
    vals = [rng.randint(-32768, 32767) for _ in range(n)]
    raw = struct.pack(f"<{n}h", *vals)
    shuffled = z.bitshuffle(raw, 2)
    plane = n // 8
    ok = True
    for e in range(0, n, 13):
        for byte_pos in range(2):
            for bit in range(8):
                got = (shuffled[(byte_pos * 8 + bit) * plane + e // 8] >> (e % 8)) & 1
                ok &= got == reference_bit(raw, n, e, byte_pos, bit)
    check(ok, "bitshuffle matches the plane layout definition")
    check(z.bitunshuffle(shuffled, 2) == raw, "bitunshuffle inverts bitshuffle (random int16)")
    smooth = struct.pack(f"<{n}h", *[int(12000 * ((i % 37) / 37 - 0.5)) for i in range(n)])
    check(z.bitunshuffle(z.bitshuffle(smooth, 2), 2) == smooth, "bitunshuffle inverts bitshuffle (structured int16)")


def zstd_compress(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-7", "-c"], input=data, capture_output=True, check=True).stdout


def test_blosc() -> None:
    rng = random.Random(99)
    blocksize = 4096
    n = (2 * blocksize + 1024) // 2
    vals = [int(3000 * ((i % 50) / 50.0)) + rng.randint(-40, 40) for i in range(n)]
    raw = struct.pack(f"<{n}h", *vals)
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    payloads = []
    for i, block in enumerate(blocks):
        shuffled = z.bitshuffle(block, 2)
        if i == 2:
            payloads.append(struct.pack("<I", len(shuffled)) + shuffled)  # stored raw
        else:
            comp = zstd_compress(shuffled)
            payloads.append(struct.pack("<I", len(comp)) + comp)
    header_len = 16 + 4 * len(blocks)
    starts, pos = [], header_len
    for p in payloads:
        starts.append(pos)
        pos += len(p)
    frame = struct.pack("<BBBBIII", 2, 1, 0x94, 2, len(raw), blocksize, pos)
    frame += b"".join(struct.pack("<I", s) for s in starts) + b"".join(payloads)
    check(z.blosc_decode(frame, len(raw)) == raw, "blosc1 0x94 frame decodes byte-exactly")
    bad = bytearray(frame)
    bad[2] = 0x95
    try:
        z.blosc_decode(bytes(bad), len(raw))
        check(False, "blosc rejects unexpected flags")
    except z.H5Error:
        check(True, "blosc rejects unexpected flags")
    try:
        z.blosc_decode(frame, len(raw) + 2)
        check(False, "blosc rejects nbytes mismatch")
    except z.H5Error:
        check(True, "blosc rejects nbytes mismatch")


def test_btree() -> None:
    # rank-2 dataset (frames, 4) chunked (1, 4): chunk coordinate (f, 0).
    rank = 2
    key_size = 8 + 8 * (rank + 1)

    def key(f: int, second: int = 0) -> bytes:
        return struct.pack("<II", 100, 0) + struct.pack("<QQQ", f, second, 0)

    buf = bytearray(4096)
    leaves = {}
    # leaf A at 512: chunks 0..2, leaf B at 1024: chunks 3..5; root at 128
    def node(addr: int, level: int, keys: list[bytes], children: list[int]) -> None:
        body = b"TREE" + bytes([1, level]) + struct.pack("<H", len(children)) + struct.pack("<QQ", z.UNDEF, z.UNDEF)
        for i, child in enumerate(children):
            body += keys[i] + struct.pack("<Q", child)
        body += keys[-1]
        buf[addr:addr + len(body)] = body

    node(512, 0, [key(0), key(1), key(2), key(3)], [2000, 2100, 2200])
    node(1024, 0, [key(3), key(4), key(5), key(5, 4)], [2300, 2400, 2500])
    node(128, 1, [key(0), key(3), key(5, 4)], [512, 1024])
    reader = z.BytesReader(bytes(buf))
    zf = z.ZeaFile.__new__(z.ZeaFile)
    zf.raw = reader
    info = {"shape": (6, 4), "btree": 128}
    ok = all(zf.find_chunk(info, (f, 0))[0] == 2000 + 100 * f for f in range(6))
    check(ok, "chunk B-tree v1 descent resolves all 6 chunks")
    try:
        zf.find_chunk(info, (2, 1))
        check(False, "absent chunk raises")
    except z.H5Error:
        check(True, "absent chunk raises")
    del key_size, leaves


def main() -> None:
    test_lookup3()
    test_bitshuffle()
    test_blosc()
    test_btree()
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
