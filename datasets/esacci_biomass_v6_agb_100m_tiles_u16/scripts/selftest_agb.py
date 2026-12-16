#!/usr/bin/env python3
"""Synthetic self-test for scripts/agb.py (run before build and verify).

1. An independent TIFF-LZW encoder (libtiff semantics: MSB-first, 9..12-bit
   codes, early change, Clear when the next free code reaches 4094) encodes
   random, low-entropy, constant, KwKwK-heavy and long (multi-Clear) inputs;
   both decoders must reproduce them exactly and reject truncation and wrong
   expected lengths.
2. A small synthetic GeoTIFF (40x40 uint16, one LZW strip per row, GeoTIFF
   pixel scale / tiepoint / GDAL metadata) is parsed by TIFF readers A and B,
   passes check_layout, and decodes row-by-row to the original pixels.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agb  # noqa: E402


def lzw_encode(data: bytes) -> bytes:
    codes: list[tuple[int, int]] = []
    width = 9
    codes.append((256, width))
    table = {bytes((i,)): i for i in range(256)}
    free = 258
    w = b""
    for b in data:
        wc = w + bytes((b,))
        if wc in table:
            w = wc
            continue
        codes.append((table[w], width))
        table[wc] = free
        free += 1
        if free == 4094:
            codes.append((256, width))
            table = {bytes((i,)): i for i in range(256)}
            free = 258
            width = 9
        elif free > (1 << width) - 1:
            width += 1
        w = bytes((b,))
    if w:
        codes.append((table[w], width))
    codes.append((257, width))
    acc = 0
    nb = 0
    out = bytearray()
    for code, wd in codes:
        acc = (acc << wd) | code
        nb += wd
        while nb >= 8:
            nb -= 8
            out.append((acc >> nb) & 0xFF)
        acc &= (1 << nb) - 1
    if nb:
        out.append((acc << (8 - nb)) & 0xFF)
    return bytes(out)


def check_codec() -> None:
    rnd = random.Random(20261215)
    cases = [b"", b"\x00", b"ab", b"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", bytes(22500),
             b"abababababababababababababababab" * 50]
    for n in (100, 5000, 22500, 90000):
        cases.append(bytes(rnd.randrange(256) for _ in range(n)))
        cases.append(bytes(rnd.randrange(3) for _ in range(n)))
        vals = []
        while len(vals) < n // 2:
            vals.extend([rnd.choice([0, 0, 0, rnd.randrange(800)])] * rnd.randrange(1, 40))
        cases.append(struct.pack("<%dH" % (n // 2), *vals[: n // 2]))
    for data in cases:
        enc = lzw_encode(data)
        a = agb.lzw_decode_a(enc, len(data))
        b = agb.lzw_decode_b(enc, len(data))
        assert a == data, "decoder A mismatch"
        assert b == data, "decoder B mismatch"
        if data:
            for bad in (lambda: agb.lzw_decode_a(enc, len(data) + 1), lambda: agb.lzw_decode_b(enc, len(data) + 1),
                        lambda: agb.lzw_decode_a(enc[: max(1, len(enc) // 2)], len(data)),
                        lambda: agb.lzw_decode_b(enc[: max(1, len(enc) // 2)], len(data))):
                try:
                    bad()
                except ValueError:
                    pass
                else:
                    raise AssertionError("decoder accepted a bad stream")
    # make sure at least one case really crossed a table reset (> 3836 codes added)
    big = bytes(rnd.randrange(256) for _ in range(20000))
    enc = lzw_encode(big)
    assert agb.lzw_decode_a(enc, len(big)) == big and agb.lzw_decode_b(enc, len(big)) == big
    print(f"codec ok: {len(cases) + 1} cases (largest {max(len(c) for c in cases)} bytes, incl. multi-Clear streams)")


def build_tiff(pixels: list[list[int]], ul_lon: int, ul_lat: int, file_name: str) -> bytes:
    dim = len(pixels)
    strips = [lzw_encode(struct.pack("<%dH" % dim, *row)) for row in pixels]
    md = ("<GDALMetadata>\n"
          f'  <Item name="id">{file_name}</Item>\n'
          '  <Item name="key_variables">AGB</Item>\n'
          '  <Item name="license">ESA CCI Data Policy: free and open access</Item>\n'
          '  <Item name="product_version">6.0</Item>\n'
          '  <Item name="time_coverage_start">20200101T000000Z</Item>\n'
          "</GDALMetadata>\n").encode() + b"\x00"
    entries = []  # (tag, type, count, payload bytes)
    short = lambda tag, v: (tag, 3, 1, struct.pack("<H", v))
    entries += [short(256, dim), short(257, dim), short(258, 16), short(259, 5), short(262, 1)]
    entries.append((273, 4, dim, None))  # offsets filled later
    entries += [short(277, 1), short(278, 1)]
    entries.append((279, 4, dim, struct.pack("<%dI" % dim, *[len(s) for s in strips])))
    entries += [short(284, 1), short(317, 1), short(339, 1)]
    entries.append((33550, 12, 3, struct.pack("<3d", 1 / 1125, 1 / 1125, 0.0)))
    entries.append((33922, 12, 6, struct.pack("<6d", 0, 0, 0, float(ul_lon), float(ul_lat), 0)))
    entries.append((42112, 2, len(md), md))
    n = len(entries)
    ifd_size = 2 + 12 * n + 4
    extra_start = 8 + ifd_size
    # lay out out-of-line payloads, then strips
    layout = {}
    cursor = extra_start
    for tag, ftype, cnt, payload in entries:
        size = {2: 1, 3: 2, 4: 4, 12: 8}[ftype] * cnt
        if size > 4:
            layout[tag] = cursor
            cursor += size + (size & 1)
    strip_start = cursor
    offsets = []
    for s in strips:
        offsets.append(cursor)
        cursor += len(s)
    buf = bytearray(b"II*\x00" + struct.pack("<I", 8))
    buf += struct.pack("<H", n)
    blobs = bytearray(strip_start - extra_start)
    for tag, ftype, cnt, payload in entries:
        if tag == 273:
            payload = struct.pack("<%dI" % dim, *offsets)
        size = len(payload)
        if size <= 4:
            buf += struct.pack("<HHI", tag, ftype, cnt) + payload.ljust(4, b"\x00")
        else:
            buf += struct.pack("<HHII", tag, ftype, cnt, layout[tag])
            pos = layout[tag] - extra_start
            blobs[pos:pos + size] = payload
    buf += struct.pack("<I", 0)
    buf += blobs
    assert len(buf) == strip_start
    for s in strips:
        buf += s
    return bytes(buf)


def check_tiff() -> None:
    dim = 40
    agb.DIM = dim
    agb.ROW_BYTES = dim * 2
    agb.SAMPLE_BYTES = dim * dim * 2
    rnd = random.Random(7)
    pixels = [[0 if rnd.random() < 0.3 else rnd.randrange(1, 700) for _ in range(dim)] for _ in range(dim)]
    pixels[0] = [0] * dim
    name = "N10E020_ESACCI-BIOMASS-L4-AGB-MERGED-100m-2020-fv6.0.tif"
    data = build_tiff(pixels, 20, 10, name)
    tile = {"tile": "N10E020", "file_name": name, "ul_lon": 20, "ul_lat": 10}
    lay = agb.layout_from_tags_a(agb.read_ifd_a(data))
    agb.check_layout(lay, tile, len(data))
    offs_b, cnts_b = agb.strip_table_b(data)
    assert offs_b == lay["offsets"] and cnts_b == lay["counts"]
    t = agb.read_ifd_b(data)
    tp = agb.doubles_b(data, t[33922])
    assert (tp[3], tp[4]) == (20, 10)
    raw = bytearray()
    for r in range(dim):
        a = agb.lzw_decode_a(data[lay["offsets"][r]:lay["offsets"][r] + lay["counts"][r]], dim * 2)
        b = agb.lzw_decode_b(data[offs_b[r]:offs_b[r] + cnts_b[r]], dim * 2)
        assert a == b == struct.pack("<%dH" % dim, *pixels[r]), f"row {r} mismatch"
        raw += a
    st = agb.stats_of(raw)
    flat = [v for row in pixels for v in row]
    assert st["value_count"] == dim * dim and st["max"] == max(flat) and st["zero_count"] == flat.count(0)
    assert st["distinct"] == len(set(flat))
    # wrong tiepoint must be rejected
    try:
        agb.check_layout(lay, dict(tile, ul_lat=0), len(data))
    except ValueError:
        pass
    else:
        raise AssertionError("check_layout accepted a wrong tiepoint")
    print(f"tiff ok: synthetic {dim}x{dim} GeoTIFF parsed by readers A and B, rows decoded identically")


if __name__ == "__main__":
    check_codec()
    check_tiff()
    print("selftest_agb: PASS")
