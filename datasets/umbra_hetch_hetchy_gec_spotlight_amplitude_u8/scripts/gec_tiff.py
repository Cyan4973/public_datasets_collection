#!/usr/bin/env python3
"""Minimal pure-stdlib reader for Umbra 2023 GEC GeoTIFFs (IFD0 only).

Supported layout, asserted by `assert_regime`:
  classic little-endian TIFF (II, magic 42; BigTIFF magic 43 is rejected),
  IFD0 = full resolution, ImageWidth x ImageLength, BitsPerSample 8,
  SamplesPerPixel 1, SampleFormat 1 (unsigned), Compression 1 (none),
  Photometric 1 (BlackIsZero), PlanarConfiguration 1, TileWidth = TileLength
  = 512, TileOffsets/TileByteCounts as SHORT or LONG arrays, every tile
  byte count = 512*512, tiles in row-major tile order.

Only IFD0 is read. The following IFDs (GDAL reduced-resolution overviews,
NewSubfileType 1) and any SubIFDs are ignored. Tile padding beyond
ImageWidth (right edge) and ImageLength (bottom edge) is cropped.
"""
from __future__ import annotations

import struct

TILE = 512
TILE_BYTES = TILE * TILE
MIN_DIM = 1000  # pinned files are >= 6305 px; lowered only by the synthetic self-test
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d"}


class GecError(ValueError):
    pass


def _read_at(f, off, n):
    f.seek(off)
    b = f.read(n)
    if len(b) != n:
        raise GecError(f"short read at {off} (+{n})")
    return b


def read_ifd0(f):
    """Return dict tag -> tuple of values (ASCII as str, RATIONAL as pairs)."""
    head = _read_at(f, 0, 8)
    if head[:2] != b"II":
        raise GecError(f"not little-endian TIFF: {head[:4]!r}")
    magic = struct.unpack_from("<H", head, 2)[0]
    if magic == 43:
        raise GecError("BigTIFF (magic 43) is not the pinned layout")
    if magic != 42:
        raise GecError(f"bad TIFF magic {magic}")
    ifd_off = struct.unpack_from("<I", head, 4)[0]
    n = struct.unpack("<H", _read_at(f, ifd_off, 2))[0]
    if not 1 <= n <= 200:
        raise GecError(f"implausible IFD0 entry count {n}")
    ent = _read_at(f, ifd_off + 2, 12 * n + 4)
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHI", ent, 12 * i)
        if typ not in TYPE_SIZE:
            continue
        size = TYPE_SIZE[typ] * cnt
        raw = ent[12 * i + 8:12 * i + 8 + size] if size <= 4 else _read_at(
            f, struct.unpack_from("<I", ent, 12 * i + 8)[0], size)
        if typ == 2:
            tags[tag] = (raw.rstrip(b"\0").decode("latin-1"),)
        elif typ in (5, 10):
            v = struct.unpack("<%d%s" % (2 * cnt, "I" if typ == 5 else "i"), raw)
            tags[tag] = tuple(zip(v[0::2], v[1::2]))
        elif typ == 7:
            tags[tag] = (raw,)
        else:
            tags[tag] = struct.unpack("<%d%s" % (cnt, TYPE_FMT[typ]), raw)
    tags["_ifd0_offset"] = (ifd_off,)
    tags["_next_ifd"] = (struct.unpack_from("<I", ent, 12 * n)[0],)
    return tags


def _one(tags, tag, default=None):
    v = tags.get(tag)
    if v is None:
        return default
    if len(v) != 1:
        raise GecError(f"tag {tag} has {len(v)} values, expected 1")
    return v[0]


def assert_regime(tags, file_size=None):
    """Check the pinned layout; return (width, height, offsets, bytecounts)."""
    w, h = _one(tags, 256), _one(tags, 257)
    checks = {
        "BitsPerSample": (_one(tags, 258), 8),
        "Compression": (_one(tags, 259), 1),
        "Photometric": (_one(tags, 262), 1),
        "SamplesPerPixel": (_one(tags, 277, 1), 1),
        "PlanarConfiguration": (_one(tags, 284, 1), 1),
        "SampleFormat": (_one(tags, 339, 1), 1),
        "TileWidth": (_one(tags, 322), TILE),
        "TileLength": (_one(tags, 323), TILE),
        "NewSubfileType": (_one(tags, 254, 0), 0),
    }
    for name, (got, want) in checks.items():
        if got != want:
            raise GecError(f"{name}={got}, pinned {want}")
    if not (isinstance(w, int) and isinstance(h, int) and MIN_DIM <= w <= 40000 and MIN_DIM <= h <= 40000):
        raise GecError(f"implausible dims {w}x{h}")
    if 273 in tags or 279 in tags:
        raise GecError("strip layout present in IFD0")
    offs, bcs = tags.get(324), tags.get(325)
    tx, ty = -(-w // TILE), -(-h // TILE)
    if offs is None or bcs is None or len(offs) != tx * ty or len(bcs) != tx * ty:
        raise GecError(f"tile arrays do not match {tx}x{ty} tiles")
    if any(b != TILE_BYTES for b in bcs):
        raise GecError("a TileByteCount differs from 512*512 (compressed or truncated)")
    if file_size is not None and any(o + TILE_BYTES > file_size for o in offs):
        raise GecError("a tile lies beyond end of file")
    return w, h, offs, bcs


def iter_rows(f, w, h, offs):
    """Yield (tile_row_index, bytes) per tile row: rows*W cropped pixels."""
    tx, ty = -(-w // TILE), -(-h // TILE)
    widths = [min(TILE, w - c * TILE) for c in range(tx)]
    for tr in range(ty):
        tiles = [_read_at(f, offs[tr * tx + c], TILE_BYTES) for c in range(tx)]
        nrows = min(TILE, h - tr * TILE)
        out = bytearray()
        for r in range(nrows):
            base = r * TILE
            for c in range(tx):
                out += tiles[c][base:base + widths[c]]
        yield tr, bytes(out)


def decode_to(path, out_fh):
    """Decode IFD0 of `path` into out_fh (row-major uint8). Returns (w, h)."""
    import os
    with open(path, "rb") as f:
        tags = read_ifd0(f)
        w, h, offs, _ = assert_regime(tags, os.path.getsize(path))
        for _, chunk in iter_rows(f, w, h, offs):
            out_fh.write(chunk)
    return w, h
