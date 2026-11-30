#!/usr/bin/env python3
"""Synthetic self-test of both PNG decoders (build and verify).

Encodes random and structured 8-bit PNGs (colour types 0 and 2) with every
scanline filter (0-4, fixed per image and mixed per row), split IDAT chunks
and ancillary chunks, then checks both decoders return the exact pixels and
both single-plane extractors keep gray RGB losslessly and reject non-gray RGB.
Also checks that malformed or unsupported PNGs are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bbbc030 as B  # noqa: E402
import bbbc030_verify as V  # noqa: E402


def chunk(t: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_row(f, row, prev, bpp):
    out = bytearray([f])
    for i, x in enumerate(row):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        pred = [0, a, b, (a + b) >> 1, paeth(a, b, c)][f]
        out.append((x - pred) & 0xFF)
    return bytes(out)


def encode(w, h, colour, pixels, filters, idat_split=0, extra=True, **ihdr_over):
    bpp = 1 if colour == 0 else 3
    stride = w * bpp
    prev = bytes(stride)
    raw = bytearray()
    for y in range(h):
        row = pixels[y * stride:(y + 1) * stride]
        raw += filter_row(filters[y % len(filters)], row, prev, bpp)
        prev = row
    z = zlib.compress(bytes(raw), 6)
    ih = dict(depth=8, ctype=colour, comp=0, filt=0, il=0)
    ih.update(ihdr_over)
    out = B.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, ih["depth"], ih["ctype"], ih["comp"], ih["filt"], ih["il"]))
    if extra:
        out += chunk(b"tEXt", b"Software\x00selftest") + chunk(b"pHYs", b"\x00" * 9)
    if idat_split:
        for i in range(0, len(z), idat_split):
            out += chunk(b"IDAT", z[i:i + idat_split])
    else:
        out += chunk(b"IDAT", z)
    if extra:
        out += chunk(b"tIME", b"\x07\xe0\x01\x06\x14\x1a\x25")
    return out + chunk(b"IEND", b"")


def gray_rgb(gray: bytes) -> bytes:
    out = bytearray(3 * len(gray))
    out[0::3] = gray
    out[1::3] = gray
    out[2::3] = gray
    return bytes(out)


def check_ok(png, w, h, colour, pixels, plane):
    bw, bh, bc, bch, bpx = B.decode_png(png)
    assert (bw, bh, bc) == (w, h, colour) and bpx == pixels, "build decoder mismatch"
    vw, vh, vc, vpx = V.png_pixels(png)
    assert (vw, vh, vc) == (w, h, colour) and vpx == pixels, "verify decoder mismatch"
    assert B.gray_plane(w, h, colour, bpx) == plane
    assert V.single_plane(colour, vpx) == plane


def expect_reject(png, label):
    try:
        B.decode_png(png)
    except B.PNGError:
        pass
    else:
        raise AssertionError(f"build decoder accepted {label}")
    try:
        V.png_pixels(png)
    except (SystemExit, Exception):
        pass
    else:
        raise AssertionError(f"verify decoder accepted {label}")


def main():
    rng = random.Random(30)
    cases = 0
    shapes = [(1, 1), (2, 3), (7, 5), (33, 17), (64, 40)]
    for w, h in shapes:
        for kind in ("random", "gradient"):
            if kind == "random":
                gray = bytes(rng.randrange(256) for _ in range(w * h))
            else:
                gray = bytes(((x * 7 + y * 13) ^ (x * y)) & 0xFF for y in range(h) for x in range(w))
            for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 3]):
                for split in (0, 7):
                    check_ok(encode(w, h, 0, gray, filters, split), w, h, 0, gray, gray)
                    rgb = gray_rgb(gray)
                    check_ok(encode(w, h, 2, rgb, filters, split), w, h, 2, rgb, gray)
                    cases += 2
            # non-gray RGB must decode exactly but be refused as a single plane
            rgb = bytearray(gray_rgb(gray))
            rgb[-1] ^= 1
            rgb = bytes(rgb)
            png = encode(w, h, 2, rgb, [0, 1, 2, 3, 4])
            assert B.decode_png(png)[4] == rgb and V.png_pixels(png)[3] == rgb
            try:
                B.gray_plane(w, h, 2, rgb)
                raise AssertionError("gray_plane accepted non-gray RGB")
            except B.PNGError:
                pass
            assert V.single_plane(2, rgb) is None
            cases += 1
    # one full-size image (only the build decoder at full size, for speed)
    gray = bytes(rng.randrange(256) for _ in range(B.WIDTH * 8)) * (B.HEIGHT // 8)
    rgb = gray_rgb(gray)
    png = encode(B.WIDTH, B.HEIGHT, 2, rgb, [3, 3, 3, 4, 1, 2, 0], 65536)
    out = B.decode_png(png)
    assert out[4] == rgb and B.gray_plane(B.WIDTH, B.HEIGHT, 2, out[4]) == gray
    cases += 1

    # rejections
    gray = bytes(rng.randrange(256) for _ in range(12 * 9))
    good = encode(12, 9, 0, gray, [0, 1, 2, 3, 4])
    bad_crc = bytearray(good)
    bad_crc[40] ^= 0xFF
    expect_reject(bytes(bad_crc), "bad chunk CRC")
    expect_reject(good[:-12], "missing IEND")
    expect_reject(b"\x89PNG\r\n\x1a\x0b" + good[8:], "bad signature")
    expect_reject(encode(12, 9, 0, gray, [0], depth=16), "16-bit depth")
    expect_reject(encode(12, 9, 0, gray, [0], il=1), "interlace")
    expect_reject(encode(4, 3, 2, bytes(36), [0], ctype=6), "RGBA colour type")
    expect_reject(encode(12, 9, 0, gray, [0], ctype=3), "palette colour type")
    # bad filter byte
    bad_filter = B.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 0, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"\x05\x01\x02")) + chunk(b"IEND", b"")
    expect_reject(bad_filter, "filter type 5")
    short = B.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 2, 8, 0, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"\x00\x01\x02\x03\x04")) + chunk(b"IEND", b"")
    expect_reject(short, "short scanlines")
    print(f"selftest ok: {cases} round-trip cases, 9 rejections")


if __name__ == "__main__":
    main()
