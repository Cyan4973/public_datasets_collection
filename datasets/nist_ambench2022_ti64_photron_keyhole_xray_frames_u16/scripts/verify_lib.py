"""Independent re-derivation path for verify.sh.

Unlike ambench_lib (central directory -> member), this walks the zip
*sequentially* through local file headers from offset 0, inflates each member
with a streaming decompressor, and reads TIFF pixels by gathering every strip
through its own StripOffsets/StripByteCounts (no contiguity shortcut).
"""
from __future__ import annotations

import struct
import zlib


def walk_local_headers(path, want):
    """Yield (name, data_or_None) for every member in file order.

    `want(name)` decides whether the member is inflated. Only flag-0 members
    (sizes in the local header, no data descriptor) are accepted.
    """
    with open(path, "rb") as fh:
        while True:
            hdr = fh.read(30)
            if len(hdr) < 4:
                raise ValueError("unexpected end of zip before central directory")
            sig = struct.unpack_from("<I", hdr)[0]
            if sig == 0x02014B50:  # central directory reached
                return
            if sig != 0x04034B50 or len(hdr) != 30:
                raise ValueError(f"bad local header at {fh.tell() - len(hdr)}")
            (_s, _v, flags, method, _t, _d, crc, csize, usize, nlen, xlen) = struct.unpack("<IHHHHHIIIHH", hdr)
            if flags & 0x0009:
                raise ValueError("encrypted member or data descriptor not supported")
            name = fh.read(nlen).decode("cp437")
            fh.seek(xlen, 1)
            if not want(name):
                fh.seek(csize, 1)
                yield name, None
                continue
            if method != 8:
                raise ValueError(f"{name}: method {method}, expected deflate")
            dec = zlib.decompressobj(-15)
            parts, left, c = [], csize, 0
            while left:
                chunk = fh.read(min(left, 1 << 20))
                if not chunk:
                    raise ValueError(f"{name}: truncated")
                left -= len(chunk)
                out = dec.decompress(chunk)
                c = zlib.crc32(out, c)
                parts.append(out)
            tail = dec.flush()
            c = zlib.crc32(tail, c)
            parts.append(tail)
            data = b"".join(parts)
            if len(data) != usize or (c & 0xFFFFFFFF) != crc:
                raise ValueError(f"{name}: size/CRC mismatch")
            yield name, data


def tiff_tags(data: bytes) -> dict[int, list[int]]:
    if data[0:2] != b"II" or struct.unpack_from("<H", data, 2)[0] != 42:
        raise ValueError("not II*")
    (ifd,) = struct.unpack_from("<I", data, 4)
    (n,) = struct.unpack_from("<H", data, ifd)
    out = {}
    for i in range(n):
        base = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack_from("<HHI", data, base)
        size = {3: 2, 4: 4}.get(typ)
        if size is None:
            continue
        code = "H" if typ == 3 else "I"
        loc = base + 8 if size * cnt <= 4 else struct.unpack_from("<I", data, base + 8)[0]
        out[tag] = list(struct.unpack_from(f"<{cnt}{code}", data, loc))
    return out


def tiff_pixels(data: bytes) -> tuple[int, int, bytes]:
    t = tiff_tags(data)
    if t.get(258) != [16] or t.get(259) != [1] or t.get(277, [1]) != [1] or t.get(262) != [1]:
        raise ValueError(f"unexpected TIFF format tags {t.get(258)} {t.get(259)} {t.get(277)} {t.get(262)}")
    w, h = t[256][0], t[257][0]
    strips = b"".join(data[o:o + c] for o, c in zip(t[273], t[279]))
    if len(strips) != 2 * w * h:
        raise ValueError("strip bytes do not cover W*H*2")
    return w, h, strips
