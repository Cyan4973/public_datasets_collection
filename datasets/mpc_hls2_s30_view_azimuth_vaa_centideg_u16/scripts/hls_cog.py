#!/usr/bin/env python3
"""Strict pure-stdlib reader for Planetary Computer HLS S30 v2.0 VAA COGs.

Used by probe.py (overview screening), download.sh (header validation) and
build.sh (primary-grid decode). verify.sh deliberately uses its own
independent decoder (scripts/verify_samples.py).

Each file is a little-endian classic TIFF. IFD0 is the 3660x3660 primary
grid: uint16 (SampleFormat 1), Deflate (Compression 8), horizontal
differencing (Predictor 2), 256x256 tiles, GDAL nodata 40000, GDAL metadata
scale_factor 0.01 / add_offset 0.0 / _FillValue 40000. It is followed by
four NEAREST overviews (1830, 915, 458, 229; 128x128 tiles) that the build
ignores. 3660 = 14 x 256 + 76, so the last tile row and column carry 180
pixels of TIFF padding that is cropped.

Predictor 2 for 16-bit samples: each tile row stores the first sample and
then successive differences modulo 2**16 (in file byte order, little
endian). Undoing it is a running sum mod 65536 along each tile row.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from array import array
from itertools import accumulate

WIDTH = 3660
HEIGHT = 3660
TILE = 256
FILL = 40000
VALID_MIN = 0
VALID_MAX = 36000
OVERVIEW_SIZES = [1830, 915, 458, 229]
OVERVIEW_TILE = 128

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d"}

EXPECTED_PRIMARY = {
    256: WIDTH,   # ImageWidth
    257: HEIGHT,  # ImageLength
    258: 16,      # BitsPerSample
    259: 8,       # Compression: Adobe Deflate
    262: 1,       # Photometric: BlackIsZero
    277: 1,       # SamplesPerPixel
    284: 1,       # PlanarConfiguration: chunky
    317: 2,       # Predictor: horizontal differencing
    322: TILE,    # TileWidth
    323: TILE,    # TileLength
    339: 1,       # SampleFormat: unsigned integer
}
TAG_DEFAULTS = {259: 1, 277: 1, 284: 1, 317: 1, 339: 1}
EXPECTED_GDAL_METADATA = {"scale_factor": "0.01", "add_offset": "0.0", "_FillValue": str(FILL)}


class CogError(ValueError):
    pass


def parse_ifds(data: bytes, allow_truncated: bool = False) -> list[dict[int, object]]:
    """Parse every IFD of a little-endian classic TIFF into {tag: values}.

    With allow_truncated (probe of a header range only), stop at the first
    IFD or value that lies outside the bytes available.
    """
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise CogError("not a little-endian classic TIFF")
    offset = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    seen: set[int] = set()
    while offset:
        if offset in seen or offset + 2 > len(data):
            if allow_truncated:
                break
            raise CogError(f"invalid IFD offset {offset}")
        seen.add(offset)
        count = struct.unpack_from("<H", data, offset)[0]
        end = offset + 2 + 12 * count
        if end + 4 > len(data):
            if allow_truncated:
                break
            raise CogError(f"truncated IFD at {offset}")
        tags: dict[int, object] = {}
        for index in range(count):
            entry = offset + 2 + 12 * index
            tag, field_type, n = struct.unpack_from("<HHI", data, entry)
            size = TYPE_SIZE.get(field_type)
            if size is None:
                raise CogError(f"unsupported TIFF field type {field_type} for tag {tag}")
            nbytes = size * n
            if nbytes <= 4:
                raw = data[entry + 8:entry + 8 + nbytes]
            else:
                value_offset = struct.unpack_from("<I", data, entry + 8)[0]
                if value_offset + nbytes > len(data):
                    raise CogError(f"tag {tag} values outside file")
                raw = data[value_offset:value_offset + nbytes]
            if field_type == 2:
                tags[tag] = raw.split(b"\x00", 1)[0].decode("latin-1")
            elif field_type in TYPE_FMT:
                tags[tag] = list(struct.unpack("<" + TYPE_FMT[field_type] * n, raw))
            else:
                tags[tag] = raw
        ifds.append(tags)
        offset = struct.unpack_from("<I", data, end)[0]
    return ifds


def scalar(tags: dict[int, object], tag: int) -> int:
    value = tags.get(tag)
    if value is None:
        if tag in TAG_DEFAULTS:
            return TAG_DEFAULTS[tag]
        raise CogError(f"missing TIFF tag {tag}")
    if not isinstance(value, list) or len(value) != 1:
        raise CogError(f"tag {tag} is not a scalar: {value!r}")
    return int(value[0])


def gdal_items(tags: dict[int, object]) -> dict[str, str]:
    text = tags.get(42112)
    if not isinstance(text, str):
        raise CogError("missing GDAL_METADATA tag 42112")
    items: dict[str, str] = {}
    for name, value in re.findall(r'<Item name="([^"]+)"(?: [^>]*)?>([^<]*)</Item>', text):
        items.setdefault(name, value)
    return items


def check_structure(data: bytes, file_size: int | None = None, allow_truncated: bool = False) -> list[dict[int, object]]:
    """Reject anything that is not an HLS S30 v2.0 VAA COG of the pinned layout.

    data may be the full file or (probe) a header prefix; file_size bounds
    the tile tables when only a prefix is available.
    """
    ifds = parse_ifds(data, allow_truncated=allow_truncated)
    limit = file_size if file_size is not None else len(data)
    if len(ifds) != 1 + len(OVERVIEW_SIZES):
        raise CogError(f"expected primary IFD plus {len(OVERVIEW_SIZES)} overviews, found {len(ifds)} IFDs")
    primary = ifds[0]
    actual = {tag: scalar(primary, tag) for tag in EXPECTED_PRIMARY}
    if actual != EXPECTED_PRIMARY:
        raise CogError(f"unexpected primary TIFF structure {actual}")
    if primary.get(254) not in (None, [0]):
        raise CogError("IFD0 is flagged as a reduced-resolution image")
    if str(primary.get(42113, "")).strip() != str(FILL):
        raise CogError(f"GDAL nodata is {primary.get(42113)!r}, expected {FILL}")
    meta = gdal_items(primary)
    wrong = {k: (meta.get(k), v) for k, v in EXPECTED_GDAL_METADATA.items() if meta.get(k) != v}
    if wrong:
        raise CogError(f"GDAL metadata mismatch {wrong}")
    pixel = primary.get(33550)
    if not isinstance(pixel, list) or [round(x, 6) for x in pixel[:2]] != [30.0, 30.0]:
        raise CogError(f"unexpected ModelPixelScale {pixel!r}")
    for overview, size in zip(ifds[1:], OVERVIEW_SIZES):
        geom = tuple(scalar(overview, t) for t in (254, 256, 257, 258, 259, 317, 322, 323, 339))
        if geom != (1, size, size, 16, 8, 2, OVERVIEW_TILE, OVERVIEW_TILE, 1):
            raise CogError(f"unexpected overview IFD geometry {geom}")
        for off, n in zip(overview.get(324, []), overview.get(325, [])):
            if off <= 0 or n <= 0 or off + n > limit:
                raise CogError(f"overview tile range outside file offset={off} bytes={n}")
    tiles = -(-WIDTH // TILE) * -(-HEIGHT // TILE)
    offsets, counts = primary.get(324), primary.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list) or len(offsets) != tiles or len(counts) != tiles:
        raise CogError("primary tile tables have the wrong length")
    for off, n in zip(offsets, counts):
        if off <= 0 or n <= 0 or off + n > limit:
            raise CogError(f"tile range outside file offset={off} bytes={n}")
    return ifds


def inflate_exact(payload: bytes, expected: int) -> bytes:
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(payload)
        raw += inflater.flush()
    except zlib.error as exc:
        raise CogError(f"corrupt Deflate tile stream: {exc}") from exc
    if not inflater.eof:
        raise CogError("truncated Deflate tile stream")
    if inflater.unused_data:
        raise CogError(f"{len(inflater.unused_data)} unexpected bytes after Deflate tile stream")
    if len(raw) != expected:
        raise CogError(f"decoded tile bytes={len(raw)} expected={expected}")
    return raw


def undo_predictor2_u16(raw: bytes, tile_w: int, tile_h: int) -> array:
    """Undo TIFF Predictor 2 on a little-endian uint16 tile (running sum mod 2**16 per row)."""
    diffs = array("H")
    diffs.frombytes(raw)
    if sys.byteorder != "little":
        diffs.byteswap()
    if len(diffs) != tile_w * tile_h:
        raise CogError("tile sample count mismatch")
    out = array("H")
    for row in range(tile_h):
        seg = diffs[row * tile_w:(row + 1) * tile_w]
        out.extend([v & 0xFFFF for v in accumulate(seg)])
    return out


def assemble_tiles(data: bytes, width: int, height: int, tile_w: int, tile_h: int,
                   offsets: list[int], counts: list[int]) -> array:
    """Inflate + unpredict every tile and crop TIFF edge padding into a row-major uint16 grid."""
    across = -(-width // tile_w)
    down = -(-height // tile_h)
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError("tile table length mismatch")
    out = array("H", bytes(2 * width * height))
    for index, (off, n) in enumerate(zip(offsets, counts)):
        tile = undo_predictor2_u16(inflate_exact(data[off:off + n], tile_w * tile_h * 2), tile_w, tile_h)
        tx, ty = index % across, index // across
        copy_w = min(tile_w, width - tx * tile_w)
        copy_h = min(tile_h, height - ty * tile_h)
        for row in range(copy_h):
            src = row * tile_w
            dst = (ty * tile_h + row) * width + tx * tile_w
            out[dst:dst + copy_w] = tile[src:src + copy_w]
    return out


def grid_to_le_bytes(grid: array) -> bytes:
    if sys.byteorder != "little":
        grid = array("H", grid)
        grid.byteswap()
    return grid.tobytes()


def decode_primary(data: bytes) -> bytes:
    """Return the 3660x3660 primary VAA grid as row-major little-endian uint16 bytes."""
    ifds = check_structure(data)
    primary = ifds[0]
    grid = assemble_tiles(data, WIDTH, HEIGHT, TILE, TILE, list(primary[324]), list(primary[325]))
    return grid_to_le_bytes(grid)


def decode_smallest_overview(data: bytes, file_size: int) -> tuple[int, array]:
    """Decode the 229x229 overview from a header prefix (probe screening)."""
    ifds = check_structure(data, file_size=file_size, allow_truncated=False)
    ov = ifds[-1]
    size = OVERVIEW_SIZES[-1]
    offsets, counts = list(ov[324]), list(ov[325])
    if max(o + n for o, n in zip(offsets, counts)) > len(data):
        raise CogError("smallest overview not contained in header prefix")
    return size, assemble_tiles(data, size, size, OVERVIEW_TILE, OVERVIEW_TILE, offsets, counts)


def main(argv: list[str]) -> int:
    """Header check mode: hls_cog.py --check-headers PLAN.tsv RASTER_DIR."""
    if len(argv) != 4 or argv[1] != "--check-headers":
        print(main.__doc__, file=sys.stderr)
        return 2
    import csv
    from pathlib import Path
    plan, raster_dir = Path(argv[2]), Path(argv[3])
    with plan.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for row in rows:
        path = raster_dir / f"{row['item_id']}.VAA.tif"
        data = path.read_bytes()
        try:
            check_structure(data)
            meta = gdal_items(parse_ifds(data)[0])
            zone = meta.get("UTM_ZONE_HEMISPHERE", "")
            tile = row["mgrs_tile"]  # e.g. T15TVF: UTM zone 15, latitude band T (N hemisphere)
            want = f"{int(tile[1:3])}{'N' if tile[3] >= 'N' else 'S'}"
            if re.sub(r"^0+", "", zone) != want:
                raise CogError(f"UTM_ZONE_HEMISPHERE {zone!r} does not match tile {tile} ({want})")
        except CogError as exc:
            print(f"FATAL: header check failed item={row['item_id']}: {exc}", file=sys.stderr)
            return 1
        print(f"header_ok item={row['item_id']} tile={row['mgrs_tile']} utm={meta.get('UTM_ZONE_HEMISPHERE')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
