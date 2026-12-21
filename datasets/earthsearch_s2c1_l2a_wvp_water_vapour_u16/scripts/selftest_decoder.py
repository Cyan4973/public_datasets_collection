#!/usr/bin/env python3
"""Self-test wvp_cog.decode on a synthetic 5490x5490 uint16 tiled TIFF.

Builds a TIFF with the exact WVP layout (16-bit, Deflate + predictor 2,
512x512 tiles, padded edge tiles filled with junk) from a known pseudo-random
grid that includes large jumps (so predictor deltas wrap modulo 2^16), then
checks the decoder reproduces the grid byte-exactly as little-endian uint16,
and rejects a truncated file, a wrong predictor and an 8-bit file.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wvp_cog  # noqa: E402

W = H = wvp_cog.WIDTH
T = wvp_cog.TILE


def make_grid(seed: int) -> array:
    rnd = random.Random(seed)
    g = array("H", bytes(2 * W * H))
    for y in range(0, H, 9):
        base = rnd.randrange(100, 6000)
        n = min(9, H - y)
        for dy in range(n):
            seg = [base + rnd.randrange(-300, 300) for _ in range(0, W, 47)]
            row = array("H", (max(1, v) for v in seg for _ in range(47)))[:W]
            g[(y + dy) * W:(y + dy + 1) * W] = row
    for _ in range(30000):  # extreme values force wrap-around deltas
        g[rnd.randrange(W * H)] = rnd.choice([1, 65535, rnd.randrange(65536)])
    return g


def make_tiff(grid: array, predictor: int = 2, bps: int = 16) -> bytes:
    across = (W + T - 1) // T
    tiles = []
    rnd = random.Random(7)
    for ty in range(across):
        for tx in range(across):
            buf = array("H", (rnd.randrange(65536) for _ in range(T))) * T  # junk padding
            for r in range(T):
                y = ty * T + r
                if y >= H:
                    break
                x0 = tx * T
                cw = min(T, W - x0)
                buf[r * T:r * T + cw] = grid[y * W + x0:y * W + x0 + cw]
            enc = array("H", buf)
            if predictor == 2:
                for r in range(T):
                    for x in range(T - 1, 0, -1):
                        enc[r * T + x] = (buf[r * T + x] - buf[r * T + x - 1]) & 0xFFFF
            if sys.byteorder != "little":
                enc.byteswap()
            tiles.append(zlib.compress(enc.tobytes(), 6))
    entries = [(256, 3, 1, W), (257, 3, 1, H), (258, 3, 1, bps), (259, 3, 1, 8), (262, 3, 1, 1),
               (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, predictor), (322, 3, 1, T), (323, 3, 1, T),
               (324, 4, len(tiles), None), (325, 4, len(tiles), None), (339, 3, 1, 1), (42113, 2, 2, b"0\x00")]
    n = len(entries)
    ifd_off = 8
    offs_off = ifd_off + 2 + n * 12 + 4
    cnts_off = offs_off + 4 * len(tiles)
    data_off = cnts_off + 4 * len(tiles)
    offsets, pos = [], data_off
    for t in tiles:
        offsets.append(pos)
        pos += len(t)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_off) + struct.pack("<H", n))
    for tag, ft, cnt, val in entries:
        if tag == 324:
            out += struct.pack("<HHII", tag, ft, cnt, offs_off)
        elif tag == 325:
            out += struct.pack("<HHII", tag, ft, cnt, cnts_off)
        elif ft == 2:
            out += struct.pack("<HHI", tag, ft, cnt) + val.ljust(4, b"\x00")
        else:
            out += struct.pack("<HHIHH", tag, ft, cnt, val, 0)
    out += struct.pack("<I", 0)
    out += struct.pack(f"<{len(tiles)}I", *offsets)
    out += struct.pack(f"<{len(tiles)}I", *[len(t) for t in tiles])
    for t in tiles:
        out += t
    return bytes(out)


def main() -> None:
    grid = make_grid(1)
    tif = make_tiff(grid)
    got = wvp_cog.decode(tif)
    want = array("H", grid)
    if sys.byteorder != "little":
        want.byteswap()
    assert got == want.tobytes(), "decoded grid differs from synthetic source"
    assert struct.unpack_from("<H", got, 2 * (1234 * W + 4321))[0] == grid[1234 * W + 4321]
    for bad, label in ((tif[:-1000], "truncated"), (make_tiff(grid, predictor=1), "predictor 1"),
                       (make_tiff(grid, bps=8), "8-bit")):
        try:
            wvp_cog.decode(bad)
        except wvp_cog.WvpFormatError as exc:
            print(f"rejected {label}: {exc}")
        else:
            raise SystemExit(f"decoder accepted {label} TIFF")
    print("selftest_ok synthetic 5490x5490 uint16 Deflate+predictor2 grid decoded byte-exact (LE)")


if __name__ == "__main__":
    main()
