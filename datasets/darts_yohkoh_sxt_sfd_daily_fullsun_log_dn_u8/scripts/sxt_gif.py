#!/usr/bin/env python3
"""Strict pure-stdlib GIF87a/89a reader for the Yohkoh SXT daily SFD images.

Accepted layout only (anything else raises GifError):
  * signature GIF87a or GIF89a, logical screen 512 x 512
  * global colour table present, 256 entries (size field 7), palette MD5 pinned
    by the caller
  * extension blocks (0x21) are skipped (none are expected in GIF87a)
  * exactly one image descriptor: left 0, top 0, 512 x 512, no local colour
    table, not interlaced
  * LZW minimum code size 8
  * trailer 0x3B after the single image (a second image descriptor is refused)

LZW decoding: variable code width 9..12 bits, LSB-first bit packing, clear
code 256 resets the table and the width, end code 257 terminates, the width
grows when the next free table slot reaches 2**width (no early change), the
table freezes at 4096 entries (deferred clear: codes stay 12 bits until the
encoder sends clear), and the KwKwK case (code == next free slot) is handled.
The decoded index stream must be exactly width*height long.

The palette is NEVER applied: the returned bytes are the raw colour-table
indices, which for these files are the SXT log-compressed intensity codes.
"""
import hashlib
import struct

WIDTH = 512
HEIGHT = 512
NPIX = WIDTH * HEIGHT


class GifError(ValueError):
    pass


def lzw_decode(data, min_code_size, expected):
    """Decode a GIF LZW stream (concatenated sub-block payload)."""
    if not 2 <= min_code_size <= 8:
        raise GifError(f"bad LZW minimum code size {min_code_size}")
    clear = 1 << min_code_size
    end = clear + 1
    base = [bytes([i]) for i in range(clear)] + [b"", b""]
    table = list(base)
    size = min_code_size + 1
    mask = (1 << size) - 1
    out = bytearray()
    prev = None
    buf = 0
    nbits = 0
    pos = 0
    n = len(data)
    clears = 0
    saw_end = False
    full_seen = False
    while True:
        while nbits < size:
            if pos >= n:
                break
            buf |= data[pos] << nbits
            pos += 1
            nbits += 8
        if nbits < size:
            break  # data exhausted without end code
        code = buf & mask
        buf >>= size
        nbits -= size
        if code == clear:
            table = list(base)
            size = min_code_size + 1
            mask = (1 << size) - 1
            prev = None
            clears += 1
            continue
        if code == end:
            saw_end = True
            break
        if prev is None:
            if code >= clear:
                raise GifError(f"first code after clear is {code}")
            entry = table[code]
            out += entry
            prev = entry
            continue
        ntab = len(table)
        if code < ntab:
            entry = table[code]
        elif code == ntab:
            entry = prev + prev[:1]  # KwKwK
        else:
            raise GifError(f"LZW code {code} beyond table size {ntab}")
        out += entry
        if ntab < 4096:
            table.append(prev + entry[:1])
            if len(table) == (1 << size) and size < 12:
                size += 1
                mask = (1 << size) - 1
        else:
            full_seen = True
        prev = entry
        if len(out) > expected:
            raise GifError(f"LZW output overruns {expected} pixels")
    if len(out) != expected:
        raise GifError(f"LZW produced {len(out)} pixels, expected {expected}")
    stats = {"clears": clears, "end_code": saw_end, "table_full_seen": full_seen,
             "unused_bytes": n - pos}
    return bytes(out), stats


def decode(raw, palette_md5=None):
    """Return (indices: bytes of length 512*512, info: dict)."""
    if len(raw) < 13 + 768 + 10 + 2:
        raise GifError("file too short")
    sig = raw[:6]
    if sig not in (b"GIF87a", b"GIF89a"):
        raise GifError(f"bad signature {sig!r}")
    w, h, flags, _bg, _aspect = struct.unpack_from("<HHBBB", raw, 6)
    if (w, h) != (WIDTH, HEIGHT):
        raise GifError(f"logical screen {w}x{h}, expected 512x512")
    if not flags & 0x80:
        raise GifError("no global colour table")
    if flags & 0x07 != 7:
        raise GifError(f"global colour table size field {flags & 7}, expected 7 (256)")
    pal = raw[13:13 + 768]
    pmd5 = hashlib.md5(pal).hexdigest()
    if palette_md5 is not None and pmd5 != palette_md5:
        raise GifError(f"palette md5 {pmd5} != pinned {palette_md5}")
    p = 13 + 768
    indices = None
    info = {"signature": sig.decode(), "palette_md5": pmd5, "extensions": 0}
    while True:
        if p >= len(raw):
            raise GifError("missing trailer")
        b = raw[p]
        if b == 0x3B:
            p += 1
            break
        if b == 0x21:
            info["extensions"] += 1
            p += 2
            while True:
                if p >= len(raw):
                    raise GifError("truncated extension")
                ln = raw[p]
                p += 1 + ln
                if ln == 0:
                    break
            continue
        if b != 0x2C:
            raise GifError(f"unexpected block 0x{b:02x} at {p}")
        if indices is not None:
            raise GifError("multi-frame GIF (second image descriptor)")
        left, top, iw, ih, iflags = struct.unpack_from("<HHHHB", raw, p + 1)
        if (left, top, iw, ih) != (0, 0, WIDTH, HEIGHT):
            raise GifError(f"image descriptor {left},{top},{iw}x{ih}")
        if iflags & 0x80:
            raise GifError("local colour table present")
        if iflags & 0x40:
            raise GifError("interlaced image")
        p += 10
        mcs = raw[p]
        p += 1
        if mcs != 8:
            raise GifError(f"LZW minimum code size {mcs}, expected 8")
        chunks = []
        while True:
            if p >= len(raw):
                raise GifError("truncated image data")
            ln = raw[p]
            p += 1
            if ln == 0:
                break
            if p + ln > len(raw):
                raise GifError("truncated sub-block")
            chunks.append(raw[p:p + ln])
            p += ln
        indices, st = lzw_decode(b"".join(chunks), mcs, NPIX)
        info.update(st)
    if indices is None:
        raise GifError("no image descriptor")
    info["trailing_bytes"] = len(raw) - p
    return indices, info


def lzw_encode(indices, min_code_size=8, clear_at_full=True, initial_clear=True):
    """Reference GIF LZW encoder used only by the self-test.

    clear_at_full=False keeps emitting 12-bit codes after the table fills
    (deferred clear), exercising the decoder's frozen-table path.
    """
    clear = 1 << min_code_size
    end = clear + 1
    size = min_code_size + 1
    out = bytearray()
    acc = 0
    nacc = 0

    def put(code):
        nonlocal acc, nacc
        acc |= code << nacc
        nacc += size
        while nacc >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nacc -= 8

    def reset():
        return {bytes([i]): i for i in range(clear)}

    d = reset()
    nxt = end + 1
    if initial_clear:
        put(clear)
    w = b""
    for c in indices:
        wc = w + bytes([c])
        if wc in d:
            w = wc
            continue
        put(d[w])
        if nxt < 4096:
            d[wc] = nxt
            nxt += 1
            # decoder lags one entry behind: widen when the decoder's next
            # free slot (nxt) exceeds the current width
            if nxt - 1 == (1 << size) and size < 12:
                size += 1
        elif clear_at_full:
            put(clear)
            d = reset()
            nxt = end + 1
            size = min_code_size + 1
        w = bytes([c])
    if w:
        put(d[w])
        # account for the decoder adding an entry after this code
        if nxt < 4096 and nxt == (1 << size) and size < 12:
            size += 1
    put(end)
    if nacc:
        out.append(acc & 0xFF)
    return bytes(out)


def build_gif(indices, palette, signature=b"GIF87a", w=WIDTH, h=HEIGHT,
              interlace=False, local_table=False, frames=1, min_code_size=8,
              **enc):
    """Assemble a synthetic GIF (self-test only)."""
    g = bytearray(signature)
    g += struct.pack("<HHBBB", w, h, 0xF7, 0, 0)
    g += palette
    for _ in range(frames):
        fl = (0x40 if interlace else 0) | (0x87 if local_table else 0)
        g += b"\x2c" + struct.pack("<HHHHB", 0, 0, w, h, fl)
        if local_table:
            g += palette
        g.append(min_code_size)
        data = lzw_encode(indices, min_code_size, **enc)
        for i in range(0, len(data), 255):
            blk = data[i:i + 255]
            g.append(len(blk))
            g += blk
        g.append(0)
    g.append(0x3B)
    return bytes(g)
