#!/usr/bin/env python3
"""Self-test of both PNG decoders and the manual zip walker on synthetic data.

- encodes random 8-bit grayscale images with every filter type (0-4, fixed
  and mixed per row), split IDAT, ancillary chunks, and one full 512x624
  image, and requires both decoders to return the exact pixels;
- requires both decoders to reject malformed or out-of-contract PNGs;
- round-trips stored and deflated members of a synthetic zip through the
  verify-side manual zip walker.
"""

import io
import os
import random
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crack_build as B  # noqa: E402
import crack_pins as P  # noqa: E402
import crack_verify as V  # noqa: E402


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def filter_rows(pix, w, h, ftypes):
    out = bytearray()
    for y in range(h):
        ft = ftypes[y]
        row = pix[y * w:(y + 1) * w]
        prev = pix[(y - 1) * w:y * w] if y else bytes(w)
        out.append(ft)
        for x in range(w):
            a = row[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            pred = (0, a, b, (a + b) >> 1, paeth(a, b, c))[ft]
            out.append((row[x] - pred) & 255)
    return bytes(out)


def make_png(pix, w, h, ftypes, split_idat=1, ancillary=False, ihdr=None, extra_critical=None,
             corrupt_crc=False, trailing=b"", raw_override=None):
    raw = raw_override if raw_override is not None else filter_rows(pix, w, h, ftypes)
    z = zlib.compress(raw, 6)
    hdr = ihdr if ihdr is not None else struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    s = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", hdr)
    if ancillary:
        s += chunk(b"tEXt", b"Comment\x00synthetic")
    if extra_critical:
        s += chunk(extra_critical, b"\x00\x00\x00")
    step = max(1, len(z) // split_idat + 1)
    for i in range(0, len(z), step):
        s += chunk(b"IDAT", z[i:i + step])
    if ancillary:
        s += chunk(b"tIME", b"\x07\xea\x0b\x1e\x00\x00\x00")
    s += chunk(b"IEND", b"")
    if corrupt_crc:
        s = bytearray(s)
        s[40] ^= 0xFF
        s = bytes(s)
    return s + trailing


def both(png, w, h):
    a = B.decode_png(png, w, h)
    b = V.png_pixels(png, w, h)
    return a, b


def main():
    rng = random.Random(20261130)
    n_ok = 0
    shapes = [(1, 1), (2, 3), (7, 5), (33, 17), (64, 40)]
    for w, h in shapes:
        for mode in ("smooth", "noise"):
            if mode == "noise":
                pix = bytes(rng.randrange(256) for _ in range(w * h))
            else:
                pix = bytes((x * 3 + y * 5 + rng.randrange(4)) & 255 for y in range(h) for x in range(w))
            plans = [[f] * h for f in range(5)] + [[rng.randrange(5) for _ in range(h)] for _ in range(3)]
            for ft in plans:
                for split, anc in ((1, False), (3, True)):
                    png = make_png(pix, w, h, ft, split_idat=split, ancillary=anc)
                    a, b = both(png, w, h)
                    if a != pix or b != pix:
                        raise SystemExit(f"selftest FAIL: decode mismatch w={w} h={h} ft={ft[:4]}")
                    n_ok += 1
    # One full-size image with mixed filters (the real geometry).
    w, h = P.WIDTH, P.HEIGHT
    pix = bytes((120 + ((x * 7 + y * 13) % 41) - 20 + rng.randrange(9)) & 255 for y in range(h) for x in range(w))
    ft = [y % 5 for y in range(h)]
    a, b = both(make_png(pix, w, h, ft, split_idat=7), w, h)
    if a != pix or b != pix:
        raise SystemExit("selftest FAIL: full-size decode mismatch")
    n_ok += 1

    # Rejections.
    w, h = 9, 4
    pix = bytes(rng.randrange(256) for _ in range(w * h))
    ft = [1] * h
    good_raw = filter_rows(pix, w, h, ft)
    bad = {
        "bit_depth_16": make_png(pix, w, h, ft, ihdr=struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0)),
        "color_rgb": make_png(pix, w, h, ft, ihdr=struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)),
        "interlaced": make_png(pix, w, h, ft, ihdr=struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 1)),
        "wrong_width": make_png(pix, w, h, ft, ihdr=struct.pack(">IIBBBBB", w + 1, h, 8, 0, 0, 0, 0)),
        "wrong_height": make_png(pix, w, h, ft, ihdr=struct.pack(">IIBBBBB", w, h + 1, 8, 0, 0, 0, 0)),
        "plte_chunk": make_png(pix, w, h, ft, extra_critical=b"PLTE"),
        "unknown_critical": make_png(pix, w, h, ft, extra_critical=b"ABCD"),
        "bad_crc": make_png(pix, w, h, ft, corrupt_crc=True),
        "trailing_bytes": make_png(pix, w, h, ft, trailing=b"junk"),
        "filter_5": make_png(pix, w, h, ft, raw_override=b"\x05" + good_raw[1:]),
        "short_stream": make_png(pix, w, h, ft, raw_override=good_raw[:-1]),
        "long_stream": make_png(pix, w, h, ft, raw_override=good_raw + b"\x00"),
        "bad_signature": b"\x89PNX" + make_png(pix, w, h, ft)[4:],
        "no_iend": make_png(pix, w, h, ft)[:-12],
    }
    split_idat = make_png(pix, w, h, ft, split_idat=2)
    # Insert an ancillary chunk between the two IDATs -> non-consecutive IDAT.
    first_idat = split_idat.index(b"IDAT") - 4
    n1 = struct.unpack(">I", split_idat[first_idat:first_idat + 4])[0]
    cut = first_idat + 12 + n1
    bad["split_idat"] = split_idat[:cut] + chunk(b"tEXt", b"a\x00b") + split_idat[cut:]
    for label, png in bad.items():
        for which, fn in (("build", B.decode_png), ("verify", V.png_pixels)):
            try:
                fn(png, w, h)
            except (B.PngError, ValueError):
                continue
            raise SystemExit(f"selftest FAIL: {which} decoder accepted malformed PNG '{label}'")

    # Manual zip walker on a synthetic archive.
    payloads = {"3DCrack_v1/Test/img/sample_000001.png": make_png(pix, w, h, ft),
                "3DCrack_v1/Test/CVM/sample_000001.geojson": b'{"type":"FeatureCollection"}',
                "3DCrack_v1/vis_cvm.py": b"print(1)\n" * 50}
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as zf:
        for i, (name, data) in enumerate(payloads.items()):
            zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED if i % 2 == 0 else zipfile.ZIP_STORED)
    buf = bio.getvalue()
    saved = P.ZIP_ENTRIES
    P.ZIP_ENTRIES = len(payloads)
    try:
        entries = V.central_directory(buf)
    finally:
        P.ZIP_ENTRIES = saved
    got = {e[0]: V.member_bytes(buf, e) for e in entries}
    if got != payloads:
        raise SystemExit("selftest FAIL: manual zip walker mismatch")
    if V.png_pixels(got["3DCrack_v1/Test/img/sample_000001.png"], w, h) != pix:
        raise SystemExit("selftest FAIL: zip+png round trip")
    corrupt = bytearray(buf)
    e0 = entries[0]
    data_start = e0[5] + 30 + len(e0[0])
    corrupt[data_start + 5] ^= 0x55
    try:
        V.member_bytes(bytes(corrupt), e0)
    except (SystemExit, zlib.error):
        pass
    else:
        raise SystemExit("selftest FAIL: corrupted zip member accepted")

    # Stats tie-break agreement.
    tie = bytes([5, 5, 3, 3, 9])
    if B.stats(tie)["mode_value"] != V.describe(tie)["mode_value"] or B.stats(tie) != V.describe(tie):
        raise SystemExit("selftest FAIL: stats disagree")

    print(f"selftest_ok roundtrips={n_ok} rejections={len(bad)}x2 zip_members={len(payloads)}")


if __name__ == "__main__":
    main()
