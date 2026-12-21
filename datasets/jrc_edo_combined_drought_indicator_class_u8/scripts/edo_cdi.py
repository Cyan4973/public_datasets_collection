#!/usr/bin/env python3
"""Pure-stdlib checker, builder and verifier for the JRC European Drought
Observatory (EDO) Combined Drought Indicator (CDI) v4.1.0 dekadal GeoTIFFs.

Source: the yearly zips cdinx_m_edo_<YYYY>0101_<YYYY>1221_t.zip (2012..2025)
under https://drought.emergency.copernicus.eu/data/Drought_Observatories_datasets/
EDO_Combined_Drought_Indicator/ver4-1-1/. Each zip holds 36 dekadal maps
cdinx_m_edo_<YYYYMMDD>_t_410_z01.tif plus README.txt and copyright.txt.

Each map is a little-endian classic TIFF: 1824 x 1200, uint8, 1 band, LZW
(compression 5), predictor 1, 256 x 256 tiles (8 x 5 = 40), GDAL_NODATA "8",
EPSG:4326 grid with the upper-left corner at (-25, 72) and 1/24-degree pixels.
The recipe undoes the LZW compression and the tiling, crops the right/bottom
edge-tile padding and writes the CDI class codes 0..8 unchanged.

Subcommands:
  selftest                                      synthetic LZW / TIFF round trips
  checkzip ZIP --recipe-dir R                   member pins + decode of selected maps
  build  --data-dir D --recipe-dir R
  verify --data-dir D --recipe-dir R
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import struct
import sys
import tomllib
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "jrc_edo_combined_drought_indicator_class_u8"
SERIES_ID = "cdi_class_u8"
WIDTH = 1824
HEIGHT = 1200
TILE = 256
TILES_ACROSS = (WIDTH + TILE - 1) // TILE  # 8
TILES_DOWN = (HEIGHT + TILE - 1) // TILE  # 5
N_TILES = TILES_ACROSS * TILES_DOWN  # 40
N_CELLS = WIDTH * HEIGHT  # 2,188,800
MAX_CLASS = 8
OUTSIDE = 8  # "Outside LISFLOOD domain"
PIXEL_DEG = 1.0 / 24.0
UL_LON = -25.0
UL_LAT = 72.0
PRODUCT_VERSION = "4.1.0"
YEARS = list(range(2012, 2026))
EXPECTED_SAMPLES = 12 * len(YEARS)  # 168
# Outside-domain (8) share bounds per map; observed 0.6197 (identical mask).
OUTSIDE_FAIL_MIN = 0.55
OUTSIDE_FAIL_MAX = 0.70
MODE_SHARE_FAIL = 0.80
MIN_DISTINCT_IN_DOMAIN = 4  # distinct codes among 0..6 per map
LEGEND = ("0: No drought, 1: Watch. Precipitation deficit, 2: Warning. Soil moisture deficit "
          "following precipitation deficit, 3: Alert. Vegetation stress following precipitation / "
          "soil moisture deficit, 4: Recovery to normal condition, 5: Temporary soil moisture "
          "recovery, 6: Temporary vegetation recovery, 7: No data inside LISFLOOD domain, "
          "8: Outside LISFLOOD domain")
MEMBER_RE = re.compile(r"^cdinx_m_edo_(\d{4})(\d{2})(\d{2})_t_(\d{3})_([pz])(\d{2})\.tif$")

# Geographic sanity points (label, lat, lon, inside_domain) checked on every map.
SPOT_CHECKS = [
    ("mid North Atlantic", 45.02, -20.02, False),
    ("central Sahara", 25.02, 10.02, False),
    ("central Germany", 51.02, 10.02, True),
    ("central Spain", 40.02, -3.98, True),
    ("Paris basin", 48.02, 2.02, True),
]

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


class DecodeError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF LZW (MSB-first, 9..12-bit codes, Clear 256, EOI 257, early change)
# --------------------------------------------------------------------------

def lzw_decode(data: bytes, expected: int) -> bytes:
    """Table-based TIFF LZW decoder. The stream must decode to exactly
    `expected` bytes (more or fewer is an error)."""
    if len(data) >= 2 and data[0] == 0 and (data[1] & 1):
        raise DecodeError("old-style (LSB-first) LZW is not supported")
    table: list[bytes] = [bytes((i,)) for i in range(256)] + [b"", b""]
    out: list[bytes] = []
    produced = 0
    width = 9
    mask = 511
    bitbuf = 0
    bitcnt = 0
    pos = 0
    n = len(data)
    prev: bytes | None = None
    while True:
        while bitcnt < width:
            if pos >= n:
                break
            bitbuf = ((bitbuf << 8) | data[pos]) & 0xFFFFFFFF
            pos += 1
            bitcnt += 8
        if bitcnt < width:
            break  # stream exhausted without EOI
        code = (bitbuf >> (bitcnt - width)) & mask
        bitcnt -= width
        if code == 257:
            break
        if code == 256:
            del table[258:]
            width = 9
            mask = 511
            prev = None
            continue
        if prev is None:
            if code > 255:
                raise DecodeError(f"first code after clear is {code}")
            entry = table[code]
        else:
            size = len(table)
            if code < size:
                entry = table[code]
                if size < 4096:
                    table.append(prev + entry[:1])
            elif code == size:
                entry = prev + prev[:1]
                if size < 4096:
                    table.append(entry)
            else:
                raise DecodeError(f"code {code} beyond table size {size}")
            if len(table) + 1 >= (1 << width) and width < 12:
                width += 1
                mask = (1 << width) - 1
        out.append(entry)
        produced += len(entry)
        prev = entry
        if produced > expected:
            raise DecodeError(f"LZW stream overruns tile: > {expected} bytes")
    if produced != expected:
        raise DecodeError(f"LZW stream decoded to {produced} bytes, expected {expected}")
    return b"".join(out)


def lzw_decode_ref(data: bytes, expected: int) -> bytes:
    """Independent bit-serial prefix/suffix LZW decoder (verification only)."""
    prefix = [-1] * 4096
    suffix = list(range(256)) + [0] * (4096 - 256)
    first = list(range(256)) + [0] * (4096 - 256)
    out = bytearray()
    next_code = 258
    width = 9
    old = -1
    bitpos = 0
    total_bits = len(data) * 8

    def read(nbits: int) -> int:
        nonlocal bitpos
        value = 0
        for _ in range(nbits):
            byte = data[bitpos >> 3]
            bit = (byte >> (7 - (bitpos & 7))) & 1
            value = (value << 1) | bit
            bitpos += 1
        return value

    def emit(code: int) -> None:
        stack = []
        while code >= 0:
            stack.append(suffix[code])
            code = prefix[code]
        out.extend(reversed(stack))

    while bitpos + width <= total_bits:
        code = read(width)
        if code == 257:
            break
        if code == 256:
            next_code = 258
            width = 9
            old = -1
            continue
        if old < 0:
            if code > 255:
                raise DecodeError("ref: first code after clear > 255")
            emit(code)
            old = code
            continue
        if code < next_code:
            emit(code)
            fc = first[code]
        elif code == next_code:
            fc = first[old]
            emit(old)
            out.append(fc)
        else:
            raise DecodeError("ref: code beyond table")
        if next_code < 4096:
            prefix[next_code] = old
            suffix[next_code] = fc
            first[next_code] = first[old]
            next_code += 1
        if next_code + 1 >= (1 << width) and width < 12:
            width += 1
        old = code
        if len(out) > expected:
            raise DecodeError("ref: LZW stream overruns tile")
    if len(out) != expected:
        raise DecodeError(f"ref: LZW stream decoded to {len(out)} bytes, expected {expected}")
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None, stats: dict | None = None) -> bytes:
    """Reference TIFF LZW encoder (self-test only), early change, MSB-first.
    If `stats` is given, it receives the set of code widths used."""
    bits = []  # list of (code, width)
    width = 9
    table = {bytes((i,)): i for i in range(256)}
    next_code = 258
    bits.append((256, width))
    w = b""
    emitted_since_clear = 0
    for byte in data:
        wc = w + bytes((byte,))
        if wc in table:
            w = wc
            continue
        bits.append((table[w], width))
        emitted_since_clear += 1
        table[wc] = next_code
        next_code += 1
        if next_code + 1 > (1 << width) and width < 12:
            width += 1
        w = bytes((byte,))
        if next_code >= 4094 or (clear_every and emitted_since_clear >= clear_every):
            bits.append((256, width))
            table = {bytes((i,)): i for i in range(256)}
            next_code = 258
            width = 9
            emitted_since_clear = 0
    if w:
        bits.append((table[w], width))
        next_code += 1
        if next_code + 1 > (1 << width) and width < 12:
            width += 1
    bits.append((257, width))
    if stats is not None:
        stats["widths"] = sorted({nb for _, nb in bits})
    acc = 0
    nacc = 0
    out = bytearray()
    for code, nb in bits:
        acc = (acc << nb) | code
        nacc += nb
        while nacc >= 8:
            out.append((acc >> (nacc - 8)) & 0xFF)
            nacc -= 8
            acc &= (1 << nacc) - 1
    if nacc:
        out.append((acc << (8 - nacc)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------
# TIFF container
# --------------------------------------------------------------------------

def read_ifd(data: bytes) -> dict[int, tuple]:
    if data[:4] != b"II*\x00":
        raise DecodeError("not a little-endian classic TIFF")
    off = struct.unpack_from("<I", data, 4)[0]
    if off + 2 > len(data):
        raise DecodeError("IFD offset beyond file")
    count = struct.unpack_from("<H", data, off)[0]
    tags: dict[int, tuple] = {}
    for i in range(count):
        tag, typ, cnt, raw = struct.unpack_from("<HHI4s", data, off + 2 + 12 * i)
        if typ not in TYPE_SIZES:
            raise DecodeError(f"tag {tag}: unsupported type {typ}")
        size = TYPE_SIZES[typ] * cnt
        if size <= 4:
            payload = raw[:size]
        else:
            voff = struct.unpack("<I", raw)[0]
            if voff + size > len(data):
                raise DecodeError(f"tag {tag}: value beyond file")
            payload = data[voff:voff + size]
        if typ == 2:
            tags[tag] = (payload.rstrip(b"\x00").decode("utf-8", "replace"),)
        elif typ in (5, 10):
            fmt = "<" + ("I" if typ == 5 else "i") * (2 * cnt)
            v = struct.unpack(fmt, payload)
            tags[tag] = tuple(v[k] / v[k + 1] if v[k + 1] else 0.0 for k in range(0, len(v), 2))
        else:
            tags[tag] = struct.unpack("<" + TYPE_FMT[typ] * cnt, payload)
    next_ifd = struct.unpack_from("<I", data, off + 2 + 12 * count)[0]
    if next_ifd != 0:
        raise DecodeError("unexpected second IFD")
    return tags


def check_layout(tags: dict[int, tuple], width: int = WIDTH, height: int = HEIGHT,
                 georef: bool = True) -> None:
    def want(tag: int, value, name: str) -> None:
        got = tags.get(tag)
        if got is None or got[0] != value:
            raise DecodeError(f"{name} (tag {tag}) = {got}, expected {value}")

    want(256, width, "ImageWidth")
    want(257, height, "ImageLength")
    want(258, 8, "BitsPerSample")
    want(259, 5, "Compression (LZW)")
    want(277, 1, "SamplesPerPixel")
    want(322, TILE, "TileWidth")
    want(323, TILE, "TileLength")
    if tags.get(284, (1,))[0] != 1:
        raise DecodeError("PlanarConfiguration != 1")
    if tags.get(317, (1,))[0] != 1:
        raise DecodeError("Predictor != 1")
    if tags.get(339, (1,))[0] != 1:
        raise DecodeError("SampleFormat != 1 (uint)")
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    for tag, name in ((324, "TileOffsets"), (325, "TileByteCounts")):
        if len(tags.get(tag, ())) != across * down:
            raise DecodeError(f"{name} count {len(tags.get(tag, ()))} != {across * down}")
    if georef:
        if tags.get(42113, ("",))[0].strip() != str(OUTSIDE):
            raise DecodeError(f"GDAL_NODATA = {tags.get(42113)}, expected '{OUTSIDE}'")
        scale = tags.get(33550)
        tie = tags.get(33922)
        if not scale or abs(scale[0] - PIXEL_DEG) > 1e-9 or abs(scale[1] - PIXEL_DEG) > 1e-9:
            raise DecodeError(f"ModelPixelScale {scale}")
        if (not tie or tie[0] != 0 or tie[1] != 0 or abs(tie[3] - UL_LON) > 1e-9
                or abs(tie[4] - UL_LAT) > 1e-9):
            raise DecodeError(f"ModelTiepoint {tie}")
        geokeys = tags.get(34735, ())
        if 4326 not in geokeys:
            raise DecodeError("GeoKeyDirectory does not declare EPSG:4326")


def gdal_metadata(tags: dict[int, tuple]) -> dict[str, str]:
    xml = tags.get(42112, ("",))[0]
    items = dict(re.findall(r'<Item name="([^"]+)"[^>]*>([^<]*)</Item>', xml))
    if not items:
        raise DecodeError("missing GDAL metadata (tag 42112)")
    return items


def decode_raster(data: bytes, decoder=lzw_decode, width: int = WIDTH, height: int = HEIGHT,
                  georef: bool = True) -> bytearray:
    tags = read_ifd(data)
    check_layout(tags, width, height, georef)
    offsets = tags[324]
    counts = tags[325]
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    raster = bytearray(width * height)
    for t in range(across * down):
        off, cnt = offsets[t], counts[t]
        if cnt == 0 or off + cnt > len(data):
            raise DecodeError(f"tile {t}: sparse or out of range ({off}, {cnt})")
        block = decoder(data[off:off + cnt], TILE * TILE)
        if len(block) != TILE * TILE:
            raise DecodeError(f"tile {t}: decoded {len(block)} bytes, expected {TILE * TILE}")
        ty, tx = divmod(t, across)
        x0 = tx * TILE
        y0 = ty * TILE
        cols = min(TILE, width - x0)
        rows = min(TILE, height - y0)
        for r in range(rows):
            dst = (y0 + r) * width + x0
            raster[dst:dst + cols] = block[r * TILE:r * TILE + cols]
    return raster


def make_tiff(raster: bytes, width: int, height: int, clear_every: int | None = None) -> bytes:
    """Write a minimal tiled LZW TIFF (self-test only)."""
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    blocks = []
    for ty in range(down):
        for tx in range(across):
            tile = bytearray(TILE * TILE)
            for r in range(TILE):
                y = ty * TILE + r
                if y >= height:
                    tile[r * TILE:(r + 1) * TILE] = bytes([0xEE]) * TILE  # padding garbage
                    continue
                x0 = tx * TILE
                cols = min(TILE, width - x0)
                tile[r * TILE:r * TILE + cols] = raster[y * width + x0:y * width + x0 + cols]
                if cols < TILE:
                    tile[r * TILE + cols:(r + 1) * TILE] = bytes([0xEE]) * (TILE - cols)
            blocks.append(lzw_encode(bytes(tile), clear_every))
    body = bytearray(b"II*\x00\x00\x00\x00\x00")
    offsets = []
    for b in blocks:
        offsets.append(len(body))
        body += b
    n = len(blocks)
    off_arr = len(body)
    body += struct.pack("<" + "I" * n, *offsets)
    cnt_arr = len(body)
    body += struct.pack("<" + "I" * n, *[len(b) for b in blocks])
    entries = [
        (256, 3, 1, struct.pack("<HH", width, 0)),
        (257, 3, 1, struct.pack("<HH", height, 0)),
        (258, 3, 1, struct.pack("<HH", 8, 0)),
        (259, 3, 1, struct.pack("<HH", 5, 0)),
        (262, 3, 1, struct.pack("<HH", 1, 0)),
        (277, 3, 1, struct.pack("<HH", 1, 0)),
        (284, 3, 1, struct.pack("<HH", 1, 0)),
        (317, 3, 1, struct.pack("<HH", 1, 0)),
        (322, 3, 1, struct.pack("<HH", TILE, 0)),
        (323, 3, 1, struct.pack("<HH", TILE, 0)),
        (324, 4, n, struct.pack("<I", off_arr) if n > 1 else struct.pack("<I", offsets[0])),
        (325, 4, n, struct.pack("<I", cnt_arr) if n > 1 else struct.pack("<I", len(blocks[0]))),
        (339, 3, 1, struct.pack("<HH", 1, 0)),
    ]
    ifd = len(body)
    body[4:8] = struct.pack("<I", ifd)
    body += struct.pack("<H", len(entries))
    for tag, typ, cnt, val in entries:
        body += struct.pack("<HHI", tag, typ, cnt) + val
    body += struct.pack("<I", 0)
    return bytes(body)


def selftest() -> None:
    rng = random.Random(20261221)
    cases = [
        b"A",
        b"ABABABA",  # KwKwK
        b"\x08" * 70000,  # long runs, grows to 12-bit codes
        bytes(rng.randrange(256) for _ in range(20000)),  # table-full clears, crosses 511/1023/2047
        bytes(rng.randrange(9) for _ in range(65536)),  # 9-symbol alphabet like the CDI
        bytes((i * 7 + (i >> 9)) % 9 for i in range(65536)),
    ]
    for idx, case in enumerate(cases):
        for clear_every in (None, 300):
            enc = lzw_encode(case, clear_every)
            got = lzw_decode(enc, len(case))
            ref = lzw_decode_ref(enc, len(case))
            if got != case or ref != case:
                raise SystemExit(f"selftest: LZW round trip failed case={idx} clear={clear_every}")
    # Width switches (early change at 511/1023/2047): the random 256-symbol case
    # must exercise 9-, 10-, 11- and 12-bit codes and still round-trip.
    st: dict = {}
    enc = lzw_encode(cases[3], None, st)
    if st["widths"] != [9, 10, 11, 12] or lzw_decode_ref(enc, len(cases[3])) != cases[3]:
        raise SystemExit(f"selftest: code-width coverage {st.get('widths')}")
    if lzw_encode(b"A")[0] != 0x80:
        raise SystemExit("selftest: first code is not an MSB-first Clear code")
    # Truncated stream, overlong expectation and short expectation must be rejected.
    enc = lzw_encode(cases[4])
    for label, blob, want in (("truncated", enc[: len(enc) // 2], len(cases[4])),
                              ("expect longer", enc, len(cases[4]) + 1),
                              ("expect shorter", enc, len(cases[4]) - 1)):
        for dec in (lzw_decode, lzw_decode_ref):
            try:
                dec(blob, want)
            except DecodeError:
                continue
            raise SystemExit(f"selftest: {label} stream accepted by {dec.__name__}")
    # Synthetic tiled TIFF with right/bottom edge padding (600 x 300 -> 3 x 2 tiles).
    w, h = 600, 300
    raster = bytes(((x // 37) + (y // 23) * 3) % 9 for y in range(h) for x in range(w))
    tif = make_tiff(raster, w, h, clear_every=500)
    if decode_raster(tif, lzw_decode, w, h, georef=False) != raster:
        raise SystemExit("selftest: tiled TIFF decode (fast) mismatch")
    if decode_raster(tif, lzw_decode_ref, w, h, georef=False) != raster:
        raise SystemExit("selftest: tiled TIFF decode (ref) mismatch")
    print("selftest ok: LZW round trips (KwKwK, 9..12-bit growth across 511/1023/2047, table-full and "
          "explicit clears, EOI), truncated/overrun/underrun streams rejected, tiled TIFF with "
          "edge-tile cropping (fast and reference decoders)")


# --------------------------------------------------------------------------
# Map-level checks
# --------------------------------------------------------------------------

def parse_member(name: str) -> dict:
    m = MEMBER_RE.match(name)
    if not m:
        raise DecodeError(f"unexpected member name {name}")
    y, mo, d, ver, kind, num = m.groups()
    return {"date": f"{y}-{mo}-{d}", "year": int(y), "month": int(mo), "day": int(d),
            "version_tag": ver, "kind": kind, "file_version": int(num)}


def check_metadata(member: str, tags: dict, raster: bytes) -> dict:
    info = parse_member(member)
    md = gdal_metadata(tags)
    want = {
        "01_PROD_CODE": "cdinx",
        "03_SCALE_ID": "edo",
        "11_DATA_SRS": "EPSG:4326",
        "15_FREQUENCY": "t",
        "28_PRODUCT_VERSION": PRODUCT_VERSION,
        "31_UPDATE_STATUS": "final",
        "33_CHECKSUM_METHOD": "sum of abs values",
        "35_START_PERIOD": info["date"],
        "36_END_PERIOD": info["date"],
        "08_VALUES_LEGEND": LEGEND,
    }
    for key, val in want.items():
        if md.get(key) != val:
            raise DecodeError(f"{member}: GDAL metadata {key}={md.get(key)!r}, expected {val!r}")
    if info["version_tag"] != "410" or info["kind"] != "z":
        raise DecodeError(f"{member}: not a final v4.1.0 file (tag {info['version_tag']}, kind {info['kind']})")
    if "Creative Commons Attribution" not in md.get("09_LICENSE", ""):
        raise DecodeError(f"{member}: 09_LICENSE = {md.get('09_LICENSE')!r}")
    if "/ver4-1-0/" not in md.get("source_key", ""):
        raise DecodeError(f"{member}: source_key {md.get('source_key')!r} not under ver4-1-0")
    checksum = float(md.get("32_CHECKSUM_VALUE", "nan"))
    total = sum(raster)
    if checksum != float(total):
        raise DecodeError(f"{member}: decoded sum {total} != GDAL 32_CHECKSUM_VALUE {checksum}")
    return {"product_version": md["28_PRODUCT_VERSION"], "update_status": md["31_UPDATE_STATUS"],
            "gdal_checksum": int(checksum), "sw_version": md.get("29_SW_VERSION", ""),
            "time_produced": md.get("time_produced", "")}


def raster_stats(raster: bytes) -> dict:
    hist = [raster.count(bytes((v,))) for v in range(256)]
    if sum(hist) != len(raster):
        raise DecodeError("histogram does not cover raster")
    bad = [v for v in range(MAX_CLASS + 1, 256) if hist[v]]
    if bad:
        raise DecodeError(f"values outside 0..{MAX_CLASS}: {bad[:10]}")
    present = [v for v in range(0, 7) if hist[v]]
    return {
        "histogram": hist[: MAX_CLASS + 1],
        "outside_fraction": hist[OUTSIDE] / len(raster),
        "distinct_in_domain_classes": len(present),
        "min": min(v for v in range(256) if hist[v]),
        "max": max(v for v in range(256) if hist[v]),
        "mode_share": max(hist) / len(raster),
        "sum": sum(v * c for v, c in enumerate(hist)),
    }


def check_raster(name: str, raster: bytes, st: dict) -> None:
    if len(raster) != N_CELLS:
        raise DecodeError(f"{name}: raster size {len(raster)}")
    o = st["outside_fraction"]
    if not (OUTSIDE_FAIL_MIN <= o < OUTSIDE_FAIL_MAX):
        raise DecodeError(f"{name}: outside-domain fraction {o:.4f} outside [{OUTSIDE_FAIL_MIN}, {OUTSIDE_FAIL_MAX})")
    if st["mode_share"] >= MODE_SHARE_FAIL:
        raise DecodeError(f"{name}: one value covers {st['mode_share']:.4f} >= {MODE_SHARE_FAIL}")
    if st["distinct_in_domain_classes"] < MIN_DISTINCT_IN_DOMAIN:
        raise DecodeError(f"{name}: only {st['distinct_in_domain_classes']} distinct codes among 0..6")
    for label, lat, lon, inside in SPOT_CHECKS:
        row = int((UL_LAT - lat) / PIXEL_DEG)
        col = int((lon - UL_LON) / PIXEL_DEG)
        v = raster[row * WIDTH + col]
        if (v != OUTSIDE) != inside:
            raise DecodeError(f"{name}: spot check {label} (lat {lat}, lon {lon}) = {v}, "
                              f"expected {'inside' if inside else 'outside'} domain")


def outside_mask_digest(raster: bytes) -> str:
    return hashlib.sha256(raster.translate(bytes(1 if b == OUTSIDE else 0 for b in range(256)))).hexdigest()


# --------------------------------------------------------------------------
# Pins and zip handling
# --------------------------------------------------------------------------

def load_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    if len(rows) != 38 * len(YEARS):
        raise SystemExit(f"sources.tsv: expected {38 * len(YEARS)} member rows, got {len(rows)}")
    return rows


def zips_from_sources(rows: list[dict]) -> dict[str, dict]:
    zips: dict[str, dict] = {}
    for r in rows:
        z = zips.setdefault(r["zip_name"], {"year": int(r["year"]), "size": int(r["zip_size"]), "members": {}})
        z["members"][r["member"]] = r
    if sorted(z["year"] for z in zips.values()) != YEARS:
        raise SystemExit("sources.tsv: years do not cover 2012..2025 exactly once")
    return zips


def selected_members(zinfo: dict) -> list[str]:
    """Pick the day-11 dekad of each month; if several file versions of a dekad
    existed, the final (z) file with the highest number wins; provisional (p)
    files are never used."""
    by_dekad: dict[str, tuple[int, str]] = {}
    for name in zinfo["members"]:
        if not name.endswith(".tif"):
            continue
        info = parse_member(name)
        if info["kind"] != "z" or info["day"] != 11:
            continue
        cur = by_dekad.get(info["date"])
        if cur is None or info["file_version"] > cur[0]:
            by_dekad[info["date"]] = (info["file_version"], name)
    chosen = [by_dekad[d][1] for d in sorted(by_dekad)]
    pinned = sorted(n for n, r in zinfo["members"].items() if r["selected"] == "1")
    if sorted(chosen) != pinned or len(chosen) != 12:
        raise DecodeError(f"selection {chosen} differs from pinned selection {pinned}")
    return chosen


def open_pinned_zip(path: Path, zinfo: dict) -> zipfile.ZipFile:
    if not path.is_file():
        raise SystemExit(f"missing local source {path}; run download.sh first")
    if path.stat().st_size != zinfo["size"]:
        raise DecodeError(f"{path.name}: size {path.stat().st_size} != pinned {zinfo['size']}")
    zf = zipfile.ZipFile(path)
    infos = {i.filename: i for i in zf.infolist()}
    if sorted(infos) != sorted(zinfo["members"]):
        raise DecodeError(f"{path.name}: member set differs from pinned list")
    for name, info in infos.items():
        pin = zinfo["members"][name]
        if (format(info.CRC, "08x") != pin["crc32"] or info.compress_size != int(pin["compressed_size"])
                or info.file_size != int(pin["uncompressed_size"])):
            raise DecodeError(f"{path.name}:{name}: CRC/size differ from pin")
    return zf


def read_member(zf: zipfile.ZipFile, name: str, pin: dict) -> bytes:
    data = zf.read(name)  # zipfile verifies the CRC32 itself
    if len(data) != int(pin["uncompressed_size"]) or format(zlib.crc32(data), "08x") != pin["crc32"]:
        raise DecodeError(f"{name}: extracted bytes differ from pin")
    return data


def check_zip_docs(zf: zipfile.ZipFile, zinfo: dict) -> None:
    cr = read_member(zf, "copyright.txt", zinfo["members"]["copyright.txt"]).decode("utf-8")
    if "Creative Commons Attribution 4.0 International (CC BY 4.0)" not in cr:
        raise DecodeError("copyright.txt does not carry the CC BY 4.0 grant")
    rd = read_member(zf, "README.txt", zinfo["members"]["README.txt"]).decode("utf-8")
    if "data of version 4.1.0 from 2012-01-01" not in rd:
        raise DecodeError("README.txt does not document the v4.1.0 period")


def decode_member(member: str, data: bytes, decoder=lzw_decode) -> tuple[bytes, dict, dict]:
    tags = read_ifd(data)
    raster = bytes(decode_raster(data, decoder))
    meta = check_metadata(member, tags, raster)
    st = raster_stats(raster)
    check_raster(member, raster, st)
    return raster, meta, st


def check_zip(path: Path, recipe_dir: Path) -> None:
    zips = zips_from_sources(load_sources(recipe_dir))
    zinfo = zips.get(path.name.removesuffix(".part"))
    if zinfo is None:
        raise DecodeError(f"{path.name} is not a pinned zip")
    zf = open_pinned_zip(path, zinfo)
    check_zip_docs(zf, zinfo)
    bad = zf.testzip()
    if bad is not None:
        raise DecodeError(f"{path.name}: CRC failure in {bad}")
    for member in selected_members(zinfo):
        _, _, st = decode_member(member, read_member(zf, member, zinfo["members"][member]))
        print(f"  ok {member}: outside={st['outside_fraction']:.4f} hist={st['histogram']}")


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def manifest_series(recipe_dir: Path) -> dict:
    doc = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    for s in doc.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise SystemExit("manifest: series not found")


def plan(recipe_dir: Path) -> list[tuple[str, dict, str]]:
    zips = zips_from_sources(load_sources(recipe_dir))
    out = []
    for zip_name in sorted(zips, key=lambda n: zips[n]["year"]):
        for member in selected_members(zips[zip_name]):
            out.append((zip_name, zips[zip_name], member))
    if len(out) != EXPECTED_SAMPLES:
        raise SystemExit(f"plan has {len(out)} maps, expected {EXPECTED_SAMPLES}")
    return out


def sample_name(member: str) -> str:
    info = parse_member(member)
    return f"cdi_{info['year']:04d}{info['month']:02d}{info['day']:02d}"


def cross_map_checks(results: list[tuple[str, bytes, dict]]) -> dict:
    masks = {outside_mask_digest(r) for _, r, _ in results}
    if len(masks) != 1:
        raise DecodeError(f"outside-domain (8) mask differs across maps: {len(masks)} distinct masks")
    digests = [hashlib.sha256(r).hexdigest() for _, r, _ in results]
    if len(set(digests)) != len(digests):
        raise DecodeError("duplicate rasters among maps")
    union = [0] * (MAX_CLASS + 1)
    for _, _, st in results:
        for v, c in enumerate(st["histogram"]):
            union[v] += c
    absent = [v for v in range(0, 7) if union[v] == 0]
    if absent:
        raise DecodeError(f"CDI classes absent from every map: {absent}")
    return {"outside_mask_sha256": masks.pop(), "union_histogram": union,
            "max_mode_share": max(st["mode_share"] for _, _, st in results)}


def build(data_dir: Path, recipe_dir: Path) -> None:
    items = plan(recipe_dir)
    dl = data_dir / "downloads" / DATASET_ID
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    results = []
    index_rows = []
    opened: dict[str, zipfile.ZipFile] = {}
    for zip_name, zinfo, member in items:
        if zip_name not in opened:
            opened[zip_name] = open_pinned_zip(dl / zip_name, zinfo)
            check_zip_docs(opened[zip_name], zinfo)
        data = read_member(opened[zip_name], member, zinfo["members"][member])
        raster, meta, st = decode_member(member, data)
        name = sample_name(member)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        tmp = data_dir / (rel + ".tmp")
        tmp.write_bytes(raster)
        os.replace(tmp, data_dir / rel)
        results.append((name, raster, st))
        info = parse_member(member)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": name,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raster),
            "value_count": len(raster),
            "shape": [HEIGHT, WIDTH],
            "axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
            "dekad_start": info["date"],
            "source_zip": zip_name,
            "source_member": member,
            "source_member_crc32": zinfo["members"][member]["crc32"],
            "product_version": meta["product_version"],
            "update_status": meta["update_status"],
            "gdal_checksum": meta["gdal_checksum"],
            "sample_sha256": hashlib.sha256(raster).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "histogram_0_8": st["histogram"],
        })
        print(f"built {name} <- {member}: outside={st['outside_fraction']:.4f} "
              f"mode_share={st['mode_share']:.4f} hist={st['histogram']}", flush=True)
    summary = cross_map_checks(results)
    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    stats = {
        "samples": len(index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        **summary,
        "per_map_histogram_0_8": {n: st["histogram"] for n, _, st in results},
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"summary: {stats['samples']} samples, {stats['total_bytes']} bytes, one identical outside-domain "
          f"mask, max mode share {summary['max_mode_share']:.4f}, union histogram {summary['union_histogram']}")
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != stats["samples"] or series.get("total_size_bytes") != stats["total_bytes"]:
        raise SystemExit(f"manifest totals ({series.get('sample_count')}, {series.get('total_size_bytes')}) "
                         f"!= realized ({stats['samples']}, {stats['total_bytes']})")


def verify(data_dir: Path, recipe_dir: Path) -> None:
    items = plan(recipe_dir)
    dl = data_dir / "downloads" / DATASET_ID
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(items):
        raise SystemExit(f"index has {len(index)} rows, expected {len(items)}")
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_files = sorted(f"{sample_name(m)}.bin" for _, _, m in items)
    if on_disk != expected_files:
        raise SystemExit(f"sample directory contents differ from expected {len(expected_files)} files")
    results = []
    total = 0
    opened: dict[str, zipfile.ZipFile] = {}
    for (zip_name, zinfo, member), rec in zip(items, index):
        name = sample_name(member)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        want_fields = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": N_CELLS, "value_count": N_CELLS,
            "source_zip": zip_name, "source_member": member, "product_version": PRODUCT_VERSION,
            "update_status": "final",
        }
        for key, val in want_fields.items():
            if rec.get(key) != val:
                raise SystemExit(f"index row {name}: {key}={rec.get(key)!r}, expected {val!r}")
        sample = (data_dir / rel).read_bytes()
        if len(sample) != N_CELLS:
            raise SystemExit(f"{rel}: size {len(sample)}")
        if hashlib.sha256(sample).hexdigest() != rec.get("sample_sha256"):
            raise SystemExit(f"{rel}: sha256 differs from index")
        if zip_name not in opened:
            opened[zip_name] = open_pinned_zip(dl / zip_name, zinfo)
            check_zip_docs(opened[zip_name], zinfo)
        data = read_member(opened[zip_name], member, zinfo["members"][member])
        # Independent re-derivation with the bit-serial reference LZW decoder.
        ref, meta, st = decode_member(member, data, lzw_decode_ref)
        if ref != sample:
            raise SystemExit(f"{rel}: reference decoder output differs from emitted sample")
        if st["histogram"] != rec.get("histogram_0_8") or st["min"] != rec.get("min") or st["max"] != rec.get("max"):
            raise SystemExit(f"{rel}: histogram/min/max differ from index")
        if meta["gdal_checksum"] != rec.get("gdal_checksum") or st["sum"] != meta["gdal_checksum"]:
            raise SystemExit(f"{rel}: GDAL checksum mismatch")
        if st["max"] == st["min"]:
            raise SystemExit(f"{rel}: constant raster")
        total += len(sample)
        results.append((name, sample, st))
        print(f"verified {name}: outside={st['outside_fraction']:.4f} mode_share={st['mode_share']:.4f} "
              f"checksum={meta['gdal_checksum']}", flush=True)
    summary = cross_map_checks(results)
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != len(results) or series.get("total_size_bytes") != total:
        raise SystemExit("manifest totals do not match realized output")
    print(f"verify ok: {len(results)} samples, {total} bytes, reference decoder byte-identical, GDAL checksums "
          f"match, identical outside-domain mask, no duplicates, max mode share {summary['max_mode_share']:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("checkzip")
    c.add_argument("path", type=Path)
    c.add_argument("--recipe-dir", type=Path, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "checkzip":
            check_zip(args.path, args.recipe_dir)
        elif args.cmd == "build":
            build(args.data_dir, args.recipe_dir)
        else:
            verify(args.data_dir, args.recipe_dir)
    except DecodeError as exc:
        raise SystemExit(f"{args.cmd} failed: {exc}")


if __name__ == "__main__":
    main()
