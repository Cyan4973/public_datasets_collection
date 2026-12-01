#!/usr/bin/env python3
"""Synthetic self-test of both PNG decoders (build decoder A, verify decoder B)
and of the verifier's independent zip reader.

Encodes random 512 x 512 gray images as 8-bit RGB PNGs (R = G = B) with an
independent forward filter (each of the five filter types fixed, and mixed per
row), split IDAT streams and the ancillary chunks the source uses (sRGB, gAMA,
pHYs), and checks that both decoders return the original raster. Then checks
that malformed or out-of-policy PNGs are rejected by both decoders, and that
the verifier's central-directory reader and raw inflate round-trip a small
synthetic zip with stored, deflated, directory and __MACOSX entries.
"""
from __future__ import annotations

import random
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oct_common as pins  # noqa: E402
import oct_verify  # noqa: E402
from oct_png import PngError, decode_oct_png  # noqa: E402

W = pins.WIDTH
H = pins.HEIGHT


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def forward_filter(rgb: bytes, modes: list[int], bpp: int = 3, width: int = W) -> bytes:
    stride = width * bpp
    out = bytearray()
    prev = bytes(stride)
    for y, mode in enumerate(modes):
        row = rgb[y * stride:(y + 1) * stride]
        out.append(mode)
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            pred = (0, a, b, (a + b) // 2, paeth(a, b, c))[mode]
            out.append((row[i] - pred) & 255)
        prev = row
    return bytes(out)


def make_png(rgb: bytes, modes: list[int], idat_split: int = 4, ihdr=(W, H, 8, 2, 0, 0, 0),
             raw_override: bytes | None = None, extra_mid: bytes | None = None, extra_pre: bytes = b"",
             tail: bytes = b"", stream_cut: int = 0) -> bytes:
    raw = raw_override if raw_override is not None else forward_filter(rgb, modes)
    stream = zlib.compress(raw, 6)
    if stream_cut:
        stream = stream[:-stream_cut]
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", *ihdr))
    out += chunk(b"sRGB", b"\x00") + chunk(b"gAMA", struct.pack(">I", 45455))
    out += chunk(b"pHYs", struct.pack(">IIB", 3779, 3779, 1)) + extra_pre
    size = max(1, -(-len(stream) // idat_split))
    pieces = [stream[i:i + size] for i in range(0, len(stream), size)]
    for k, piece in enumerate(pieces):
        out += chunk(b"IDAT", piece)
        if extra_mid is not None and k == 0 and len(pieces) > 1:
            out += extra_mid
    return out + chunk(b"IEND", b"") + tail


def gray_image(rng: random.Random) -> bytes:
    # Speckle-like content: zero band on top, noisy attenuating layer, wraparound extremes.
    gray = bytearray()
    for y in range(H):
        for x in range(W):
            if y < 20:
                gray.append(0)
            else:
                v = int(rng.expovariate(1.0) * max(5, 200 - y // 3))
                gray.append(0 if v < 15 else min(255, v))
    gray[W * 30] = 255
    gray[W * 30 + 1] = 0
    return bytes(gray)


def to_rgb(gray: bytes) -> bytes:
    out = bytearray(3 * len(gray))
    out[0::3] = gray
    out[1::3] = gray
    out[2::3] = gray
    return bytes(out)


def expect_reject(label: str, png: bytes) -> None:
    try:
        decode_oct_png(png)
    except PngError:
        pass
    else:
        raise SystemExit(f"selftest FAIL: decoder A accepted {label}")
    try:
        oct_verify.decode_b(png)
    except oct_verify.DecodeError:
        pass
    else:
        raise SystemExit(f"selftest FAIL: decoder B accepted {label}")


def main() -> None:
    rng = random.Random(20261201)
    gray = gray_image(rng)
    rgb = to_rgb(gray)
    cases = {f"filter{m}": [m] * H for m in range(5)}
    cases["mixed"] = [rng.randrange(5) for _ in range(H)]
    cases["cycle"] = [y % 5 for y in range(H)]
    for label, modes in cases.items():
        png = make_png(rgb, modes, idat_split=1 + len(label) % 4)
        a, info = decode_oct_png(png)
        b = oct_verify.decode_b(png)
        if a != gray or b != gray:
            raise SystemExit(f"selftest FAIL: round trip {label} (A ok={a == gray}, B ok={b == gray})")
        if sum(info["filter_rows"]) != H:
            raise SystemExit("selftest FAIL: filter row count")
    base = make_png(rgb, [0] * H)

    bad_rgb = bytearray(rgb)
    bad_rgb[3 * (W * 100 + 7) + 1] ^= 1  # one G value differs
    expect_reject("non-gray RGB", make_png(bytes(bad_rgb), cases["mixed"]))
    expect_reject("colour type 0", make_png(rgb, [0] * H, ihdr=(W, H, 8, 0, 0, 0, 0)))
    expect_reject("colour type 6", make_png(rgb, [0] * H, ihdr=(W, H, 8, 6, 0, 0, 0)))
    expect_reject("bit depth 16", make_png(rgb, [0] * H, ihdr=(W, H, 16, 2, 0, 0, 0)))
    expect_reject("interlaced", make_png(rgb, [0] * H, ihdr=(W, H, 8, 2, 0, 0, 1)))
    expect_reject("width 511", make_png(rgb, [0] * H, ihdr=(W - 1, H, 8, 2, 0, 0, 0)))
    raw5 = bytearray(forward_filter(rgb, [0] * H))
    raw5[(3 * W + 1) * 9] = 5
    expect_reject("filter type 5", make_png(rgb, [0] * H, raw_override=bytes(raw5)))
    expect_reject("short raw", make_png(rgb, [0] * H, raw_override=bytes(raw5[:-1])))
    expect_reject("truncated zlib", make_png(rgb, [0] * H, stream_cut=6))
    expect_reject("bytes after IEND", base + b"\x00")
    expect_reject("PLTE chunk", make_png(rgb, [0] * H, extra_pre=chunk(b"PLTE", bytes(9))))
    expect_reject("non-consecutive IDAT", make_png(rgb, [0] * H, extra_mid=chunk(b"tEXt", b"k\x00v")))
    corrupt = bytearray(base)
    corrupt[60] ^= 0xFF
    expect_reject("bad CRC", bytes(corrupt))
    expect_reject("truncated file", base[:-20])
    expect_reject("no signature", b"\x89PNX" + base[4:])

    # Zip reader round trip (stored + deflated members, ignored entries).
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "t.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("FabricOCTData/", b"")
            zf.writestr("FabricOCTData/.DS_Store", b"x" * 100, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("__MACOSX/FabricOCTData/._.DS_Store", b"y" * 10, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("FabricOCTData/Wool/Wool1/OCTImage 000001_07172020.png", base, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("FabricOCTData/Wool/Wool1/OCTImage 000002_07172020.png", base, compress_type=zipfile.ZIP_STORED)
        entries = oct_verify.read_zip_members(zpath, expected_entries=5)
        kept = sorted(n for n in entries if not pins.is_ignored_entry(n))
        if len(kept) != 2:
            raise SystemExit(f"selftest FAIL: ignored-entry filter kept {kept}")
        with zpath.open("rb") as handle:
            for name in kept:
                if oct_verify.decode_b(oct_verify.read_member(handle, entries[name])) != gray:
                    raise SystemExit(f"selftest FAIL: zip round trip {name}")
    print(f"selftest_ok round_trips={len(cases)} rejections=15 zip_round_trip=2")


if __name__ == "__main__":
    main()
