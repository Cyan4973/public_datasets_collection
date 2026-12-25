#!/usr/bin/env python3
"""Independent second decoder used by verify.sh (shares no code with rs1_cog.py).

Differences from rs1_cog.py on purpose: IFD0 is read by looking up only the
needed tags with a direct entry scan; LZW codes are read by absolute bit
position from a 3-byte big-endian window (no shift register); the code table
tracks an explicit next-code counter; tiles are placed through memoryview
slices. Empty tiles (TileByteCount 0) are zeros.
"""
from __future__ import annotations

import struct


class DecodeError(ValueError):
    pass


def lzw_decode(data: bytes, expected: int) -> bytes:
    nbytes = len(data)
    padded = bytes(data) + b"\x00\x00\x00"
    strings = [bytes((i,)) for i in range(256)] + [b"", b""]
    next_code = 258
    width = 9
    bitpos = 0
    limit_bits = nbytes * 8
    out = bytearray()
    old = -1
    while len(out) < expected:
        if bitpos + width > limit_bits:
            raise DecodeError("LZW stream exhausted before the tile was complete")
        b = bitpos >> 3
        window = (padded[b] << 16) | (padded[b + 1] << 8) | padded[b + 2]
        code = (window >> (24 - (bitpos & 7) - width)) & ((1 << width) - 1)
        bitpos += width
        if code == 256:
            strings = strings[:258]
            next_code = 258
            width = 9
            old = -1
            continue
        if code == 257:
            raise DecodeError("LZW EOI before the tile was complete")
        if old < 0:
            if code >= 256:
                raise DecodeError("LZW code after ClearCode is not a literal")
            cur = strings[code]
        else:
            if code < next_code:
                cur = strings[code]
                new = strings[old] + cur[:1]
            elif code == next_code:
                new = strings[old] + strings[old][:1]
                cur = new
            else:
                raise DecodeError(f"LZW code {code} > next code {next_code}")
            if next_code >= 4096:
                raise DecodeError("LZW table full")
            strings.append(new)
            next_code += 1
            # early change: switch when next_code reaches 2**width - 1
            if next_code == (1 << width) - 1 and width < 12:
                width += 1
        out += cur
        old = code
    del out[expected:]
    return bytes(out)


def _ifd0_tags(data: bytes, wanted: set[int]) -> dict:
    if data[:4] != b"II*\x00":
        raise DecodeError("not a classic little-endian TIFF")
    (ifd,) = struct.unpack_from("<I", data, 4)
    (n,) = struct.unpack_from("<H", data, ifd)
    sizes = {3: 2, 4: 4}
    tags = {}
    for k in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", data, ifd + 2 + 12 * k)
        if tag not in wanted:
            continue
        if typ not in sizes:
            raise DecodeError(f"tag {tag} has unexpected type {typ}")
        sz = sizes[typ] * cnt
        src = data[ifd + 10 + 12 * k:ifd + 14 + 12 * k] if sz <= 4 else data[val:val + sz]
        if len(src) < sz:
            raise DecodeError(f"tag {tag} truncated")
        tags[tag] = list(struct.unpack_from("<" + ("H" if typ == 3 else "I") * cnt, src))
    missing = wanted - set(tags) - {254, 317}
    if missing:
        raise DecodeError(f"IFD0 lacks tags {sorted(missing)}")
    return tags


def decode_file_bytes(data: bytes) -> tuple[tuple[int, int], bytes]:
    t = _ifd0_tags(data, {254, 256, 257, 258, 259, 317, 322, 323, 324, 325})
    if t.get(254, [0]) != [0] or t[258] != [8] or t[259] != [5] or t.get(317, [1]) != [1]:
        raise DecodeError("IFD0 is not full-resolution uint8 LZW without predictor")
    w, h, tw, th = t[256][0], t[257][0], t[322][0], t[323][0]
    across = -(-w // tw)
    down = -(-h // th)
    offs, cnts = t[324], t[325]
    if len(offs) != across * down or len(cnts) != len(offs):
        raise DecodeError("tile table size mismatch")
    raster = bytearray(w * h)
    view = memoryview(raster)
    for ty in range(down):
        for tx in range(across):
            i = ty * across + tx
            off, cnt = offs[i], cnts[i]
            if cnt == 0:
                continue  # sparse tile: zeros already in place
            if off + cnt > len(data):
                raise DecodeError(f"tile {i} outside the file")
            tile = lzw_decode(data[off:off + cnt], tw * th)
            cw = min(tw, w - tx * tw)
            rows = min(th, h - ty * th)
            for r in range(rows):
                dst = (ty * th + r) * w + tx * tw
                view[dst:dst + cw] = tile[r * tw:r * tw + cw]
    return (h, w), bytes(raster)
