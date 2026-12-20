"""Pure-stdlib decoder for 8-bit grayscale, non-interlaced PNG files.

Used by build (primary decoder). verify.sh uses an independently written
decoder in verify_disp.py and byte-compares the result.
"""
from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PngError(ValueError):
    pass


def read_chunks(data: bytes):
    if data[:8] != PNG_SIGNATURE:
        raise PngError("missing PNG signature")
    pos = 8
    seen_iend = False
    while pos < len(data):
        if pos + 8 > len(data):
            raise PngError("truncated chunk header")
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        if len(body) != length or pos + 12 + length > len(data):
            raise PngError(f"truncated chunk {ctype!r}")
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in chunk {ctype!r}")
        yield ctype, body
        pos += 12 + length
        if ctype == b"IEND":
            seen_iend = True
            break
    if not seen_iend:
        raise PngError("missing IEND")
    if pos != len(data):
        raise PngError("trailing bytes after IEND")


def parse_ihdr(data: bytes) -> dict:
    chunks = read_chunks(data)
    ctype, body = next(chunks)
    if ctype != b"IHDR" or len(body) != 13:
        raise PngError("first chunk is not a valid IHDR")
    width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
    return {
        "width": width,
        "height": height,
        "bit_depth": depth,
        "color_type": color,
        "compression": comp,
        "filter_method": filt,
        "interlace": interlace,
    }


def decode_gray8(data: bytes) -> tuple[int, int, bytes]:
    """Return (width, height, row-major uint8 raster) or raise PngError."""
    width = height = None
    idat = []
    for ctype, body in read_chunks(data):
        if ctype == b"IHDR":
            width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            if (depth, color, comp, filt, interlace) != (8, 0, 0, 0, 0):
                raise PngError(
                    f"unsupported IHDR depth={depth} color={color} comp={comp} "
                    f"filter={filt} interlace={interlace} (need 8/0/0/0/0)"
                )
        elif ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"PLTE":
            raise PngError("palette chunk in grayscale PNG")
    if width is None or not idat:
        raise PngError("missing IHDR or IDAT")
    if width <= 0 or height <= 0:
        raise PngError("zero-sized image")
    dec = zlib.decompressobj()
    raw = dec.decompress(b"".join(idat))
    raw += dec.flush()
    if not dec.eof:
        raise PngError("truncated zlib stream")
    stride = width  # 1 byte per pixel
    if len(raw) != height * (stride + 1):
        raise PngError(f"decompressed size {len(raw)} != {height * (stride + 1)}")
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1 : pos + 1 + stride])
        pos += stride + 1
        if ftype == 0:
            pass
        elif ftype == 1:  # Sub
            for x in range(1, stride):
                line[x] = (line[x] + line[x - 1]) & 0xFF
        elif ftype == 2:  # Up
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 0xFF
        elif ftype == 3:  # Average
            line[0] = (line[0] + (prev[0] >> 1)) & 0xFF
            for x in range(1, stride):
                line[x] = (line[x] + ((line[x - 1] + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            line[0] = (line[0] + prev[0]) & 0xFF
            for x in range(1, stride):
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
            raise PngError(f"invalid filter type {ftype} on row {y}")
        out[y * stride : (y + 1) * stride] = line
        prev = line
    return width, height, bytes(out)
