#!/usr/bin/env python3
"""Independent decoder used by verify (different chunk walk and flat-buffer
unfilter from fomo_png.py). Returns the 400 x 6848 power bytes and the
per-row metadata tuples."""
import struct
import zlib

SIG = bytes([137, 80, 78, 71, 13, 10, 26, 10])


def idat_and_header(buf):
    if buf[:8] != SIG:
        raise ValueError("not a PNG")
    view = memoryview(buf)
    off = 8
    header = None
    parts = []
    order = []
    while True:
        if off + 12 > len(buf):
            raise ValueError("truncated PNG (no IEND)")
        n = int.from_bytes(view[off:off + 4], "big")
        kind = bytes(view[off + 4:off + 8])
        payload = bytes(view[off + 8:off + 8 + n])
        crc = int.from_bytes(view[off + 8 + n:off + 12 + n], "big")
        if len(payload) != n or zlib.crc32(payload, zlib.crc32(kind)) != crc:
            raise ValueError(f"bad chunk {kind!r}")
        order.append(kind)
        if kind == b"IHDR":
            header = struct.unpack(">2I5B", payload)
        elif kind == b"IDAT":
            parts.append(payload)
        elif kind == b"IEND":
            off += 12 + n
            break
        elif kind[0] < 97:  # upper-case first letter: critical
            raise ValueError(f"critical chunk {kind!r}")
        off += 12 + n
    if off != len(buf) or order[0] != b"IHDR":
        raise ValueError("bad chunk layout")
    first = order.index(b"IDAT")
    last = len(order) - 1 - order[::-1].index(b"IDAT")
    if any(k != b"IDAT" for k in order[first:last + 1]):
        raise ValueError("IDAT run interrupted")
    return header, b"".join(parts)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def unfilter_flat(raw, w, h):
    stride = w + 1
    if len(raw) != h * stride:
        raise ValueError(f"inflated {len(raw)} bytes, expected {h * stride}")
    out = bytearray(w * h)
    for y in range(h):
        f = raw[y * stride]
        src = y * stride + 1
        dst = y * w
        up = dst - w
        for x in range(w):
            v = raw[src + x]
            a = out[dst + x - 1] if x > 0 else 0
            b = out[up + x] if y > 0 else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) // 2
            elif f == 4:
                c = out[up + x - 1] if (x > 0 and y > 0) else 0
                pred = paeth(a, b, c)
            else:
                raise ValueError(f"filter {f}")
            out[dst + x] = (v + pred) % 256
    return out


def decode(buf, expect_wh=(6859, 400), meta_cols=11):
    header, z = idat_and_header(buf)
    w, h, depth, color, comp, filt, lace = header
    if expect_wh is not None and (w, h) != tuple(expect_wh):
        raise ValueError(f"size {w}x{h}")
    if (depth, color, comp, filt, lace) != (8, 0, 0, 0, 0):
        raise ValueError(f"format {header}")
    d = zlib.decompressobj()
    raw = d.decompress(z) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError("zlib stream end")
    img = unfilter_flat(raw, w, h)
    power = bytearray()
    meta = []
    for y in range(h):
        row = img[y * w:(y + 1) * w]
        if meta_cols >= 11:
            meta.append((int.from_bytes(row[0:8], "little", signed=True),
                         int.from_bytes(row[8:10], "little"), row[10]))
        power += row[meta_cols:]
    return (w, h), bytes(power), meta, bytes(img)
