#!/usr/bin/env python3
"""Self-test for wocount_cog.py on synthetic Deflate + predictor-2 int16 TIFFs.

The encoder below is written independently from the decoder, following TIFF
6.0 section 14: for each tile row, the first sample is stored as is and each
later sample as (value - previous) modulo 2^16, packed little-endian uint16.
It covers partial last tile rows/columns, -999, 0, int16 extremes and large
row-to-row jumps (so the modular wrap is exercised), and checks that a
truncated file, predictor 1, an unsigned sample format, SHORT tile-offset
tags and a BigTIFF magic are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wocount_cog  # noqa: E402


def encode_tile(vals: list[int], tile: int, predictor: int) -> bytes:
    raw = bytearray()
    for r in range(tile):
        prev = 0
        for v in vals[r * tile:(r + 1) * tile]:
            u = v & 0xFFFF
            raw += struct.pack("<H", (u - prev) & 0xFFFF if predictor == 2 else u)
            if predictor == 2:
                prev = u
    return zlib.compress(bytes(raw), 6)


def make_tiff(grid: list[int], width: int, height: int, tile: int, predictor: int = 2,
              sample_format: int = 2, offset_type: int = 4, magic: bytes = b"II*\x00") -> bytes:
    across, down = -(-width // tile), -(-height // tile)
    tiles = []
    for ty in range(down):
        for tx in range(across):
            vals = []
            for r in range(tile):
                for c in range(tile):
                    y, x = ty * tile + r, tx * tile + c
                    vals.append(grid[y * width + x] if y < height and x < width else 0)
            tiles.append(encode_tile(vals, tile, predictor))
    n_t = len(tiles)
    nodata = b"-999\x00"
    entries = [(256, 3, 1, width), (257, 3, 1, height), (258, 3, 1, 16), (259, 3, 1, 8),
               (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, predictor),
               (322, 3, 1, tile), (323, 3, 1, tile), (324, offset_type, n_t, None),
               (325, offset_type, n_t, None), (339, 3, 1, sample_format), (42113, 2, len(nodata), None)]
    ifd_off = 8
    ifd_size = 2 + 12 * len(entries) + 4
    esz = 4 if offset_type == 4 else 2
    efmt = "I" if offset_type == 4 else "H"
    off_arr_pos = ifd_off + ifd_size
    cnt_arr_pos = off_arr_pos + esz * n_t
    nod_pos = cnt_arr_pos + esz * n_t
    data_pos = nod_pos + len(nodata)
    offsets, p = [], data_pos
    for t in tiles:
        offsets.append(p)
        p += len(t)
    out = bytearray(magic + struct.pack("<I", ifd_off))
    out += struct.pack("<H", len(entries))
    for tag, ft, cnt, val in entries:
        if tag in (324, 325) and n_t * esz <= 4:  # values that fit are stored inline (TIFF 6.0)
            vals = offsets if tag == 324 else [len(t) for t in tiles]
            out += struct.pack("<HHI", tag, ft, cnt) + struct.pack(f"<{n_t}{efmt}", *vals).ljust(4, b"\x00")
        elif tag == 324:
            out += struct.pack("<HHII", tag, ft, cnt, off_arr_pos)
        elif tag == 325:
            out += struct.pack("<HHII", tag, ft, cnt, cnt_arr_pos)
        elif tag == 42113:
            out += struct.pack("<HHII", tag, ft, cnt, nod_pos)
        else:
            out += struct.pack("<HHI", tag, ft, cnt) + struct.pack("<H", val) + b"\x00\x00"
    out += struct.pack("<I", 0)
    out += struct.pack(f"<{n_t}{efmt}", *offsets) + struct.pack(f"<{n_t}{efmt}", *[len(t) for t in tiles])
    out += nodata
    for t in tiles:
        out += t
    return bytes(out)


def main() -> None:
    rng = random.Random(20261222)
    width, height, tile = 40, 24, 16
    special = [-999, 0, 32767, -32768, 1, -1, 1683, 255, 256]
    grid = []
    for i in range(width * height):
        if i % 5 == 0:
            grid.append(special[(i // 5) % len(special)])
        else:
            grid.append(rng.randint(-32768, 32767) if i % 3 == 0 else rng.randint(0, 1800))
    want = b"".join(struct.pack("<h", v) for v in grid)
    data = make_tiff(grid, width, height, tile)
    w, h, got = wocount_cog.decode(data)
    assert (w, h) == (width, height), (w, h)
    assert got == want, "decoded bytes differ from the synthetic grid"

    # exactly one full tile (no padding), smooth count-like field
    g2 = [1000 + (x // 3) - (y // 5) for y in range(32) for x in range(32)]
    _, _, got2 = wocount_cog.decode(make_tiff(g2, 32, 32, 32))
    assert got2 == b"".join(struct.pack("<h", v) for v in g2)

    def rejects(blob: bytes, why: str) -> None:
        try:
            wocount_cog.decode(blob)
        except wocount_cog.CogFormatError:
            return
        raise AssertionError(f"decoder accepted {why}")

    rejects(data[:-10], "a truncated file")
    rejects(make_tiff(grid, width, height, tile, predictor=1), "predictor 1")
    rejects(make_tiff(grid, width, height, tile, sample_format=1), "sample format 1")
    rejects(make_tiff(grid, width, height, tile, offset_type=3), "SHORT tile offsets")
    rejects(b"II+\x00" + data[4:], "BigTIFF magic")
    bad = bytearray(data)
    bad[-30] ^= 0xFF
    try:
        _, _, got3 = wocount_cog.decode(bytes(bad))
        assert got3 != want, "corruption went unnoticed"
    except wocount_cog.CogFormatError:
        pass
    print("selftest_decoder ok: predictor-2 int16 round trip, partial tiles, -999/extremes/wrap, rejections")


if __name__ == "__main__":
    main()
