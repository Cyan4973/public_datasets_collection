#!/usr/bin/env python3
"""Self-test fc_cog.decode on synthetic tiled TIFFs.

Builds TIFFs with the ga_ls_fc_3 layout (Deflate + predictor 2, 512x512
tiles, GDAL_NODATA "255") whose size is not a multiple of the tile size, so
the last tile row and column are partial and their padding is filled with
junk. Checks the decoder reproduces the known grid byte-exactly with
ImageWidth/ImageLength stored as SHORT and as LONG, and that it rejects a
truncated file, a wrong predictor and a wrong nodata tag.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fc_cog  # noqa: E402

T = fc_cog.TILE


def make_grid(w: int, h: int, seed: int) -> bytearray:
    rnd = random.Random(seed)
    g = bytearray(w * h)
    for y in range(h):
        base = rnd.randrange(0, 100)
        for x in range(w):
            v = base + ((x * 7 + y * 3) % 23) - 11
            g[y * w + x] = 255 if (x + y) % 97 < 30 else max(0, min(120, v))
    for _ in range(5000):
        g[rnd.randrange(w * h)] = rnd.randrange(256)
    return g


def make_tiff(grid: bytes, w: int, h: int, predictor: int = 2, dim_type: int = 3, nodata: bytes = b"255\x00") -> bytes:
    across, down = (w + T - 1) // T, (h + T - 1) // T
    tiles = []
    rnd = random.Random(7)
    for ty in range(down):
        for tx in range(across):
            buf = bytearray(rnd.randrange(256) for _ in range(T)) * T  # junk padding
            for r in range(T):
                y = ty * T + r
                if y >= h:
                    break
                x0 = tx * T
                cw = min(T, w - x0)
                buf[r * T:r * T + cw] = grid[y * w + x0:y * w + x0 + cw]
            enc = bytearray(buf)
            if predictor == 2:
                for r in range(T):
                    for x in range(T - 1, 0, -1):
                        enc[r * T + x] = (buf[r * T + x] - buf[r * T + x - 1]) & 255
            tiles.append(zlib.compress(bytes(enc), 6))
    entries = [(256, dim_type, 1, w), (257, dim_type, 1, h), (258, 3, 1, 8), (259, 3, 1, 8), (262, 3, 1, 1),
               (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, predictor), (322, 3, 1, T), (323, 3, 1, T),
               (324, 4, len(tiles), None), (325, 4, len(tiles), None), (339, 3, 1, 1),
               (42113, 2, len(nodata), nodata)]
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
        elif ft == 4:
            out += struct.pack("<HHII", tag, ft, cnt, val)
        else:
            out += struct.pack("<HHIHH", tag, ft, cnt, val, 0)
    out += struct.pack("<I", 0)
    out += struct.pack(f"<{len(tiles)}I", *offsets)
    out += struct.pack(f"<{len(tiles)}I", *[len(t) for t in tiles])
    for t in tiles:
        out += t
    return bytes(out)


def main() -> None:
    for w, h, dim_type in ((1100, 700, 3), (513, 1030, 4), (1024, 1024, 3)):
        grid = make_grid(w, h, w * h)
        tif = make_tiff(grid, w, h, dim_type=dim_type)
        gw, gh, got = fc_cog.decode(tif)
        assert (gw, gh) == (w, h), (gw, gh, w, h)
        assert got == bytes(grid), f"decoded {w}x{h} grid differs from synthetic source"
        print(f"ok synthetic {w}x{h} (dim type {dim_type}) decoded byte-exact")
    grid = make_grid(1100, 700, 1)
    tif = make_tiff(grid, 1100, 700)
    for bad, label in ((tif[:-1000], "truncated"),
                       (make_tiff(grid, 1100, 700, predictor=1), "predictor 1"),
                       (make_tiff(grid, 1100, 700, nodata=b"0\x00"), "nodata 0")):
        try:
            fc_cog.decode(bad)
        except fc_cog.FcFormatError as exc:
            print(f"rejected {label}: {exc}")
        else:
            raise SystemExit(f"decoder accepted {label} TIFF")
    print("selftest_ok Deflate+predictor2 partial-tile decoding")


if __name__ == "__main__":
    main()
