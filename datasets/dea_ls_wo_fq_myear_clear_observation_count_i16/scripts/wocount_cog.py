"""Pure-stdlib reader for DEA Water Observations Statistics (ga_ls_wo_fq_myear_3
v2.1.0) count_clear GeoTIFFs.

Only the layout of these assets is accepted (anything else is fatal):
classic little-endian TIFF (not BigTIFF), BitsPerSample 16, SamplesPerPixel 1,
SampleFormat 2 (signed int), Compression 8 (Deflate/zlib), Predictor 2
(horizontal differencing), PlanarConfiguration 1, square tiles, TileOffsets /
TileByteCounts of type LONG. IFD0 is the full-resolution 3200x3200 grid with
800x800 tiles; later IFDs are reduced-resolution overviews with 256x256 tiles
(used only by the authoring-time screening probe). GDAL_NODATA is "-999".

Predictor 2 decode for 16-bit samples, per tile row of W pixels: read the row
as W little-endian uint16 differences, take the running sum modulo 2^16, and
reinterpret the result as two's-complement int16 (TIFF 6.0 section 14).
"""
from __future__ import annotations

import array
import struct
import sys
import zlib
from itertools import accumulate

TYPE_FMT = {1: "B", 2: "s", 3: "H", 4: "I", 12: "d"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8}
NODATA = -999


class CogFormatError(ValueError):
    pass


def _add16(a: int, b: int) -> int:
    return (a + b) & 0xFFFF


def read_ifds(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    """Parse the IFD chain; tag values lying outside `data` are omitted (this
    lets the screening probe parse a header-only prefix). Tag types are
    recorded under key (tag, 'type')."""
    if data[:4] != b"II*\x00":
        raise CogFormatError("not a classic little-endian TIFF (BigTIFF and big-endian are rejected)")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    while off and len(ifds) < max_ifds:
        if off + 2 > len(data):
            raise CogFormatError("IFD offset outside data")
        n = struct.unpack_from("<H", data, off)[0]
        if off + 2 + n * 12 + 4 > len(data):
            raise CogFormatError("IFD entries outside data")
        tags: dict = {}
        for i in range(n):
            pos = off + 2 + i * 12
            tag, ftype, count = struct.unpack_from("<HHI", data, pos)
            tags[(tag, "type")] = ftype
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
        raise CogFormatError(f"IFD {ifd_index} missing")
    t = ifds[ifd_index]

    def one(tag: int, default: int | None = None) -> int:
        v = t.get(tag)
        if v is None:
            if default is None:
                raise CogFormatError(f"missing TIFF tag {tag}")
            return default
        return int(v[0])  # type: ignore[index]

    want = {258: 16, 259: 8, 277: 1, 317: 2, 339: 2}
    for tag, value in want.items():
        got = one(tag)
        if got != value:
            raise CogFormatError(f"TIFF tag {tag}={got}, expected {value}")
    if one(284, 1) != 1:
        raise CogFormatError("unexpected PlanarConfiguration")
    for tag in (324, 325):
        if t.get((tag, "type")) != 4:
            raise CogFormatError(f"tag {tag} has type {t.get((tag, 'type'))}, expected LONG (4)")
    nod = t.get(42113)
    if nod is not None and nod.strip() != str(NODATA):
        raise CogFormatError(f"GDAL_NODATA {nod!r}, expected '{NODATA}'")
    tw, th = one(322), one(323)
    if tw != th or tw % 16 or not 16 <= tw <= 4096:
        raise CogFormatError(f"unexpected tile size {tw}x{th}")
    width, height = one(256), one(257)
    if not (1 <= width <= 20000 and 1 <= height <= 20000):
        raise CogFormatError(f"implausible raster size {width}x{height}")
    offsets = list(t.get(324, ()))  # type: ignore[arg-type]
    counts = list(t.get(325, ()))  # type: ignore[arg-type]
    across = (width + tw - 1) // tw
    down = (height + th - 1) // th
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogFormatError(f"tile table has {len(offsets)}/{len(counts)} entries, expected {across * down}")
    if check_ranges:
        for o, c in zip(offsets, counts):
            if c <= 0 or o + c > len(data):
                raise CogFormatError("tile byte range outside file (truncated?)")
    return {"width": width, "height": height, "tile": tw, "offsets": offsets, "counts": counts,
            "across": across, "down": down, "nodata": nod}


def decode_tile(comp: bytes, tile: int) -> array.array:
    """Inflate one tile and undo predictor 2; return tile*tile int16 values
    (array 'h', native order) in row-major order."""
    try:
        raw = zlib.decompress(comp)
    except zlib.error as exc:
        raise CogFormatError(f"corrupt Deflate stream: {exc}") from exc
    if len(raw) != tile * tile * 2:
        raise CogFormatError(f"tile inflated to {len(raw)} bytes, expected {tile * tile * 2}")
    diffs = array.array("H")
    diffs.frombytes(raw)
    if sys.byteorder != "little":
        diffs.byteswap()
    out = array.array("H", bytes(tile * tile * 2))
    for r in range(tile):
        s = r * tile
        out[s:s + tile] = array.array("H", accumulate(diffs[s:s + tile], _add16))
    signed = array.array("h")
    signed.frombytes(out.tobytes())  # same native order: reinterpret uint16 bits as int16
    return signed


def decode(data: bytes, ifd_index: int = 0) -> tuple[int, int, bytes]:
    """Return (width, height, grid) with the little-endian int16 grid row-major (y, x)."""
    lay = layout(data, ifd_index)
    width, height, tile = int(lay["width"]), int(lay["height"]), int(lay["tile"])  # type: ignore[arg-type]
    across = int(lay["across"])  # type: ignore[arg-type]
    out = array.array("h", bytes(width * height * 2))
    for idx, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):  # type: ignore[arg-type]
        try:
            px = decode_tile(data[o:o + c], tile)
        except CogFormatError as exc:
            raise CogFormatError(f"tile {idx}: {exc}") from exc
        ty, tx = divmod(idx, across)
        x0, y0 = tx * tile, ty * tile
        cw = min(tile, width - x0)
        ch = min(tile, height - y0)
        for r in range(ch):
            dst = (y0 + r) * width + x0
            out[dst:dst + cw] = px[r * tile:r * tile + cw]
    if sys.byteorder != "little":
        out.byteswap()
    return width, height, out.tobytes()
