#!/usr/bin/env python3
"""Pure-stdlib reader for Landsat C2 L2SP ST_CDIST Cloud-Optimized GeoTIFFs.

Every Landsat 8/9 Collection 2 Level-2 Science Product ST_CDIST file (asset
`cdist` of the Planetary Computer collection landsat-c2-l2) is a classic
little-endian TIFF whose first IFD holds one signed 16-bit sample per pixel
(BitsPerSample 16, SampleFormat 2), Deflate compressed (Compression 8) in
square tiles with no predictor (Predictor 1), GDAL_NODATA "-9999".
Reduced-resolution overview IFDs follow it and are ignored by `decode`.

The accepted layout is deliberately narrow: any other bit depth, sample
format, compression, predictor, planar configuration, nodata string, or a
sparse (never written) IFD-0 tile is a hard error, so a changed upstream
encoding cannot silently produce wrong numbers.

The tiles hold little-endian int16 bytes, which are already the output
encoding: decoding is inflate + tile reassembly + cropping of the right and
bottom edge-tile padding to the IFD-0 width and height (rows north to south,
columns west to east).

Usage:
    cdist_cog.py header <file> [--partial]  IFD-0 structure as JSON (--partial
                                            accepts a header-only prefix)
    cdist_cog.py validate <file>            header + every IFD-0 tile inflates
    cdist_cog.py selftest                   synthetic round trip (both decoders)
"""
from __future__ import annotations

import json
import math
import struct
import sys
import zlib

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}
NODATA_TEXT = "-9999"
NODATA = -9999
ELEMENT = 2


class CogError(ValueError):
    pass


def _entry_value(data: bytes, field_type: int, count: int, raw: bytes, partial: bool):
    size = TYPE_SIZE.get(field_type)
    if size is None:
        raise CogError(f"unsupported TIFF field type {field_type}")
    nbytes = size * count
    if nbytes <= 4:
        blob = raw[:nbytes]
    else:
        offset = struct.unpack("<I", raw)[0]
        if offset + nbytes > len(data):
            if partial:
                return None
            raise CogError(f"TIFF value outside file offset={offset} bytes={nbytes}")
        blob = data[offset:offset + nbytes]
    if field_type == 2:
        return blob.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    fmt = TYPE_FMT.get(field_type)
    if fmt is None:
        return blob
    return list(struct.unpack("<" + fmt * count, blob))


def parse_ifds(data: bytes, partial: bool = False) -> list[dict[int, object]]:
    if data[:4] != b"II*\x00":
        raise CogError(f"not a classic little-endian TIFF (magic={data[:4]!r})")
    offset = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    seen: set[int] = set()
    while offset:
        if offset in seen:
            raise CogError(f"IFD loop at offset {offset}")
        if offset + 2 > len(data):
            if partial and ifds:
                break
            raise CogError(f"invalid IFD offset {offset}")
        seen.add(offset)
        count = struct.unpack_from("<H", data, offset)[0]
        end = offset + 2 + 12 * count
        if end + 4 > len(data):
            if partial and ifds:
                break
            raise CogError(f"truncated IFD at offset {offset}")
        tags: dict[int, object] = {}
        for i in range(count):
            pos = offset + 2 + 12 * i
            tag, field_type, n = struct.unpack_from("<HHI", data, pos)
            tags[tag] = _entry_value(data, field_type, n, data[pos + 8:pos + 12], partial)
        ifds.append(tags)
        offset = struct.unpack_from("<I", data, end)[0]
        if len(ifds) > 64:
            raise CogError("too many IFDs")
    return ifds


def _ints(tags: dict[int, object], tag: int, default: list[int] | None = None) -> list[int]:
    value = tags.get(tag)
    if isinstance(value, list) and value:
        return [int(v) for v in value]
    if value is None and tag in tags:
        raise CogError(f"TIFF tag {tag} lies outside the probed bytes")
    if default is not None:
        return default
    raise CogError(f"missing TIFF tag {tag}")


def _scalar(tags: dict[int, object], tag: int, default: int | None = None) -> int:
    values = _ints(tags, tag, None if default is None else [default])
    if len(values) != 1:
        raise CogError(f"TIFF tag {tag} has {len(values)} values, expected 1")
    return values[0]


def structure(data: bytes, partial: bool = False) -> dict:
    """Validate IFD 0 (single-band int16, Deflate, predictor 1, tiled, nodata -9999)."""
    ifds = parse_ifds(data, partial)
    tags = ifds[0]
    if _scalar(tags, 254, 0) != 0:
        raise CogError("first IFD is not the full-resolution image")
    width, height = _scalar(tags, 256), _scalar(tags, 257)
    if width <= 0 or height <= 0:
        raise CogError(f"invalid image size {width}x{height}")
    if _scalar(tags, 277, 1) != 1:
        raise CogError("SamplesPerPixel != 1")
    bps = _ints(tags, 258)
    if bps != [16]:
        raise CogError(f"BitsPerSample {bps}, expected [16]")
    sample_format = _scalar(tags, 339, 1)
    if sample_format != 2:
        raise CogError(f"SampleFormat {sample_format}, expected 2 (signed integer)")
    if _scalar(tags, 284, 1) != 1:
        raise CogError("PlanarConfiguration != 1")
    compression = _scalar(tags, 259, 1)
    if compression != 8:
        raise CogError(f"Compression {compression}, expected 8 (Deflate)")
    predictor = _scalar(tags, 317, 1)
    if predictor != 1:
        raise CogError(f"Predictor {predictor}, expected 1 (none)")
    if 322 not in tags or 323 not in tags:
        raise CogError("IFD 0 is not tiled")
    tw, th = _scalar(tags, 322), _scalar(tags, 323)
    if tw <= 0 or th <= 0 or tw % 16 or th % 16:
        raise CogError(f"invalid tile size {tw}x{th}")
    across, down = math.ceil(width / tw), math.ceil(height / th)
    offsets, counts = _ints(tags, 324), _ints(tags, 325)
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError(f"tile table sizes {len(offsets)}/{len(counts)} != {across * down}")
    for index, (off, cnt) in enumerate(zip(offsets, counts)):
        if cnt <= 0 or off <= 0:
            raise CogError(f"tile {index} sparse or invalid offset={off} bytes={cnt}")
        if not partial and off + cnt > len(data):
            raise CogError(f"tile {index} outside file offset={off} bytes={cnt}")
    for level, ifd in enumerate(ifds[1:], 1):
        if _scalar(ifd, 254, 0) & 1 != 1:
            raise CogError(f"IFD {level} is not a reduced-resolution overview")
    nodata = tags.get(42113)
    nodata = nodata.strip() if isinstance(nodata, str) else None
    if nodata != NODATA_TEXT:
        raise CogError(f"GDAL_NODATA {nodata!r}, expected {NODATA_TEXT!r}")
    pixel_scale = tags.get(33550)
    return {
        "width": width,
        "height": height,
        "bits_per_sample": 16,
        "sample_format": sample_format,
        "compression": compression,
        "predictor": predictor,
        "tile_width": tw,
        "tile_height": th,
        "tiles_across": across,
        "tiles_down": down,
        "ifd_count": len(ifds),
        "gdal_nodata": nodata,
        "pixel_scale": [float(v) for v in pixel_scale[:2]] if isinstance(pixel_scale, list) else None,
        "tile_offsets": offsets,
        "tile_byte_counts": counts,
    }


def public_structure(info: dict) -> dict:
    return {k: v for k, v in info.items() if k not in ("tile_offsets", "tile_byte_counts")}


def _inflate(payload: bytes, expected: int, index: int) -> bytes:
    try:
        tile = zlib.decompress(payload)
    except zlib.error as exc:
        raise CogError(f"tile {index}: deflate error {exc}") from exc
    if len(tile) != expected:
        raise CogError(f"tile {index}: inflated {len(tile)} bytes, expected {expected}")
    return tile


def decode(data: bytes, info: dict | None = None) -> bytes:
    """Rebuild IFD 0 as row-major little-endian int16 bytes (height * width * 2)."""
    info = structure(data) if info is None else info
    width, height = info["width"], info["height"]
    tw, th, across = info["tile_width"], info["tile_height"], info["tiles_across"]
    row_bytes = width * ELEMENT
    tile_row_bytes = tw * ELEMENT
    out = bytearray(height * row_bytes)
    for index, (off, cnt) in enumerate(zip(info["tile_offsets"], info["tile_byte_counts"])):
        tile = _inflate(data[off:off + cnt], tw * th * ELEMENT, index)
        tx, ty = index % across, index // across
        copy_w = min(tw, width - tx * tw) * ELEMENT
        copy_h = min(th, height - ty * th)
        for r in range(copy_h):
            src = r * tile_row_bytes
            dst = (ty * th + r) * row_bytes + tx * tile_row_bytes
            out[dst:dst + copy_w] = tile[src:src + copy_w]
    return bytes(out)


def validate(data: bytes) -> dict:
    info = structure(data)
    expected = info["tile_width"] * info["tile_height"] * ELEMENT
    for index, (off, cnt) in enumerate(zip(info["tile_offsets"], info["tile_byte_counts"])):
        _inflate(data[off:off + cnt], expected, index)
    return public_structure(info)


# ---------------------------------------------------------------------------
# Synthetic self-test: an independent TIFF writer (int16 tiles with garbage
# edge padding, an overview IFD) and a round trip through this decoder and the
# separate verify decoder, plus structural rejections.

def synthetic_tiff(width: int, height: int, tile: int, seed: int, *, nodata: bytes = b"-9999\x00",
                   bps: int = 16, sample_format: int = 2, compression: int = 8, predictor: int = 1,
                   sparse: tuple[int, ...] = ()) -> tuple[bytes, bytes]:
    """Return (tiff_bytes, expected_raster_le_int16) for a distance-like int16 image."""
    import array
    import random

    rng = random.Random(seed)
    clouds = [(rng.randrange(width), rng.randrange(height), rng.randint(1, 6)) for _ in range(3)]
    values = array.array("h", [0]) * (width * height)
    for y in range(height):
        for x in range(width):
            inside = (x - y // 4) > width // 8 and (x - y // 4) < width - width // 8
            if not inside:
                values[y * width + x] = NODATA
                continue
            d = min(max(0.0, math.hypot(x - cx, y - cy) - r) for cx, cy, r in clouds)
            v = int(round(d * 3)) + (900 if (x * 7 + y) % 29 == 0 else 0)  # spikes cross byte boundaries
            values[y * width + x] = min(32767, v)
    if sys.byteorder != "little":
        values.byteswap()
    raster = values.tobytes()
    across, down = math.ceil(width / tile), math.ceil(height / tile)
    pad = struct.pack("<h", 12345)
    tiles: list[bytes] = []
    for ty in range(down):
        for tx in range(across):
            block = bytearray(pad * (tile * tile))  # padding beyond the edge must be cropped
            for r in range(tile):
                y = ty * tile + r
                if y >= height:
                    continue
                for c in range(tile):
                    x = tx * tile + c
                    if x < width:
                        i = 2 * (y * width + x)
                        block[2 * (r * tile + c):2 * (r * tile + c) + 2] = raster[i:i + 2]
            tiles.append(zlib.compress(bytes(block), 6))

    def build_ifd(entries: list, data_offset: int, next_ifd: int) -> bytes:
        ifd = bytearray(struct.pack("<H", len(entries)))
        blob = bytearray()
        for tag, typ, vals in sorted(entries, key=lambda e: e[0]):
            raw = bytes(vals) if typ == 2 else struct.pack("<" + TYPE_FMT[typ] * len(vals), *vals)
            count = len(raw) if typ == 2 else len(vals)
            if len(raw) <= 4:
                ifd += struct.pack("<HHI", tag, typ, count) + raw.ljust(4, b"\x00")
            else:
                ifd += struct.pack("<HHI", tag, typ, count) + struct.pack("<I", data_offset + len(blob))
                blob += raw + (b"\x00" if len(raw) % 2 else b"")
        ifd += struct.pack("<I", next_ifd)
        return bytes(ifd + blob)

    def layout(tile_start: int) -> bytes:
        offsets, cursor = [], tile_start
        for k, t in enumerate(tiles):
            offsets.append(0 if k in sparse else cursor)
            cursor += 0 if k in sparse else len(t)
        primary = [
            (256, 4, [width]), (257, 4, [height]), (258, 3, [bps]), (259, 3, [compression]),
            (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [predictor]), (322, 3, [tile]),
            (323, 3, [tile]), (324, 4, offsets),
            (325, 4, [0 if k in sparse else len(t) for k, t in enumerate(tiles)]),
            (339, 3, [sample_format]), (33550, 12, [30.0, 30.0, 0.0]), (42113, 2, nodata),
        ]
        overview = [(254, 4, [1]), (256, 4, [1]), (257, 4, [1]), (258, 3, [16]), (259, 3, [8]),
                    (277, 3, [1]), (322, 3, [16]), (323, 3, [16]), (324, 4, [tile_start]), (325, 4, [1]),
                    (339, 3, [2]), (42113, 2, b"-9999\x00")]
        ifd0_at = 8
        ifd0_head = 2 + 12 * len(primary) + 4
        ifd0_size = len(build_ifd(primary, ifd0_at + ifd0_head, 0))
        ovr_at = ifd0_at + ifd0_size + (ifd0_size % 2)
        ovr_head = 2 + 12 * len(overview) + 4
        header = bytearray(b"II*\x00" + struct.pack("<I", ifd0_at))
        header += build_ifd(primary, ifd0_at + ifd0_head, ovr_at)
        header += b"\x00" * (ovr_at - len(header))
        header += build_ifd(overview, ovr_at + ovr_head, 0)
        return bytes(header)

    header_len = len(layout(0))
    tile_start = header_len + (-header_len % 16)
    header = layout(tile_start)
    if len(header) != header_len:
        raise RuntimeError("synthetic header size changed between layout passes")
    out = bytearray(header) + b"\x00" * (tile_start - header_len)
    for k, t in enumerate(tiles):
        if k not in sparse:
            out += t
    return bytes(out), raster


def selftest() -> int:
    import os
    import tempfile

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cdist_independent_decode as independent  # noqa: E402

    cases = [(37, 23, 16, 1), (48, 32, 16, 2), (70, 50, 32, 3), (300, 270, 256, 4), (513, 260, 256, 5)]
    for width, height, tile, seed in cases:
        tiff, expected = synthetic_tiff(width, height, tile, seed)
        info = structure(tiff)
        got = decode(tiff, info)
        if got != expected:
            raise SystemExit(f"selftest FAIL build decoder {width}x{height} tile={tile}")
        with tempfile.NamedTemporaryFile(suffix=".tif") as fh:
            fh.write(tiff)
            fh.flush()
            shape, again = independent.decode_file(fh.name)
        if again != expected or shape != (height, width):
            raise SystemExit(f"selftest FAIL independent decoder {width}x{height} tile={tile}")
        prefix = tiff[:min(info["tile_offsets"])]
        if public_structure(structure(prefix, partial=True)) != public_structure(info):
            raise SystemExit("selftest FAIL: partial header parse differs")
        try:
            structure(prefix)
        except CogError:
            pass
        else:
            raise SystemExit("selftest FAIL: header-only prefix accepted as a full file")
        vals = struct.unpack(f"<{width * height}h", expected)
        print(f"selftest ok {width}x{height} tile={tile} values={len(vals)} fill={vals.count(NODATA)} "
              f"max={max(vals)} gt255={sum(1 for v in vals if v > 255)}")
    rejections = {
        "8-bit samples": synthetic_tiff(37, 23, 16, 1, bps=8)[0],
        "unsigned samples": synthetic_tiff(37, 23, 16, 1, sample_format=1)[0],
        "LZW compression": synthetic_tiff(37, 23, 16, 1, compression=5)[0],
        "predictor 2": synthetic_tiff(37, 23, 16, 1, predictor=2)[0],
        "missing nodata": synthetic_tiff(37, 23, 16, 1, nodata=b"\x00")[0],
        "nodata 0": synthetic_tiff(37, 23, 16, 1, nodata=b"0\x00")[0],
        "sparse tile": synthetic_tiff(70, 50, 16, 5, sparse=(3,))[0],
        "big-endian magic": b"MM\x00*" + synthetic_tiff(37, 23, 16, 1)[0][4:],
    }
    for label, blob in rejections.items():
        try:
            structure(blob)
        except CogError:
            pass
        else:
            raise SystemExit(f"selftest FAIL: {label} accepted by build decoder")
        with tempfile.NamedTemporaryFile(suffix=".tif") as fh:
            fh.write(blob)
            fh.flush()
            try:
                independent.decode_file(fh.name)
            except independent.DecodeError:
                pass
            else:
                raise SystemExit(f"selftest FAIL: {label} accepted by independent decoder")
    tiff, _ = synthetic_tiff(70, 50, 16, 5)
    try:
        validate(tiff[:-10])
    except CogError:
        pass
    else:
        raise SystemExit("selftest FAIL: truncated file validated")
    print("selftest ok rejections")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        return selftest()
    if len(argv) in (3, 4) and argv[1] == "header":
        partial = len(argv) == 4 and argv[3] == "--partial"
        with open(argv[2], "rb") as fh:
            data = fh.read()
        try:
            report = public_structure(structure(data, partial=partial))
        except CogError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, sort_keys=True))
        return 0
    if len(argv) == 3 and argv[1] == "validate":
        with open(argv[2], "rb") as fh:
            data = fh.read()
        try:
            report = validate(data)
        except CogError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, sort_keys=True))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
