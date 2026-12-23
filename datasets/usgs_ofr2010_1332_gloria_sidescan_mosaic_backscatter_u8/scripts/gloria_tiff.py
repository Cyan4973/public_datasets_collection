#!/usr/bin/env python3
"""Pure-stdlib reader for the USGS OFR 2010-1332 GLORIA quadrangle GeoTIFFs.

Accepted layout only (anything else raises TiffError):
  classic little-endian TIFF ("II", magic 42; BigTIFF and "MM" rejected),
  first IFD: BitsPerSample=8, SamplesPerPixel=1, Compression=1 (none),
  Photometric=1 (BlackIsZero), PlanarConfiguration=1 (or absent),
  SampleFormat=1 (or absent), strip layout (TileWidth/TileOffsets rejected),
  StripOffsets/StripByteCounts as SHORT or LONG, any RowsPerStrip.
Pixels are returned row-major, exactly width*height bytes: each strip
contributes exactly rows_in_strip*width bytes (padding beyond that is ignored,
a short strip is fatal).
"""
from __future__ import annotations

import struct
import zipfile

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TAG_WIDTH, TAG_HEIGHT, TAG_BPS, TAG_COMPRESSION, TAG_PHOTOMETRIC = 256, 257, 258, 259, 262
TAG_STRIP_OFFSETS, TAG_SPP, TAG_ROWS_PER_STRIP, TAG_STRIP_BYTE_COUNTS = 273, 277, 278, 279
TAG_PLANAR, TAG_TILE_WIDTH, TAG_TILE_LENGTH, TAG_TILE_OFFSETS, TAG_TILE_BYTE_COUNTS = 284, 322, 323, 324, 325
TAG_SAMPLE_FORMAT = 339


class TiffError(ValueError):
    pass


def _read_ifd(data: bytes, offset: int) -> tuple[dict[int, tuple[int, int, list[int]]], int]:
    if offset < 8 or offset + 2 > len(data):
        raise TiffError(f"IFD offset {offset} out of range")
    (count,) = struct.unpack_from("<H", data, offset)
    end = offset + 2 + 12 * count
    if end + 4 > len(data):
        raise TiffError("truncated IFD")
    tags: dict[int, tuple[int, int, list[int]]] = {}
    for i in range(count):
        tag, typ, n, raw = struct.unpack_from("<HHI4s", data, offset + 2 + 12 * i)
        if typ not in (3, 4):
            tags[tag] = (typ, n, [])  # value not needed for non-integer tags
            continue
        size = TYPE_SIZES[typ] * n
        if size <= 4:
            buf = raw[:size]
        else:
            (ptr,) = struct.unpack("<I", raw)
            if ptr + size > len(data):
                raise TiffError(f"tag {tag} values out of range")
            buf = data[ptr:ptr + size]
        fmt = "<%d%s" % (n, "H" if typ == 3 else "I")
        tags[tag] = (typ, n, list(struct.unpack(fmt, buf)))
    (next_ifd,) = struct.unpack_from("<I", data, end)
    return tags, next_ifd


def _one(tags, tag, default=None):
    if tag not in tags:
        if default is None:
            raise TiffError(f"missing required tag {tag}")
        return default
    values = tags[tag][2]
    if not values:
        raise TiffError(f"tag {tag} has non-integer type")
    if len(set(values)) != 1:
        raise TiffError(f"tag {tag} has non-uniform values {values[:8]}")
    return values[0]


def decode(data: bytes) -> dict:
    """Decode a GLORIA TIFF; returns width, height, pixels and header facts."""
    if len(data) < 8:
        raise TiffError("file too short")
    order = data[:2]
    if order != b"II":
        raise TiffError(f"byte order {order!r} is not little-endian II")
    (magic,) = struct.unpack_from("<H", data, 2)
    if magic == 43:
        raise TiffError("BigTIFF is not supported")
    if magic != 42:
        raise TiffError(f"bad TIFF magic {magic}")
    (ifd0,) = struct.unpack_from("<I", data, 4)
    tags, next_ifd = _read_ifd(data, ifd0)
    for tag in (TAG_TILE_WIDTH, TAG_TILE_LENGTH, TAG_TILE_OFFSETS, TAG_TILE_BYTE_COUNTS):
        if tag in tags:
            raise TiffError("tiled TIFF is not supported")
    width = _one(tags, TAG_WIDTH)
    height = _one(tags, TAG_HEIGHT)
    bps = _one(tags, TAG_BPS)
    spp = _one(tags, TAG_SPP, 1)
    compression = _one(tags, TAG_COMPRESSION, 1)
    photometric = _one(tags, TAG_PHOTOMETRIC)
    planar = _one(tags, TAG_PLANAR, 1)
    sample_format = _one(tags, TAG_SAMPLE_FORMAT, 1)
    facts = {"width": width, "height": height, "bps": bps, "spp": spp, "compression": compression,
             "photometric": photometric, "planar": planar, "sample_format": sample_format}
    if (bps, spp, compression, photometric, planar, sample_format) != (8, 1, 1, 1, 1, 1):
        raise TiffError(f"unsupported pixel layout {facts}")
    if width <= 0 or height <= 0:
        raise TiffError("empty raster")
    rows_per_strip = min(_one(tags, TAG_ROWS_PER_STRIP, 2**32 - 1), height)
    if rows_per_strip <= 0:
        raise TiffError("RowsPerStrip must be positive")
    if TAG_STRIP_OFFSETS not in tags or TAG_STRIP_BYTE_COUNTS not in tags:
        raise TiffError("missing strip tags")
    offsets = tags[TAG_STRIP_OFFSETS][2]
    counts = tags[TAG_STRIP_BYTE_COUNTS][2]
    strips = (height + rows_per_strip - 1) // rows_per_strip
    if len(offsets) != strips or len(counts) != strips:
        raise TiffError(f"expected {strips} strips, got {len(offsets)} offsets / {len(counts)} counts")
    out = bytearray()
    for i, (off, cnt) in enumerate(zip(offsets, counts)):
        rows = min(rows_per_strip, height - i * rows_per_strip)
        need = rows * width
        if cnt < need:
            raise TiffError(f"strip {i} holds {cnt} bytes, needs {need}")
        if off + need > len(data):
            raise TiffError(f"strip {i} runs past end of file")
        out += data[off:off + need]
    if len(out) != width * height:
        raise TiffError("pixel count mismatch")
    facts.update({"rows_per_strip": rows_per_strip, "strips": strips,
                  "strip_offset_type": tags[TAG_STRIP_OFFSETS][0], "strip_count_type": tags[TAG_STRIP_BYTE_COUNTS][0],
                  "next_ifd": next_ifd, "pixels": bytes(out)})
    return facts


def read_sheet_tif(zip_path, sheet: str) -> bytes:
    """Read exactly the member '<sheet>.tif' (flat name, stored or deflated) without extracting."""
    name = sheet + ".tif"
    with zipfile.ZipFile(zip_path) as archive:
        members = [info for info in archive.infolist() if info.filename == name]
        if len(members) != 1:
            raise TiffError(f"{zip_path}: expected exactly one member {name}, found {len(members)}")
        info = members[0]
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise TiffError(f"{zip_path}: unsupported zip compression {info.compress_type}")
        if info.file_size > 400_000_000:
            raise TiffError(f"{zip_path}: member too large ({info.file_size})")
        data = archive.read(info)
    if len(data) != info.file_size:
        raise TiffError("zip member size mismatch")
    return data


def histogram(pixels: bytes) -> list[int]:
    hist = [0] * 256
    for value in range(256):
        hist[value] = pixels.count(value)
    return hist
