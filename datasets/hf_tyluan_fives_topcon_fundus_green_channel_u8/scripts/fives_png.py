"""Strict pure-stdlib decoder for the FIVES 2048x2048 8-bit RGB PNGs.

Accepted input: IHDR exactly WIDTH x HEIGHT, bit depth 8, colour type 2 (RGB),
compression 0, filter method 0, interlace 0. Anything else (palette, RGBA,
grey, 16-bit, interlaced) is a DecodeError, never a conversion. Every chunk
CRC is checked; IDAT chunks must be consecutive and are concatenated before a
single zlib inflate that must end exactly at the end of the data; unknown
critical chunks are fatal; ancillary chunks are counted and ignored.

Scanline unfiltering (bpp = 3) uses C-speed paths where the filter allows it:
Sub = per-channel running sums (itertools.accumulate), Up = SWAR byte-wise
addition on big integers; Average and Paeth are plain Python loops. The green
plane (byte 1 of each RGB triple) of each row is kept, row-major, top row
first. verify.py re-implements all of this independently.
"""

from __future__ import annotations

import collections
import itertools
import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
WIDTH = 2048
HEIGHT = 2048
BPP = 3


class DecodeError(ValueError):
    pass


def parse_chunks(png: bytes):
    """Return (ihdr_tuple, idat_bytes, info) after full chunk validation."""
    if png[:8] != PNG_SIGNATURE:
        raise DecodeError("missing PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_closed = False
    ancillary: collections.Counter = collections.Counter()
    first = True
    while True:
        if pos + 12 > len(png):
            raise DecodeError("truncated PNG chunk stream (no IEND)")
        (length,) = struct.unpack_from(">I", png, pos)
        ctype = png[pos + 4 : pos + 8]
        if pos + 12 + length > len(png):
            raise DecodeError(f"chunk {ctype!r} overruns the PNG")
        body = png[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack_from(">I", png, pos + 8 + length)
        if zlib.crc32(body, zlib.crc32(ctype)) & 0xFFFFFFFF != crc:
            raise DecodeError(f"chunk {ctype!r} CRC mismatch")
        pos += 12 + length
        if first:
            if ctype != b"IHDR" or length != 13:
                raise DecodeError("first chunk is not a 13-byte IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
            first = False
            continue
        if ctype == b"IDAT":
            if idat_closed:
                raise DecodeError("IDAT chunks are not consecutive")
            idat.append(body)
        elif ctype == b"IEND":
            if length:
                raise DecodeError("IEND has a body")
            break
        elif ctype in (b"IHDR", b"PLTE"):
            raise DecodeError(f"{ctype!r} chunk not allowed for an RGB image here")
        elif ctype[0:1].isupper():
            raise DecodeError(f"unexpected critical chunk {ctype!r}")
        else:
            ancillary[ctype.decode("latin-1")] += 1
            if idat:
                idat_closed = True
    if pos != len(png):
        raise DecodeError(f"{len(png) - pos} bytes after IEND")
    if not idat:
        raise DecodeError("no IDAT chunk")
    return ihdr, b"".join(idat), {"idat_chunks": len(idat), "ancillary": dict(ancillary)}


def check_ihdr(ihdr, width=WIDTH, height=HEIGHT) -> None:
    if tuple(ihdr) != (width, height, 8, 2, 0, 0, 0):
        raise DecodeError(
            f"IHDR {tuple(ihdr)} is not {width}x{height}, bit depth 8, colour type 2, compression 0, filter 0, interlace 0"
        )


def inflate_exact(idat: bytes, expected: int) -> bytes:
    inflater = zlib.decompressobj()
    raw = inflater.decompress(idat) + inflater.flush()
    if not inflater.eof:
        raise DecodeError("IDAT zlib stream is incomplete")
    if inflater.unused_data:
        raise DecodeError("trailing data after the IDAT zlib stream")
    if len(raw) != expected:
        raise DecodeError(f"inflated image data has {len(raw)} bytes, expected {expected}")
    return raw


_AND255 = (255).__and__


def _swar_add(a: bytes, b: bytes) -> bytes:
    """Byte-wise (a + b) mod 256 using big-integer SWAR arithmetic."""
    n = len(a)
    m7 = int.from_bytes(b"\x7f" * n, "little")
    m8 = int.from_bytes(b"\x80" * n, "little")
    x = int.from_bytes(a, "little")
    y = int.from_bytes(b, "little")
    s = ((x & m7) + (y & m7)) ^ ((x ^ y) & m8)
    return s.to_bytes(n, "little")


def unfilter_rows(raw: bytes, width: int, height: int, bpp: int = BPP):
    """Yield (filter_type, reconstructed_row_bytes) for every scanline."""
    rowlen = width * bpp
    stride = rowlen + 1
    if len(raw) != stride * height:
        raise DecodeError("raw scanline buffer has the wrong length")
    prev = bytes(rowlen)
    for y in range(height):
        start = y * stride
        ftype = raw[start]
        cur = raw[start + 1 : start + stride]
        if ftype == 0:
            row = bytes(cur)
        elif ftype == 1:
            out = bytearray(rowlen)
            for c in range(bpp):
                out[c::bpp] = bytes(map(_AND255, itertools.accumulate(cur[c::bpp])))
            row = bytes(out)
        elif ftype == 2:
            row = _swar_add(cur, prev)
        elif ftype == 3:
            out = bytearray(cur)
            for i in range(bpp):
                out[i] = (out[i] + (prev[i] >> 1)) & 255
            for i in range(bpp, rowlen):
                out[i] = (out[i] + ((out[i - bpp] + prev[i]) >> 1)) & 255
            row = bytes(out)
        elif ftype == 4:
            out = bytearray(cur)
            for i in range(bpp):
                out[i] = (out[i] + prev[i]) & 255
            for i in range(bpp, rowlen):
                a = out[i - bpp]
                b = prev[i]
                c = prev[i - bpp]
                pa = b - c
                pb = a - c
                pc = pa + pb
                if pa < 0:
                    pa = -pa
                if pb < 0:
                    pb = -pb
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                out[i] = (out[i] + pred) & 255
            row = bytes(out)
        else:
            raise DecodeError(f"row {y}: invalid PNG filter type {ftype}")
        yield ftype, row
        prev = row


def decode_green(png: bytes, width: int = WIDTH, height: int = HEIGHT):
    """Decode one RGB PNG and return (green_plane_bytes, info)."""
    ihdr, idat, info = parse_chunks(png)
    check_ihdr(ihdr, width, height)
    raw = inflate_exact(idat, (width * BPP + 1) * height)
    green = bytearray(width * height)
    filters = [0, 0, 0, 0, 0]
    for y, (ftype, row) in enumerate(unfilter_rows(raw, width, height)):
        filters[ftype] += 1
        green[y * width : (y + 1) * width] = row[1::BPP]
    info["filter_rows"] = filters
    return bytes(green), info
