#!/usr/bin/env python3
"""Pure-stdlib reader for Landsat-5 TM Collection-1 Level-1 band-6 GeoTIFFs.

Every Collection-1 L1TP band file hosted in gcp-public-data-landsat is a
classic little-endian TIFF with a single IFD: one uint8 sample per pixel
(BitsPerSample 8, SampleFormat 1, PhotometricInterpretation 1, PlanarConfig
1), TIFF-LZW compression (Compression 5) with horizontal differencing
(Predictor 2) in 256 x 256 tiles. There is no GDAL_NODATA tag; the USGS
product convention is DN 0 = fill (QUANTIZE_CAL_MIN_BAND_6 = 1).

TIFF-LZW (TIFF 6.0 section 13): codes are packed MSB-first, start at 9 bits,
ClearCode 256, EndOfInformation 257, first free code 258, and the code width
grows one code early ("early change": after the table reaches 511, 1023,
2047 entries) up to 12 bits. Predictor 2 is undone per tile row as a running
byte sum mod 256. Right/bottom edge tiles are padded to the full tile size and
cropped to ImageWidth/ImageLength.

BigTIFF, big-endian TIFF, strip layouts, multi-sample or non-8-bit rasters,
other compressions and extra IFDs are rejected explicitly.

Usage:
    tm_b6_tiff.py header <file> [--partial]  IFD structure as JSON
    tm_b6_tiff.py validate <file>            header + every tile decodes (JSON)
    tm_b6_tiff.py decode <file> <out.u8>     write the row-major uint8 raster
    tm_b6_tiff.py selftest                   synthetic round trip
"""
from __future__ import annotations

import json
import math
import struct
import sys

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


class TiffError(ValueError):
    pass


def _entry_value(data: bytes, field_type: int, count: int, raw: bytes, partial: bool):
    size = TYPE_SIZE.get(field_type)
    if size is None:
        raise TiffError(f"unsupported TIFF field type {field_type}")
    nbytes = size * count
    if nbytes <= 4:
        blob = raw[:nbytes]
    else:
        offset = struct.unpack("<I", raw)[0]
        if offset + nbytes > len(data):
            if partial:
                return None
            raise TiffError(f"TIFF value outside file offset={offset} bytes={nbytes}")
        blob = data[offset:offset + nbytes]
    if field_type == 2:
        return blob.split(b"\x00", 1)[0].decode("latin-1")
    fmt = TYPE_FMT.get(field_type)
    if fmt is None:
        return blob
    return list(struct.unpack("<" + fmt * count, blob))


def parse_ifds(data: bytes, partial: bool = False) -> list[dict]:
    if data[:4] == b"II+\x00" or data[:4] == b"MM\x00+":
        raise TiffError("BigTIFF is not supported (expected classic TIFF)")
    if data[:4] != b"II*\x00":
        raise TiffError(f"not a classic little-endian TIFF (magic={data[:4]!r})")
    offset = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict] = []
    seen: set[int] = set()
    while offset:
        if offset in seen:
            raise TiffError(f"IFD loop at offset {offset}")
        if offset + 2 > len(data):
            raise TiffError(f"invalid IFD offset {offset}")
        seen.add(offset)
        count = struct.unpack_from("<H", data, offset)[0]
        end = offset + 2 + 12 * count
        if end + 4 > len(data):
            raise TiffError(f"truncated IFD at offset {offset}")
        tags: dict = {}
        for i in range(count):
            pos = offset + 2 + 12 * i
            tag, field_type, n = struct.unpack_from("<HHI", data, pos)
            tags[tag] = _entry_value(data, field_type, n, data[pos + 8:pos + 12], partial)
        ifds.append(tags)
        offset = struct.unpack_from("<I", data, end)[0]
        if len(ifds) > 8:
            raise TiffError("too many IFDs")
    if not ifds:
        raise TiffError("no IFD")
    return ifds


def _ints(tags: dict, tag: int, default: list[int] | None = None) -> list[int]:
    value = tags.get(tag)
    if isinstance(value, list) and value:
        return [int(v) for v in value]
    if value is None and tag in tags:
        raise TiffError(f"TIFF tag {tag} lies outside the available bytes")
    if default is not None:
        return default
    raise TiffError(f"missing TIFF tag {tag}")


def _scalar(tags: dict, tag: int, default: int | None = None) -> int:
    values = _ints(tags, tag, None if default is None else [default])
    if len(values) != 1:
        raise TiffError(f"TIFF tag {tag} has {len(values)} values, expected 1")
    return values[0]


def structure(data: bytes, partial: bool = False) -> dict:
    """Validate the single IFD (uint8, 1 sample, LZW, predictor 1/2, tiled)."""
    ifds = parse_ifds(data, partial)
    if len(ifds) != 1:
        raise TiffError(f"{len(ifds)} IFDs, expected exactly 1 (Collection-1 band file)")
    tags = ifds[0]
    if _scalar(tags, 254, 0) != 0:
        raise TiffError("IFD is not a full-resolution image")
    width, height = _scalar(tags, 256), _scalar(tags, 257)
    if width <= 0 or height <= 0:
        raise TiffError(f"invalid image size {width}x{height}")
    if _scalar(tags, 277, 1) != 1:
        raise TiffError("SamplesPerPixel != 1")
    bps = _ints(tags, 258)
    if bps != [8]:
        raise TiffError(f"BitsPerSample {bps}, expected [8]")
    if _scalar(tags, 339, 1) != 1:
        raise TiffError("SampleFormat != 1 (unsigned integer)")
    if _scalar(tags, 262, 1) != 1:
        raise TiffError("PhotometricInterpretation != 1 (BlackIsZero)")
    if _scalar(tags, 284, 1) != 1:
        raise TiffError("PlanarConfiguration != 1")
    compression = _scalar(tags, 259, 1)
    if compression != 5:
        raise TiffError(f"Compression {compression}, expected 5 (LZW)")
    predictor = _scalar(tags, 317, 1)
    if predictor not in (1, 2):
        raise TiffError(f"Predictor {predictor}, expected 1 or 2")
    if 273 in tags or 279 in tags:
        raise TiffError("strip layout (StripOffsets/StripByteCounts) is not supported")
    if 322 not in tags or 323 not in tags:
        raise TiffError("image is not tiled")
    tw, th = _scalar(tags, 322), _scalar(tags, 323)
    if tw <= 0 or th <= 0 or tw % 16 or th % 16:
        raise TiffError(f"invalid tile size {tw}x{th}")
    across, down = math.ceil(width / tw), math.ceil(height / th)
    offsets, counts = _ints(tags, 324), _ints(tags, 325)
    if len(offsets) != across * down or len(counts) != across * down:
        raise TiffError(f"tile table sizes {len(offsets)}/{len(counts)} != {across * down}")
    for index, (off, cnt) in enumerate(zip(offsets, counts)):
        if cnt <= 0 or off <= 0:
            raise TiffError(f"tile {index} invalid offset={off} bytes={cnt}")
        if not partial and off + cnt > len(data):
            raise TiffError(f"tile {index} outside file offset={off} bytes={cnt}")
    return {
        "width": width, "height": height, "bits_per_sample": 8, "sample_format": 1,
        "compression": compression, "predictor": predictor, "tile_width": tw, "tile_height": th,
        "tiles_across": across, "tiles_down": down, "ifd_count": len(ifds),
        "gdal_nodata": tags.get(42113),
        "tile_offsets": offsets, "tile_byte_counts": counts,
    }


def public_structure(info: dict) -> dict:
    return {k: v for k, v in info.items() if k not in ("tile_offsets", "tile_byte_counts")}


def lzw_decode(data: bytes, expected: int, stats: dict | None = None) -> bytes:
    """TIFF-LZW decode (MSB-first, early change). Returns exactly `expected` bytes.

    libtiff semantics (the reference reader GDAL and USGS use): decoding stops
    as soon as the tile buffer is full; codes after that point are ignored. A
    few USGS tiles carry a handful of trailing codes and no EOI after the full
    tile (seen on LT05_L1TP_038037_20100124 tile 114: 5 extra bytes, the
    first 65,536 bytes continuous with both neighbour tiles). Such tiles are
    counted in stats["overlong_tiles"]; a stream
    that ends before the buffer is full is always fatal."""
    out = bytearray()
    table: list[bytes] = [bytes((i,)) for i in range(256)] + [b"", b""]
    width = 9
    limit = 511  # table length at which the width grows (early change)
    buf = 0
    nbits = 0
    pos = 0
    n = len(data)
    prev = None
    saw_eoi = False
    while True:
        while nbits < width:
            if pos >= n:
                break
            buf = (buf << 8) | data[pos]
            pos += 1
            nbits += 8
        if nbits < width:
            break  # ran out of data without EOI
        nbits -= width
        code = buf >> nbits
        buf &= (1 << nbits) - 1
        if code == 256:
            del table[258:]
            width, limit = 9, 511
            prev = None
            continue
        if code == 257:
            saw_eoi = True
            break
        if prev is None:
            if code >= 256:
                raise TiffError(f"LZW: first code after clear is {code}")
            entry = table[code]
        else:
            size = len(table)
            if code < size:
                entry = table[code]
                table.append(prev + entry[:1])
            elif code == size:
                entry = prev + prev[:1]
                table.append(entry)
            else:
                raise TiffError(f"LZW: code {code} beyond table size {size}")
            if len(table) >= limit:
                if width < 12:
                    width += 1
                    limit = (1 << width) - 1
                elif len(table) > 4096:
                    raise TiffError("LZW: table overflow without ClearCode")
        out += entry
        prev = entry
        if len(out) >= expected:
            break
    if len(out) >= expected and not saw_eoi:
        # Buffer full: peek whether the next code is EOI (normal) or trailing data.
        extra = len(out) - expected
        while nbits < width and pos < n:
            buf = (buf << 8) | data[pos]
            pos += 1
            nbits += 8
        nxt = (buf >> (nbits - width)) if nbits >= width else 257
        if extra or nxt != 257:
            if stats is not None:
                stats["overlong_tiles"] = stats.get("overlong_tiles", 0) + 1
        del out[expected:]
    if len(out) != expected:
        raise TiffError(f"LZW: decoded {len(out)} bytes, expected {expected} (eoi={saw_eoi})")
    return bytes(out)


def undo_predictor2_u8(tile: bytes, tile_width: int, tile_height: int) -> bytes:
    out = bytearray(tile)
    for r in range(tile_height):
        base = r * tile_width
        acc = out[base]
        for i in range(base + 1, base + tile_width):
            acc = (acc + out[i]) & 0xFF
            out[i] = acc
    return bytes(out)


def decode_tile(data: bytes, info: dict, index: int, stats: dict | None = None) -> bytes:
    tw, th = info["tile_width"], info["tile_height"]
    off, cnt = info["tile_offsets"][index], info["tile_byte_counts"][index]
    try:
        tile = lzw_decode(data[off:off + cnt], tw * th, stats)
    except TiffError as exc:
        raise TiffError(f"tile {index}: {exc}") from exc
    if info["predictor"] == 2:
        tile = undo_predictor2_u8(tile, tw, th)
    return tile


def decode(data: bytes, info: dict | None = None, stats: dict | None = None) -> bytes:
    """Rebuild the raster as row-major uint8 (height * width bytes)."""
    info = structure(data) if info is None else info
    width, height = info["width"], info["height"]
    tw, th, across = info["tile_width"], info["tile_height"], info["tiles_across"]
    out = bytearray(height * width)
    for index in range(len(info["tile_offsets"])):
        tile = decode_tile(data, info, index, stats)
        tx, ty = index % across, index // across
        copy_w = min(tw, width - tx * tw)
        copy_h = min(th, height - ty * th)
        for r in range(copy_h):
            src = r * tw
            dst = (ty * th + r) * width + tx * tw
            out[dst:dst + copy_w] = tile[src:src + copy_w]
    return bytes(out)


# ---------------------------------------------------------------------------
# Synthetic self-test: an independent TIFF-LZW *encoder* and TIFF writer.

def lzw_encode(raw: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF-LZW encoder (libtiff conventions: leading ClearCode,
    width grows when the next free code reaches 2**width, ClearCode when the
    next free code would be 4094, final EOI). `clear_every` forces extra
    ClearCodes to exercise mid-stream resets."""
    bits: list[tuple[int, int]] = []

    def reset():
        return {bytes((i,)): i for i in range(256)}, 258, 9

    dictionary, next_code, width = reset()
    bits.append((256, 9))
    w = b""
    emitted = 0
    for byte in raw:
        wc = w + bytes((byte,))
        if wc in dictionary:
            w = wc
            continue
        bits.append((dictionary[w], width))
        emitted += 1
        dictionary[wc] = next_code
        next_code += 1
        # libtiff order: full table -> clear; else width growth; else an
        # optional (ratio-driven in libtiff, forced here) clear.
        if next_code == 4094:
            bits.append((256, width))
            dictionary, next_code, width = reset()
        elif next_code == (1 << width) and width < 12:
            width += 1
        elif clear_every and emitted % clear_every == 0:
            bits.append((256, width))
            dictionary, next_code, width = reset()
        w = bytes((byte,))
    if w:
        bits.append((dictionary[w], width))
        next_code += 1
        if next_code == (1 << width) and width < 12:
            width += 1
    bits.append((257, width))
    acc = 0
    nacc = 0
    out = bytearray()
    for code, wd in bits:
        acc = (acc << wd) | code
        nacc += wd
        while nacc >= 8:
            nacc -= 8
            out.append((acc >> nacc) & 0xFF)
        acc &= (1 << nacc) - 1
    if nacc:
        out.append((acc << (8 - nacc)) & 0xFF)
    return bytes(out)


def synthetic_tiff(width: int, height: int, tile: int, predictor: int, seed: int,
                   compression: int = 5, bps: int = 8, strips: bool = False,
                   clear_every: int | None = None, noisy: bool = False) -> tuple[bytes, bytes]:
    import random

    rng = random.Random(seed)
    raster = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            inside = (x - y // 4) > width // 8 and (x - y // 4) < width - width // 8
            if inside:
                if noisy:
                    v = rng.randint(1, 255)  # high-entropy: drives the table to 12 bits
                else:
                    v = 90 + ((x * 3 + y * 2) // 7) % 40 + rng.randint(-3, 3)
                    if (x + 2 * y) % 29 == 0:
                        v = 255
                raster[y * width + x] = max(1, min(255, v))
    across, down = math.ceil(width / tile), math.ceil(height / tile)
    tiles: list[bytes] = []
    for ty in range(down):
        for tx in range(across):
            block = bytearray([7]) * (tile * tile)  # edge padding must be cropped
            for r in range(tile):
                y = ty * tile + r
                if y >= height:
                    continue
                for c in range(tile):
                    x = tx * tile + c
                    if x < width:
                        block[r * tile + c] = raster[y * width + x]
            if predictor == 2:
                enc = bytearray(block)
                for r in range(tile):
                    for c in range(tile - 1, 0, -1):
                        i = r * tile + c
                        enc[i] = (block[i] - block[i - 1]) & 0xFF
                block = enc
            tiles.append(lzw_encode(bytes(block), clear_every))
    entries = [(256, 3, [width]), (257, 3, [height]), (258, 3, [bps]), (259, 3, [compression]),
               (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [predictor]), (339, 3, [1])]
    if strips:
        entries += [(273, 4, [0] * len(tiles)), (279, 4, [len(t) for t in tiles])]
    entries += [(322, 3, [tile]), (323, 3, [tile]), (324, 4, [0] * len(tiles)),
                (325, 4, [len(t) for t in tiles])]
    entries.sort(key=lambda e: e[0])
    ifd_at = 8
    ifd_len = 2 + 12 * len(entries) + 4
    blob_at = ifd_at + ifd_len
    # first pass: blob layout for out-of-line arrays, then tile offsets
    blobs_len = sum(len(v) * TYPE_SIZE[t] for _, t, v in entries if len(v) * TYPE_SIZE[t] > 4)
    tile_at = blob_at + blobs_len
    offsets, cursor = [], tile_at
    for t in tiles:
        offsets.append(cursor)
        cursor += len(t)
    entries = [(tag, t, offsets if tag in (324, 273) else v) for tag, t, v in entries]
    ifd = bytearray(struct.pack("<H", len(entries)))
    blob = bytearray()
    for tag, typ, vals in entries:
        raw = struct.pack("<" + TYPE_FMT[typ] * len(vals), *vals)
        if len(raw) <= 4:
            ifd += struct.pack("<HHI", tag, typ, len(vals)) + raw.ljust(4, b"\x00")
        else:
            ifd += struct.pack("<HHI", tag, typ, len(vals)) + struct.pack("<I", blob_at + len(blob))
            blob += raw
    ifd += struct.pack("<I", 0)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_at)) + ifd + blob
    assert len(out) == tile_at
    for t in tiles:
        out += t
    return bytes(out), bytes(raster)


def selftest() -> int:
    import os
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import tm_b6_independent as independent  # noqa: E402

    # LZW alone: empty-ish, KwKwK case, 12-bit growth with ClearCode at 4094.
    import random
    rng = random.Random(11)
    for raw in (b"\x00", b"ababababababab" * 5, bytes(rng.randint(0, 255) for _ in range(70000)),
                bytes([5]) * 65536, bytes((i * 7 // 300) & 0xFF for i in range(65536))):
        for clear_every in (None, 300):
            enc = lzw_encode(raw, clear_every)
            if lzw_decode(enc, len(raw)) != raw or independent.lzw_decode(enc, len(raw)) != raw:
                raise SystemExit(f"selftest FAIL lzw round trip len={len(raw)} clear_every={clear_every}")
    # Overlong stream (extra codes after a full buffer, no EOI) decodes to the
    # first `expected` bytes and is counted; a short stream is fatal.
    raw = bytes((i * 7 // 300) & 0xFF for i in range(65536))
    longer = lzw_encode(raw + bytes([0, 255, 0, 0, 255]))[:-1]  # drop EOI byte region
    stats: dict = {}
    if lzw_decode(longer, len(raw), stats) != raw or stats.get("overlong_tiles") != 1:
        raise SystemExit(f"selftest FAIL overlong tile handling {stats}")
    if independent.lzw_decode(longer, len(raw)) != raw:
        raise SystemExit("selftest FAIL independent overlong tile handling")
    stats = {}
    if lzw_decode(lzw_encode(raw), len(raw), stats) != raw or stats:
        raise SystemExit(f"selftest FAIL clean tile counted as overlong {stats}")
    for decoder, err in ((lzw_decode, TiffError), (independent.lzw_decode, independent.DecodeError)):
        try:
            decoder(lzw_encode(raw[:-3]), len(raw))
        except err:
            pass
        else:
            raise SystemExit("selftest FAIL short LZW stream accepted")
    print("selftest ok lzw (KwKwK, 12-bit growth, ClearCode at 4094, forced clears, overlong/short streams)")
    cases = [
        (37, 23, 16, 2, 1, None, False),
        (48, 32, 16, 1, 2, None, False),
        (53, 41, 32, 2, 3, 50, False),
        (300, 270, 256, 2, 4, None, False),
        (300, 270, 256, 2, 5, None, True),
        (520, 300, 256, 1, 6, None, True),
    ]
    for width, height, tile, predictor, seed, clear_every, noisy in cases:
        tiff, expected = synthetic_tiff(width, height, tile, predictor, seed, clear_every=clear_every, noisy=noisy)
        start = time.time()
        info = structure(tiff)
        got = decode(tiff, info)
        t1 = time.time() - start
        if got != expected:
            raise SystemExit(f"selftest FAIL decoder {width}x{height} tile={tile} predictor={predictor}")
        start = time.time()
        shape, again = independent.decode_bytes(tiff)
        t2 = time.time() - start
        if again != expected or shape != (height, width):
            raise SystemExit(f"selftest FAIL independent decoder {width}x{height} tile={tile}")
        print(f"selftest ok {width}x{height} tile={tile} predictor={predictor} noisy={noisy} "
              f"clear_every={clear_every} fill={expected.count(0)} build_s={t1:.3f} verify_s={t2:.3f}")
    tiff, expected = synthetic_tiff(53, 41, 32, 2, 3)
    if decode(tiff, dict(structure(tiff), predictor=1)) == expected:
        raise SystemExit("selftest FAIL: predictor ignored but output still matched")
    rejections = {
        "16-bit samples": synthetic_tiff(37, 23, 16, 2, 1, bps=16)[0],
        "deflate compression": synthetic_tiff(37, 23, 16, 2, 1, compression=8)[0],
        "strip layout": synthetic_tiff(37, 23, 16, 2, 1, strips=True)[0],
        "big-endian magic": b"MM\x00*" + synthetic_tiff(37, 23, 16, 2, 1)[0][4:],
        "BigTIFF magic": b"II+\x00" + synthetic_tiff(37, 23, 16, 2, 1)[0][4:],
    }
    for label, blob in rejections.items():
        try:
            structure(blob)
        except TiffError:
            continue
        raise SystemExit(f"selftest FAIL: {label} accepted")
    tiff, _ = synthetic_tiff(70, 50, 16, 2, 5)
    try:
        decode(tiff[:-6])
    except TiffError:
        pass
    else:
        raise SystemExit("selftest FAIL: truncated file decoded")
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
            print(json.dumps(public_structure(structure(data, partial=partial)), sort_keys=True))
        except TiffError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        return 0
    if len(argv) == 3 and argv[1] == "validate":
        with open(argv[2], "rb") as fh:
            data = fh.read()
        try:
            info = structure(data)
            stats: dict = {}
            raster = decode(data, info, stats)
        except TiffError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        report = public_structure(info)
        report["fill_pixels"] = raster.count(0)
        report["overlong_tiles"] = stats.get("overlong_tiles", 0)
        print(json.dumps(report, sort_keys=True))
        return 0
    if len(argv) == 4 and argv[1] == "decode":
        with open(argv[2], "rb") as fh:
            data = fh.read()
        raster = decode(data)
        with open(argv[3], "wb") as fh:
            fh.write(raster)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
