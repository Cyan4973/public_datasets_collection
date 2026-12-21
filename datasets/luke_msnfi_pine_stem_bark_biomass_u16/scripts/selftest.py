#!/usr/bin/env python3
"""Synthetic self-tests run before build and verify (no network, no data).

* LZW decoder A (msnfi_tiff) and decoder B (verify_msnfi) both reproduce
  inputs encoded by the reference TIFF LZW encoder, including streams that
  cross the 9->10->11->12-bit width changes and multiple Clear codes.
* Both decoders reject truncated streams (no EOI).
* TM35 sheet geometry matches NLS-published sheet corners (taken from the
  NLS dem10m_direct.vrt on Funet, 1:25 000 sheets) and the 1:50 000 sheets
  used by the recipe.
* The sheet crop of build reproduces a synthetic tiled raster exactly.
"""

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msnfi_tiff as m  # noqa: E402
import verify_msnfi as vb  # noqa: E402


def test_lzw():
    rnd = random.Random(20261220)
    cases = [b"", b"a", b"ab" * 10, bytes(range(256)) * 3,
             bytes(rnd.getrandbits(8) for _ in range(150000)),
             b"\xff\x7f" * 262144]
    for n in (509, 510, 511, 512, 1021, 1022, 1023, 1024, 2045, 2046, 2047,
              4093, 4094, 4095, 4096, 9999):
        cases.append(bytes(rnd.getrandbits(8) for _ in range(n)))
    vals = [32767 if rnd.random() < 0.3 else min(int(rnd.expovariate(1 / 3000.0)), 30000)
            for _ in range(m.TILE * m.TILE)]
    cases.append(struct.pack("<%dH" % len(vals), *vals))
    for c in cases:
        enc = m.lzw_encode(c)
        a = m.lzw_decode(enc)
        b = vb.lzw_decode_b(enc)
        assert a == c, ("decoder A", len(c))
        assert b == c, ("decoder B", len(c))
    enc = m.lzw_encode(cases[4])
    for dec in (m.lzw_decode, vb.lzw_decode_b):
        try:
            dec(enc[: len(enc) // 2])
        except ValueError:
            pass
        else:
            raise AssertionError("truncated stream accepted")
    try:
        m.lzw_decode(m.lzw_encode(b"abc"), expected=4)
    except ValueError:
        pass
    else:
        raise AssertionError("length check missing")
    print("selftest lzw ok cases=%d" % len(cases))


def test_geometry():
    # (code, E_min, N_min) of NLS 1:25 000 sheets read from dem10m_direct.vrt
    ref = [("K3214", 140000, 6630000), ("L4131", 356000, 6666000),
           ("N5243", 572000, 6930000), ("Q4412", 404000, 7110000),
           ("V4421", 404000, 7602000), ("W5224", 524000, 7710000),
           ("M3341", 260000, 6786000)]
    for code, e, n in ref:
        assert m.sheet_bounds(code) == (e, n, 24000, 12000), code
        assert vb.sheet_corner_b(code) == (e, n, 24000, 12000), code
    for code in ("L522", "Q514", "W433", "V444"):
        assert m.sheet_bounds(code) == vb.sheet_corner_b(code), code
        assert m.sheet_bounds(code)[2:] == (48000, 24000)
    print("selftest geometry ok")


def test_crop():
    rnd = random.Random(7)
    T = 8  # small fake tile for the crop arithmetic
    W, H = 5 * T + 3, 4 * T + 1
    full = [[rnd.randrange(65536) for _ in range(W)] for _ in range(H)]
    x0, y0, nx, ny = 5, 3, 3 * T + 1, 2 * T + 2
    out = bytearray(nx * ny * 2)
    for r in range(y0 // T, (y0 + ny - 1) // T + 1):
        for c in range(x0 // T, (x0 + nx - 1) // T + 1):
            tile = b"".join(struct.pack("<%dH" % T, *(
                (full[y][c * T: c * T + T] + [0] * T)[:T] if y < H else [0] * T))
                for y in range(r * T, r * T + T))
            m.crop_into(out, tile, r, c, x0, y0, nx, ny, T)
    want = b"".join(struct.pack("<%dH" % nx, *full[y][x0: x0 + nx]) for y in range(y0, y0 + ny))
    assert bytes(out) == want
    print("selftest crop ok")


if __name__ == "__main__":
    test_lzw()
    test_geometry()
    test_crop()
