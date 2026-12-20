"""Independent second PNG decoder for verify.sh (written separately from
png_gray8.py). It reads chunks with a different walker, inflates IDAT
incrementally, and undoes the scanline filters with whole-row operations
where possible, so a bug in the build decoder is unlikely to repeat here.
Supports only 8-bit grayscale, non-interlaced PNGs.
"""
from __future__ import annotations

import struct
import zlib


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def ihdr(data: bytes) -> tuple[int, int, int, int, int, int, int]:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not a PNG")
    if data[12:16] != b"IHDR":
        raise ValueError("IHDR is not the first chunk")
    return struct.unpack(">IIBBBBB", data[16:29])


def decode(data: bytes) -> tuple[int, int, bytes]:
    width, height, depth, color, comp, filt, lace = ihdr(data)
    if (depth, color, comp, filt, lace) != (8, 0, 0, 0, 0):
        raise ValueError("not 8-bit grayscale non-interlaced")
    inflater = zlib.decompressobj()
    raw = bytearray()
    offset = 8
    end_seen = False
    while offset < len(data):
        (length,) = struct.unpack_from(">I", data, offset)
        kind = bytes(data[offset + 4 : offset + 8])
        payload = data[offset + 8 : offset + 8 + length]
        (stored_crc,) = struct.unpack_from(">I", data, offset + 8 + length)
        if zlib.crc32(payload, zlib.crc32(kind)) & 0xFFFFFFFF != stored_crc:
            raise ValueError(f"bad CRC in {kind!r}")
        if kind == b"IDAT":
            raw += inflater.decompress(payload)
        offset += 12 + length
        if kind == b"IEND":
            end_seen = True
            break
    raw += inflater.flush()
    if not end_seen or not inflater.eof or offset != len(data):
        raise ValueError("incomplete PNG or zlib stream")
    row_len = width + 1
    if len(raw) != row_len * height:
        raise ValueError("decompressed size mismatch")
    image = bytearray(width * height)
    zero_row = bytes(width)
    for y in range(height):
        f = raw[y * row_len]
        src = raw[y * row_len + 1 : (y + 1) * row_len]
        up = image[(y - 1) * width : y * width] if y else zero_row
        if f == 0:
            row = bytearray(src)
        elif f == 2:
            row = bytearray((s + u) & 255 for s, u in zip(src, up))
        elif f in (1, 3, 4):
            row = bytearray(width)
            left = 0
            upleft = 0
            for x in range(width):
                u = up[x]
                if f == 1:
                    pred = left
                elif f == 3:
                    pred = (left + u) // 2
                else:
                    pred = _paeth(left, u, upleft)
                left = (src[x] + pred) & 255
                row[x] = left
                upleft = u
        else:
            raise ValueError(f"bad filter {f}")
        image[y * width : (y + 1) * width] = row
    return width, height, bytes(image)
