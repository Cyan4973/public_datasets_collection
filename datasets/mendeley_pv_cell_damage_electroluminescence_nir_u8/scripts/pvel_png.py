#!/usr/bin/env python3
"""Strict pure-stdlib PNG decoder for the PV EL images (build-side decoder A).

Accepts only what the pinned EL population uses: bit depth 8, colour type 0
(grayscale) or colour type 6 (RGBA that must be lossless grayscale: R == G == B
and A == 255 on every pixel), compression 0, filter 0, no interlace. Every
chunk CRC is checked; the only critical chunks allowed are IHDR, IDAT
(consecutive) and IEND; PLTE, tRNS and unknown critical chunks are rejected;
nothing may follow IEND. Returns the height x width uint8 raster, row-major.
"""
from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 6: 4}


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


def _unfilter(raw: bytes, height: int, stride: int, bpp: int) -> tuple[bytearray, list[int]]:
    out = bytearray(height * stride)
    prev = bytearray(stride)
    filters = [0, 0, 0, 0, 0]
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        if ftype > 4:
            raise PngError(f"row {y}: invalid filter type {ftype}")
        filters[ftype] += 1
        row = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(bpp):
                row[i] = (row[i] + (prev[i] >> 1)) & 255
            for i in range(bpp, stride):
                row[i] = (row[i] + ((row[i - bpp] + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(bpp):
                row[i] = (row[i] + prev[i]) & 255
            for i in range(bpp, stride):
                a = row[i - bpp]
                b = prev[i]
                c = prev[i - bpp]
                p = a + b - c
                pa = p - a if p >= a else a - p
                pb = p - b if p >= b else b - p
                pc = p - c if p >= c else c - p
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                row[i] = (row[i] + pred) & 255
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return out, filters


def decode_el_png(data: bytes, expect_width: int | None = None, expect_height: int | None = None,
                  expect_color_type: int | None = None) -> tuple[bytes, dict]:
    """Decode one EL PNG to (gray uint8 raster bytes, info dict)."""
    header = None
    idat = []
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
            continue  # _chunks() stops here and rejects trailing bytes
        if ctype in (b"PLTE", b"tRNS") or not (ctype[0] & 0x20):
            raise PngError(f"unsupported chunk {ctype!r}")
        name = ctype.decode("latin-1")
        ancillary[name] = ancillary.get(name, 0) + 1
    width, height, bit_depth, color_type, compression, filter_method, interlace = header
    if bit_depth != 8 or color_type not in CHANNELS or compression != 0 or filter_method != 0 or interlace != 0:
        raise PngError(f"unsupported IHDR bd={bit_depth} ct={color_type} cm={compression} fm={filter_method} il={interlace}")
    if width <= 0 or height <= 0:
        raise PngError("empty image")
    if expect_width is not None and (width, height) != (expect_width, expect_height):
        raise PngError(f"dimensions {width}x{height} differ from pinned {expect_width}x{expect_height}")
    if expect_color_type is not None and color_type != expect_color_type:
        raise PngError(f"colour type {color_type} differs from pinned {expect_color_type}")
    if not idat:
        raise PngError("no IDAT")
    bpp = CHANNELS[color_type]
    stride = width * bpp
    inflater = zlib.decompressobj()
    raw = inflater.decompress(b"".join(idat))
    raw += inflater.flush()
    if not inflater.eof or inflater.unused_data:
        raise PngError("IDAT zlib stream not terminated exactly")
    if len(raw) != height * (stride + 1):
        raise PngError(f"inflated {len(raw)} bytes, expected {height * (stride + 1)}")
    pixels, filters = _unfilter(raw, height, stride, bpp)
    if color_type == 6:
        red = bytes(pixels[0::4])
        if bytes(pixels[1::4]) != red or bytes(pixels[2::4]) != red:
            raise PngError("RGBA image is not grayscale (R, G, B differ)")
        alpha = pixels[3::4]
        if alpha.count(255) != width * height:
            raise PngError("RGBA image has non-opaque alpha")
        gray = red
    else:
        gray = bytes(pixels)
    info = {
        "width": width,
        "height": height,
        "color_type": color_type,
        "idat_chunks": len(idat),
        "ancillary": ancillary,
        "filter_rows": filters,
    }
    return gray, info
