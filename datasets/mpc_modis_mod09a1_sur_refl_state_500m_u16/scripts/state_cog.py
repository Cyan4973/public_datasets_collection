#!/usr/bin/env python3
"""Strict pure-stdlib reader for Planetary Computer MOD09A1.061 sur_refl_state_500m COGs.

Used by download.sh (header validation) and build.sh (primary-grid decode).
verify.sh deliberately uses its own independent decoder.

The files are little-endian classic TIFFs. IFD0 is the 2400x2400 primary grid:
uint16, SampleFormat 1, Deflate, 512x512 tiles, GDAL nodata 65535. It is
followed by three reduced-resolution overview IFDs (1200, 600, 300), which the
recipe ignores. 2400 = 4x512 + 352, so the last tile column and row carry
TIFF padding that is cropped. All probed files use Predictor 1 (none).
Predictor 2 (horizontal differencing, 16-bit) is also decoded; any other
predictor is rejected.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from array import array

WIDTH = 2400
HEIGHT = 2400
TILE = 512
FILL = 65535
VALID_MIN = 0
VALID_MAX = 57343
OVERVIEW_SIZES = [1200, 600, 300]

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
    322: TILE,    # TileWidth
    323: TILE,    # TileLength
    339: 1,       # SampleFormat: unsigned integer
}
TAG_DEFAULTS = {259: 1, 277: 1, 284: 1, 317: 1, 339: 1}
ALLOWED_PREDICTORS = (1, 2)


class CogError(ValueError):
    pass


def parse_ifds(data: bytes) -> list[dict[int, object]]:
    """Parse every IFD of a little-endian classic TIFF into {tag: values}."""
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise CogError("not a little-endian classic TIFF")
    offset = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    seen: set[int] = set()
    while offset:
        if offset in seen or offset + 2 > len(data):
            raise CogError(f"invalid IFD offset {offset}")
        seen.add(offset)
        count = struct.unpack_from("<H", data, offset)[0]
        end = offset + 2 + 12 * count
        if end + 4 > len(data):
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


def check_primary_tags(primary: dict[int, object], width: int, height: int, tile: int) -> int:
    """Check the primary IFD layout and return its predictor (1 or 2)."""
    expected = dict(EXPECTED_PRIMARY)
    expected.update({256: width, 257: height, 322: tile, 323: tile})
    actual = {tag: scalar(primary, tag) for tag in expected}
    if actual != expected:
        raise CogError(f"unexpected primary TIFF structure {actual}")
    predictor = scalar(primary, 317)
    if predictor not in ALLOWED_PREDICTORS:
        raise CogError(f"unsupported TIFF predictor {predictor}")
    return predictor


def check_structure(data: bytes, item_id: str, tile: str, start_date: str, end_date: str) -> tuple[dict[int, object], int]:
    """Reject anything that is not the pinned MOD09A1.061 Terra sur_refl_state_500m composite."""
    ifds = parse_ifds(data)
    if len(ifds) != 1 + len(OVERVIEW_SIZES):
        raise CogError(f"expected primary IFD plus {len(OVERVIEW_SIZES)} overviews, found {len(ifds)} IFDs")
    primary = ifds[0]
    predictor = check_primary_tags(primary, WIDTH, HEIGHT, TILE)
    if predictor != 1:
        # Every pinned file was probed with Predictor 1; a change means the
        # mirror re-encoded the blob, which the pinned MD5 would also catch.
        raise CogError(f"pinned files use Predictor 1, found {predictor}")
    if primary.get(254) not in (None, [0]):
        raise CogError("IFD0 is flagged as a reduced-resolution image")
    if str(primary.get(42113, "")).strip() != str(FILL):
        raise CogError(f"GDAL nodata is {primary.get(42113)!r}, expected {FILL}")
    for overview, size in zip(ifds[1:], OVERVIEW_SIZES):
        if scalar(overview, 254) != 1 or scalar(overview, 256) != size or scalar(overview, 257) != size:
            raise CogError("unexpected overview IFD geometry")
        for off, n in zip(overview.get(324, []), overview.get(325, [])):
            if off <= 0 or n <= 0 or off + n > len(data):
                raise CogError(f"overview tile range outside file offset={off} bytes={n}")
    tiles = (WIDTH + TILE - 1) // TILE * ((HEIGHT + TILE - 1) // TILE)
    offsets, counts = primary.get(324), primary.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list) or len(offsets) != tiles or len(counts) != tiles:
        raise CogError("primary tile tables have the wrong length")
    for off, n in zip(offsets, counts):
        if off <= 0 or n <= 0 or off + n > len(data):
            raise CogError(f"tile range outside file offset={off} bytes={n}")
    meta = gdal_items(primary)
    h, v = int(tile[1:3]), int(tile[4:6])
    expected_meta = {
        "SHORTNAME": "MOD09A1",
        "VERSIONID": "61",
        "ASSOCIATEDPLATFORMSHORTNAME.1": "Terra",
        "PARAMETERNAME.1": "MOD09A1",
        "LOCALGRANULEID": f"{item_id}.hdf",
        "RANGEBEGINNINGDATE": start_date,
        "RANGEENDINGDATE": end_date,
        "long_name": "Surface_reflectance_500m_state_flags",
        "units": "bit field",
        "_FillValue": str(FILL),
        "valid_range": f"{VALID_MIN}, {VALID_MAX}",
    }
    wrong = {k: (meta.get(k), want) for k, want in expected_meta.items() if meta.get(k) != want}
    if wrong:
        raise CogError(f"GDAL metadata mismatch {wrong}")
    for key, number in (("HORIZONTALTILENUMBER", h), ("VERTICALTILENUMBER", v)):
        if not re.fullmatch(r"\d{1,2}", meta.get(key, "")) or int(meta[key]) != number:
            raise CogError(f"GDAL metadata {key}={meta.get(key)!r}, expected {number}")
    if "QA bitmap index" not in meta or "cloud state" not in meta["QA bitmap index"]:
        raise CogError("embedded 'QA bitmap index' bit-layout description missing")
    return primary, predictor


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


def undo_predictor2(tile: bytes, tile_w: int, tile_h: int) -> bytes:
    """Undo TIFF horizontal differencing for one 16-bit single-sample tile."""
    values = array("H")
    values.frombytes(tile)
    if sys.byteorder != "little":
        values.byteswap()
    for row in range(tile_h):
        base = row * tile_w
        acc = values[base]
        for col in range(1, tile_w):
            acc = (acc + values[base + col]) & 0xFFFF
            values[base + col] = acc
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def assemble_tiles(data: bytes, width: int, height: int, tile_w: int, tile_h: int,
                   offsets: list[int], counts: list[int], predictor: int = 1, element: int = 2) -> bytes:
    """Inflate every tile and crop TIFF edge padding into a row-major grid."""
    if predictor not in ALLOWED_PREDICTORS:
        raise CogError(f"unsupported TIFF predictor {predictor}")
    across = (width + tile_w - 1) // tile_w
    down = (height + tile_h - 1) // tile_h
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError("tile table length mismatch")
    out = bytearray(width * height * element)
    row_bytes = width * element
    tile_row_bytes = tile_w * element
    for index, (off, n) in enumerate(zip(offsets, counts)):
        tile = inflate_exact(data[off:off + n], tile_w * tile_h * element)
        if predictor == 2:
            tile = undo_predictor2(tile, tile_w, tile_h)
        tx, ty = index % across, index // across
        copy_w = min(tile_w, width - tx * tile_w) * element
        copy_h = min(tile_h, height - ty * tile_h)
        for row in range(copy_h):
            src = row * tile_row_bytes
            dst = (ty * tile_h + row) * row_bytes + tx * tile_w * element
            out[dst:dst + copy_w] = tile[src:src + copy_w]
    return bytes(out)


def decode_primary(data: bytes, item_id: str, tile: str, start_date: str, end_date: str) -> bytes:
    primary, predictor = check_structure(data, item_id, tile, start_date, end_date)
    return assemble_tiles(data, WIDTH, HEIGHT, TILE, TILE, list(primary[324]), list(primary[325]), predictor)


def source_name(item_id: str) -> str:
    return f"{item_id}_sur_refl_state_500m.tif"


def main(argv: list[str]) -> int:
    """Header check mode: state_cog.py --check-headers PLAN.tsv RASTER_DIR."""
    if len(argv) != 4 or argv[1] != "--check-headers":
        print(main.__doc__, file=sys.stderr)
        return 2
    import csv
    from pathlib import Path
    plan, raster_dir = Path(argv[2]), Path(argv[3])
    with plan.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for row in rows:
        data = (raster_dir / source_name(row["item_id"])).read_bytes()
        try:
            check_structure(data, row["item_id"], row["tile"], row["start_date"], row["end_date"])
        except CogError as exc:
            print(f"FATAL: header check failed item={row['item_id']}: {exc}", file=sys.stderr)
            return 1
        print(f"header_ok item={row['item_id']} tile={row['tile']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
