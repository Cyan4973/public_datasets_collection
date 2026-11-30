"""Pure-stdlib reader for DEA Landsat Fractional Cover (ga_ls_fc_3) GeoTIFFs.

Only the layout of these assets is accepted (anything else is fatal):
classic little-endian TIFF, BitsPerSample 8, SamplesPerPixel 1,
SampleFormat 1 (uint), Compression 8 (Deflate/zlib), Predictor 2 (horizontal
differencing), PlanarConfiguration 1, 512x512 tiles, GDAL_NODATA "255".
IFD0 is the full-resolution grid; later IFDs are reduced-resolution
overviews (used only by the authoring-time selection probe). Image width and
height vary per Landsat path/row and are read from the IFD; partial last tile
rows/columns are cropped to ImageWidth/ImageLength.
"""
from __future__ import annotations

import struct
import zlib
from itertools import accumulate

TILE = 512
NODATA = 255
TYPE_FMT = {1: "B", 2: "s", 3: "H", 4: "I", 12: "d", 16: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8, 16: 8}
_AND255 = (255).__and__


class FcFormatError(ValueError):
    pass


def read_ifds(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    """Parse the IFD chain; tag values that lie outside `data` are omitted
    (this lets the selection probe parse a header-only prefix)."""
    if data[:4] != b"II*\x00":
        raise FcFormatError("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    while off and len(ifds) < max_ifds:
        if off + 2 > len(data):
            raise FcFormatError("IFD offset outside data")
        n = struct.unpack_from("<H", data, off)[0]
        tags: dict[int, object] = {}
        for i in range(n):
            pos = off + 2 + i * 12
            tag, ftype, count = struct.unpack_from("<HHI", data, pos)
            if ftype not in TYPE_FMT:
                continue
            size = TYPE_SIZE[ftype] * count
            if size <= 4:
                raw = data[pos + 8:pos + 8 + size]
            else:
                voff = struct.unpack_from("<I", data, pos + 8)[0]
                raw = data[voff:voff + size]
                if len(raw) != size:
                    continue
            if ftype == 2:
                tags[tag] = raw.rstrip(b"\x00").decode("latin1")
            else:
                tags[tag] = struct.unpack("<" + TYPE_FMT[ftype] * count, raw)
        ifds.append(tags)
        off = struct.unpack_from("<I", data, off + 2 + n * 12)[0]
    return ifds


def layout(data: bytes, ifd_index: int = 0, check_ranges: bool = True) -> dict[str, object]:
    ifds = read_ifds(data)
    if ifd_index >= len(ifds):
        raise FcFormatError(f"IFD {ifd_index} missing")
    t = ifds[ifd_index]

    def one(tag: int, default: int | None = None) -> int:
        v = t.get(tag)
        if v is None:
            if default is None:
                raise FcFormatError(f"missing TIFF tag {tag}")
            return default
        return int(v[0])  # type: ignore[index]

    want = {258: 8, 259: 8, 277: 1, 317: 2, 322: TILE, 323: TILE}
    for tag, value in want.items():
        got = one(tag)
        if got != value:
            raise FcFormatError(f"TIFF tag {tag}={got}, expected {value}")
    if one(284, 1) != 1 or one(339, 1) != 1:
        raise FcFormatError("unexpected PlanarConfiguration or SampleFormat")
    width, height = one(256), one(257)
    if not (1 <= width <= 20000 and 1 <= height <= 20000):
        raise FcFormatError(f"implausible raster size {width}x{height}")
    offsets = list(t.get(324, ()))  # type: ignore[arg-type]
    counts = list(t.get(325, ()))  # type: ignore[arg-type]
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    if len(offsets) != across * down or len(counts) != across * down:
        raise FcFormatError(f"tile table has {len(offsets)}/{len(counts)} entries, expected {across * down}")
    if check_ranges:
        for o, c in zip(offsets, counts):
            if c <= 0 or o + c > len(data):
                raise FcFormatError("tile byte range outside file (truncated?)")
    nodata = t.get(42113)
    if nodata != str(NODATA):
        raise FcFormatError(f"GDAL_NODATA is {nodata!r}, expected '{NODATA}'")
    return {"width": width, "height": height, "offsets": offsets, "counts": counts,
            "across": across, "down": down}


def decode(data: bytes, ifd_index: int = 0) -> tuple[int, int, bytes]:
    """Return (width, height, grid) with the uint8 grid row-major (y, x)."""
    lay = layout(data, ifd_index)
    width, height = int(lay["width"]), int(lay["height"])  # type: ignore[arg-type]
    out = bytearray(width * height)
    across = int(lay["across"])  # type: ignore[arg-type]
    for idx, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):  # type: ignore[arg-type]
        try:
            raw = zlib.decompress(data[o:o + c])
        except zlib.error as exc:
            raise FcFormatError(f"tile {idx}: corrupt Deflate stream: {exc}") from exc
        if len(raw) != TILE * TILE:
            raise FcFormatError(f"tile {idx}: inflated to {len(raw)} bytes, expected {TILE * TILE}")
        ty, tx = divmod(idx, across)
        x0, y0 = tx * TILE, ty * TILE
        cw = min(TILE, width - x0)
        ch = min(TILE, height - y0)
        for r in range(ch):
            # predictor 2: running byte-wise sum along the tile row, modulo 256
            row = bytes(map(_AND255, accumulate(raw[r * TILE:r * TILE + cw])))
            dst = (y0 + r) * width + x0
            out[dst:dst + cw] = row
    return width, height, bytes(out)
