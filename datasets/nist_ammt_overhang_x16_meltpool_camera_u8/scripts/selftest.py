#!/usr/bin/env python3
"""Self-tests for deflate64.py and the TIFF stack parser (synthetic inputs only).

1. RFC 1951 mode against zlib for stored/fixed/dynamic blocks and long runs
   (length code 285 = 258 in plain deflate).
2. Truncation: every decoded prefix of a truncated stream is an exact prefix
   of the full output.
3. Deflate64 mode on a synthetic stream from a minimal fixed-Huffman encoder
   that deliberately uses length code 285 with 16 extra bits and distance
   codes 30/31 (> 32 KiB); the stream is wrapped as a ZIP method-9 member and,
   when /usr/bin/unzip with USE_DEFLATE64 is present, cross-checked with it.
4. TIFF: a synthetic big-endian ImageJ-style stack header parses to the right
   geometry and strip offset.

Usage: selftest.py [workdir]   (workdir receives the temporary zip)
"""

import os
import random
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deflate64 import inflate  # noqa: E402
import mpm_tiff  # noqa: E402


def zraw(data, level, strategy=zlib.Z_DEFAULT_STRATEGY):
    c = zlib.compressobj(level, zlib.DEFLATED, -15, 9, strategy)
    return c.compress(data) + c.flush()


def corpus():
    rnd = random.Random(1234)
    items = [b"", b"a", bytes(100000), bytes(range(256)) * 300]
    items.append(bytes(rnd.getrandbits(8) for _ in range(70000)))
    # sparse "melt-pool-like" frames: mostly zeros with a bright blob
    frames = bytearray()
    for k in range(60):
        f = bytearray(14400)
        cx, cy = 40 + k % 30, 50 + (k * 7) % 20
        for y in range(120):
            for x in range(120):
                d2 = (x - cx) ** 2 + (y - cy) ** 2
                if d2 < 200:
                    f[y * 120 + x] = max(0, min(255, 300 - d2 + rnd.randint(-5, 5)))
        frames += f
    items.append(bytes(frames))
    text = b" ".join(str(rnd.random()).encode() for _ in range(20000))
    items.append(text)
    return items


def test_deflate_mode():
    n = 0
    for data in corpus():
        for level in (0, 1, 6, 9):
            for strat in (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FIXED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE):
                comp = zraw(data, level, strat)
                out, info = inflate(comp, deflate64=False)
                assert bytes(out) == data, ("deflate mismatch", len(data), level, strat)
                assert info["complete"], "stream not complete"
                n += 1
    print("deflate-mode zlib round trips ok:", n)


def test_truncation():
    data = corpus()[5]
    comp = zraw(data, 6)
    checked = 0
    last = -1
    for cut in list(range(1, len(comp), max(1, len(comp) // 97))) + [len(comp) - 1]:
        out, info = inflate(comp[:cut], deflate64=False)
        assert not info["complete"]
        assert data.startswith(bytes(out)), ("truncated prefix not a prefix", cut)
        assert len(out) >= last, "output shrank for longer input"
        assert info["consumed_bits"] <= cut * 8
        last = len(out)
        checked += 1
    # stored blocks truncated mid-block
    comp0 = zraw(data[:200000], 0)
    for cut in (3, 100, 65535 + 5, 70000, len(comp0) - 2):
        out, _ = inflate(comp0[:cut], deflate64=False)
        assert data.startswith(bytes(out))
        checked += 1
    print("truncated prefixes ok:", checked)


class BitWriter:
    def __init__(self):
        self.acc = 0
        self.n = 0
        self.out = bytearray()

    def bits(self, value, count):  # LSB-first
        self.acc |= value << self.n
        self.n += count
        while self.n >= 8:
            self.out.append(self.acc & 255)
            self.acc >>= 8
            self.n -= 8

    def huff(self, code, length):  # Huffman codes are MSB-first
        rev = 0
        for _ in range(length):
            rev = (rev << 1) | (code & 1)
            code >>= 1
        self.bits(rev, length)

    def flush(self):
        if self.n:
            self.out.append(self.acc & 255)
        self.acc = 0
        self.n = 0
        return bytes(self.out)


def fixed_lit(w, sym):
    if sym < 144:
        w.huff(0x30 + sym, 8)
    elif sym < 256:
        w.huff(0x190 + sym - 144, 9)
    elif sym < 280:
        w.huff(sym - 256, 7)
    else:
        w.huff(0xC0 + sym - 280, 8)


LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
            35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227]
LEN_EXTRA = [0] * 8 + [1] * 4 + [2] * 4 + [3] * 4 + [4] * 4 + [5] * 4
DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
             257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145,
             8193, 12289, 16385, 24577, 32769, 49153]
DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
              7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 14, 14]


def emit_match(w, length, dist):
    if length > 258:
        sym, extra, eb = 285, length - 3, 16
    else:
        i = max(k for k in range(28) if LEN_BASE[k] <= length)
        sym, extra, eb = 257 + i, length - LEN_BASE[i], LEN_EXTRA[i]
        assert extra < (1 << eb) or eb == 0 and extra == 0, (length, i)
    fixed_lit(w, sym)
    if eb:
        w.bits(extra, eb)
    j = max(k for k in range(32) if DIST_BASE[k] <= dist)
    w.huff(j, 5)
    if DIST_EXTRA[j]:
        w.bits(dist - DIST_BASE[j], DIST_EXTRA[j])


def synth_deflate64():
    """Return (expected_bytes, deflate64_stream) using 285 and dist 30/31."""
    rnd = random.Random(99)
    w = BitWriter()
    expected = bytearray()
    w.bits(1, 1)  # BFINAL
    w.bits(1, 2)  # fixed Huffman
    for _ in range(80000):  # 80000 random literals -> history > 64 KiB
        b = rnd.getrandbits(8)
        fixed_lit(w, b)
        expected.append(b)
    ops = [(40000, 33000), (300, 40000), (65538, 50000), (259, 65536),
           (1000, 49153), (12345, 32769), (258, 17), (3, 1), (70, 7),
           (65538, 1), (5000, 60000)]
    for length, dist in ops:
        emit_match(w, length, dist)
        start = len(expected) - dist
        for i in range(length):
            expected.append(expected[start + i])
        for _ in range(37):
            b = rnd.getrandbits(8)
            fixed_lit(w, b)
            expected.append(b)
    fixed_lit(w, 256)
    return bytes(expected), w.flush()


def make_zip(name, comp, raw):
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    nm = name.encode()
    lh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 21, 0, 9, 0, 0x21, crc,
                     len(comp), len(raw), len(nm), 0) + nm
    cd = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 21, 21, 0, 9, 0, 0x21, crc,
                     len(comp), len(raw), len(nm), 0, 0, 0, 0, 0, 0) + nm
    body = lh + comp
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cd), len(body), 0)
    return body + cd + eocd


def test_deflate64(workdir):
    expected, stream = synth_deflate64()
    out, info = inflate(stream, deflate64=True)
    assert info["complete"]
    assert info["stats"]["len285"] >= 3 and info["stats"]["dist30"] >= 1 and info["stats"]["dist31"] >= 1, info
    assert bytes(out) == expected, "deflate64 synthetic mismatch"
    # truncated synthetic prefixes
    for cut in (1000, 80000, len(stream) - 50, len(stream) - 3):
        o, _ = inflate(stream[:cut], deflate64=True)
        assert expected.startswith(bytes(o))
    print("deflate64 synthetic stream ok: bytes=%d stats=%s" % (len(expected), info["stats"]))
    unzip = "/usr/bin/unzip"
    if os.path.exists(unzip):
        os.makedirs(workdir, exist_ok=True)
        zp = os.path.join(workdir, "synthetic_deflate64.zip")
        with open(zp, "wb") as f:
            f.write(make_zip("synthetic.bin", stream, expected))
        res = subprocess.run([unzip, "-p", zp, "synthetic.bin"], capture_output=True)
        if res.returncode == 0:
            assert res.stdout == expected, "unzip -p disagrees on synthetic Deflate64"
            print("unzip -p cross-check on synthetic Deflate64 zip ok")
        else:
            print("WARNING: unzip -p failed (rc=%d): %s" % (res.returncode, res.stderr[:200]))
        os.remove(zp)


def test_tiff():
    n_img, w, h = 1234, 120, 120
    desc = ("ImageJ=1.52a\nimages=%d\nslices=%d\nloop=false\n\x00" % (n_img, n_img)).encode()
    entries = []
    # tag, type, count, value
    hdr_len = 8
    n_ent = 11
    ifd_len = 2 + 12 * n_ent + 4
    desc_off = hdr_len + ifd_len
    strip0 = desc_off + len(desc) + 1000
    entries = [(254, 4, 1, 0), (256, 3, 1, w), (257, 3, 1, h), (258, 3, 1, 8),
               (259, 3, 1, 1), (262, 3, 1, 1), (270, 2, len(desc), desc_off),
               (273, 4, 1, strip0), (277, 3, 1, 1), (278, 3, 1, h), (279, 4, 1, w * h)]
    b = bytearray(b"MM\x00\x2a" + struct.pack(">I", 8))
    b += struct.pack(">H", n_ent)
    for tag, typ, cnt, val in entries:
        if typ == 3 and cnt == 1:
            b += struct.pack(">HHIHH", tag, typ, cnt, val, 0)
        else:
            b += struct.pack(">HHII", tag, typ, cnt, val)
    b += struct.pack(">I", 0)
    b += desc
    b += bytes(strip0 - len(b))
    b += bytes(range(256)) * 200
    g = mpm_tiff.parse_header(bytes(b))
    assert g["width"] == w and g["height"] == h and g["bits"] == 8 and g["spp"] == 1
    assert g["images"] == n_img and g["strip0"] == strip0 and g["frame_bytes"] == w * h
    try:
        bad = bytearray(b)
        bad[0:2] = b"II"
        mpm_tiff.parse_header(bytes(bad))
        raise AssertionError("little-endian TIFF accepted")
    except mpm_tiff.TiffError:
        pass
    print("tiff header parser ok")


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
    test_deflate_mode()
    test_truncation()
    test_deflate64(workdir)
    test_tiff()
    print("selftest ok")


if __name__ == "__main__":
    main()
