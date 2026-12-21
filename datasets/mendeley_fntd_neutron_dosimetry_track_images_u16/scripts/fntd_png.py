"""Decoder A: strict pure-stdlib decoder for 16-bit greyscale, non-interlaced
PNGs. Returns the raster as little-endian uint16 bytes (row-major, top row
first). The dominant Up filter is undone with a SWAR big-integer byte-wise
addition; Sub/Average/Paeth use per-byte loops."""
from __future__ import annotations

import struct
import zlib

SIG = b"\x89PNG\r\n\x1a\n"
_MASKS: dict[int, tuple[int, int]] = {}


class PngError(ValueError):
    pass


def _masks(n: int) -> tuple[int, int]:
    m = _MASKS.get(n)
    if m is None:
        m = (int.from_bytes(b"\x7f" * n, "big"), int.from_bytes(b"\x80" * n, "big"))
        _MASKS[n] = m
    return m


def add_mod256(a: bytes, b: bytes) -> bytes:
    """Byte-wise (a + b) mod 256 over equal-length byte strings."""
    n = len(a)
    lo, hi = _masks(n)
    x = int.from_bytes(a, "big")
    y = int.from_bytes(b, "big")
    return (((x & lo) + (y & lo)) ^ ((x ^ y) & hi)).to_bytes(n, "big")


def decode_gray16(png: bytes, expect_w: int | None = None, expect_h: int | None = None) -> tuple[int, int, bytes, list]:
    """Return (width, height, little-endian uint16 bytes, filter histogram)."""
    if png[:8] != SIG:
        raise PngError("missing PNG signature")
    pos = 8
    n = len(png)
    ihdr = None
    idat = []
    idat_done = False
    seen_iend = False
    first = True
    while pos < n:
        if pos + 12 > n:
            raise PngError("truncated chunk")
        ln = struct.unpack_from(">I", png, pos)[0]
        ctype = png[pos + 4:pos + 8]
        if pos + 12 + ln > n:
            raise PngError(f"truncated {ctype!r} chunk")
        cdata = png[pos + 8:pos + 8 + ln]
        crc = struct.unpack_from(">I", png, pos + 8 + ln)[0]
        if zlib.crc32(ctype + cdata) != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        pos += 12 + ln
        if first:
            if ctype != b"IHDR":
                raise PngError("IHDR is not the first chunk")
            first = False
        if ctype == b"IHDR":
            if ihdr is not None or ln != 13:
                raise PngError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", cdata)
        elif ctype == b"IDAT":
            if idat_done:
                raise PngError("non-consecutive IDAT chunks")
            idat.append(cdata)
        elif ctype == b"IEND":
            seen_iend = True
            if ln != 0 or pos != n:
                raise PngError("IEND not empty or data after IEND")
            break
        else:
            if idat:
                idat_done = True
            if not (ctype[0] & 0x20):
                raise PngError(f"unexpected critical chunk {ctype!r}")
            # ancillary chunks (tIME observed) are skipped
        if ctype != b"IDAT" and idat:
            idat_done = True
    if not seen_iend:
        raise PngError("missing IEND")
    if ihdr is None or not idat:
        raise PngError("missing IHDR or IDAT")
    width, height, depth, ctype_, comp, filt, interlace = ihdr
    if (depth, ctype_, comp, filt, interlace) != (16, 0, 0, 0, 0):
        raise PngError(f"unsupported IHDR depth={depth} colour={ctype_} comp={comp} filter={filt} interlace={interlace}")
    if width == 0 or height == 0:
        raise PngError("empty image")
    if expect_w is not None and (width, height) != (expect_w, expect_h):
        raise PngError(f"size {width}x{height} != {expect_w}x{expect_h}")
    d = zlib.decompressobj()
    raw = d.decompress(b"".join(idat)) + d.flush()
    if not d.eof or d.unused_data:
        raise PngError("zlib stream incomplete or trailing data")
    stride = width * 2
    if len(raw) != height * (stride + 1):
        raise PngError(f"raw length {len(raw)} != {height * (stride + 1)}")
    rows = []
    prev = bytes(stride)
    hist = [0, 0, 0, 0, 0]
    p = 0
    for _y in range(height):
        ft = raw[p]
        line = raw[p + 1:p + 1 + stride]
        p += stride + 1
        if ft == 0:
            cur = line
        elif ft == 2:
            cur = add_mod256(line, prev)
        elif ft == 1:
            b = bytearray(line)
            for i in range(2, stride):
                b[i] = (b[i] + b[i - 2]) & 0xFF
            cur = bytes(b)
        elif ft == 3:
            b = bytearray(line)
            for i in range(stride):
                left = b[i - 2] if i >= 2 else 0
                b[i] = (b[i] + ((left + prev[i]) >> 1)) & 0xFF
            cur = bytes(b)
        elif ft == 4:
            b = bytearray(line)
            for i in range(stride):
                a = b[i - 2] if i >= 2 else 0
                up = prev[i]
                c = prev[i - 2] if i >= 2 else 0
                pa = abs(up - c)
                pb = abs(a - c)
                pc = abs(a + up - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (up if pb <= pc else c)
                b[i] = (b[i] + pr) & 0xFF
            cur = bytes(b)
        else:
            raise PngError(f"bad filter type {ft}")
        hist[ft] += 1
        rows.append(cur)
        prev = cur
    be = b"".join(rows)
    # big-endian samples -> little-endian: swap each byte pair
    le = bytearray(len(be))
    le[0::2] = be[1::2]
    le[1::2] = be[0::2]
    return width, height, bytes(le), hist
