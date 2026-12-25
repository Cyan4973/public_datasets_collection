#!/usr/bin/env python3
"""Strict pure-stdlib reader for Planetary Computer MOD11A1.061 Day_view_angl COGs.

Used by probe.py (plan selection), download.sh (header validation) and
build.sh (primary-grid decode). verify.sh deliberately uses its own
independent decoder (verify_samples.py).

The files are little-endian classic TIFFs. IFD0 is the 1200x1200 primary grid
(uint8, SampleFormat 1, 1 sample per pixel, Deflate compression 8 or 32946,
predictor 1, 512x512 tiles, GDAL nodata 255). It is followed by
reduced-resolution overview IFDs (NewSubfileType 1), which are ignored: only
IFD0 is decoded.
"""
from __future__ import annotations

import re
import struct
import sys
import zlib

WIDTH = 1200
HEIGHT = 1200
TILE = 512
NODATA = 255
VALID_MIN = 0
VALID_MAX = 130
ADD_OFFSET = "-65"
SCALE = "1"
LONG_NAME = "View zenith angle of daytime Land-surface Temperature"
ASSET = "Day_view_angl"

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}

# Tag -> allowed values for the primary IFD.
EXPECTED_PRIMARY = {
    256: (WIDTH,),        # ImageWidth
    257: (HEIGHT,),       # ImageLength
    258: (8,),            # BitsPerSample
    259: (8, 32946),      # Compression: Adobe Deflate or legacy Deflate
    277: (1,),            # SamplesPerPixel
    284: (1,),            # PlanarConfiguration
    317: (1,),            # Predictor: none (anything else is fatal)
    322: (TILE,),         # TileWidth
    323: (TILE,),         # TileLength
    339: (1,),            # SampleFormat: unsigned integer
}
TAG_DEFAULTS = {259: 1, 277: 1, 284: 1, 317: 1, 339: 1}

# Lookup table: 1 for a byte value that is neither valid (0..130) nor fill (255).
INVALID_TABLE = bytes(0 if (VALID_MIN <= v <= VALID_MAX or v == NODATA) else 1 for v in range(256))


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
        if offset in seen or offset + 2 > len(data) or len(ifds) > 16:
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
    """Dataset-level GDAL metadata items (first occurrence wins)."""
    text = tags.get(42112)
    if not isinstance(text, str):
        raise CogError("missing GDAL_METADATA tag 42112")
    items: dict[str, str] = {}
    for name, value in re.findall(r'<Item name="([^"]+)"(?: [^>]*)?>([^<]*)</Item>', text):
        items.setdefault(name, value)
    return items


def check_metadata(meta: dict[str, str], item_id: str, tile: str, date: str) -> None:
    h, v = int(tile[1:3]), int(tile[4:6])
    expected = {
        "SHORTNAME": "MOD11A1",
        "VERSIONID": "61",
        "ASSOCIATEDPLATFORMSHORTNAME.1": "Terra",
        "LOCALGRANULEID": f"{item_id}.hdf",
        "RANGEBEGINNINGDATE": date,
        "RANGEENDINGDATE": date,
        "identifier_product_doi": "10.5067/MODIS/MOD11A1.061",
        "long_name": LONG_NAME,
        "_FillValue": str(NODATA),
        "valid_range": f"{VALID_MIN}, {VALID_MAX}",
        "scale_factor": SCALE,
        "add_offset": ADD_OFFSET,
    }
    wrong = {k: (meta.get(k), want) for k, want in expected.items() if meta.get(k) != want}
    for key, want in (("HORIZONTALTILENUMBER", h), ("VERTICALTILENUMBER", v)):
        got = meta.get(key, "")
        if not got.strip().isdigit() or int(got) != want:
            wrong[key] = (got, want)
    if wrong:
        raise CogError(f"GDAL metadata mismatch {wrong}")


def check_primary(primary: dict[int, object], file_size: int) -> None:
    actual = {tag: scalar(primary, tag) for tag in EXPECTED_PRIMARY}
    bad = {tag: val for tag, val in actual.items() if val not in EXPECTED_PRIMARY[tag]}
    if bad:
        raise CogError(f"unexpected primary TIFF structure {bad} (need uint8 1-band Deflate predictor 1 512x512 tiles)")
    if primary.get(254) not in (None, [0]):
        raise CogError("IFD0 is flagged as a reduced-resolution image")
    if str(primary.get(42113, "")).strip() != str(NODATA):
        raise CogError(f"GDAL nodata is {primary.get(42113)!r}, expected {NODATA}")
    tiles = ((WIDTH + TILE - 1) // TILE) * ((HEIGHT + TILE - 1) // TILE)
    offsets, counts = primary.get(324), primary.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list) or len(offsets) != tiles or len(counts) != tiles:
        raise CogError("primary tile tables have the wrong length")
    for off, n in zip(offsets, counts):
        if off <= 0 or n <= 0 or off + n > file_size:
            raise CogError(f"tile range outside file offset={off} bytes={n}")


def check_structure(data: bytes, item_id: str, tile: str, date: str) -> dict[int, object]:
    """Reject anything that is not the pinned MOD11A1.061 Terra Day_view_angl tile."""
    ifds = parse_ifds(data)
    primary = ifds[0]
    check_primary(primary, len(data))
    for overview in ifds[1:]:
        if scalar(overview, 254) != 1:
            raise CogError("a non-primary IFD is not flagged as a reduced-resolution overview")
    check_metadata(gdal_items(primary), item_id, tile, date)
    return primary


def granule_metadata(data: bytes) -> dict[str, str]:
    return gdal_items(parse_ifds(data)[0])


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


def assemble_tiles(data: bytes, width: int, height: int, tile_w: int, tile_h: int,
                   offsets: list[int], counts: list[int]) -> bytes:
    """Inflate every tile and crop TIFF edge padding into a row-major uint8 grid."""
    across = (width + tile_w - 1) // tile_w
    down = (height + tile_h - 1) // tile_h
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError("tile table length mismatch")
    out = bytearray(width * height)
    for index, (off, n) in enumerate(zip(offsets, counts)):
        tile = inflate_exact(data[off:off + n], tile_w * tile_h)
        tx, ty = index % across, index // across
        copy_w = min(tile_w, width - tx * tile_w)
        copy_h = min(tile_h, height - ty * tile_h)
        for row in range(copy_h):
            src = row * tile_w
            dst = (ty * tile_h + row) * width + tx * tile_w
            out[dst:dst + copy_w] = tile[src:src + copy_w]
    return bytes(out)


def check_values(grid: bytes) -> None:
    bad = grid.translate(INVALID_TABLE).count(1)
    if bad:
        raise CogError(f"{bad} pixels outside valid range {VALID_MIN}..{VALID_MAX} and not fill {NODATA}")


def decode_primary(data: bytes, item_id: str, tile: str, date: str) -> bytes:
    primary = check_structure(data, item_id, tile, date)
    grid = assemble_tiles(data, WIDTH, HEIGHT, TILE, TILE, list(primary[324]), list(primary[325]))
    check_values(grid)
    return grid


def main(argv: list[str]) -> int:
    """Header check mode: mod11a1_cog.py --check-headers PLAN.tsv RASTER_DIR."""
    if len(argv) != 4 or argv[1] != "--check-headers":
        print(main.__doc__, file=sys.stderr)
        return 2
    import csv
    from pathlib import Path
    plan, raster_dir = Path(argv[2]), Path(argv[3])
    with plan.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for row in rows:
        path = raster_dir / f"{row['item_id']}_{ASSET}.tif"
        data = path.read_bytes()
        try:
            decode_primary(data, row["item_id"], row["tile"], row["date"])
        except CogError as exc:
            print(f"FATAL: check failed item={row['item_id']}: {exc}", file=sys.stderr)
            return 1
        print(f"header_and_range_ok item={row['item_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
