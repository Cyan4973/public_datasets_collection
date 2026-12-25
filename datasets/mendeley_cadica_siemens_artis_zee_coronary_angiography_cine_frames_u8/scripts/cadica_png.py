"""PNG decoder A (build side): 8-bit grayscale, non-interlaced, stdlib only.

decode_gray8(data, width, height) -> bytes of width*height uint8 pixels,
top row first. Raises ValueError on anything that is not a well-formed PNG
with exactly the pinned IHDR (bit depth 8, colour type 0, interlace 0).
"""
from __future__ import annotations

import struct
import zlib
from itertools import accumulate

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunks(data: bytes):
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("bad PNG signature")
    pos = 8
    n = len(data)
    while True:
        if pos + 12 > n:
            raise ValueError("truncated PNG chunk")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        end = pos + 8 + length
        if end + 4 > n:
            raise ValueError("truncated PNG chunk body")
        body = data[pos + 8:end]
        (crc,) = struct.unpack(">I", data[end:end + 4])
        if zlib.crc32(ctype + body) != crc:
            raise ValueError(f"PNG chunk CRC mismatch in {ctype!r}")
        pos = end + 4
        if ctype == b"IEND" and pos != n:
            raise ValueError("data after IEND")
        yield ctype, body
        if ctype == b"IEND":
            return


def _idat(data: bytes, width: int, height: int) -> bytes:
    parts = []
    seen_ihdr = False
    idat_closed = False
    for i, (ctype, body) in enumerate(_chunks(data)):
        if i == 0:
            if ctype != b"IHDR" or len(body) != 13:
                raise ValueError("first chunk is not a 13-byte IHDR")
            w, h, bd, ct, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            if (w, h, bd, ct, comp, filt, inter) != (width, height, 8, 0, 0, 0, 0):
                raise ValueError(f"IHDR {w}x{h} bd{bd} ct{ct} comp{comp} filt{filt} il{inter} "
                                 f"!= {width}x{height} bd8 ct0 comp0 filt0 il0")
            seen_ihdr = True
            continue
        if ctype == b"IDAT":
            if idat_closed:
                raise ValueError("non-consecutive IDAT chunks")
            parts.append(body)
        else:
            if parts:
                idat_closed = True
            if ctype == b"IEND":
                break
            if ctype in (b"IHDR", b"PLTE", b"tRNS"):
                raise ValueError(f"unexpected chunk {ctype!r} for 8-bit grayscale")
            if not (ctype[0] & 0x20):
                raise ValueError(f"unknown critical chunk {ctype!r}")
    if not seen_ihdr or not parts:
        raise ValueError("missing IHDR or IDAT")
    return b"".join(parts)


def decode_gray8(data: bytes, width: int, height: int) -> bytes:
    zdata = _idat(data, width, height)
    d = zlib.decompressobj()
    raw = d.decompress(zdata)
    raw += d.flush()
    if not d.eof:
        raise ValueError("truncated zlib stream")
    if d.unused_data:
        raise ValueError("trailing bytes after the zlib stream")
    stride = width + 1
    if len(raw) != stride * height:
        raise ValueError(f"inflated {len(raw)} bytes, expected {stride * height}")
    m7 = int.from_bytes(b"\x7f" * width, "little")
    m8 = int.from_bytes(b"\x80" * width, "little")
    prev = bytes(width)
    rows = []
    for y in range(height):
        base = y * stride
        ft = raw[base]
        line = raw[base + 1:base + stride]
        if ft == 0:
            cur = line
        elif ft == 1:
            cur = bytes(accumulate(line, lambda a, b: (a + b) & 255))
        elif ft == 2:
            x = int.from_bytes(line, "little")
            p = int.from_bytes(prev, "little")
            cur = (((x & m7) + (p & m7)) ^ ((x ^ p) & m8)).to_bytes(width, "little")
        elif ft == 3:
            out = bytearray(width)
            left = 0
            for i in range(width):
                left = (line[i] + ((left + prev[i]) >> 1)) & 255
                out[i] = left
            cur = bytes(out)
        elif ft == 4:
            out = bytearray(width)
            left = 0
            upleft = 0
            for i in range(width):
                up = prev[i]
                pa = up - upleft
                pb = left - upleft
                pc = pa + pb
                if pa < 0:
                    pa = -pa
                if pb < 0:
                    pb = -pb
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pred = left
                elif pb <= pc:
                    pred = up
                else:
                    pred = upleft
                left = (line[i] + pred) & 255
                out[i] = left
                upleft = up
            cur = bytes(out)
        else:
            raise ValueError(f"invalid PNG filter type {ft} on row {y}")
        rows.append(cur)
        prev = cur
    return b"".join(rows)
