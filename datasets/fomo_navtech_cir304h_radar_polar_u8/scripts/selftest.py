#!/usr/bin/env python3
"""Self-test both PNG decoders on synthetic 8-bit grayscale PNGs.

Covers filter types 0-4 (fixed per image and mixed per row), IDAT split into
many chunks, ancillary chunks, a full-size 6859 x 400 synthetic scan with
Oxford metadata columns (checks split_scan), and malformed-input rejection.
"""
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fomo_png  # noqa: E402
import fomo_verify_decode  # noqa: E402


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_row(ftype, row, prev):
    out = bytearray([ftype])
    for i, v in enumerate(row):
        a = row[i - 1] if i else 0
        b = prev[i]
        c = prev[i - 1] if i else 0
        pred = (0, a, b, (a + b) >> 1, paeth(a, b, c))[ftype]
        out.append((v - pred) & 0xFF)
    return out


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def make_png(rows, filters, n_idat=1, ancillary=False, bad_crc=False, interlace=0, ctype=0):
    h = len(rows)
    w = len(rows[0])
    raw = bytearray()
    prev = bytes(w)
    for r, row in enumerate(rows):
        raw += filter_row(filters[r % len(filters)], row, prev)
        prev = row
    z = zlib.compress(bytes(raw), 6)
    out = bytearray(fomo_png.PNG_SIG)
    out += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, interlace))
    if ancillary:
        out += chunk(b"tEXt", b"Comment\x00synthetic")
    step = max(1, -(-len(z) // n_idat))
    for k in range(0, len(z), step):
        out += chunk(b"IDAT", z[k:k + step])
    out += chunk(b"IEND", b"")
    if bad_crc:
        out[-5] ^= 1
    return bytes(out)


def check_roundtrip(rows, filters, **kw):
    png = make_png(rows, filters, **kw)
    w, h = len(rows[0]), len(rows)
    _, dec = fomo_png.decode_gray8(png, expect=(w, h, 8, 0, 0, 0, 0))
    assert dec == [bytes(r) for r in rows], "build decoder mismatch"
    (_, _), _, _, img = fomo_verify_decode.decode(png, expect_wh=(w, h), meta_cols=0)
    assert img == b"".join(bytes(r) for r in rows), "verify decoder mismatch"


def expect_fail(png, what):
    for fn in (lambda: fomo_png.decode_gray8(png, expect=None),
               lambda: fomo_verify_decode.decode(png, expect_wh=None, meta_cols=0)):
        try:
            fn()
        except ValueError:
            continue
        raise AssertionError(f"decoder accepted malformed PNG: {what}")


def main():
    rng = random.Random(20261130)
    n = 0
    for w, h in ((1, 1), (2, 3), (7, 5), (33, 17), (257, 9)):
        for kind in ("noise", "smooth", "edges"):
            rows = []
            for y in range(h):
                if kind == "noise":
                    rows.append(bytes(rng.randrange(256) for _ in range(w)))
                elif kind == "smooth":
                    rows.append(bytes((x * 3 + y * 5) & 0xFF for x in range(w)))
                else:
                    rows.append(bytes(255 if (x + y) % 4 < 2 else 0 for x in range(w)))
            for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 2]):
                for n_idat in (1, 3):
                    check_roundtrip(rows, filters, n_idat=n_idat, ancillary=(n_idat == 3))
                    n += 1
    # Full-size synthetic scan with Oxford metadata columns.
    t0 = 1738249094234416
    rows = []
    for y in range(fomo_png.HEIGHT):
        meta = struct.pack("<qHB", t0 + 625 * y, (3 + 14 * y) % 5600, 0)
        power = bytes(min(255, max(0, int(60 - x / 200 + rng.gauss(0, 8)))) for x in range(fomo_png.BINS))
        rows.append(meta + power)
    png = make_png(rows, [1, 4, 2, 3, 0], n_idat=17)
    _, dec = fomo_png.decode_gray8(png)
    power, meta = fomo_png.split_scan(dec, t0)
    assert power == b"".join(r[11:] for r in rows)
    assert meta["encoder_steps"] == [14] and meta["row0_minus_filename_us"] == 0
    _, vpower, vmeta, _ = fomo_verify_decode.decode(png)
    assert vpower == power and vmeta[5] == (t0 + 3125, 73, 0)
    n += 1
    # split_scan must reject wrong timestamps and non-monotone encoders.
    for bad in ("ts", "enc", "pad"):
        try:
            if bad == "ts":
                fomo_png.split_scan(dec, t0 + 5_000_000)
            elif bad == "enc":
                bad_rows = list(dec)
                bad_rows[7] = bad_rows[7][:8] + struct.pack("<H", 4000) + bad_rows[7][10:]
                fomo_png.split_scan(bad_rows, t0)
            else:
                bad_rows = list(dec)
                bad_rows[0] = bad_rows[0][:10] + b"\x01" + bad_rows[0][11:]
                fomo_png.split_scan(bad_rows, t0)
        except fomo_png.PngError:
            continue
        raise AssertionError(f"split_scan accepted bad metadata: {bad}")
    # Malformed inputs.
    small = [bytes(rng.randrange(256) for _ in range(9)) for _ in range(4)]
    good = make_png(small, [0, 1, 2, 3, 4])
    expect_fail(good[:-12], "missing IEND")
    expect_fail(make_png(small, [1], bad_crc=True), "bad CRC")
    expect_fail(b"\x89PNX" + good[4:], "bad signature")
    expect_fail(good + b"\x00", "trailing bytes")
    expect_fail(make_png(small, [1], interlace=1), "interlaced")
    expect_fail(make_png(small, [1], ctype=2), "colour type 2")
    bad_filter = bytearray(zlib.decompress(make_png(small, [1])[33 + 8:-12 - 4]))
    bad_filter[0] = 5
    z = zlib.compress(bytes(bad_filter))
    expect_fail(fomo_png.PNG_SIG + good[8:33] + chunk(b"IDAT", z) + chunk(b"IEND", b""), "filter 5")
    short = zlib.compress(bytes(bad_filter[:-1]))
    expect_fail(fomo_png.PNG_SIG + good[8:33] + chunk(b"IDAT", short) + chunk(b"IEND", b""), "short IDAT")
    split = make_png(small, [1], n_idat=2)
    # Insert an ancillary chunk between the two IDAT chunks.
    first_end = 33 + struct.unpack(">I", split[33:37])[0] + 12
    expect_fail(split[:first_end] + chunk(b"tEXt", b"a\x00b") + split[first_end:], "split IDAT run")
    expect_fail(good[:33] + chunk(b"PLTE", b"\x00\x00\x00") + good[33:], "PLTE")
    try:
        fomo_png.decode_gray8(good)  # wrong geometry vs the scan IHDR
    except fomo_png.PngError:
        pass
    else:
        raise AssertionError("geometry gate accepted a 9x4 PNG")
    print(f"selftest ok roundtrips={n} malformed_rejections=12")


if __name__ == "__main__":
    main()
