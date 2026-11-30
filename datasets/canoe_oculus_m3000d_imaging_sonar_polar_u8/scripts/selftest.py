#!/usr/bin/env python3
"""Synthetic self-test for both PNG decoders (build: canoe_png, verify: canoe_verify).

A reference encoder here applies each scanline filter (0-4, fixed per image
and mixed per row, including random per-row choice) to random and structured
8-bit grayscale images, splits the zlib stream across several IDAT chunks and
adds ancillary chunks. Both decoders must reproduce the pixels exactly,
including a full 512x380 sonar-shaped frame whose rows 0-1 carry a synthetic
int16 bearing table that both sides must split off identically. Both must
reject RGB, palette, tRNS, 16-bit, interlaced, bad-CRC, bad-filter,
trailing-data, truncated and non-consecutive-IDAT inputs. In memory only.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_png as build_side  # noqa: E402
import canoe_verify as verify_side  # noqa: E402


def chunk(kind: bytes, body: bytes, corrupt: bool = False) -> bytes:
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    if corrupt:
        crc ^= 1
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_rows(pixels: bytes, w: int, h: int, filters: list[int]) -> bytes:
    out = bytearray()
    prev = [0] * w
    for y in range(h):
        row = pixels[y * w:(y + 1) * w]
        f = filters[y]
        out.append(f)
        for x in range(w):
            a = row[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            pred = (0, a, b, (a + b) >> 1, paeth(a, b, c))[f]
            out.append((row[x] - pred) & 255)
        prev = list(row)
    return bytes(out)


def encode(pixels: bytes, w: int, h: int, filters: list[int], *, colour: int = 0, depth: int = 8,
           interlace: int = 0, parts: int = 3, ancillary: bool = True, split_with: bytes | None = None,
           corrupt_crc: bool = False, trailing: bytes = b"", raw: bytes | None = None,
           extra_critical: bytes | None = None) -> bytes:
    stream = zlib.compress(raw if raw is not None else filter_rows(pixels, w, h, filters), 9)
    step = max(1, len(stream) // parts + 1)
    pieces = [stream[i:i + step] for i in range(0, len(stream), step)]
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, colour, 0, 0, interlace))
    if ancillary:
        out += chunk(b"tEXt", b"Comment\x00synthetic") + chunk(b"pHYs", b"\x00" * 9)
    if extra_critical:
        out += chunk(extra_critical, b"\x00\x00\x00")
    for i, piece in enumerate(pieces):
        out += chunk(b"IDAT", piece, corrupt=corrupt_crc and i == 0)
        if split_with is not None and i == 0 and len(pieces) > 1:
            out += chunk(split_with, b"x")
    if ancillary:
        out += chunk(b"tIME", b"\x07\xe9\x08\x14\x10\x07\x00")
    return out + chunk(b"IEND", b"") + trailing


def rejects(fn, data: bytes) -> bool:
    try:
        fn(data)
    except (build_side.PngError, SystemExit, zlib.error, struct.error, ValueError):
        return True
    return False


def main() -> int:
    rng = random.Random(20261129)
    n_ok = 0
    shapes = [(1, 1), (7, 5), (33, 17), (64, 9), (5, 40)]
    for (w, h) in shapes:
        images = [
            bytes(rng.randrange(256) for _ in range(w * h)),
            bytes(((x * 7 + y * 13) ^ (x * y)) & 255 for y in range(h) for x in range(w)),
            bytes(rng.choice((0, 47, 59, 254, 255)) for _ in range(w * h)),
        ]
        for img in images:
            filter_sets = [[f] * h for f in range(5)]
            filter_sets.append([y % 5 for y in range(h)])
            filter_sets.append([rng.randrange(5) for _ in range(h)])
            for fs in filter_sets:
                for parts in (1, 3):
                    data = encode(img, w, h, fs, parts=parts)
                    bw, bh, bpx = build_side.decode_gray8(data)
                    vw, vh, vpx = verify_side.read_png_gray8(data)
                    if (bw, bh, bytes(bpx)) != (w, h, img) or (vw, vh, vpx) != (w, h, img):
                        print(f"FAIL round trip {w}x{h} filters={fs[:6]} parts={parts}")
                        return 1
                    n_ok += 1

    # Full sonar-shaped frame: bearing table in rows 0-1 (low byte, high byte).
    w, h = 512, 380
    bearings = sorted(rng.sample(range(-6500, 6501), 512))
    bearings[0], bearings[-1] = -6500, 6500
    raw16 = struct.pack("<512h", *bearings)
    row0 = bytes(raw16[0::2])
    row1 = bytes(raw16[1::2])
    body = bytes(rng.choice((0, 47, 59, 67, 73, 120, 200, 254)) for _ in range(378 * 512))
    img = row0 + row1 + body
    for fs in ([1] * h, [y % 5 for y in range(h)], [rng.randrange(5) for _ in range(h)]):
        data = encode(img, w, h, fs, parts=7)
        bw, bh, bpx = build_side.decode_gray8(data, 512, 380)
        b_bear, b_payload = build_side.split_frame(bpx)
        vw, vh, vpx = verify_side.read_png_gray8(data)
        v_bear = list(struct.unpack("<512h", bytes(b for pair in zip(vpx[0:512], vpx[512:1024]) for b in pair)))
        if b_bear != bearings or v_bear != bearings or b_payload != body or vpx[1024:] != body:
            print("FAIL sonar frame split")
            return 1
        n_ok += 1

    # Rejections.
    w, h = 9, 4
    img = bytes(rng.randrange(256) for _ in range(w * h))
    fs = [0, 1, 2, 4]
    good = encode(img, w, h, fs)
    bad_raw = bytearray(filter_rows(img, w, h, fs))
    bad_raw[(w + 1) * 2] = 5
    cases = {
        "rgb": encode(img, 3, 4, fs, colour=2, raw=filter_rows(img[:36], 9, 4, fs)),
        "palette": encode(img, w, h, fs, colour=3),
        "grey16": encode(img, w, h, fs, depth=16),
        "interlaced": encode(img, w, h, fs, interlace=1),
        "bad_crc": encode(img, w, h, fs, corrupt_crc=True),
        "bad_filter": encode(img, w, h, fs, raw=bytes(bad_raw)),
        "trailing": encode(img, w, h, fs, trailing=b"junk"),
        "split_idat": encode(img, w, h, fs, split_with=b"tEXt"),
        "trns": encode(img, w, h, fs, extra_critical=b"tRNS"),
        "plte": encode(img, w, h, fs, extra_critical=b"PLTE"),
        "unknown_critical": encode(img, w, h, fs, extra_critical=b"ABCD"),
        "short_raw": encode(img, w, h, fs, raw=filter_rows(img, w, h, fs)[:-1]),
        "truncated": good[:-20],
        "not_png": b"<?xml version='1.0'?><Error>AccessDenied</Error>",
    }
    for name, data in cases.items():
        if name == "split_idat" and data.count(b"IDAT") < 2:
            print("FAIL split_idat case did not split")
            return 1
        b_rej = rejects(build_side.decode_gray8, data)
        v_rej = rejects(verify_side.read_png_gray8, data)
        if not (b_rej and v_rej):
            print(f"FAIL rejection {name}: build={b_rej} verify={v_rej}")
            return 1
    # IHDR-only check used by download.sh.
    if build_side.read_ihdr(good)[:4] != (9, 4, 8, 0) or not rejects(build_side.read_ihdr, cases["not_png"]):
        print("FAIL read_ihdr")
        return 1
    print(f"selftest ok round_trips={n_ok} rejections={len(cases)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
