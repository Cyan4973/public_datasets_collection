#!/usr/bin/env python3
"""Strict pure-stdlib decoder for CANOE Oculus M3000d sonar PNGs (build side).

Accepts only non-interlaced 8-bit grayscale PNGs (colour type 0, bit depth 8,
compression 0, filter 0, interlace 0). Chunk CRCs are checked, IDAT chunks
must be consecutive, PLTE/tRNS/unknown critical chunks are rejected, the zlib
stream must end exactly and inflate to height * (width + 1) bytes, and the
five scanline filters (0 none, 1 sub, 2 up, 3 average, 4 Paeth) are undone
row by row.
"""
from __future__ import annotations

import struct
import zlib

PNG_SIG = b"\x89PNG\r\n\x1a\n"
FRAME_WIDTH = 512   # beams (azimuth columns)
FRAME_HEIGHT = 380  # 2 bearing rows + 378 range bins
HEADER_ROWS = 2
RANGE_BINS = FRAME_HEIGHT - HEADER_ROWS


class PngError(ValueError):
    pass


def read_ihdr(data: bytes) -> tuple[int, int, int, int, int, int, int]:
    """Return (width, height, bit_depth, colour_type, compression, filter, interlace)."""
    if len(data) < 33 or data[:8] != PNG_SIG:
        raise PngError("missing PNG signature")
    length, kind = struct.unpack(">I4s", data[8:16])
    if kind != b"IHDR" or length != 13:
        raise PngError("first chunk is not a 13-byte IHDR")
    body = data[16:29]
    crc = struct.unpack(">I", data[29:33])[0]
    if zlib.crc32(b"IHDR" + body) & 0xFFFFFFFF != crc:
        raise PngError("IHDR CRC mismatch")
    return struct.unpack(">IIBBBBB", body)


def iter_chunks(data: bytes):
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
        crc = struct.unpack(">I", data[end - 4:end])[0]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {kind!r}")
        if kind == b"IEND" and end != n:
            raise PngError("trailing bytes after IEND")
        yield kind, body
        pos = end
        if kind == b"IEND":
            return
    raise PngError("missing IEND")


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


def unfilter(raw: bytes, width: int, height: int) -> bytearray:
    """Undo PNG filters for 1 byte per pixel."""
    stride = width + 1
    if len(raw) != stride * height:
        raise PngError(f"inflated length {len(raw)} != {stride * height}")
    out = bytearray(width * height)
    prev = bytearray(width)
    for y in range(height):
        ftype = raw[y * stride]
        line = bytearray(raw[y * stride + 1:(y + 1) * stride])
        if ftype == 0:
            pass
        elif ftype == 1:
            for x in range(1, width):
                line[x] = (line[x] + line[x - 1]) & 0xFF
        elif ftype == 2:
            for x in range(width):
                line[x] = (line[x] + prev[x]) & 0xFF
        elif ftype == 3:
            line[0] = (line[0] + (prev[0] >> 1)) & 0xFF
            for x in range(1, width):
                line[x] = (line[x] + ((line[x - 1] + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            line[0] = (line[0] + prev[0]) & 0xFF
            for x in range(1, width):
                line[x] = (line[x] + _paeth(line[x - 1], prev[x], prev[x - 1])) & 0xFF
        else:
            raise PngError(f"bad filter type {ftype} on row {y}")
        out[y * width:(y + 1) * width] = line
        prev = line
    return out


def decode_gray8(data: bytes, width: int | None = None, height: int | None = None) -> tuple[int, int, bytearray]:
    w, h, depth, ctype, comp, filt, inter = read_ihdr(data)
    if (depth, ctype, comp, filt, inter) != (8, 0, 0, 0, 0):
        raise PngError(f"unsupported IHDR depth={depth} colour={ctype} comp={comp} filter={filt} interlace={inter}")
    if width is not None and w != width:
        raise PngError(f"width {w} != {width}")
    if height is not None and h != height:
        raise PngError(f"height {h} != {height}")
    if w == 0 or h == 0:
        raise PngError("empty image")
    idat = []
    seen_idat = False
    idat_closed = False
    first = True
    for kind, body in iter_chunks(data):
        if first:
            if kind != b"IHDR":
                raise PngError("IHDR not first")
            first = False
            continue
        if kind == b"IDAT":
            if idat_closed:
                raise PngError("non-consecutive IDAT chunks")
            seen_idat = True
            idat.append(body)
            continue
        if seen_idat:
            idat_closed = True
        if kind == b"IEND":
            break
        if kind in (b"PLTE", b"tRNS", b"IHDR"):
            raise PngError(f"unexpected {kind!r} chunk")
        if not (kind[0] & 0x20):
            raise PngError(f"unknown critical chunk {kind!r}")
    if not seen_idat:
        raise PngError("no IDAT")
    d = zlib.decompressobj()
    raw = d.decompress(b"".join(idat), h * (w + 1) + 1)
    if not d.eof or d.unconsumed_tail or d.unused_data:
        raise PngError("zlib stream did not end exactly")
    return w, h, unfilter(raw, w, h)


def split_frame(pixels: bytes) -> tuple[list[int], bytes]:
    """Return (bearing int16 per beam, range-bin payload rows 2..379)."""
    if len(pixels) != FRAME_WIDTH * FRAME_HEIGHT:
        raise PngError("frame has wrong pixel count")
    lo = pixels[0:FRAME_WIDTH]
    hi = pixels[FRAME_WIDTH:2 * FRAME_WIDTH]
    bearings = []
    for x in range(FRAME_WIDTH):
        v = lo[x] | (hi[x] << 8)
        bearings.append(v - 0x10000 if v & 0x8000 else v)
    return bearings, bytes(pixels[HEADER_ROWS * FRAME_WIDTH:])


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        data = open(p, "rb").read()
        w, h, px = decode_gray8(data)
        b, payload = split_frame(px)
        hist = [0] * 256
        for v in payload:
            hist[v] += 1
        print(p, w, h, "bearing[0,255,256,511]=", b[0], b[255], b[256], b[511],
              "zero=%.4f" % (hist[0] / len(payload)), "sat254+=%.4f" % ((hist[254] + hist[255]) / len(payload)),
              "distinct=", sum(1 for c in hist if c), "top=", sorted(range(256), key=lambda i: -hist[i])[:10])
