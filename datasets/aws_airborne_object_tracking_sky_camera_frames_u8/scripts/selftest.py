#!/usr/bin/env python3
"""Self-test of both PNG decoders (aot.py and aot_verify.py) on synthetic
8-bit greyscale PNGs written by an independent forward encoder that applies
every scanline filter (0 none, 1 sub, 2 up, 3 average, 4 Paeth), fixed per
image and mixed per row, with the IDAT stream split across several chunks and
ancillary chunks interleaved before IDAT. Also checks that malformed or
non-matching PNGs (wrong geometry, bit depth 16, colour type 2, interlace,
bad CRC, bad filter byte, non-consecutive IDAT, truncation) are refused.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True  # python3 -I ignores PYTHONDONTWRITEBYTECODE
sys.path.insert(0, str(Path(__file__).resolve().parent))
import aot  # noqa: E402
import aot_verify  # noqa: E402


def chunk(t: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def encode(pix: bytes, w: int, h: int, filters, *, depth=8, colour=0, interlace=0,
           split=3, ancillary=True, corrupt=None) -> bytes:
    raw = bytearray()
    for y in range(h):
        f = filters[y % len(filters)]
        raw.append(f)
        for x in range(w):
            v = pix[y * w + x]
            a = pix[y * w + x - 1] if x else 0
            b = pix[(y - 1) * w + x] if y else 0
            c = pix[(y - 1) * w + x - 1] if x and y else 0
            pred = (0, a, b, (a + b) // 2, paeth(a, b, c))[f]
            raw.append((v - pred) % 256)
    if corrupt == "filter":
        raw[0] = 7
    z = zlib.compress(bytes(raw), 6)
    if corrupt == "truncate_z":
        z = z[:-6]
    parts = [z[i * len(z) // split:(i + 1) * len(z) // split] for i in range(split)]
    out = aot.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, colour, 0, 0, interlace))
    if ancillary:
        out += chunk(b"tEXt", b"Comment\x00synthetic") + chunk(b"gAMA", struct.pack(">I", 45455))
    for i, p in enumerate(parts):
        out += chunk(b"IDAT", p)
        if corrupt == "gap" and i == 0:
            out += chunk(b"tEXt", b"x\x00y")
    out += chunk(b"IEND", b"")
    if corrupt == "crc":
        out = out[:40] + bytes([out[40] ^ 1]) + out[41:]
    return out


def image(w, h, seed):
    rng = random.Random(seed)
    # Smooth sky-like gradient + noise + a few saturated / black pixels.
    px = bytearray()
    for y in range(h):
        for x in range(w):
            v = int(20 + 200 * y / max(h - 1, 1) + rng.gauss(0, 6))
            px.append(min(255, max(0, v)))
    for _ in range(max(1, w * h // 50)):
        px[rng.randrange(w * h)] = rng.choice((0, 255))
    return bytes(px)


def expect_fail(fn, label):
    try:
        fn()
    except (aot.PNGError, SystemExit, zlib.error):
        return
    raise SystemExit(f"selftest: {label} was accepted")


def main():
    n = 0
    sizes = [(1, 1), (7, 3), (33, 17), (64, 40)]
    filter_sets = [[0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 2, 4]]
    for si, (w, h) in enumerate(sizes):
        pix = image(w, h, si)
        for fs in filter_sets:
            for split in (1, 4):
                png = encode(pix, w, h, fs, split=split, ancillary=split > 1)
                if aot.decode_png(png, (w, h)) != pix:
                    raise SystemExit(f"selftest: aot decode mismatch {w}x{h} filters={fs}")
                if aot_verify.png_pixels(png, w, h) != pix:
                    raise SystemExit(f"selftest: verifier decode mismatch {w}x{h} filters={fs}")
                n += 1
    # Full-geometry frame with mixed filters (exercises the real dimensions).
    full = image(aot.WIDTH, 64, 99) * (aot.HEIGHT // 64)
    png = encode(full, aot.WIDTH, aot.HEIGHT, [1, 4, 2, 3, 0, 1, 1, 4], split=5)
    if aot.decode_png(png) != full:
        raise SystemExit("selftest: full-size aot decode mismatch")
    n += 1

    w, h = 33, 17
    pix = image(w, h, 7)
    bad = {
        "wrong geometry": lambda: aot.decode_png(encode(pix, w, h, [1]), (w + 1, h)),
        "bit depth 16": lambda: aot.decode_png(encode(pix, w, h, [1], depth=16), (w, h)),
        "colour type 2": lambda: aot.decode_png(encode(pix, w, h, [1], colour=2), (w, h)),
        "interlace": lambda: aot.decode_png(encode(pix, w, h, [1], interlace=1), (w, h)),
        "bad CRC": lambda: aot.decode_png(encode(pix, w, h, [1], corrupt="crc"), (w, h)),
        "bad filter": lambda: aot.decode_png(encode(pix, w, h, [1], corrupt="filter"), (w, h)),
        "IDAT gap": lambda: aot.decode_png(encode(pix, w, h, [1], corrupt="gap"), (w, h)),
        "truncated zlib": lambda: aot.decode_png(encode(pix, w, h, [1], corrupt="truncate_z"), (w, h)),
        "truncated file": lambda: aot.decode_png(encode(pix, w, h, [1])[:-20], (w, h)),
    }
    for label, fn in bad.items():
        expect_fail(fn, f"aot: {label}")
    vbad = {
        "wrong geometry": lambda: aot_verify.png_pixels(encode(pix, w, h, [1]), w + 1, h),
        "bit depth 16": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], depth=16), w, h),
        "colour type 2": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], colour=2), w, h),
        "interlace": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], interlace=1), w, h),
        "bad CRC": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], corrupt="crc"), w, h),
        "bad filter": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], corrupt="filter"), w, h),
        "IDAT gap": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], corrupt="gap"), w, h),
        "truncated zlib": lambda: aot_verify.png_pixels(encode(pix, w, h, [1], corrupt="truncate_z"), w, h),
        "truncated file": lambda: aot_verify.png_pixels(encode(pix, w, h, [1])[:-20], w, h),
    }
    for label, fn in vbad.items():
        expect_fail(fn, f"verify: {label}")
    # Degeneracy policy.
    if aot.degenerate_reason(aot.frame_stats(bytes(1000))) is None:
        raise SystemExit("selftest: constant frame not flagged")
    if aot.degenerate_reason(aot.frame_stats(bytes([255]) * 600 + bytes(range(256)) * 2)) is None:
        raise SystemExit("selftest: saturated frame not flagged")
    if aot.degenerate_reason(aot.frame_stats(image(64, 64, 3))) is not None:
        raise SystemExit("selftest: normal frame flagged")
    print(f"selftest_ok round_trips={n} rejections={len(bad) + len(vbad)}")


if __name__ == "__main__":
    main()
