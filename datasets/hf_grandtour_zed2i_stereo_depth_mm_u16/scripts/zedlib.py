"""Shared helpers for hf_grandtour_zed2i_stereo_depth_mm_u16 (pure stdlib).

- find_member(window, ...): resynchronise to the first complete tar member
  named zed2i_depth_image/<digits>.png inside a byte window that starts on a
  512-byte boundary of the tar. Candidate headers must carry the ustar magic
  AND a valid header checksum; a pax extended header ('x') directly before
  the real header is parsed and its path/size overrides are honoured.
- decode_png_gray16(data): non-interlaced 16-bit grayscale PNG -> list of
  uint16 values (big-endian source samples), filter types 0-4, bpp = 2,
  chunk CRCs checked.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from array import array

BLOCK = 512
MEMBER_RE = re.compile(r"^(?:\./)?zed2i_depth_image/(\d{6})\.png$")
WIDTH, HEIGHT = 1920, 1080
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _octal(field: bytes) -> int:
    s = field.split(b"\0", 1)[0].strip(b" \0")
    if not s:
        return 0
    if field[0] & 0x80:  # GNU base-256
        raise ValueError("base-256 numeric field not expected")
    return int(s, 8)


def parse_header(block: bytes) -> dict | None:
    """Return the parsed ustar header or None if the block is not a valid one."""
    if len(block) < BLOCK or block[257:262] != b"ustar":
        return None
    try:
        stored = _octal(block[148:156])
    except ValueError:
        return None
    calc = sum(block[:148]) + 8 * 32 + sum(block[156:512])
    if stored != calc:
        return None
    try:
        size = _octal(block[124:136])
    except ValueError:
        return None
    name = block[0:100].split(b"\0", 1)[0]
    prefix = block[345:500].split(b"\0", 1)[0] if block[257:263] == b"ustar\0" else b""
    full = (prefix + b"/" + name) if prefix else name
    return {"name": full.decode("utf-8", "replace"), "size": size, "type": block[156:157]}


def parse_pax(data: bytes) -> dict:
    out = {}
    pos = 0
    while pos < len(data):
        sp = data.index(b" ", pos)
        ln = int(data[pos:sp])
        rec = data[sp + 1:pos + ln]
        if not rec.endswith(b"\n"):
            raise ValueError("bad pax record")
        k, v = rec[:-1].split(b"=", 1)
        out[k.decode()] = v.decode("utf-8", "replace")
        pos += ln
    return out


def find_member(win: bytes, start_block: int = 0):
    """First complete depth-PNG member in `win` (win[0] is 512-aligned in the tar).

    Returns dict(name, header_offset, data_offset, size, pax) or None.
    """
    n = len(win)
    off = start_block * BLOCK
    pending_pax = None  # (pax dict, offset of the block right after the pax data)
    while off + BLOCK <= n:
        h = parse_header(win[off:off + BLOCK])
        if h is None:
            off += BLOCK
            pending_pax = None
            continue
        dsz = h["size"]
        dstart = off + BLOCK
        dend = dstart + dsz
        nxt = dstart + ((dsz + BLOCK - 1) // BLOCK) * BLOCK
        if h["type"] in (b"x", b"g"):
            if dend > n:
                return None  # pax data cut off; later members are not reachable either
            pax = parse_pax(win[dstart:dend]) if h["type"] == b"x" else None
            pending_pax = (pax, nxt) if pax is not None else None
            off = nxt
            continue
        if h["type"] in (b"0", b"\0"):
            pax = pending_pax[0] if pending_pax and pending_pax[1] == off else {}
            name = pax.get("path", h["name"])
            size = int(pax["size"]) if "size" in pax else dsz
            dend = dstart + size
            nxt = dstart + ((size + BLOCK - 1) // BLOCK) * BLOCK
            if MEMBER_RE.match(name):
                if dend > n:
                    return None  # member cut off by the window: caller widens
                return {"name": name[2:] if name.startswith("./") else name,
                        "header_offset": off, "data_offset": dstart, "size": size,
                        "pax": bool(pax)}
            off = nxt
            pending_pax = None
            continue
        off = nxt
        pending_pax = None
    return None


def png_chunks(data: bytes):
    if data[:8] != PNG_SIG:
        raise ValueError("not a PNG")
    pos = 8
    while pos + 12 <= len(data):
        ln = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        if len(body) != ln:
            raise ValueError("truncated chunk")
        crc = struct.unpack_from(">I", data, pos + 8 + ln)[0]
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise ValueError(f"CRC mismatch in {ctype!r}")
        yield ctype, body
        pos += 12 + ln
        if ctype == b"IEND":
            return
    raise ValueError("missing IEND")


def decode_png_gray16(data: bytes, expect=(WIDTH, HEIGHT)) -> array:
    """Decode to array('H') of native-order values (row-major)."""
    ihdr = None
    idat = []
    for ctype, body in png_chunks(data):
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
    if ihdr is None:
        raise ValueError("missing IHDR")
    w, h, bd, ct, comp, filt, inter = ihdr
    if (bd, ct, comp, filt, inter) != (16, 0, 0, 0, 0):
        raise ValueError(f"unexpected IHDR {ihdr}")
    if expect is not None and (w, h) != tuple(expect):
        raise ValueError(f"unexpected size {w}x{h}")
    raw = zlib.decompress(b"".join(idat))
    bpp = 2
    stride = w * bpp
    if len(raw) != (stride + 1) * h:
        raise ValueError(f"inflated size {len(raw)} != {(stride + 1) * h}")
    out = bytearray(h * stride)
    prev = bytes(stride)
    p = 0
    for y in range(h):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ft == 0:
            pass
        elif ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:
            line = bytearray((a + b) & 0xFF for a, b in zip(line, prev))
        elif ft == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                line[i] = (line[i] + pr) & 0xFF
        else:
            raise ValueError(f"bad filter type {ft} on row {y}")
        out[y * stride:(y + 1) * stride] = line
        prev = bytes(line)
    vals = array("H")
    vals.frombytes(bytes(out))
    if sys.byteorder == "little":
        vals.byteswap()  # PNG samples are big-endian
    return vals
