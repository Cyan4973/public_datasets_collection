#!/usr/bin/env python3
"""Self-test for wofs_cog.py on synthetic Deflate + predictor-3 float32 TIFFs.

The encoder below is written independently from the decoder, following TIFF
Technical Note 3: for each tile row, split the big-endian bytes of every
float into 4 byte planes (MSB plane first), concatenate the planes, then take
byte-wise horizontal differences over the whole row. It covers partial last
tile rows/columns, NaN, +-0.0, 1.0, subnormals and exact rationals, and checks
that truncated files, a wrong predictor and a wrong sample format are rejected.
"""
from __future__ import annotations

import math
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wofs_cog  # noqa: E402


def encode_tile(vals: list[float], tile: int) -> bytes:
    raw = bytearray()
    for r in range(tile):
        be = [struct.pack(">f", v) for v in vals[r * tile:(r + 1) * tile]]
        planes = bytes(b[k] for k in range(4) for b in be)
        prev = 0
        for b in planes:
            raw.append((b - prev) & 0xFF)
            prev = b
    return zlib.compress(bytes(raw), 6)


def make_tiff(grid: list[float], width: int, height: int, tile: int,
              predictor: int = 3, sample_format: int = 3) -> bytes:
    across, down = -(-width // tile), -(-height // tile)
    tiles = []
    for ty in range(down):
        for tx in range(across):
            vals = []
            for r in range(tile):
                for c in range(tile):
                    y, x = ty * tile + r, tx * tile + c
                    vals.append(grid[y * width + x] if y < height and x < width else 0.0)
            tiles.append(encode_tile(vals, tile))
    n_t = len(tiles)
    entries = [(256, 3, 1, width), (257, 3, 1, height), (258, 3, 1, 32), (259, 3, 1, 8),
               (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, predictor),
               (322, 3, 1, tile), (323, 3, 1, tile), (324, 4, n_t, None), (325, 4, n_t, None),
               (339, 3, 1, sample_format)]
    ifd_off = 8
    ifd_size = 2 + 12 * len(entries) + 4
    arr_off = ifd_off + ifd_size
    off_arr_pos, cnt_arr_pos = arr_off, arr_off + 4 * n_t
    data_pos = cnt_arr_pos + 4 * n_t
    offsets, p = [], data_pos
    for t in tiles:
        offsets.append(p)
        p += len(t)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_off))
    out += struct.pack("<H", len(entries))
    for tag, ft, cnt, val in entries:
        if tag in (324, 325) and n_t == 1:  # a single LONG is stored inline
            out += struct.pack("<HHII", tag, ft, cnt, offsets[0] if tag == 324 else len(tiles[0]))
        elif tag == 324:
            out += struct.pack("<HHII", tag, ft, cnt, off_arr_pos)
        elif tag == 325:
            out += struct.pack("<HHII", tag, ft, cnt, cnt_arr_pos)
        else:
            out += struct.pack("<HHI", tag, ft, cnt) + struct.pack("<H", val) + b"\x00\x00"
    out += struct.pack("<I", 0)
    out += struct.pack(f"<{n_t}I", *offsets) + struct.pack(f"<{n_t}I", *[len(t) for t in tiles])
    for t in tiles:
        out += t
    return bytes(out)


def main() -> None:
    rng = random.Random(20261220)
    width, height, tile = 40, 24, 16
    special = [float("nan"), 0.0, -0.0, 1.0, 1 / 811, 6 / 7, 1e-40, 0.5]
    grid = []
    for i in range(width * height):
        if i % 7 == 0:
            grid.append(special[(i // 7) % len(special)])
        else:
            d = rng.randint(1, 1200)
            grid.append(rng.randint(0, d) / d)
    want = b"".join(struct.pack("<f", v) for v in grid)
    data = make_tiff(grid, width, height, tile)
    w, h, got = wofs_cog.decode(data)
    assert (w, h) == (width, height), (w, h)
    assert got == want, "decoded bytes differ from the synthetic grid"
    n_nan = sum(1 for (v,) in struct.iter_unpack("<f", got) if math.isnan(v))
    assert n_nan == sum(1 for v in grid if math.isnan(v))

    # one full tile exactly (no padding)
    g2 = [rng.random() for _ in range(32 * 32)]
    _, _, got2 = wofs_cog.decode(make_tiff(g2, 32, 32, 32))
    assert got2 == b"".join(struct.pack("<f", v) for v in g2)

    def rejects(blob: bytes, why: str) -> None:
        try:
            wofs_cog.decode(blob)
        except wofs_cog.WofsFormatError:
            return
        raise AssertionError(f"decoder accepted {why}")

    rejects(data[:-10], "a truncated file")
    rejects(make_tiff(grid, width, height, tile, predictor=2), "predictor 2")
    rejects(make_tiff(grid, width, height, tile, sample_format=1), "sample format 1")
    bad = bytearray(data)
    bad[-30] ^= 0xFF
    try:
        _, _, got3 = wofs_cog.decode(bytes(bad))
        assert got3 != want, "corruption went unnoticed"
    except wofs_cog.WofsFormatError:
        pass
    print("selftest_decoder ok: predictor-3 float32 round trip, partial tiles, NaN/-0/subnormal, rejections")


if __name__ == "__main__":
    main()
