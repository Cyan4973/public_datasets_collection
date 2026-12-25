#!/usr/bin/env python3
"""Strict pure-stdlib decoder for the CFC26 3-channel unwarped PNG frames
(build side).

Accepts only non-interlaced 8-bit truecolour PNGs (colour type 2, bit depth 8,
compression 0, filter method 0, interlace 0). Chunk CRCs are checked, IDAT
chunks must be consecutive, PLTE/tRNS/unknown critical chunks are rejected,
and the zlib stream must end exactly at height * (3 * width + 1) bytes.

With 3 bytes per pixel every PNG filter predictor (a = left pixel, b = above,
c = above-left) reads the SAME channel, so each channel can be unfiltered on
its own. decode_planes() undoes filter types 0-4 for the requested channels
only, row by row, which keeps the R-only build three times cheaper than a full
decode. cfc_verify.py uses an independent full-RGB unfilter instead.
"""
from __future__ import annotations

import struct
import zlib

PNG_SIG = b"\x89PNG\r\n\x1a\n"


class PngError(ValueError):
    pass


def read_ihdr(data: bytes) -> tuple[int, int, int, int, int, int, int]:
    if len(data) < 33 or data[:8] != PNG_SIG:
        raise PngError("missing PNG signature")
    length, kind = struct.unpack(">I4s", data[8:16])
    if kind != b"IHDR" or length != 13:
        raise PngError("first chunk is not a 13-byte IHDR")
    body = data[16:29]
    if zlib.crc32(b"IHDR" + body) & 0xFFFFFFFF != struct.unpack(">I", data[29:33])[0]:
        raise PngError("IHDR CRC mismatch")
    return struct.unpack(">IIBBBBB", body)


def _chunks(data: bytes):
    pos = 8
    n = len(data)
    while pos < n:
        if pos + 12 > n:
            raise PngError("truncated chunk header")
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + length
        if end > n:
            raise PngError(f"truncated {kind!r} chunk")
        body = data[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != struct.unpack(">I", data[end - 4:end])[0]:
            raise PngError(f"CRC mismatch in {kind!r}")
        if kind == b"IEND" and end != n:
            raise PngError("trailing bytes after IEND")
        yield kind, body
        pos = end
        if kind == b"IEND":
            return
    raise PngError("missing IEND")


def inflate_rgb8(data: bytes) -> tuple[int, int, bytes]:
    """Validate structure and return (width, height, filtered scanline bytes)."""
    w, h, depth, ctype, comp, filt, inter = read_ihdr(data)
    if (depth, ctype, comp, filt, inter) != (8, 2, 0, 0, 0):
        raise PngError(f"unsupported IHDR depth={depth} colour={ctype} comp={comp} filter={filt} interlace={inter}")
    if w == 0 or h == 0:
        raise PngError("empty image")
    idat = []
    seen = closed = False
    first = True
    for kind, body in _chunks(data):
        if first:
            if kind != b"IHDR":
                raise PngError("IHDR not first")
            first = False
            continue
        if kind == b"IDAT":
            if closed:
                raise PngError("non-consecutive IDAT chunks")
            seen = True
            idat.append(body)
            continue
        if seen:
            closed = True
        if kind == b"IEND":
            break
        if kind in (b"PLTE", b"tRNS", b"IHDR"):
            raise PngError(f"unexpected {kind!r} chunk")
        if not (kind[0] & 0x20):
            raise PngError(f"unknown critical chunk {kind!r}")
    if not seen:
        raise PngError("no IDAT")
    expect = h * (3 * w + 1)
    d = zlib.decompressobj()
    raw = d.decompress(b"".join(idat), expect + 1)
    if len(raw) != expect or not d.eof or d.unconsumed_tail or d.unused_data:
        raise PngError(f"zlib stream did not end exactly at {expect} bytes")
    return w, h, raw


def _unfilter_plane(raw: bytes, w: int, h: int, ch: int) -> bytearray:
    stride = 3 * w + 1
    out = bytearray(w * h)
    prev = bytearray(w)
    for y in range(h):
        base = y * stride
        ftype = raw[base]
        line = bytearray(raw[base + 1 + ch:base + stride:3])
        if ftype == 0:
            pass
        elif ftype == 1:
            for x in range(1, w):
                line[x] = (line[x] + line[x - 1]) & 0xFF
        elif ftype == 2:
            for x in range(w):
                line[x] = (line[x] + prev[x]) & 0xFF
        elif ftype == 3:
            line[0] = (line[0] + (prev[0] >> 1)) & 0xFF
            for x in range(1, w):
                line[x] = (line[x] + ((line[x - 1] + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            line[0] = (line[0] + prev[0]) & 0xFF
            for x in range(1, w):
                a = line[x - 1]
                b = prev[x]
                c = prev[x - 1]
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                line[x] = (line[x] + pr) & 0xFF
        else:
            raise PngError(f"bad filter type {ftype} on row {y}")
        out[y * w:(y + 1) * w] = line
        prev = line
    return out


def decode_planes(data: bytes, channels=(0,)) -> tuple[int, int, list[bytearray]]:
    """Return (width, height, [plane for each requested channel]), each plane
    row-major height x width."""
    w, h, raw = inflate_rgb8(data)
    return w, h, [_unfilter_plane(raw, w, h, ch) for ch in channels]


def filter_histogram(data: bytes) -> dict[int, int]:
    w, h, raw = inflate_rgb8(data)
    stride = 3 * w + 1
    hist: dict[int, int] = {}
    for y in range(h):
        hist[raw[y * stride]] = hist.get(raw[y * stride], 0) + 1
    return hist
