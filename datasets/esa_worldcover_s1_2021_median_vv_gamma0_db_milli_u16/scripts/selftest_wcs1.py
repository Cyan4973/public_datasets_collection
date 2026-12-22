#!/usr/bin/env python3
"""Self-test of both decoders on a synthetic 3-sample chunky, Deflate + Predictor 2,
tiled little-endian TIFF laid out like a GDAL COG (4-byte size leader and
4-byte repeated trailer around every tile).  Exercises: stride-3 predictor
undo with mod-65536 wraparound, keeping sample 0 only (VH and ratio are
different on purpose), edge-tile cropping, leader/trailer validation, and
reader A vs reader B tag parsing."""
from __future__ import annotations

import array
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wcs1  # noqa: E402

SIZE, TW, SPP = 300, 128, 3          # 3x3 tiles, last row/column cropped to 44
NT = (SIZE + TW - 1) // TW


def make_planes(seed: int) -> list[list[int]]:
    rng = random.Random(seed)
    vv = []
    for i in range(SIZE * SIZE):
        r = rng.random()
        if r < 0.05:
            vv.append(0)                         # nodata
        elif r < 0.10:
            vv.append(65535 - rng.randrange(8))  # forces wraparound in diffs
        else:
            vv.append(20000 + rng.randrange(0, 15000, 7))
    vh = [(v * 7 + 13) & 0xFFFF for v in vv]
    ratio = [(v ^ 0x5A5A) for v in vv]
    return [vv, vh, ratio]


def encode_tile(planes, ty: int, tx: int) -> bytes:
    a = array.array("H", bytes(TW * TW * SPP * 2))
    for r in range(TW):
        for c in range(TW):
            y, x = ty * TW + r, tx * TW + c
            for s in range(SPP):
                a[(r * TW + c) * SPP + s] = planes[s][y * SIZE + x] if (y < SIZE and x < SIZE) else 0
    # forward horizontal predictor, per sample, right to left
    for r in range(TW):
        base = r * TW * SPP
        for k in range(TW * SPP - 1, SPP - 1, -1):
            a[base + k] = (a[base + k] - a[base + k - SPP]) & 0xFFFF
    if sys.byteorder != "little":
        a.byteswap()
    return zlib.compress(a.tobytes(), 6)


def build_tiff(planes) -> tuple[bytes, dict]:
    payloads = [encode_tile(planes, ty, tx) for ty in range(NT) for tx in range(NT)]
    n = NT * NT
    entries = [  # tag, type, values
        (256, 3, [SIZE]), (257, 3, [SIZE]), (258, 3, [16, 16, 16]), (259, 3, [8]),
        (277, 3, [SPP]), (284, 3, [1]), (317, 3, [2]), (322, 3, [TW]), (323, 3, [TW]),
        (324, 4, [0] * n), (325, 4, [len(p) for p in payloads]), (339, 3, [1, 1, 1]),
    ]
    ifd_off = 8
    ifd_len = 2 + 12 * len(entries) + 4
    extra_off = ifd_off + ifd_len
    extra = bytearray()
    # first pass to size the extra area
    for tag, typ, vals in entries:
        size = {3: 2, 4: 4}[typ] * len(vals)
        if size > 4:
            extra += bytes(size)
    data_start = extra_off + len(extra) + 16          # some slack before data
    offs, pos = [], data_start
    span = bytearray()
    for p in payloads:
        span += struct.pack("<I", len(p))
        offs.append(data_start + len(span))
        span += p + p[-4:]
    entries[9] = (324, 4, offs)
    extra = bytearray()
    body = bytearray(struct.pack("<H", len(entries)))
    for tag, typ, vals in entries:
        fmt = {3: "H", 4: "I"}[typ]
        raw = struct.pack("<%d%s" % (len(vals), fmt), *vals)
        if len(raw) <= 4:
            body += struct.pack("<HHI", tag, typ, len(vals)) + raw.ljust(4, b"\0")
        else:
            body += struct.pack("<HHII", tag, typ, len(vals), extra_off + len(extra))
            extra += raw
    body += struct.pack("<I", 0)
    head = b"II*\x00" + struct.pack("<I", ifd_off) + bytes(body) + bytes(extra)
    head = head.ljust(data_start, b"\0")
    lay = {"offs": offs, "cnts": [len(p) for p in payloads], "start": data_start,
           "end": data_start + len(span)}
    return head + bytes(span), lay


def inflate_small(p: bytes) -> array.array:
    a = array.array("H", zlib.decompress(p))
    if sys.byteorder != "little":
        a.byteswap()
    assert len(a) == TW * TW * SPP
    return a


def main() -> None:
    planes = make_planes(20261221)
    blob, lay = build_tiff(planes)
    header = blob[:lay["start"]]
    span = blob[lay["start"]:lay["end"]]
    expected = array.array("H", planes[0])

    # reader A sees the right tile table
    ifds = wcs1.read_ifds_a(header)
    assert ifds[0][324] == lay["offs"] and ifds[0][325] == lay["cnts"], "reader A tile table"
    assert ifds[0][258] == [16, 16, 16] and ifds[0][277] == [3]

    # decoder A
    payloads = wcs1.split_span_a(span, lay, "SYNTH")
    got_a = wcs1.assemble_a(payloads, "SYNTH", size=SIZE, tile_w=TW, inflate=inflate_small)
    assert got_a == expected, "decoder A != synthetic VV"
    assert got_a != array.array("H", planes[1]) and got_a != array.array("H", planes[2])

    # decoder B (independent reader + explicit loop)
    got_b = wcs1.decode_b(header, span, lay["start"], size=SIZE, tile_w=TW, ovr=0)
    assert got_b == expected, "decoder B != synthetic VV"
    assert wcs1.vv_bytes(got_a) == wcs1.vv_bytes(got_b)
    assert wcs1.vv_bytes(got_a)[:2] == struct.pack("<H", expected[0])

    # a broken trailer and a broken leader must be rejected
    for pos in (lay["offs"][3] - lay["start"] + lay["cnts"][3], lay["offs"][5] - lay["start"] - 4):
        bad = bytearray(span)
        bad[pos] ^= 0xFF
        try:
            wcs1.split_span_a(bytes(bad), lay, "SYNTH")
        except SystemExit:
            pass
        else:
            raise AssertionError("corrupted leader/trailer accepted")

    # policy helpers
    st = wcs1.stats_of(expected)
    assert st["value_count"] == SIZE * SIZE and 0.03 < st["zero_share"] < 0.07
    try:
        wcs1.enforce_policy("SYNTH", wcs1.stats_of(array.array("H", [0] * 900 + [5] * 100)))
    except SystemExit:
        pass
    else:
        raise AssertionError("fill-dominated raster accepted")

    # tile name -> upper-left corner
    assert wcs1.tile_ul("N48E010") == (10.0, 49.0)
    assert wcs1.tile_ul("S04W063") == (-63.0, -3.0)
    print("selftest ok: decoders A and B reproduce synthetic VV (300x300, 3x3 tiles of 128, "
          "stride-3 predictor with wraparound, edge crop, leader/trailer checks)")


if __name__ == "__main__":
    main()
