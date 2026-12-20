#!/usr/bin/env python3
"""Pure-stdlib reader for the swisstopo Swiss Map Raster 25 'komb' GeoTIFFs.

Only what the recipe needs:
  * classic little-endian TIFF (magic 42); BigTIFF (43) and big-endian files
    fail loudly;
  * the first IFD only (the full-resolution image of the COG); overview and
    mask IFDs that follow are never decoded;
  * the IFD0 profile must be: NewSubfileType 0 (or absent), 8 bits per
    sample, 1 sample per pixel, Compression 5 (LZW), Photometric 3 (palette),
    Predictor 1 (or absent), PlanarConfiguration 1, SampleFormat 1 (or
    absent), tiled, with a 3 * 256 entry ColorMap;
  * TIFF 6.0 LZW (MSB-first codes, 9..12 bits, early change, Clear 256,
    EOI 257). Old-style (pre-6.0, LSB-first) LZW fails loudly.

Tiles are assembled row-major and the right/bottom tile padding is cropped,
giving height * width palette indices (uint8), not colours.

Subcommands:
  self-test                 LZW round-trip and synthetic-TIFF tests
  header <tif>              print the IFD0 profile as JSON
"""

from __future__ import annotations

import json
import random
import struct
import sys

TAG_NEWSUBFILE = 254
TAG_WIDTH = 256
TAG_HEIGHT = 257
TAG_BPS = 258
TAG_COMPRESSION = 259
TAG_PHOTOMETRIC = 262
TAG_SPP = 277
TAG_PLANAR = 284
TAG_PREDICTOR = 317
TAG_COLORMAP = 320
TAG_TILE_W = 322
TAG_TILE_H = 323
TAG_TILE_OFFSETS = 324
TAG_TILE_COUNTS = 325
TAG_SAMPLEFORMAT = 339

TYPE_FMT = {1: ("B", 1), 2: ("B", 1), 3: ("H", 2), 4: ("I", 4), 6: ("b", 1),
            7: ("B", 1), 8: ("h", 2), 9: ("i", 4), 11: ("f", 4), 12: ("d", 8),
            16: ("Q", 8)}


class TiffError(Exception):
    pass


def read_ifd0(read_at, file_size: int | None = None) -> dict:
    """Parse the first IFD. ``read_at(offset, length)`` returns bytes."""
    head = read_at(0, 8)
    if len(head) < 8:
        raise TiffError("file shorter than a TIFF header")
    if head[:2] == b"MM":
        raise TiffError("big-endian TIFF is not supported")
    if head[:2] != b"II":
        raise TiffError(f"not a TIFF byte-order mark: {head[:2]!r}")
    magic = struct.unpack_from("<H", head, 2)[0]
    if magic == 43:
        raise TiffError("BigTIFF (magic 43) is not supported")
    if magic != 42:
        raise TiffError(f"bad TIFF magic {magic}")
    ifd_off = struct.unpack_from("<I", head, 4)[0]
    n = struct.unpack("<H", read_at(ifd_off, 2))[0]
    raw = read_at(ifd_off + 2, 12 * n + 4)
    if len(raw) != 12 * n + 4:
        raise TiffError("truncated IFD0")
    tags: dict[int, tuple] = {}
    for i in range(n):
        tag, typ, count, val = struct.unpack_from("<HHI4s", raw, 12 * i)
        if typ not in TYPE_FMT:
            continue
        fmt, size = TYPE_FMT[typ]
        nbytes = size * count
        if nbytes <= 4:
            data = val[:nbytes]
        else:
            off = struct.unpack("<I", val)[0]
            if file_size is not None and off + nbytes > file_size:
                raise TiffError(f"tag {tag} data beyond end of file")
            data = read_at(off, nbytes)
            if len(data) != nbytes:
                raise TiffError(f"truncated data for tag {tag}")
        tags[tag] = struct.unpack(f"<{count}{fmt}", data)
    next_ifd = struct.unpack_from("<I", raw, 12 * n)[0]

    def one(tag, default=None):
        if tag not in tags:
            if default is None:
                raise TiffError(f"IFD0 lacks required tag {tag}")
            return default
        return tags[tag][0]

    prof = {
        "new_subfile_type": one(TAG_NEWSUBFILE, 0),
        "width": one(TAG_WIDTH),
        "height": one(TAG_HEIGHT),
        "bits_per_sample": list(tags.get(TAG_BPS, (1,))),
        "compression": one(TAG_COMPRESSION, 1),
        "photometric": one(TAG_PHOTOMETRIC),
        "samples_per_pixel": one(TAG_SPP, 1),
        "planar_config": one(TAG_PLANAR, 1),
        "predictor": one(TAG_PREDICTOR, 1),
        "sample_format": one(TAG_SAMPLEFORMAT, 1),
        "tile_width": one(TAG_TILE_W, 0),
        "tile_height": one(TAG_TILE_H, 0),
        "colormap_len": len(tags.get(TAG_COLORMAP, ())),
        "next_ifd": next_ifd,
    }
    prof["tile_offsets"] = list(tags.get(TAG_TILE_OFFSETS, ()))
    prof["tile_byte_counts"] = list(tags.get(TAG_TILE_COUNTS, ()))
    prof["colormap"] = list(tags.get(TAG_COLORMAP, ()))
    return prof


def check_profile(prof: dict) -> None:
    want = {
        "new_subfile_type": 0, "bits_per_sample": [8], "compression": 5,
        "photometric": 3, "samples_per_pixel": 1, "planar_config": 1,
        "predictor": 1, "sample_format": 1, "colormap_len": 768,
    }
    for key, val in want.items():
        if prof[key] != val:
            raise TiffError(f"IFD0 {key}={prof[key]!r}, expected {val!r}")
    tw, th = prof["tile_width"], prof["tile_height"]
    if tw <= 0 or th <= 0:
        raise TiffError("IFD0 is not tiled")
    across = -(-prof["width"] // tw)
    down = -(-prof["height"] // th)
    if len(prof["tile_offsets"]) != across * down or len(prof["tile_byte_counts"]) != across * down:
        raise TiffError("tile offset/byte-count arrays do not match the tile grid")
    if any(c == 0 for c in prof["tile_byte_counts"]):
        raise TiffError("sparse (zero-length) tiles present; refusing to invent fill values")


def lzw_decode(data: bytes, expected: int) -> bytes:
    """TIFF 6.0 LZW: MSB-first, 9..12-bit codes, early change, 256/257."""
    if len(data) >= 2 and data[0] == 0 and (data[1] & 0x01):
        raise TiffError("old-style (LSB-first) TIFF LZW is not supported")
    d = bytes(data) + b"\0\0\0\0"
    nbits = 8 * len(data)
    base = [bytes((i,)) for i in range(256)] + [b"", b""]
    table = list(base)
    append = table.append
    out = bytearray()
    width = 9
    mask = 511
    limit = 511  # table length at which the width grows (early change)
    bitpos = 0
    prev = None
    while bitpos + width <= nbits:
        p = bitpos >> 3
        code = (((d[p] << 16) | (d[p + 1] << 8) | d[p + 2]) >> (24 - (bitpos & 7) - width)) & mask
        bitpos += width
        if code == 256:
            del table[258:]
            append = table.append
            width, mask, limit = 9, 511, 511
            prev = None
            continue
        if code == 257:
            break
        if prev is None:
            if code > 255:
                raise TiffError(f"LZW first code after clear is {code}")
            entry = table[code]
            out += entry
            prev = entry
            continue
        n = len(table)
        if code < n:
            entry = table[code]
            append(prev + entry[:1])
        elif code == n:
            entry = prev + prev[:1]
            append(entry)
        else:
            raise TiffError(f"LZW code {code} beyond table size {n}")
        out += entry
        prev = entry
        if len(table) >= limit and width < 12:
            width += 1
            mask = (1 << width) - 1
            limit = mask
    if len(out) != expected:
        raise TiffError(f"LZW stream decoded to {len(out)} bytes, expected {expected}")
    return bytes(out)


def lzw_encode(data: bytes) -> bytes:
    """Reference TIFF LZW encoder (libtiff conventions), used only by the self-test.

    The encoder widens when its next free code reaches 512/1024/2048; the
    decoder, one entry behind, widens at table length 511/1023/2047 (the
    TIFF "early change"). Clear is emitted when the next free code is 4094.
    """
    codes: list[tuple[int, int]] = []
    width = 9
    table = {bytes((i,)): i for i in range(256)}
    next_code = 258
    codes.append((256, width))
    w = b""
    for b in data:
        wc = w + bytes((b,))
        if wc in table:
            w = wc
            continue
        codes.append((table[w], width))
        table[wc] = next_code
        next_code += 1
        if next_code == 4094:
            codes.append((256, width))
            table = {bytes((i,)): i for i in range(256)}
            next_code = 258
            width = 9
        elif next_code == (1 << width) and width < 12:
            width += 1
        w = bytes((b,))
    if w:
        codes.append((table[w], width))
        next_code += 1
        if next_code == (1 << width) and width < 12:
            width += 1
    codes.append((257, width))
    acc = 0
    nacc = 0
    buf = bytearray()
    for code, wd in codes:
        acc = (acc << wd) | code
        nacc += wd
        while nacc >= 8:
            nacc -= 8
            buf.append((acc >> nacc) & 0xFF)
        acc &= (1 << nacc) - 1
    if nacc:
        buf.append((acc << (8 - nacc)) & 0xFF)
    return bytes(buf)


def decode_sheet(path: str, progress=None) -> tuple[dict, bytearray]:
    """Decode IFD0 of a komb GeoTIFF into a row-major height*width uint8 raster."""
    with open(path, "rb") as fh:
        blob = fh.read()

    def read_at(off, length):
        return blob[off:off + length]

    prof = read_ifd0(read_at, len(blob))
    check_profile(prof)
    width, height = prof["width"], prof["height"]
    tw, th = prof["tile_width"], prof["tile_height"]
    across = -(-width // tw)
    down = -(-height // th)
    raster = bytearray(width * height)
    tile_bytes = tw * th
    for ty in range(down):
        y0 = ty * th
        rows = min(th, height - y0)
        for tx in range(across):
            k = ty * across + tx
            off, cnt = prof["tile_offsets"][k], prof["tile_byte_counts"][k]
            if off + cnt > len(blob):
                raise TiffError(f"tile {k} extends beyond end of file")
            tile = lzw_decode(blob[off:off + cnt], tile_bytes)
            x0 = tx * tw
            cols = min(tw, width - x0)
            for r in range(rows):
                dst = (y0 + r) * width + x0
                raster[dst:dst + cols] = tile[r * tw:r * tw + cols]
        if progress:
            progress(ty + 1, down)
    return prof, raster


def build_synthetic_tiff(width: int, height: int, tw: int, th: int, pixels: bytes,
                         *, magic: int = 42, photometric: int = 3, add_overview: bool = True) -> bytes:
    """Write a minimal tiled palette LZW TIFF (plus a dummy overview IFD)."""
    across = -(-width // tw)
    down = -(-height // th)
    tiles = []
    for ty in range(down):
        for tx in range(across):
            t = bytearray(tw * th)  # padding = 0
            for r in range(th):
                y = ty * th + r
                if y >= height:
                    break
                x0 = tx * tw
                cols = min(tw, width - x0)
                t[r * tw:r * tw + cols] = pixels[y * width + x0:y * width + x0 + cols]
            tiles.append(lzw_encode(bytes(t)))
    out = bytearray(b"II" + struct.pack("<HI", magic, 0))
    offsets = []
    for t in tiles:
        offsets.append(len(out))
        out += t
    cmap_off = len(out)
    out += struct.pack("<768H", *[(i * 257) & 0xFFFF for i in range(768)])
    toff_off = len(out)
    out += struct.pack(f"<{len(offsets)}I", *offsets)
    tcnt_off = len(out)
    out += struct.pack(f"<{len(tiles)}I", *[len(t) for t in tiles])
    entries = [
        (TAG_NEWSUBFILE, 4, 1, struct.pack("<I", 0)),
        (TAG_WIDTH, 4, 1, struct.pack("<I", width)),
        (TAG_HEIGHT, 4, 1, struct.pack("<I", height)),
        (TAG_BPS, 3, 1, struct.pack("<HH", 8, 0)),
        (TAG_COMPRESSION, 3, 1, struct.pack("<HH", 5, 0)),
        (TAG_PHOTOMETRIC, 3, 1, struct.pack("<HH", photometric, 0)),
        (TAG_SPP, 3, 1, struct.pack("<HH", 1, 0)),
        (TAG_PLANAR, 3, 1, struct.pack("<HH", 1, 0)),
        (TAG_PREDICTOR, 3, 1, struct.pack("<HH", 1, 0)),
        (TAG_COLORMAP, 3, 768, struct.pack("<I", cmap_off)),
        (TAG_TILE_W, 3, 1, struct.pack("<HH", tw, 0)),
        (TAG_TILE_H, 3, 1, struct.pack("<HH", th, 0)),
        (TAG_TILE_OFFSETS, 4, len(offsets), struct.pack("<I", toff_off) if len(offsets) > 1 else struct.pack("<I", offsets[0])),
        (TAG_TILE_COUNTS, 4, len(tiles), struct.pack("<I", tcnt_off) if len(tiles) > 1 else struct.pack("<I", len(tiles[0]))),
    ]
    ifd_off = len(out)
    out += struct.pack("<H", len(entries))
    for tag, typ, count, val in entries:
        out += struct.pack("<HHI", tag, typ, count) + val
    next_pos = len(out)
    out += struct.pack("<I", 0)
    if add_overview:
        # A garbage overview IFD that must never be read as image data.
        ov = len(out)
        out += struct.pack("<H", 1) + struct.pack("<HHI", TAG_NEWSUBFILE, 4, 1) + struct.pack("<I", 1) + struct.pack("<I", 0)
        struct.pack_into("<I", out, next_pos, ov)
    struct.pack_into("<I", out, 4, ifd_off)
    return bytes(out)


def self_test() -> None:
    rng = random.Random(20261220)
    cases = [b"", b"A", b"ABABABABABABABAB", bytes(range(256)) * 40, bytes(70000),
             bytes(rng.randrange(256) for _ in range(30000)),
             bytes(rng.choice(b"\x01\x01\x01\x01\x02\x07\x1b") for _ in range(262144))]
    # map-like: long runs of background with short strokes
    m = bytearray()
    while len(m) < 262144:
        m += bytes([1]) * rng.randrange(1, 400) + bytes([rng.randrange(2, 30)]) * rng.randrange(1, 6)
    cases.append(bytes(m[:262144]))
    for i, c in enumerate(cases):
        enc = lzw_encode(c)
        dec = lzw_decode(enc, len(c))
        if dec != c:
            raise SystemExit(f"self-test: LZW round-trip failed on case {i}")
    # KwKwK case: code == table size
    if lzw_decode(lzw_encode(b"aaaaaaaaaa"), 10) != b"aaaaaaaaaa":
        raise SystemExit("self-test: KwKwK failed")
    # Synthetic tiled TIFF with right/bottom padding and an overview IFD.
    w, h, tw, th = 77, 45, 32, 16
    px = bytes(rng.choice(b"\x01\x01\x01\x05\x09\x11") for _ in range(w * h))
    tif = build_synthetic_tiff(w, h, tw, th, px)
    import os
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    try:
        with open(path, "wb") as fh:
            fh.write(tif)
        prof, raster = decode_sheet(path)
        if (prof["width"], prof["height"]) != (w, h) or bytes(raster) != px:
            raise SystemExit("self-test: synthetic TIFF decode mismatch")
        for bad, why in ((build_synthetic_tiff(w, h, tw, th, px, magic=43), "BigTIFF"),
                         (build_synthetic_tiff(w, h, tw, th, px, photometric=1), "photometric")):
            with open(path, "wb") as fh:
                fh.write(bad)
            try:
                decode_sheet(path)
            except TiffError:
                pass
            else:
                raise SystemExit(f"self-test: {why} file was not rejected")
    finally:
        if os.path.exists(path):
            os.remove(path)
    print("smr_tiff self-test ok: LZW round-trips (9-12 bit, clear, KwKwK), tiled crop, BigTIFF/photometric rejection")


def main(argv: list[str]) -> None:
    if not argv or argv[0] == "self-test":
        self_test()
        return
    if argv[0] == "header" and len(argv) == 2:
        with open(argv[1], "rb") as fh:
            blob = fh.read()
        prof = read_ifd0(lambda o, n: blob[o:o + n], len(blob))
        prof = {k: v for k, v in prof.items() if k not in ("tile_offsets", "tile_byte_counts", "colormap")}
        print(json.dumps(prof))
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
