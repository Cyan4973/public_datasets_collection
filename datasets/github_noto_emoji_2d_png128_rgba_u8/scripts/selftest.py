#!/usr/bin/env python3
"""Self-test both PNG decoders (build and verify) on synthetic PNGs.

Encodes random and structured 128x128 RGBA rasters with every scanline
filter (fixed and mixed per row), split IDAT and ancillary chunks, checks
that both decoders return the exact raster and identical statistics, and
checks out-of-scope and malformed inputs are classified correctly.
"""

from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import noto  # noqa: E402
import noto_verify  # noqa: E402

SIDE = 128


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def ref_paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_rows(px: bytes, w: int, h: int, bpp: int, filters) -> bytes:
    stride = w * bpp
    out = bytearray()
    for y in range(h):
        f = filters[y % len(filters)]
        out.append(f)
        for x in range(stride):
            v = px[y * stride + x]
            a = px[y * stride + x - bpp] if x >= bpp else 0
            b = px[(y - 1) * stride + x] if y else 0
            c = px[(y - 1) * stride + x - bpp] if (y and x >= bpp) else 0
            pred = [0, a, b, (a + b) // 2, ref_paeth(a, b, c)][f]
            out.append((v - pred) & 0xFF)
    return bytes(out)


def encode(px: bytes, filters=(0,), w=SIDE, h=SIDE, depth=8, ctype=6, bpp=4, split=0,
           extra_before=(), extra_after=(), interlace=0) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, interlace)
    data = zlib.compress(filter_rows(px, w, h, bpp, filters), 9)
    idats = [data] if not split else [data[i:i + split] for i in range(0, len(data), split)]
    out = noto.PNG_SIGNATURE + chunk(b"IHDR", ihdr)
    for kind, body in extra_before:
        out += chunk(kind, body)
    for part in idats:
        out += chunk(b"IDAT", part)
    for kind, body in extra_after:
        out += chunk(kind, body)
    return out + chunk(b"IEND", b"")


def emoji_like(rng: random.Random) -> bytes:
    """Flat disc on a transparent background with an anti-aliased rim."""
    px = bytearray(SIDE * SIDE * 4)
    cx, cy, rad = rng.randint(40, 88), rng.randint(40, 88), rng.randint(20, 50)
    col = [rng.randrange(256) for _ in range(3)]
    for y in range(SIDE):
        for x in range(SIDE):
            d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            a = 255 if d < rad - 1 else (0 if d > rad + 1 else int(255 * (rad + 1 - d) / 2))
            i = (y * SIDE + x) * 4
            if a:
                px[i:i + 4] = bytes((col[0], col[1], col[2], a))
    return bytes(px)


def check_pair(png: bytes, raster: bytes, label: str) -> None:
    a = noto.decode_rgba(png)
    b = noto_verify.decode(png)
    if a != raster or b != raster:
        raise SystemExit(f"selftest FAIL: decode mismatch ({label})")
    sa = noto.sample_stats(a)
    sb = noto_verify.stats_of(b)
    if sa != sb:
        raise SystemExit(f"selftest FAIL: stats mismatch ({label}): {sa} vs {sb}")


def expect_raise(fn, exc, png: bytes, label: str) -> None:
    try:
        fn(png)
    except exc:
        return
    except Exception as other:  # noqa: BLE001
        raise SystemExit(f"selftest FAIL: {label}: {fn.__module__} raised {type(other).__name__}: {other}")
    raise SystemExit(f"selftest FAIL: {label}: {fn.__module__} did not raise")


def main() -> int:
    rng = random.Random(20261130)
    cases = 0
    rasters = [bytes(rng.randrange(256) for _ in range(SIDE * SIDE * 4)), emoji_like(rng), emoji_like(rng)]
    filter_sets = [(0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3, 4), (4, 3, 2, 1, 0, 2)]
    for r_i, raster in enumerate(rasters):
        for f_i, filters in enumerate(filter_sets):
            png = encode(raster, filters, split=(0, 997, 4096)[f_i % 3],
                         extra_before=((b"tEXt", b"Software\x00Adobe ImageReady"),) if f_i % 2 else (),
                         extra_after=((b"tEXt", b"Comment\x00x"),) if f_i == 3 else ())
            check_pair(png, raster, f"raster{r_i} filters{filters}")
            cases += 1
    good = encode(rasters[1], (4,))
    if noto.structure_check(good)["colour_type"] != 6 or noto.git_blob_sha1(good) != noto_verify.blob_id(good):
        raise SystemExit("selftest FAIL: structure_check / blob id")
    # git blob id against a known value: `printf 'hello\n' | git hash-object --stdin`
    if noto.git_blob_sha1(b"hello\n") != "ce013625030ba8dba906f756967f9e9ca394464a":
        raise SystemExit("selftest FAIL: git blob SHA-1 definition")

    # Out-of-scope pixel formats: both decoders must classify, not decode.
    small = bytes(rng.randrange(256) for _ in range(64 * 64 * 4))
    rgb = bytes(rng.randrange(256) for _ in range(SIDE * SIDE * 3))
    out_of_scope = {
        "64x64": encode(small, (1,), w=64, h=64),
        "colour type 2": encode(rgb, (1,), ctype=2, bpp=3),
        "interlaced": encode(rasters[0], (0,), interlace=1),
    }
    for label, png in out_of_scope.items():
        expect_raise(noto.decode_rgba, noto.FormatExcluded, png, label)
        expect_raise(noto_verify.decode, noto_verify.OutOfScope, png, label)
        cases += 1

    # Malformed streams: both decoders must refuse.
    bad_crc = bytearray(good)
    bad_crc[40] ^= 0xFF
    raw_bad_filter = zlib.compress(b"".join(b"\x07" + bytes(SIDE * 4) for _ in range(SIDE)))
    bad_filter = noto.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", SIDE, SIDE, 8, 6, 0, 0, 0)) + chunk(b"IDAT", raw_bad_filter) + chunk(b"IEND", b"")
    short = zlib.compress(b"\x00" + bytes(SIDE * 4))
    short_png = noto.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", SIDE, SIDE, 8, 6, 0, 0, 0)) + chunk(b"IDAT", short) + chunk(b"IEND", b"")
    split = encode(rasters[1], (1,), split=1000)
    # Insert an ancillary chunk between the first and second IDAT.
    first_idat_end = 8 + 25 + 12 + 1000
    gap = split[:first_idat_end] + chunk(b"tEXt", b"a\x00b") + split[first_idat_end:]
    malformed = {
        "bad CRC": bytes(bad_crc),
        "truncated": good[:-20],
        "trailing bytes": good + b"\x00",
        "bad filter": bad_filter,
        "short IDAT": short_png,
        "unknown critical": encode(rasters[1], (0,), extra_before=((b"ABCD", b"x"),)),
        "PLTE in RGBA": encode(rasters[1], (0,), extra_before=((b"PLTE", bytes(6)),)),
        "IDAT gap": gap,
        "no signature": good[8:],
    }
    for label, png in malformed.items():
        expect_raise(noto.decode_rgba, noto.PngError, png, label)
        expect_raise(noto_verify.decode, (ValueError, AssertionError), png, label)
        cases += 1

    # Degenerate detection.
    blank = bytes(SIDE * SIDE * 4)
    if noto.degenerate_reason(blank, noto.sample_stats(blank)) is None:
        raise SystemExit("selftest FAIL: blank raster not flagged")
    if noto.degenerate_reason(rasters[1], noto.sample_stats(rasters[1])) is not None:
        raise SystemExit("selftest FAIL: emoji-like raster flagged degenerate")
    print(f"selftest_ok cases={cases}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
