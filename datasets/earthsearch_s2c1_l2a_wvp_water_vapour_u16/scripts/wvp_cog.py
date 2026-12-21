"""Pure-stdlib reader for Sentinel-2 C1 L2A WVP (water vapour) Cloud Optimized GeoTIFFs.

Only the exact layout of these assets is accepted (anything else is fatal):
classic little-endian TIFF, IFD0 = full-resolution 5490x5490 grid,
BitsPerSample 16, SamplesPerPixel 1, SampleFormat 1 (uint), Compression 8
(Deflate/zlib), Predictor 2 (horizontal differencing on 16-bit samples),
PlanarConfig 1, 512x512 tiles (11x11 = 121), GDAL_NODATA "0". Overview IFDs
are ignored.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from array import array
from itertools import accumulate

WIDTH = HEIGHT = 5490
TILE = 512
TYPE_FMT = {1: "B", 2: "s", 3: "H", 4: "I", 12: "d", 16: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8, 16: 8}
_AND16 = (0xFFFF).__and__
_STATS_RE = re.compile(r'<Item name="STATISTICS_(\w+)" sample="0">([^<]+)</Item>')


class WvpFormatError(ValueError):
    pass


def read_ifd0(data: bytes) -> dict[int, object]:
    if data[:4] != b"II*\x00":
        raise WvpFormatError("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", data, 4)[0]
    if off + 2 > len(data):
        raise WvpFormatError("IFD0 offset past end of file")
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
                raise WvpFormatError(f"tag {tag} value runs past end of file")
        if ftype == 2:
            tags[tag] = raw.rstrip(b"\x00").decode("latin1")
        else:
            tags[tag] = struct.unpack("<" + TYPE_FMT[ftype] * count, raw)
    return tags


def header_stats(tags: dict[int, object]) -> dict[str, float]:
    return {k: float(v) for k, v in _STATS_RE.findall(str(tags.get(42112, "")))}


def layout(data: bytes, check_ranges: bool = True) -> dict[str, object]:
    t = read_ifd0(data)

    def one(tag: int, default: int | None = None) -> int:
        v = t.get(tag)
        if v is None:
            if default is None:
                raise WvpFormatError(f"missing TIFF tag {tag}")
            return default
        return int(v[0])  # type: ignore[index]

    want = {256: WIDTH, 257: HEIGHT, 258: 16, 259: 8, 277: 1, 317: 2, 322: TILE, 323: TILE}
    for tag, value in want.items():
        got = one(tag)
        if got != value:
            raise WvpFormatError(f"TIFF tag {tag}={got}, expected {value}")
    if one(284, 1) != 1 or one(339, 1) != 1:
        raise WvpFormatError("unexpected PlanarConfiguration or SampleFormat")
    offsets = list(t.get(324, ()))  # type: ignore[arg-type]
    counts = list(t.get(325, ()))  # type: ignore[arg-type]
    across = (WIDTH + TILE - 1) // TILE
    down = (HEIGHT + TILE - 1) // TILE
    if len(offsets) != across * down or len(counts) != across * down:
        raise WvpFormatError(f"tile table has {len(offsets)}/{len(counts)} entries, expected {across * down}")
    if check_ranges:
        for o, c in zip(offsets, counts):
            if c <= 0 or o + c > len(data):
                raise WvpFormatError("tile byte range outside file (truncated?)")
    nodata = t.get(42113)
    if nodata != "0":
        raise WvpFormatError(f"GDAL_NODATA is {nodata!r}, expected '0'")
    return {"offsets": offsets, "counts": counts, "across": across, "down": down, "stats": header_stats(t)}


def decode_tile(compressed: bytes, idx: int = -1) -> array:
    """Inflate one 512x512 tile and undo predictor 2; returns array('H') of 262,144 values."""
    try:
        raw = zlib.decompress(compressed)
    except zlib.error as exc:
        raise WvpFormatError(f"tile {idx}: corrupt Deflate stream: {exc}") from exc
    if len(raw) != TILE * TILE * 2:
        raise WvpFormatError(f"tile {idx}: inflated to {len(raw)} bytes, expected {TILE * TILE * 2}")
    vals = array("H", raw)
    if sys.byteorder != "little":
        vals.byteswap()
    out = array("H")
    for r in range(TILE):
        # predictor 2: running sum of 16-bit samples along the row, modulo 2^16
        out.extend(map(_AND16, accumulate(vals[r * TILE:(r + 1) * TILE])))
    return out


def decode(data: bytes) -> bytes:
    """Return the 5490x5490 uint16 grid as little-endian bytes, row-major (y, x)."""
    lay = layout(data)
    grid = array("H", bytes(WIDTH * HEIGHT * 2))
    across = int(lay["across"])  # type: ignore[arg-type]
    for idx, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):  # type: ignore[arg-type]
        tile = decode_tile(data[o:o + c], idx)
        ty, tx = divmod(idx, across)
        x0, y0 = tx * TILE, ty * TILE
        cw = min(TILE, WIDTH - x0)
        ch = min(TILE, HEIGHT - y0)
        for r in range(ch):
            dst = (y0 + r) * WIDTH + x0
            grid[dst:dst + cw] = tile[r * TILE:r * TILE + cw]
    if sys.byteorder != "little":
        grid.byteswap()
    return grid.tobytes()
