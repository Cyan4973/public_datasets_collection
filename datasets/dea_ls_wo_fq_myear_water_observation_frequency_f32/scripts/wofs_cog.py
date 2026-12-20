"""Pure-stdlib reader for DEA Water Observations Statistics (ga_ls_wo_fq_myear_3)
frequency GeoTIFFs.

Only the layout of these assets is accepted (anything else is fatal):
classic little-endian TIFF, BitsPerSample 32, SamplesPerPixel 1,
SampleFormat 3 (IEEE float), Compression 8 (Deflate/zlib), Predictor 3
(floating-point predictor, TIFF Technical Note 3), PlanarConfiguration 1,
square tiles. IFD0 is the full-resolution 3200x3200 grid with 800x800 tiles;
later IFDs are reduced-resolution overviews with 256x256 tiles (used only by
the authoring-time screening probe). There is no GDAL_NODATA tag: NaN is the
product's "no clear observation" value.

Predictor 3 decode, per tile row of W pixels (4*W bytes):
  1. running byte-wise sum modulo 256 over the whole 4*W-byte row;
  2. the row now holds 4 byte planes of W bytes each, most-significant byte
     plane first (big-endian byte order across planes); pixel i is
     (plane0[i], plane1[i], plane2[i], plane3[i]) big-endian, written out
     little-endian as (plane3[i], plane2[i], plane1[i], plane0[i]).
"""
from __future__ import annotations

import struct
import zlib
from itertools import accumulate

TYPE_FMT = {1: "B", 2: "s", 3: "H", 4: "I", 12: "d", 16: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8, 16: 8}
_AND255 = (255).__and__


class WofsFormatError(ValueError):
    pass


def read_ifds(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    """Parse the IFD chain; tag values that lie outside `data` are omitted
    (this lets the screening probe parse a header-only prefix)."""
    if data[:4] != b"II*\x00":
        raise WofsFormatError("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    while off and len(ifds) < max_ifds:
        if off + 2 > len(data):
            raise WofsFormatError("IFD offset outside data")
        n = struct.unpack_from("<H", data, off)[0]
        if off + 2 + n * 12 + 4 > len(data):
            raise WofsFormatError("IFD entries outside data")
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
        raise WofsFormatError(f"IFD {ifd_index} missing")
    t = ifds[ifd_index]

    def one(tag: int, default: int | None = None) -> int:
        v = t.get(tag)
        if v is None:
            if default is None:
                raise WofsFormatError(f"missing TIFF tag {tag}")
            return default
        return int(v[0])  # type: ignore[index]

    want = {258: 32, 259: 8, 277: 1, 317: 3, 339: 3}
    for tag, value in want.items():
        got = one(tag)
        if got != value:
            raise WofsFormatError(f"TIFF tag {tag}={got}, expected {value}")
    if one(284, 1) != 1:
        raise WofsFormatError("unexpected PlanarConfiguration")
    tw, th = one(322), one(323)
    if tw != th or tw % 16 or not 16 <= tw <= 4096:
        raise WofsFormatError(f"unexpected tile size {tw}x{th}")
    width, height = one(256), one(257)
    if not (1 <= width <= 20000 and 1 <= height <= 20000):
        raise WofsFormatError(f"implausible raster size {width}x{height}")
    offsets = list(t.get(324, ()))  # type: ignore[arg-type]
    counts = list(t.get(325, ()))  # type: ignore[arg-type]
    across = (width + tw - 1) // tw
    down = (height + th - 1) // th
    if len(offsets) != across * down or len(counts) != across * down:
        raise WofsFormatError(f"tile table has {len(offsets)}/{len(counts)} entries, expected {across * down}")
    if check_ranges:
        for o, c in zip(offsets, counts):
            if c <= 0 or o + c > len(data):
                raise WofsFormatError("tile byte range outside file (truncated?)")
    return {"width": width, "height": height, "tile": tw, "offsets": offsets, "counts": counts,
            "across": across, "down": down}


def decode_tile(comp: bytes, tile: int) -> bytes:
    """Inflate one tile and undo predictor 3; return tile*tile LE float32 bytes."""
    try:
        raw = zlib.decompress(comp)
    except zlib.error as exc:
        raise WofsFormatError(f"corrupt Deflate stream: {exc}") from exc
    rb = tile * 4
    if len(raw) != tile * rb:
        raise WofsFormatError(f"tile inflated to {len(raw)} bytes, expected {tile * rb}")
    out = bytearray(tile * rb)
    w = tile
    for r in range(tile):
        row = bytes(map(_AND255, accumulate(raw[r * rb:(r + 1) * rb])))
        base = r * rb
        dst = out[base:base + rb]
        dst[0::4] = row[3 * w:4 * w]
        dst[1::4] = row[2 * w:3 * w]
        dst[2::4] = row[w:2 * w]
        dst[3::4] = row[0:w]
        out[base:base + rb] = dst
    return bytes(out)


def decode(data: bytes, ifd_index: int = 0) -> tuple[int, int, bytes]:
    """Return (width, height, grid) with the LE float32 grid row-major (y, x)."""
    lay = layout(data, ifd_index)
    width, height, tile = int(lay["width"]), int(lay["height"]), int(lay["tile"])  # type: ignore[arg-type]
    across = int(lay["across"])  # type: ignore[arg-type]
    out = bytearray(width * height * 4)
    for idx, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):  # type: ignore[arg-type]
        try:
            px = decode_tile(data[o:o + c], tile)
        except WofsFormatError as exc:
            raise WofsFormatError(f"tile {idx}: {exc}") from exc
        ty, tx = divmod(idx, across)
        x0, y0 = tx * tile, ty * tile
        cw = min(tile, width - x0)
        ch = min(tile, height - y0)
        for r in range(ch):
            dst = ((y0 + r) * width + x0) * 4
            out[dst:dst + cw * 4] = px[r * tile * 4:(r * tile + cw) * 4]
    return width, height, bytes(out)
