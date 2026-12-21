#!/usr/bin/env python3
"""Pure-stdlib decoder for Pan-STARRS1 IPP warp mask FITS files.

A PS1 ``rings.v3`` warp mask is a FITS file with an empty primary HDU and one
tile-compressed image stored as a BINTABLE (``ZIMAGE = T``):

* ``ZCMPTYPE = 'GZIP_1'``, ``ZBITPIX = 16``, ``ZTILE1 = ZNAXIS1``,
  ``ZTILE2 = 1`` (one tile per image row);
* one column ``COMPRESSED_DATA`` with a ``1PB`` heap descriptor (big-endian
  int32 element count and heap offset) per tile;
* each heap tile is a gzip stream of ``ZNAXIS1`` big-endian int16 values;
* ``BZERO = 32768, BSCALE = 1``: the true unsigned mask word is
  ``stored_int16 + 32768``, i.e. the stored two's-complement word XOR 0x8000.

Anything else (quantization keywords, fallback columns, non-gzip tiles,
64-bit descriptors, tile shapes other than one row) fails loudly.

Two independent pixel decoders are provided. ``decode_rows_fast`` uses byte
slicing (flip bit 15 on the big-endian high byte, then swap lanes);
``decode_rows_reference`` uses ``array`` byteswapping plus integer arithmetic
on the signed values. ``verify`` uses the reference path.
"""
from __future__ import annotations

import array
import struct
import sys
import zlib

BLOCK = 2880

EXPECTED_MASK_TABLE = [
    ("DETECTOR", 1), ("FLAT", 2), ("DARK", 4), ("BLANK", 8), ("CTE", 16),
    ("SAT", 32), ("LOW", 64), ("SUSPECT", 128), ("CR", 256), ("SPIKE", 512),
    ("GHOST", 1024), ("STREAK", 2048), ("STARCORE", 4096), ("CONV.BAD", 8192),
    ("CONV.POOR", 16384), ("BURNTOOL", 128), ("MASK.VALUE", 8575),
    ("MARK.VALUE", 32768),
]

FORBIDDEN_KEYS = ("ZQUANTIZ", "ZSCALE", "ZZERO", "ZBLANK", "ZDITHER0", "ZTENSION")


class FitsError(ValueError):
    pass


def _parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and end + 1 < len(raw) and raw[end + 1] == "'":
            end = raw.find("'", end + 2)
        if end == -1:
            raise FitsError(f"unterminated string value: {raw!r}")
        return raw[1:end].replace("''", "'").rstrip()
    if "/" in raw:
        raw = raw.split("/", 1)[0].strip()
    if raw in ("T", "F"):
        return raw == "T"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw.replace("D", "E"))
    except ValueError:
        return raw


def read_header(buf, offset: int) -> tuple[dict, int]:
    """Parse one FITS header starting at ``offset``; return (cards, data_offset)."""
    cards: dict = {}
    pos = offset
    while True:
        if pos + 80 > len(buf):
            raise FitsError("header runs past end of file (no END card)")
        card = bytes(buf[pos:pos + 80]).decode("ascii")
        pos += 80
        key = card[:8].rstrip()
        if key == "END":
            break
        if card[8:10] == "= " and key not in ("COMMENT", "HISTORY", ""):
            cards[key] = _parse_value(card[10:])
        elif key == "HIERARCH" and "=" in card:
            name, value = card[9:].split("=", 1)
            cards["HIERARCH " + name.strip()] = _parse_value(value)
    data_offset = ((pos + BLOCK - 1) // BLOCK) * BLOCK
    return cards, data_offset


def mask_table(cards: dict) -> list[tuple[str, int]]:
    count = cards.get("MSKNUM")
    if not isinstance(count, int) or count <= 0:
        raise FitsError("missing MSKNUM")
    out = []
    for i in range(count):
        name = cards.get(f"MSKNAM{i:02d}")
        value = cards.get(f"MSKVAL{i:02d}")
        if not isinstance(name, str) or not isinstance(value, int):
            raise FitsError(f"missing MSKNAM/MSKVAL entry {i}")
        out.append((name.strip(), value))
    return out


def parse_file(buf) -> dict:
    """Validate structure and return geometry plus the tile descriptor list."""
    if bytes(buf[:30]) != b"SIMPLE  =                    T":
        raise FitsError("not a FITS file (SIMPLE = T missing)")
    primary, ext_offset = read_header(buf, 0)
    if primary.get("NAXIS") != 0:
        raise FitsError(f"primary HDU has data (NAXIS={primary.get('NAXIS')})")
    if bytes(buf[ext_offset:ext_offset + 20]) != b"XTENSION= 'BINTABLE'":
        raise FitsError("first extension is not a BINTABLE")
    ext, data_offset = read_header(buf, ext_offset)
    need = {
        "ZIMAGE": True, "ZBITPIX": 16, "ZNAXIS": 2, "ZCMPTYPE": "GZIP_1",
        "ZTILE2": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA", "NAXIS": 2,
        "NAXIS1": 8, "BITPIX": 8, "GCOUNT": 1, "BZERO": 32768, "BSCALE": 1,
    }
    for key, expected in need.items():
        value = ext.get(key)
        if isinstance(expected, int) and not isinstance(expected, bool):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == expected
        else:
            ok = value == expected
        if not ok:
            raise FitsError(f"unexpected {key}={value!r} (expected {expected!r})")
    for key in FORBIDDEN_KEYS:
        if key in ext:
            raise FitsError(f"unsupported keyword present: {key}")
    tform = str(ext.get("TFORM1", ""))
    if not tform.startswith("1PB"):
        raise FitsError(f"unsupported TFORM1={tform!r} (need 1PB descriptor)")
    width = ext.get("ZNAXIS1")
    height = ext.get("ZNAXIS2")
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        raise FitsError("bad ZNAXIS1/ZNAXIS2")
    if ext.get("ZTILE1") != width:
        raise FitsError(f"ZTILE1={ext.get('ZTILE1')} != ZNAXIS1={width}")
    if ext.get("NAXIS2") != height:
        raise FitsError(f"NAXIS2={ext.get('NAXIS2')} != ZNAXIS2={height} (one tile per row)")
    pcount = ext.get("PCOUNT")
    theap = ext.get("THEAP", 8 * height)
    if not isinstance(pcount, int) or not isinstance(theap, int):
        raise FitsError("bad PCOUNT/THEAP")
    heap_offset = data_offset + theap
    data_end = data_offset + 8 * height + pcount
    if data_end > len(buf):
        raise FitsError(f"file truncated: data needs {data_end} bytes, have {len(buf)}")
    padded_end = ((data_end + BLOCK - 1) // BLOCK) * BLOCK
    if padded_end != len(buf):
        raise FitsError(f"unexpected trailing bytes: padded end {padded_end} != size {len(buf)}")
    descriptors = []
    for row in range(height):
        nelem, off = struct.unpack_from(">ii", buf, data_offset + 8 * row)
        if nelem <= 0 or off < 0:
            raise FitsError(f"bad descriptor at row {row}: nelem={nelem} off={off}")
        if heap_offset + off + nelem > data_end:
            raise FitsError(f"descriptor at row {row} points past heap end")
        descriptors.append((heap_offset + off, nelem))
    table = mask_table(ext)
    if sorted(table) != sorted(EXPECTED_MASK_TABLE) or len(dict(table)) != len(table):
        raise FitsError(f"mask bit table differs from the pinned IPP table: {table}")
    return {
        "width": width,
        "height": height,
        "descriptors": descriptors,
        "cards": ext,
        "mask_table": table,
    }


def _gunzip_tile(buf, start: int, nelem: int, width: int, row: int) -> bytes:
    chunk = bytes(buf[start:start + nelem])
    if chunk[:2] != b"\x1f\x8b":
        raise FitsError(f"tile {row} is not a gzip stream")
    d = zlib.decompressobj(31)
    raw = d.decompress(chunk) + d.flush()
    if not d.eof or d.unused_data:
        raise FitsError(f"tile {row}: gzip stream does not end exactly at descriptor end")
    if len(raw) != 2 * width:
        raise FitsError(f"tile {row}: decoded {len(raw)} bytes, expected {2 * width}")
    return raw


_XOR80 = bytes((b ^ 0x80) for b in range(256))


def decode_rows_fast(buf, info: dict):
    """Yield little-endian uint16 bytes for each image row (slicing path)."""
    width = info["width"]
    for row, (start, nelem) in enumerate(info["descriptors"]):
        raw = _gunzip_tile(buf, start, nelem, width, row)
        out = bytearray(len(raw))
        out[1::2] = raw[0::2].translate(_XOR80)  # high byte, sign-flipped
        out[0::2] = raw[1::2]                      # low byte
        yield bytes(out)


def decode_rows_reference(buf, info: dict):
    """Yield little-endian uint16 bytes per row via signed arithmetic (independent path)."""
    width = info["width"]
    for row, (start, nelem) in enumerate(info["descriptors"]):
        raw = _gunzip_tile(buf, start, nelem, width, row)
        signed = array.array("h")
        signed.frombytes(raw)
        if sys.byteorder == "little":
            signed.byteswap()
        unsigned = array.array("H", [v + 32768 for v in signed])
        if sys.byteorder != "little":
            unsigned.byteswap()
        yield unsigned.tobytes()


# --------------------------------------------------------------------------
# synthetic self-test


def _card(key: str, value) -> bytes:
    if isinstance(value, bool):
        text = f"{key:<8}= {'T' if value else 'F':>20}"
    elif isinstance(value, int):
        text = f"{key:<8}= {value:>20}"
    elif isinstance(value, float):
        text = f"{key:<8}= {value:>20.12E}"
    else:
        text = f"{key:<8}= '{value:<8}'"
    return text.ljust(80).encode("ascii")


def _header(cards: list[tuple[str, object]]) -> bytes:
    blob = b"".join(_card(k, v) for k, v in cards) + b"END".ljust(80)
    return blob + b" " * ((-len(blob)) % BLOCK)


def build_synthetic(rows: list[list[int]], mutate: str = "") -> bytes:
    """Build a GZIP_1 tile-compressed uint16 FITS file like a PS1 warp mask."""
    import gzip
    height = len(rows)
    width = len(rows[0])
    tiles = []
    for values in rows:
        signed = array.array("h", [v - 32768 for v in values])
        if sys.byteorder == "little":
            signed.byteswap()
        payload = signed.tobytes()
        tile = gzip.compress(payload) if mutate != "zlib_tile" else zlib.compress(payload)
        tiles.append(tile)
    heap = b""
    table = b""
    for tile in tiles:
        table += struct.pack(">ii", len(tile), len(heap))
        heap += tile
    primary = _header([("SIMPLE", True), ("BITPIX", 16), ("NAXIS", 0), ("EXTEND", True)])
    cards = [
        ("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 8),
        ("NAXIS2", height), ("PCOUNT", len(heap)), ("GCOUNT", 1), ("TFIELDS", 1),
        ("TTYPE1", "COMPRESSED_DATA"), ("TFORM1", f"1PB({max(map(len, tiles))})"),
        ("ZIMAGE", True), ("ZBITPIX", 16), ("ZNAXIS", 2), ("ZNAXIS1", width),
        ("ZNAXIS2", height), ("ZTILE1", width), ("ZTILE2", 1), ("ZCMPTYPE", "GZIP_1"),
    ]
    if mutate == "quantiz":
        cards.append(("ZQUANTIZ", "NO_DITHER"))
    for i, (name, value) in enumerate(EXPECTED_MASK_TABLE):
        cards.append((f"MSKNAM{i:02d}", name))
        cards.append((f"MSKVAL{i:02d}", value))
    cards += [("MSKNUM", len(EXPECTED_MASK_TABLE)), ("BZERO", 32768.0), ("BSCALE", 1.0)]
    data = table + heap
    data += b"\0" * ((-len(data)) % BLOCK)
    return primary + _header(cards) + data


def self_test() -> None:
    import random
    rng = random.Random(1234)
    alphabet = [0, 8192, 128, 8200, 8226, 1024, 16384, 4096, 512, 32768, 65535, 1, 8209]
    rows = [[rng.choice(alphabet) for _ in range(37)] for _ in range(11)]
    rows[3] = [0] * 37
    rows[4] = [8192] * 37
    blob = build_synthetic(rows)
    info = parse_file(blob)
    assert info["width"] == 37 and info["height"] == 11
    expected = b"".join(array.array("H", r).tobytes() if sys.byteorder == "little"
                        else _swap(array.array("H", r)) for r in rows)
    fast = b"".join(decode_rows_fast(blob, info))
    ref = b"".join(decode_rows_reference(blob, info))
    assert fast == expected, "fast decoder mismatch"
    assert ref == expected, "reference decoder mismatch"
    for mutate in ("zlib_tile", "quantiz"):
        bad = build_synthetic(rows, mutate)
        try:
            b = parse_file(bad)
            b"".join(decode_rows_fast(bad, b))
        except FitsError:
            continue
        raise AssertionError(f"mutation {mutate} was not rejected")
    try:
        parse_file(blob[:-BLOCK])
    except FitsError:
        pass
    else:
        raise AssertionError("truncated file was not rejected")
    print("ps1mask self-test ok (fast and reference decoders byte-exact; "
          "non-gzip tile, ZQUANTIZ and truncation rejected)")


def _swap(a):
    a = array.array(a.typecode, a)
    a.byteswap()
    return a.tobytes()


if __name__ == "__main__":
    self_test()
