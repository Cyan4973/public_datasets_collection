#!/usr/bin/env python3
"""Synthetic self-test of both PNG decoders (build decoder A, verify decoder B).

Encodes random grayscale and grayscale-as-RGBA images with an independent
forward filter (each of the five filter types fixed, and mixed per row), split
IDAT streams and ancillary chunks, then checks that both decoders return the
original raster. Also checks that malformed or out-of-policy PNGs are rejected
by both decoders.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pvel_verify  # noqa: E402
from pvel_png import PngError, decode_el_png  # noqa: E402


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def forward_filter(pixels: bytes, width: int, height: int, bpp: int, modes: list[int]) -> bytes:
    stride = width * bpp
    out = bytearray()
    prev = bytes(stride)
    for y in range(height):
        row = pixels[y * stride:(y + 1) * stride]
        mode = modes[y]
        out.append(mode)
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            pred = [0, a, b, (a + b) // 2, paeth(a, b, c)][mode]
            out.append((row[i] - pred) & 255)
        prev = row
    return bytes(out)


def make_png(pixels: bytes, width: int, height: int, color_type: int = 0, modes: list[int] | None = None,
             idat_split: int = 1, ancillary: bool = True, ihdr_override: tuple | None = None,
             extra_before_idat: list[bytes] | None = None, extra_after_iend: bytes = b"",
             interleave_chunk: bytes | None = None, raw_override: bytes | None = None) -> bytes:
    bpp = 1 if color_type == 0 else 4
    modes = modes or [0] * height
    raw = raw_override if raw_override is not None else forward_filter(pixels, width, height, bpp, modes)
    stream = zlib.compress(raw, 6)
    fields = ihdr_override or (width, height, 8, color_type, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", *fields))
    if ancillary:
        out += chunk(b"gAMA", struct.pack(">I", 45455)) + chunk(b"pHYs", struct.pack(">IIB", 19685, 19685, 1))
        out += chunk(b"tIME", struct.pack(">HBBBBB", 2026, 2, 3, 14, 34, 25))
    for extra in extra_before_idat or []:
        out += extra
    size = max(1, -(-len(stream) // idat_split))
    pieces = [stream[i:i + size] for i in range(0, len(stream), size)]
    for k, piece in enumerate(pieces):
        out += chunk(b"IDAT", piece)
        if interleave_chunk is not None and k == 0 and len(pieces) > 1:
            out += interleave_chunk
    out += chunk(b"IEND", b"") + extra_after_iend
    return out


def gray_to_rgba(gray: bytes, alpha: int = 255) -> bytes:
    out = bytearray()
    for v in gray:
        out += bytes((v, v, v, alpha))
    return bytes(out)


def both_decode(png: bytes, w: int, h: int, ct: int) -> tuple[bytes, bytes]:
    a, info = decode_el_png(png, w, h, ct)
    bw, bh, bct, b = pvel_verify.decode_b(png)
    assert (bw, bh, bct) == (w, h, ct) == (info["width"], info["height"], info["color_type"])
    return a, b


def expect_reject(png: bytes, label: str, dims: tuple | None = None) -> None:
    w, h, ct = dims or (None, None, None)
    try:
        decode_el_png(png, w, h, ct)
    except PngError:
        pass
    else:
        raise SystemExit(f"selftest FAIL: decoder A accepted {label}")
    if dims is None:
        try:
            pvel_verify.decode_b(png)
        except SystemExit:
            pass
        else:
            raise SystemExit(f"selftest FAIL: decoder B accepted {label}")


def main() -> None:
    rng = random.Random(20261130)
    cases = 0
    for (w, h) in [(1, 1), (2, 3), (7, 5), (33, 17), (64, 40)]:
        for ct in (0, 6):
            # Smooth-ish image with noise and dark background, like EL frames.
            gray = bytes(
                min(255, max(0, (x * 3 + y * 5) % 200 + rng.randint(-3, 3) if (x + y) % 11 else 1))
                for y in range(h) for x in range(w)
            )
            pixels = gray if ct == 0 else gray_to_rgba(gray)
            mode_sets = [[m] * h for m in range(5)] + [[rng.randrange(5) for _ in range(h)]]
            for modes in mode_sets:
                for split in (1, 3):
                    png = make_png(pixels, w, h, ct, modes, idat_split=split, ancillary=(split == 1))
                    a, b = both_decode(png, w, h, ct)
                    if a != gray or b != gray:
                        raise SystemExit(f"selftest FAIL: round trip {w}x{h} ct={ct} modes={modes[:4]} split={split}")
                    cases += 1
    # Full-width rows with extreme values exercise the mod-256 wraparound.
    w, h = 300, 6
    gray = bytes(rng.choice((0, 1, 254, 255, rng.randrange(256))) for _ in range(w * h))
    for ct in (0, 6):
        pixels = gray if ct == 0 else gray_to_rgba(gray)
        png = make_png(pixels, w, h, ct, [4, 3, 1, 2, 0, 4])
        a, b = both_decode(png, w, h, ct)
        if a != gray or b != gray:
            raise SystemExit("selftest FAIL: wraparound case")
        cases += 1

    # Rejections.
    w, h = 9, 4
    gray = bytes(rng.randrange(256) for _ in range(w * h))
    good = make_png(gray, w, h, 0, [1, 2, 3, 4])
    bad_crc = bytearray(good)
    bad_crc[40] ^= 0x01
    rejections = {
        "bad CRC": bytes(bad_crc),
        "bad signature": b"\x88" + good[1:],
        "truncated": good[:-20],
        "bit depth 16": make_png(gray, w, h, 0, ihdr_override=(w, h, 16, 0, 0, 0, 0)),
        "colour type 2": make_png(gray, w, h, 0, ihdr_override=(w, h, 8, 2, 0, 0, 0)),
        "interlaced": make_png(gray, w, h, 0, ihdr_override=(w, h, 8, 0, 0, 0, 1)),
        "PLTE": make_png(gray, w, h, 0, extra_before_idat=[chunk(b"PLTE", bytes(6))]),
        "tRNS": make_png(gray, w, h, 0, extra_before_idat=[chunk(b"tRNS", b"\x00\x01")]),
        "unknown critical": make_png(gray, w, h, 0, extra_before_idat=[chunk(b"ABCD", b"x")]),
        "data after IEND": make_png(gray, w, h, 0, extra_after_iend=b"junk"),
        "non-consecutive IDAT": make_png(gray, w, h, 0, idat_split=3, interleave_chunk=chunk(b"tEXt", b"a\x00b")),
        "invalid filter byte": make_png(gray, w, h, 0, raw_override=bytes([5] + [0] * w) + bytes(([0] + [0] * w) * (h - 1))),
        "short raw stream": make_png(gray, w, h, 0, raw_override=bytes((w + 1) * h - 1)),
        "RGBA not gray": make_png(bytes(rng.randrange(256) for _ in range(w * h * 4)), w, h, 6),
        "RGBA alpha < 255": make_png(gray_to_rgba(gray, alpha=254), w, h, 6),
    }
    for label, png in rejections.items():
        expect_reject(png, label)
        cases += 1
    expect_reject(good, "dimension mismatch vs pin", (w + 1, h, 0))
    expect_reject(good, "colour type mismatch vs pin", (w, h, 6))
    cases += 2
    print(f"selftest ok: {cases} cases (round trips through both decoders + rejections)")


if __name__ == "__main__":
    main()
