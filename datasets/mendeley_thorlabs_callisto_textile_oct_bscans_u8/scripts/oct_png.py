#!/usr/bin/env python3
"""Strict pure-stdlib PNG decoder for the textile OCT B-scans (build decoder A).

Accepts only what the pinned population uses: IHDR 512 x 512, bit depth 8,
colour type 2 (RGB), compression 0, filter method 0, no interlace. Every chunk
CRC is checked; the only critical chunks allowed are IHDR, IDAT (consecutive)
and IEND; PLTE and unknown critical chunks are rejected; nothing may follow
IEND. The concatenated IDAT stream is inflated (exact end and length), all
three channels are unfiltered with bpp = 3 (filter types 0-4), and R == G == B
is required on every pixel. Returns one channel as a 512 x 512 uint8 raster,
row-major (depth rows top to bottom, lateral columns left to right).
"""
from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
WIDTH = 512
HEIGHT = 512
BPP = 3


class PngError(ValueError):
    pass


def _chunks(data: bytes):
    if data[:8] != PNG_SIGNATURE:
        raise PngError("bad PNG signature")
    pos = 8
    end = len(data)
    while True:
        if pos + 12 > end:
            raise PngError("truncated chunk header (no IEND)")
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body_end = pos + 8 + length
        if body_end + 4 > end:
            raise PngError(f"truncated chunk {ctype!r}")
        body = data[pos + 8:body_end]
        (crc,) = struct.unpack(">I", data[body_end:body_end + 4])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in chunk {ctype!r}")
        yield ctype, body
        pos = body_end + 4
        if ctype == b"IEND":
            if pos != end:
                raise PngError(f"{end - pos} bytes after IEND")
            return


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def unfilter(raw: bytes, height: int, stride: int, bpp: int) -> tuple[bytearray, list[int]]:
    """Undo PNG scanline filters 0-4 row by row; returns (pixels, filter counts)."""
    out = bytearray(height * stride)
    prev = bytearray(stride)
    counts = [0, 0, 0, 0, 0]
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        if ftype > 4:
            raise PngError(f"row {y}: invalid filter type {ftype}")
        counts[ftype] += 1
        row = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                if i >= bpp:
                    row[i] = (row[i] + _paeth(row[i - bpp], prev[i], prev[i - bpp])) & 255
                else:
                    row[i] = (row[i] + prev[i]) & 255
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return out, counts


def decode_oct_png(data: bytes) -> tuple[bytes, dict]:
    """Decode one OCT B-scan PNG to (gray uint8 raster bytes, info dict)."""
    header = None
    idat: list[bytes] = []
    idat_done = False
    ancillary: dict[str, int] = {}
    first = True
    for ctype, body in _chunks(data):
        if first:
            if ctype != b"IHDR" or len(body) != 13:
                raise PngError("IHDR must be the first chunk with length 13")
            header = struct.unpack(">IIBBBBB", body)
            first = False
            continue
        if ctype == b"IHDR":
            raise PngError("duplicate IHDR")
        if ctype == b"IDAT":
            if idat_done:
                raise PngError("non-consecutive IDAT chunks")
            idat.append(body)
            continue
        if idat:
            idat_done = True
        if ctype == b"IEND":
            continue
        if ctype == b"PLTE" or not (ctype[0] & 0x20):
            raise PngError(f"unsupported chunk {ctype!r}")
        name = ctype.decode("latin-1")
        ancillary[name] = ancillary.get(name, 0) + 1
    if header is None:
        raise PngError("no IHDR")
    width, height, bit_depth, color_type, compression, filter_method, interlace = header
    if (width, height, bit_depth, color_type, compression, filter_method, interlace) != (WIDTH, HEIGHT, 8, 2, 0, 0, 0):
        raise PngError(
            f"unsupported IHDR {width}x{height} bd={bit_depth} ct={color_type} cm={compression} "
            f"fm={filter_method} il={interlace}; expected 512x512 bd=8 ct=2 cm=0 fm=0 il=0"
        )
    if not idat:
        raise PngError("no IDAT")
    stride = width * BPP
    inflater = zlib.decompressobj()
    raw = inflater.decompress(b"".join(idat))
    raw += inflater.flush()
    if not inflater.eof or inflater.unused_data:
        raise PngError("IDAT zlib stream not terminated exactly")
    if len(raw) != height * (stride + 1):
        raise PngError(f"inflated {len(raw)} bytes, expected {height * (stride + 1)}")
    pixels, counts = unfilter(raw, height, stride, BPP)
    red = bytes(pixels[0::3])
    if bytes(pixels[1::3]) != red or bytes(pixels[2::3]) != red:
        raise PngError("RGB image is not gray (R, G, B differ)")
    info = {"idat_chunks": len(idat), "ancillary": ancillary, "filter_rows": counts}
    return red, info
