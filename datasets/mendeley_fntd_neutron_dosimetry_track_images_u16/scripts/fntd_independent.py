"""Independent re-derivation path used by verify.sh (written separately from
reader A / decoder A):

* walker B walks the prefix sequentially from offset 0 by local headers,
  finding each member's end from the deflate stream itself (decompressobj
  eof/unused_data) and the following data descriptor, without using the
  central directory for offsets or sizes;
* decoder B parses PNG chunks with memoryview slicing and undoes filters on
  a flat bytearray with list comprehensions and in-place loops, then reads
  the big-endian samples with array('H').byteswap().
"""
from __future__ import annotations

import sys
import zlib
from array import array


def walk_prefix(buf: bytes):
    """Yield (offset, name, crc32, csize, usize, data) for each local entry
    in buf, which must consist exactly of whole entries."""
    mv = memoryview(buf)
    pos = 0
    n = len(buf)
    while pos < n:
        if bytes(mv[pos:pos + 4]) != b"PK\x03\x04":
            raise ValueError(f"walker B: no local header at {pos}")
        flags = int.from_bytes(mv[pos + 6:pos + 8], "little")
        method = int.from_bytes(mv[pos + 8:pos + 10], "little")
        fnl = int.from_bytes(mv[pos + 26:pos + 28], "little")
        exl = int.from_bytes(mv[pos + 28:pos + 30], "little")
        name = bytes(mv[pos + 30:pos + 30 + fnl]).decode("utf-8")
        if method != 8:
            raise ValueError(f"walker B: {name} method {method}")
        start = pos + 30 + fnl + exl
        dec = zlib.decompressobj(wbits=-15)
        chunks = []
        q = start
        fed = 0
        step = 1 << 16
        while not dec.eof:
            if q >= n:
                raise ValueError(f"walker B: {name} deflate runs past prefix")
            piece = mv[q:q + step]
            chunks.append(dec.decompress(piece))
            fed += len(piece)
            q += len(piece)
        data = b"".join(chunks)
        csize = fed - len(dec.unused_data)
        end = start + csize
        if flags & 0x08:
            sig = bytes(mv[end:end + 4])
            if sig != b"PK\x07\x08":
                raise ValueError(f"walker B: {name} missing data descriptor")
            crc = int.from_bytes(mv[end + 4:end + 8], "little")
            dcs = int.from_bytes(mv[end + 8:end + 12], "little")
            dus = int.from_bytes(mv[end + 12:end + 16], "little")
            nxt = end + 16
        else:
            crc = int.from_bytes(mv[pos + 14:pos + 18], "little")
            dcs = int.from_bytes(mv[pos + 18:pos + 22], "little")
            dus = int.from_bytes(mv[pos + 22:pos + 26], "little")
            nxt = end
        if dcs != csize or dus != len(data) or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
            raise ValueError(f"walker B: {name} descriptor/CRC mismatch")
        yield pos, name, crc, csize, dus, data
        pos = nxt


def png16_to_values(png: bytes) -> tuple[int, int, array]:
    """Decoder B: return (width, height, array('H') of native-order values)."""
    mv = memoryview(png)
    if bytes(mv[:8]) != b"\x89PNG\r\n\x1a\n":
        raise ValueError("decoder B: signature")
    i = 8
    chunks = []
    while True:
        length = int.from_bytes(mv[i:i + 4], "big")
        kind = bytes(mv[i + 4:i + 8])
        body = mv[i + 8:i + 8 + length]
        stored = int.from_bytes(mv[i + 8 + length:i + 12 + length], "big")
        if len(body) != length or zlib.crc32(mv[i + 4:i + 8 + length]) != stored:
            raise ValueError(f"decoder B: bad chunk {kind!r}")
        chunks.append((kind, body))
        i += 12 + length
        if kind == b"IEND":
            break
        if i >= len(png):
            raise ValueError("decoder B: no IEND")
    if i != len(png):
        raise ValueError("decoder B: trailing bytes")
    kinds = [k for k, _ in chunks]
    if kinds[0] != b"IHDR" or kinds.count(b"IHDR") != 1:
        raise ValueError("decoder B: IHDR")
    for k in kinds:
        if k not in (b"IHDR", b"IDAT", b"IEND") and k[0:1].isupper():
            raise ValueError(f"decoder B: critical chunk {k!r}")
    idx = [j for j, k in enumerate(kinds) if k == b"IDAT"]
    if not idx or idx != list(range(idx[0], idx[-1] + 1)):
        raise ValueError("decoder B: IDAT missing or split")
    h = bytes(chunks[0][1])
    w = int.from_bytes(h[0:4], "big")
    ht = int.from_bytes(h[4:8], "big")
    if tuple(h[8:13]) != (16, 0, 0, 0, 0):
        raise ValueError(f"decoder B: IHDR fields {tuple(h[8:13])}")
    raw = zlib.decompress(b"".join(bytes(chunks[j][1]) for j in idx))
    rl = 2 * w
    if len(raw) != ht * (rl + 1):
        raise ValueError("decoder B: raw length")
    out = bytearray(ht * rl)
    zero = bytes(rl)
    for y in range(ht):
        f = raw[y * (rl + 1)]
        src = raw[y * (rl + 1) + 1:(y + 1) * (rl + 1)]
        o = y * rl
        up = out[o - rl:o] if y else zero
        if f == 0:
            out[o:o + rl] = src
        elif f == 2:
            out[o:o + rl] = bytes([(s + u) & 255 for s, u in zip(src, up)])
        elif f == 1:
            for x in range(rl):
                out[o + x] = (src[x] + (out[o + x - 2] if x > 1 else 0)) & 255
        elif f == 3:
            for x in range(rl):
                out[o + x] = (src[x] + (((out[o + x - 2] if x > 1 else 0) + up[x]) // 2)) & 255
        elif f == 4:
            for x in range(rl):
                a = out[o + x - 2] if x > 1 else 0
                b = up[x]
                c = up[x - 2] if x > 1 else 0
                est = a + b - c
                da, db, dc = abs(est - a), abs(est - b), abs(est - c)
                if da <= db and da <= dc:
                    pred = a
                elif db <= dc:
                    pred = b
                else:
                    pred = c
                out[o + x] = (src[x] + pred) & 255
        else:
            raise ValueError(f"decoder B: filter {f}")
    vals = array("H")
    vals.frombytes(bytes(out))
    if sys.byteorder == "little":
        vals.byteswap()
    return w, ht, vals
