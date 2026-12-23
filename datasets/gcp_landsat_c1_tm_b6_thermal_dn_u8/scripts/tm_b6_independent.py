#!/usr/bin/env python3
"""Independent second decoder for the Landsat-5 TM C1 band-6 GeoTIFFs (used by
verify.sh). Written separately from tm_b6_tiff.py: its own tag walker, an LZW
decoder that stores the string table as (prefix code, last byte, length)
triples and reconstructs strings backwards into a preallocated buffer, a bit
reader over a 24-bit byte-aligned window, and a predictor undo done on the stitched
raster row by row (per tile segment). Only the structural facts it needs are
checked here; tm_b6_tiff.py performs the full structural validation.
"""
from __future__ import annotations

import struct
import sys


class DecodeError(ValueError):
    pass


def _tags(data: bytes) -> dict:
    if data[:4] != b"II*\x00":
        raise DecodeError("not classic little-endian TIFF")
    (ifd,) = struct.unpack_from("<I", data, 4)
    (n,) = struct.unpack_from("<H", data, ifd)
    sizes = {3: 2, 4: 4}
    out = {}
    for k in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", data, ifd + 2 + 12 * k)
        if typ not in sizes:
            continue
        sz = sizes[typ] * cnt
        fmt = "<" + ("H" if typ == 3 else "I") * cnt
        if sz <= 4:
            out[tag] = list(struct.unpack(fmt, data[ifd + 10 + 12 * k: ifd + 10 + 12 * k + sz]))
        else:
            out[tag] = list(struct.unpack_from(fmt, data, val))
    (nxt,) = struct.unpack_from("<I", data, ifd + 2 + 12 * n)
    if nxt != 0:
        raise DecodeError("more than one IFD")
    return out


def lzw_decode(src: bytes, expected: int) -> bytes:
    prefix = [0] * 4096
    last = [0] * 4096
    length = [0] * 4096
    for i in range(256):
        prefix[i], last[i], length[i] = -1, i, 1
    # libtiff semantics: stop once `expected` bytes exist; trailing codes
    # (seen on a few USGS tiles) are ignored. Slack holds a straddling string.
    out = bytearray(expected + 4100)
    o = 0
    nxt = 258
    width = 9
    old = -1
    bitpos = 0
    total_bits = len(src) * 8
    padded = bytes(src) + b"\x00\x00\x00"
    while bitpos + width <= total_bits and o < expected:
        byte = bitpos >> 3
        window = (padded[byte] << 16) | (padded[byte + 1] << 8) | padded[byte + 2]
        code = (window >> (24 - (bitpos & 7) - width)) & ((1 << width) - 1)
        bitpos += width
        if code == 257:
            break
        if code == 256:
            nxt, width, old = 258, 9, -1
            continue
        if old < 0:
            if code > 255:
                raise DecodeError("bad first code")
            out[o] = code
            o += 1
            old = code
            continue
        if code < nxt:
            cur = code
        elif code == nxt:
            cur = old
        else:
            raise DecodeError(f"code {code} > next {nxt}")
        # write string of `cur` backwards
        ln = length[cur]
        end = o + ln
        k = cur
        p = end - 1
        while k >= 0:
            out[p] = last[k]
            p -= 1
            k = prefix[k]
        first = out[o]
        o = end
        if code == nxt:
            out[o] = first
            o += 1
        if nxt >= 4096:
            raise DecodeError("table overflow")
        prefix[nxt], last[nxt], length[nxt] = old, first, length[old] + 1
        nxt += 1
        if nxt + 1 >= (1 << width) and width < 12:
            width += 1
        old = code
    if o < expected:
        raise DecodeError(f"decoded {o} of {expected} bytes")
    return bytes(out[:expected])


def decode_bytes(data: bytes) -> tuple[tuple[int, int], bytes]:
    t = _tags(data)
    w, h = t[256][0], t[257][0]
    if t[258] != [8] or t[259] != [5] or t.get(277, [1]) != [1]:
        raise DecodeError("not a uint8 single-sample LZW TIFF")
    pred = t.get(317, [1])[0]
    tw, th = t[322][0], t[323][0]
    offs, cnts = t[324], t[325]
    across = (w + tw - 1) // tw
    down = (h + th - 1) // th
    if len(offs) != across * down:
        raise DecodeError("tile count")
    raster = bytearray(w * h)
    for ty in range(down):
        for tx in range(across):
            k = ty * across + tx
            tile = lzw_decode(data[offs[k]:offs[k] + cnts[k]], tw * th)
            cw = min(tw, w - tx * tw)
            for r in range(min(th, h - ty * th)):
                row = tile[r * tw:r * tw + cw]
                if pred == 2:
                    acc = bytearray(cw)
                    s = 0
                    for i, b in enumerate(row):
                        s = (s + b) & 255
                        acc[i] = s
                    row = acc
                base = (ty * th + r) * w + tx * tw
                raster[base:base + cw] = row
    return (h, w), bytes(raster)


def decode_file(path: str) -> tuple[tuple[int, int], bytes]:
    with open(path, "rb") as fh:
        return decode_bytes(fh.read())


if __name__ == "__main__":
    shape, raster = decode_file(sys.argv[1])
    if len(sys.argv) > 2:
        with open(sys.argv[2], "wb") as fh:
            fh.write(raster)
    print(shape, len(raster))
