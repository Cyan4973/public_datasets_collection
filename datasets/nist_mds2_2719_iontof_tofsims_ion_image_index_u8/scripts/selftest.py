#!/usr/bin/env python3
"""Self-test of the PackBits/TIFF/ZIP-member decoders (tofsims.py and verify.py)
on synthetic inputs with known answers. Run by build.sh before decoding real data."""
from __future__ import annotations

import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tofsims as T  # noqa: E402
import verify as V  # noqa: E402


def expect_bad(fn, *args):
    # Expected rejections: hide verify.py's "VERIFY FAIL" stderr line so the
    # build log does not show misleading failure messages.
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            fn(*args)
    except (T.Bad, SystemExit):
        return
    raise AssertionError(f"{fn.__name__}{args!r} should have failed")


def packbits_encode(row: bytes) -> bytes:
    """Reference encoder (TIFF 6.0 style), with injected 0x80 no-op headers."""
    out = bytearray()
    i = 0
    n = len(row)
    while i < n:
        j = i
        while j + 1 < n and row[j + 1] == row[i] and j - i < 127:
            j += 1
        if j > i:                                    # replicate run of j-i+1
            out += bytes((257 - (j - i + 1), row[i]))
            i = j + 1
        else:
            k = i
            while k + 1 < n and row[k + 1] != row[k] and k - i < 127:
                k += 1
            if k + 1 < n and k > i:
                k -= 1 if row[k + 1] == row[k] else 0
            out += bytes((k - i,)) + row[i:k + 1]
            i = k + 1
        if random.random() < 0.05:
            out.append(0x80)                         # -128: no-op
    return bytes(out)


def make_tiff(side: int, px: bytes) -> bytes:
    strips = [packbits_encode(px[r * side:(r + 1) * side]) for r in range(side)]
    tags = []
    head = 8
    n_tags = 13
    ifd_size = 2 + 12 * n_tags + 4
    data_at = head + ifd_size
    blobs = bytearray()

    def put(b):
        nonlocal blobs
        off = data_at + len(blobs)
        blobs += b
        return off

    cmap = put(struct.pack("<768H", *([i * 257 for i in range(256)] * 3)))
    offs_at = put(b"\0" * (4 * side))
    cnts_at = put(struct.pack("<%dI" % side, *map(len, strips)))
    res_at = put(struct.pack("<II", 100, 1))
    strip_offs = []
    for s in strips:
        strip_offs.append(put(s))
    blobs[offs_at - data_at:offs_at - data_at + 4 * side] = struct.pack("<%dI" % side, *strip_offs)
    tags = [(256, 3, 1, side), (257, 3, 1, side), (258, 3, 1, 8), (259, 3, 1, 32773), (262, 3, 1, 3),
            (273, 4, side, offs_at), (277, 3, 1, 1), (278, 3, 1, 1), (279, 4, side, cnts_at),
            (282, 5, 1, res_at), (283, 5, 1, res_at), (296, 3, 1, 3), (320, 3, 768, cmap)]
    ifd = struct.pack("<H", n_tags)
    for tag, typ, cnt, val in sorted(tags):
        if typ == 3 and cnt == 1:
            ifd += struct.pack("<HHIHH", tag, typ, cnt, val, 0)
        else:
            ifd += struct.pack("<HHII", tag, typ, cnt, val)
    ifd += b"\0\0\0\0"
    return b"II*\x00" + struct.pack("<I", head) + ifd + bytes(blobs)


def main():
    random.seed(2719)
    # --- PackBits edge cases (both decoders)
    cases = [
        (bytes([0x02, 1, 2, 3, 0xFE, 9]), 6, bytes([1, 2, 3, 9, 9, 9])),
        (bytes([0x80, 0x00, 7, 0x80, 0x81, 5]), 129, bytes([7]) + bytes([5]) * 128),
        (bytes([0x7F]) + bytes(range(128)), 128, bytes(range(128))),
    ]
    for src, n, want in cases:
        assert T.packbits_decode(src, n) == want, (src, n)
        assert bytes(V.unpackbits(src, n)) == want, (src, n)
    # a run that crosses the row boundary (decodes past width) must be rejected
    expect_bad(T.packbits_decode, bytes([0xFD, 4]), 3)        # 4 bytes into a 3-byte row
    expect_bad(V.unpackbits, bytes([0xFD, 4]), 3)
    expect_bad(T.packbits_decode, bytes([0x01, 4, 4, 0xFF, 1]), 3)
    expect_bad(T.packbits_decode, bytes([0xFE, 4]), 4)        # short row
    expect_bad(V.unpackbits, bytes([0xFE, 4]), 4)
    expect_bad(T.packbits_decode, bytes([0x05, 1, 2]), 6)     # literal past end of strip
    # --- random rows through the reference encoder
    for _ in range(300):
        w = random.choice([1, 2, 3, 17, 256])
        row = bytes(random.choice([0, 0, 0, 85, 170, 255, random.randrange(256)]) for _ in range(w))
        enc = packbits_encode(row)
        assert T.packbits_decode(enc, w) == row
        assert bytes(V.unpackbits(enc, w)) == row
    # --- full synthetic TIFF + ZIP local member
    side = 32
    M = 7
    px = bytes((2 * random.choice([0, 0, 0, 1, 2, 3, M]) * 255 + M) // (2 * M) for _ in range(side * side))
    tif = make_tiff(side, px)
    assert T.decode_image(tif, side) == px
    assert V.tiff_pixels(tif, side) == px
    expect_bad(T.decode_image, tif, 64)
    comp = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = comp.compress(tif) + comp.flush()
    name = "ToF-SIMS-NMFk NIST Data Publication/Migraine_Medicine_Particles/positive secondaries_0 (2) - 1.01 u.tif"
    nb = name.encode("ascii")
    crc = zlib.crc32(tif) & 0xFFFFFFFF
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, 0, 0, crc, len(cdata), len(tif), len(nb), 0) + nb + cdata
    span = b"\0" * 10 + local
    ent = {"name": name, "crc": crc, "csize": len(cdata), "usize": len(tif),
           "offset": 1000 + 10, "end": 1000 + len(span)}
    assert T.member_payload(span, 10, ent) == tif
    bad = bytearray(span)
    bad[-5] ^= 0xFF
    expect_bad(T.member_payload, bytes(bad), 10, ent)
    # --- lattice inference and stats
    st = T.image_stats(px)
    assert st["inferred_peak_count"] == M and st["max"] == 255, st
    assert V.peak_count(sorted(set(px))) == M
    assert T.infer_peak_count({0, 85, 170, 255}) == 3
    assert T.infer_peak_count({0, 1, 2, 255}) == 205 == V.peak_count([0, 1, 2, 255])
    assert T.infer_peak_count(set(range(256))) == 255
    assert T.degenerate_reason(T.image_stats(bytes([0, 255] * 8)), 16) is not None
    assert T.degenerate_reason(T.image_stats(bytes([0] * 97 + [85, 170, 255])), 100) is not None
    assert T.degenerate_reason(T.image_stats(bytes([0] * 94 + [85, 170, 255] * 2)), 100) is None
    print("selftest ok: PackBits (no-op, literal, replicate, row-overrun rejection), TIFF, ZIP member, lattice")


if __name__ == "__main__":
    main()
