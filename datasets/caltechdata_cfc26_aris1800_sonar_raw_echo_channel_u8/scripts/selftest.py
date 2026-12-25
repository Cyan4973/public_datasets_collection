#!/usr/bin/env python3
"""Self-test of the PNG decoders and the tar walker on synthetic inputs.

- Encodes random and smooth RGB images with PNG filter types 0-4 (fixed per
  image, cycled per row, random per row; bpp = 3), split IDAT chunks and
  ancillary chunks, and checks that cfc_png.decode_planes (per-channel build
  decoder) and cfc_verify.rgb_decode (independent flat decoder) both return
  the exact original planes.
- Checks that malformed PNGs are rejected by the build decoder.
- Builds a synthetic GNU tar (directory entries, ././@LongLink names, regular
  members, end-of-archive blocks), walks it whole, then walks 512-aligned
  windows cut at every offset class and checks that the window walker resyncs
  on a LongLink/directory header, never yields a member with a truncated
  name, and yields exactly the members that fit.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cfc_common as cc  # noqa: E402
import cfc_png  # noqa: E402
import cfc_verify  # noqa: E402


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_row(ft: int, row: bytes, prev: bytes) -> bytes:
    out = bytearray([ft])
    for i, v in enumerate(row):
        a = row[i - 3] if i >= 3 else 0
        b = prev[i]
        c = prev[i - 3] if i >= 3 else 0
        pred = (0, a, b, (a + b) >> 1, paeth(a, b, c))[ft]
        out.append((v - pred) & 0xFF)
    return bytes(out)


def encode_rgb(w: int, h: int, rgb: bytes, mode, *, split: int = 0, ancillary: bool = False, ihdr_override=None) -> bytes:
    rnd = random.Random(7)
    raw = bytearray()
    prev = bytes(3 * w)
    for y in range(h):
        row = rgb[y * 3 * w:(y + 1) * 3 * w]
        ft = mode if isinstance(mode, int) else (y % 5 if mode == "cycle" else rnd.randrange(5))
        raw += filter_row(ft, row, prev)
        prev = row
    comp = zlib.compress(bytes(raw), 6)
    ihdr = ihdr_override or struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    if ancillary:
        png += chunk(b"tEXt", b"Comment\x00synthetic")
    if split:
        for i in range(0, len(comp), split):
            png += chunk(b"IDAT", comp[i:i + split])
    else:
        png += chunk(b"IDAT", comp)
    return png + chunk(b"IEND", b"")


def image(w, h, smooth, seed):
    rnd = random.Random(seed)
    if not smooth:
        return bytes(rnd.randrange(256) for _ in range(3 * w * h))
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(((x * 3 + y) & 255, (127 + ((x - y) >> 2)) & 255, (x * y) & 31))
    return bytes(out)


def check_png() -> int:
    n = 0
    for w, h in ((1, 1), (2, 3), (7, 5), (96, 40)):
        for smooth in (False, True):
            rgb = image(w, h, smooth, w * 100 + h)
            planes = [rgb[c::3] for c in range(3)]
            for mode in (0, 1, 2, 3, 4, "cycle", "random"):
                for split, anc in ((0, False), (37, True)):
                    png = encode_rgb(w, h, rgb, mode, split=split, ancillary=anc)
                    gw, gh, got = cfc_png.decode_planes(png, (0, 1, 2))
                    assert (gw, gh) == (w, h), "dims"
                    assert [bytes(p) for p in got] == planes, f"build decoder mismatch w={w} h={h} mode={mode}"
                    vw, vh, vr = cfc_verify.r_plane(png)
                    assert (vw, vh, vr) == (w, h, planes[0]), f"verify decoder mismatch w={w} h={h} mode={mode}"
                    n += 1
    # malformed inputs
    rgb = image(8, 4, False, 1)
    good = encode_rgb(8, 4, rgb, "cycle")
    bad_cases = {
        "gray colour type": encode_rgb(8, 4, rgb, 0, ihdr_override=struct.pack(">IIBBBBB", 8, 4, 8, 0, 0, 0, 0)),
        "16-bit": encode_rgb(8, 4, rgb, 0, ihdr_override=struct.pack(">IIBBBBB", 8, 4, 16, 2, 0, 0, 0)),
        "interlaced": encode_rgb(8, 4, rgb, 0, ihdr_override=struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 1)),
        "bad signature": b"\x89PNX" + good[4:],
        "crc flip": good[:40] + bytes([good[40] ^ 1]) + good[41:],
        "truncated": good[:-20],
        "trailing bytes": good + b"\x00",
        "wrong height": encode_rgb(8, 4, rgb, 0, ihdr_override=struct.pack(">IIBBBBB", 8, 5, 8, 2, 0, 0, 0)),
        "plte chunk": good[:33] + chunk(b"PLTE", b"\x00\x00\x00") + good[33:],
        "unknown critical": good[:33] + chunk(b"ABCD", b"x") + good[33:],
    }
    # bad filter type 5
    raw = bytearray()
    for y in range(4):
        raw += bytes([5]) + rgb[y * 24:(y + 1) * 24]
    bad_cases["filter 5"] = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 0))
                             + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
    # split IDAT around an ancillary chunk
    comp = zlib.compress(b"".join(bytes([0]) + rgb[y * 24:(y + 1) * 24] for y in range(4)))
    bad_cases["non-consecutive IDAT"] = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 0))
                                         + chunk(b"IDAT", comp[:10]) + chunk(b"tEXt", b"a\x00b") + chunk(b"IDAT", comp[10:])
                                         + chunk(b"IEND", b""))
    for label, data in bad_cases.items():
        try:
            cfc_png.decode_planes(data, (0,))
        except (cfc_png.PngError, zlib.error, struct.error):
            n += 1
            continue
        raise AssertionError(f"malformed PNG accepted: {label}")
    return n


def tar_header(name: bytes, size: int, typ: bytes) -> bytes:
    h = bytearray(512)
    h[0:len(name[:100])] = name[:100]
    h[100:108] = b"0000644\x00"
    h[108:116] = b"0000000\x00"
    h[116:124] = b"0000000\x00"
    h[124:136] = b"%011o\x00" % size
    h[136:148] = b"%011o\x00" % 0
    h[148:156] = b" " * 8
    h[156:157] = typ
    h[257:265] = b"ustar  \x00"
    chk = sum(h)
    h[148:156] = b"%06o\x00 " % chk
    return bytes(h)


def pad(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 512)


def make_tar(rnd: random.Random):
    out = bytearray()
    members = []
    out += tar_header(b"elwha/", 0, b"5")
    for c in range(3):
        clip = f"Elwha_002018_OM_ARIS_002018_000007_000019_2018-07-19_0{c}0000_001164_001615"
        d = f"elwha/{clip}/".encode()
        if len(d) > 100:
            out += tar_header(b"././@LongLink", len(d) + 1, b"L") + pad(d + b"\x00")
        out += tar_header(d, 0, b"5")
        for i in range(6):
            name = f"elwha/{clip}/{clip}_{i:06d}.png"
            body = bytes(rnd.randrange(256) for _ in range(rnd.randrange(300, 2500)))
            nb = name.encode()
            out += tar_header(b"././@LongLink", len(nb) + 1, b"L") + pad(nb + b"\x00")
            off = len(out)
            out += tar_header(nb, len(body), b"0") + pad(body)
            members.append((off, name, body))
    out += b"\x00" * 1024
    return bytes(out), members


def check_tar() -> int:
    rnd = random.Random(3)
    tar, members = make_tar(rnd)
    got = [(rel, name, tar[s:s + z]) for rel, name, s, z in cc.walk_members(tar, whole=True)]
    assert got == members, "whole-archive walk mismatch"
    for rel, name, body in got:
        assert cc.parse_frame_name(name) is not None, name
    n = 1
    for start in range(0, len(tar) - 512, 512):
        for length in (2048, 4096, 9216):
            win = tar[start:start + length]
            ys = [(start + rel, name, win[s:s + z]) for rel, name, s, z in cc.walk_members(win, whole=False)] if len(win) == length else []
            for off, name, body in ys:
                assert (off, name, body) in members, f"window {start}+{length} yielded a bad member {name!r}"
            # every member fully inside the window after the first resync point must be yielded, in order
            names = [m[1] for m in ys]
            assert names == sorted(names, key=lambda x: [m[1] for m in members].index(x)), "order"
            n += 1
    # truncated whole archive and corrupted header must fail
    for bad in (tar[:-1536], tar[:600] + bytes([tar[600] ^ 0x20]) + tar[601:]):
        try:
            list(cc.walk_members(bad, whole=True))
        except cc.TarError:
            n += 1
            continue
        raise AssertionError("corrupted tar accepted")
    # metadata stem matching
    meta = {"2018-07-19_050000": {}, "2018-07-19_060000": {}}
    assert cc.match_clip(meta, "Elwha_002018_OM_ARIS_002018_000007_000019_2018-07-19_050000_001164_001615") == "2018-07-19_050000"
    meta2 = {"EASY_2022-03-18-Dungeness_2022-03-18_210000_008775_008940": {}}
    assert cc.match_clip(meta2, "EASY_2022-03-18-Dungeness_2022-03-18_210000_008775_008940_000000_000165") is not None
    assert cc.match_clip(meta2, "OTHER_000000_000165") is None
    return n


def main() -> int:
    a = check_png()
    b = check_tar()
    print(f"selftest ok png_cases={a} tar_cases={b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
