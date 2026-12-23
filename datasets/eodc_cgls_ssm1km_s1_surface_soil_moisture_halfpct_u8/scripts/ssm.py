#!/usr/bin/env python3
"""CGLS SSM1km V1.1.1 (EODC mirror) COG tiles -> raw uint8 SSM rasters.

Pure standard library. Every pinned source object is a GDAL Cloud-Optimized
GeoTIFF in classic little-endian TIFF ("II*\\0"):
  IFD 0 = full resolution, 600 x 600, BitsPerSample 8, SampleFormat 1 (uint),
  SamplesPerPixel 1, Compression 5 (LZW), Predictor 1 (none),
  PhotometricInterpretation 3 (palette; the ColorMap only colours the codes),
  256 x 256 tiles (3 x 3, edge tiles padded to 768), GDAL_NODATA "255",
  Equi7Grid EU azimuthal-equidistant georeference (lat0 53, lon0 24),
  ModelPixelScale 1000 m, tie point (E*100000, (N+6)*100000) for tile ExxxNyyyT6;
  GDAL ghost header LAYOUT=IFDS_BEFORE_DATA, BLOCK_LEADER=SIZE_AS_UINT4,
  BLOCK_TRAILER=LAST_4_BYTES_REPEATED. IFD 1..4 are overviews (never decoded).

Values (CGLOPS1_PUM_SSM1km-V1 I1.30, tables 4 and 5): 0..200 = relative
surface soil moisture 0..100 % (scale 0.5); 241 ExceedingMin, 242
ExceedingMax, 251 WaterMask, 252 SensitivityMask, 253 SlopeMask; 255 no data.
Any other code is treated as a semantic error.

Subcommands:
  selftest                    synthetic LZW / TIFF round trips and failure cases
  check PATH TILE             full layout + decode check of one download (download.sh)
  build  --data-dir --recipe-dir
  verify --data-dir --recipe-dir
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing
import os
import random
import re
import struct
import sys
import time
from pathlib import Path

DATASET_ID = "eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8"
SERIES_ID = "relative_ssm_halfpct_u8"
W = H = 600
TILE = 256
ACROSS = DOWN = 3
NTILES = ACROSS * DOWN
NPIX = W * H
NODATA = 255
SSM_MAX = 200
FLAG_CODES = (241, 242, 251, 252, 253)
ALLOWED = frozenset(list(range(SSM_MAX + 1)) + list(FLAG_CODES) + [NODATA])
# Fixed content rule (build and verify): keep a tile-day only if at least 25 %
# of its 360,000 cells carry a retrieved SSM value (0..200), no single code
# covers 80 % or more of the cells, and it has at least 50 distinct codes.
MIN_SSM_FRACTION = 0.25
MAX_MODE_FRACTION = 0.80
MIN_DISTINCT = 50
GHOST_LINES = (b"LAYOUT=IFDS_BEFORE_DATA", b"BLOCK_ORDER=ROW_MAJOR",
               b"BLOCK_LEADER=SIZE_AS_UINT4", b"BLOCK_TRAILER=LAST_4_BYTES_REPEATED")
TILE_RE = re.compile(r"^E(\d{3})N(\d{3})T6$")


class SsmError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF LZW (Compression 5, "new style"): MSB-first codes, 256 Clear, 257 EOI,
# first free code 258, 9..12-bit codes with early change (the decoder widens
# when its table size reaches 2**width - 1, i.e. 511 / 1023 / 2047).
# --------------------------------------------------------------------------
_BASE = [bytes([i]) for i in range(256)] + [b"", b""]


def lzw_decode(data: bytes, expected_len: int) -> bytes:
    """Fast table-of-strings decoder; requires leading Clear, EOI, exact size."""
    n = len(data)
    if n < 2 or data[0] != 0x80 or (data[1] & 0x80):
        raise SsmError("LZW: stream does not start with a Clear code (old-style LZW?)")
    table = list(_BASE)
    append = table.append
    out = bytearray()
    pos = 0
    acc = 0
    nbits = 0
    width = 9
    mask = 511
    size = 258
    prev = None
    saw_eoi = False
    while True:
        while nbits < width:
            if pos >= n:
                break
            acc = ((acc << 8) | data[pos]) & 0xFFFFFF
            pos += 1
            nbits += 8
        if nbits < width:
            break
        nbits -= width
        code = (acc >> nbits) & mask
        if code == 256:
            table = list(_BASE)
            append = table.append
            size = 258
            width = 9
            mask = 511
            prev = None
            continue
        if code == 257:
            saw_eoi = True
            break
        if prev is None:
            if code >= 256:
                raise SsmError(f"LZW: first code after Clear is {code}")
            entry = table[code]
        elif code < size:
            entry = table[code]
            if size < 4096:
                append(prev + entry[:1])
                size += 1
        elif code == size and size < 4096:
            entry = prev + prev[:1]
            append(entry)
            size += 1
        else:
            raise SsmError(f"LZW: invalid code {code} with table size {size}")
        out += entry
        if len(out) > expected_len:
            raise SsmError(f"LZW: output exceeds {expected_len} bytes")
        prev = entry
        if size >= mask and width < 12:
            width += 1
            mask = (1 << width) - 1
    if not saw_eoi:
        raise SsmError("LZW: stream ended without EOI")
    if len(out) != expected_len:
        raise SsmError(f"LZW: decoded {len(out)} bytes, expected {expected_len}")
    if n - pos > 1:
        raise SsmError(f"LZW: {n - pos} unused bytes after EOI")
    return bytes(out)


def lzw_decode_ref(data: bytes, expected_len: int) -> bytes:
    """Independent reference decoder: bit-serial reader, prefix/suffix table."""
    prefix = [-1] * 4096
    suffix = list(range(256)) + [0] * (4096 - 256)
    first = list(range(256)) + [0] * (4096 - 256)
    out = bytearray()
    total = len(data) * 8
    bitpos = 0
    next_code = 258
    width = 9
    old = -1
    saw_eoi = False

    def expand(c: int) -> bytes:
        s = []
        while c != -1:
            s.append(suffix[c])
            c = prefix[c]
        s.reverse()
        return bytes(s)

    while bitpos + width <= total:
        code = 0
        for _ in range(width):
            code = (code << 1) | ((data[bitpos >> 3] >> (7 - (bitpos & 7))) & 1)
            bitpos += 1
        if code == 256:
            next_code, width, old = 258, 9, -1
            continue
        if code == 257:
            saw_eoi = True
            break
        if old == -1:
            if code > 255:
                raise SsmError("LZW-ref: bad first code")
            out += expand(code)
            old = code
            continue
        if code < next_code:
            s = expand(code)
            fc = s[0]
        elif code == next_code:
            s = None
            fc = first[old]
        else:
            raise SsmError("LZW-ref: code beyond table")
        if next_code < 4096:
            prefix[next_code] = old
            suffix[next_code] = fc
            first[next_code] = first[old]
            next_code += 1
        if s is None:
            s = expand(code)
        out += s
        old = code
        if next_code + 1 >= (1 << width) and width < 12:
            width += 1
    if not saw_eoi:
        raise SsmError("LZW-ref: no EOI")
    if len(out) != expected_len:
        raise SsmError(f"LZW-ref: decoded {len(out)} bytes, expected {expected_len}")
    return bytes(out)


def lzw_encode(data: bytes, widths: list | None = None) -> bytes:
    """libtiff-style encoder (self-test only): width grows when the next free
    code exceeds 2**width - 1; Clear is emitted when the next free code reaches
    4094. If `widths` is given, the width of every emitted code is appended."""
    out = bytearray()
    acc = 0
    nbits = 0

    def emit(code: int, width: int) -> None:
        nonlocal acc, nbits
        if widths is not None:
            widths.append(width)
        acc = (acc << width) | code
        nbits += width
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)
        acc &= (1 << nbits) - 1

    def reset():
        return {bytes([i]): i for i in range(256)}, 258, 9

    table, next_code, width = reset()
    emit(256, width)
    if data:
        w = data[0:1]
        for b in data[1:]:
            wc = w + bytes([b])
            if wc in table:
                w = wc
                continue
            emit(table[w], width)
            table[wc] = next_code
            next_code += 1
            if next_code > (1 << width) - 1 and width < 12:
                width += 1
            w = bytes([b])
            if next_code >= 4094:
                emit(256, width)
                table, next_code, width = reset()
        emit(table[w], width)
        next_code += 1
        if next_code > (1 << width) - 1 and width < 12:
            width += 1
    emit(257, width)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------
# Classic TIFF parsing and layout checks
# --------------------------------------------------------------------------
_TSIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TFMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d"}


def parse_ifd0(data: bytes) -> dict:
    if len(data) < 16 or data[:4] != b"II*\x00":
        raise SsmError(f"not a little-endian classic TIFF (magic {data[:4]!r})")
    off = struct.unpack_from("<I", data, 4)[0]
    if off + 2 > len(data):
        raise SsmError("IFD0 offset beyond file")
    n = struct.unpack_from("<H", data, off)[0]
    if n == 0 or n > 64 or off + 2 + 12 * n + 4 > len(data):
        raise SsmError(f"bad IFD0 entry count {n}")
    tags: dict = {}
    for i in range(n):
        e = off + 2 + 12 * i
        tag, typ, cnt = struct.unpack_from("<HHI", data, e)
        if typ not in _TSIZE:
            raise SsmError(f"tag {tag}: unknown type {typ}")
        nb = _TSIZE[typ] * cnt
        if nb <= 4:
            raw = data[e + 8:e + 8 + nb]
        else:
            p = struct.unpack_from("<I", data, e + 8)[0]
            if p + nb > len(data):
                raise SsmError(f"tag {tag}: value beyond file")
            raw = data[p:p + nb]
        if typ == 2:
            tags[tag] = raw.split(b"\x00", 1)[0].decode("latin-1")
        elif typ in _TFMT:
            tags[tag] = list(struct.unpack("<%d%s" % (cnt, _TFMT[typ]), raw))
        else:
            tags[tag] = raw
    return tags


def _one(tags: dict, tag: int, default=None):
    v = tags.get(tag)
    if v is None:
        if default is None:
            raise SsmError(f"missing tag {tag}")
        return default
    if not isinstance(v, list) or len(v) != 1:
        raise SsmError(f"tag {tag}: expected one value, got {v!r}")
    return v[0]


def tile_origin(tile: str) -> tuple[float, float]:
    m = TILE_RE.match(tile)
    if not m:
        raise SsmError(f"bad tile name {tile!r}")
    return int(m.group(1)) * 100000.0, (int(m.group(2)) + 6) * 100000.0


def check_layout(data: bytes, tile: str) -> list[tuple[int, int]]:
    """Validate the pinned COG layout of IFD 0; return the 9 (offset, count)."""
    ghost = data[8:8 + 200]
    if not ghost.startswith(b"GDAL_STRUCTURAL_METADATA_SIZE="):
        raise SsmError("missing GDAL ghost header")
    for line in GHOST_LINES:
        if line not in ghost:
            raise SsmError(f"ghost header lacks {line!r}")
    t = parse_ifd0(data)
    want = {256: W, 257: H, 258: 8, 259: 5, 262: 3, 277: 1, 284: 1, 317: 1,
            322: TILE, 323: TILE, 339: 1}
    for tag, val in want.items():
        got = _one(t, tag)
        if got != val:
            if tag == 317:
                raise SsmError(f"Predictor {got} (only predictor 1 is supported)")
            raise SsmError(f"IFD0 tag {tag} = {got}, expected {val}")
    if _one(t, 254, 0) != 0:
        raise SsmError("IFD0 is not the full-resolution image")
    nd = t.get(42113)
    if not isinstance(nd, str) or nd.strip() != str(NODATA):
        raise SsmError(f"GDAL_NODATA is {nd!r}, expected '255'")
    if t.get(33550) != [1000.0, 1000.0, 0.0]:
        raise SsmError(f"ModelPixelScale {t.get(33550)!r}")
    x0, y0 = tile_origin(tile)
    if t.get(33922) != [0.0, 0.0, 0.0, x0, y0, 0.0]:
        raise SsmError(f"ModelTiepoint {t.get(33922)!r} does not match tile {tile}")
    gp = t.get(34736)
    if not isinstance(gp, list) or len(gp) < 2 or gp[:2] != [53.0, 24.0]:
        raise SsmError(f"GeoDoubleParams {gp!r} are not the Equi7 EU projection centre")
    offs, cnts = t.get(324), t.get(325)
    if not isinstance(offs, list) or not isinstance(cnts, list) or len(offs) != NTILES or len(cnts) != NTILES:
        raise SsmError("TileOffsets / TileByteCounts are not 9 entries")
    blocks = []
    for o, c in zip(offs, cnts):
        if c < 3 or o < 4 or o + c + 4 > len(data):
            raise SsmError(f"tile block {o}+{c} out of range")
        if struct.unpack_from("<I", data, o - 4)[0] != c:
            raise SsmError(f"block leader mismatch at {o}")
        if data[o + c:o + c + 4] != data[o + c - 4:o + c]:
            raise SsmError(f"block trailer mismatch at {o}")
        blocks.append((o, c))
    return blocks


def decode_raster(data: bytes, tile: str, ref: bool = False) -> bytes:
    blocks = check_layout(data, tile)
    dec = lzw_decode_ref if ref else lzw_decode
    img = bytearray(NPIX)
    for k, (o, c) in enumerate(blocks):
        buf = dec(data[o:o + c], TILE * TILE)
        ty, tx = divmod(k, ACROSS)
        x0 = tx * TILE
        wcols = min(W, x0 + TILE) - x0
        for r in range(TILE):
            y = ty * TILE + r
            if y >= H:
                break
            img[y * W + x0:y * W + x0 + wcols] = buf[r * TILE:r * TILE + wcols]
    return bytes(img)


# --------------------------------------------------------------------------
# Content statistics and rule (two independent implementations)
# --------------------------------------------------------------------------
def stats_hist(raster: bytes) -> dict:
    hist = [0] * 256
    for v in raster:
        hist[v] += 1
    return _stats_from_hist(hist)


def stats_count(raster: bytes) -> dict:
    hist = [raster.count(bytes([v])) for v in range(256)]
    return _stats_from_hist(hist)


def _stats_from_hist(hist: list[int]) -> dict:
    bad = [v for v in range(256) if hist[v] and v not in ALLOWED]
    ssm = sum(hist[:SSM_MAX + 1])
    present = [v for v in range(256) if hist[v]]
    mode = max(range(256), key=lambda v: (hist[v], -v))
    ssm_sum = sum(v * hist[v] for v in range(SSM_MAX + 1))
    return {
        "undocumented_codes": bad,
        "ssm_cells": ssm,
        "nodata_cells": hist[NODATA],
        "flag_cells": {str(f): hist[f] for f in FLAG_CODES},
        "distinct_codes": len(present),
        "mode_code": mode,
        "mode_cells": hist[mode],
        "min_code": present[0],
        "max_code": present[-1],
        "ssm_mean_code": round(ssm_sum / ssm, 4) if ssm else None,
    }


def rule_reason(st: dict) -> str | None:
    """None if the tile-day is kept, else the skip reason."""
    if st["undocumented_codes"]:
        raise SsmError(f"undocumented codes {st['undocumented_codes']}")
    if st["ssm_cells"] < MIN_SSM_FRACTION * NPIX:
        return f"ssm_fraction {st['ssm_cells'] / NPIX:.4f} < {MIN_SSM_FRACTION}"
    if st["mode_cells"] >= MAX_MODE_FRACTION * NPIX:
        return f"mode code {st['mode_code']} fraction {st['mode_cells'] / NPIX:.4f} >= {MAX_MODE_FRACTION}"
    if st["distinct_codes"] < MIN_DISTINCT:
        return f"distinct codes {st['distinct_codes']} < {MIN_DISTINCT}"
    return None


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _build_tiff(raster: bytes, tile: str, predictor: int = 1, width: int = W,
                trailer_ok: bool = True, tiepoint: tuple | None = None) -> bytes:
    """Synthetic GDAL-style COG (IFD 0 only) for the self-test."""
    ghost = (b"GDAL_STRUCTURAL_METADATA_SIZE=000140 bytes\n" + b"\n".join(GHOST_LINES)
             + b"\nKNOWN_INCOMPATIBLE_EDITION=NO\n ")
    x0, y0 = tiepoint if tiepoint else tile_origin(tile)
    tiles = []
    for ty in range(DOWN):
        for tx in range(ACROSS):
            buf = bytearray([0] * (TILE * TILE))
            for r in range(TILE):
                y = ty * TILE + r
                if y >= H:
                    break
                cx = tx * TILE
                wc = min(W, cx + TILE) - cx
                buf[r * TILE:r * TILE + wc] = raster[y * W + cx:y * W + cx + wc]
            tiles.append(lzw_encode(bytes(buf)))
    entries = []  # (tag, type, values)
    entries += [(256, 3, [width]), (257, 3, [H]), (258, 3, [8]), (259, 3, [5]), (262, 3, [3]),
                (277, 3, [1]), (284, 3, [1]), (317, 3, [predictor]), (322, 3, [TILE]),
                (323, 3, [TILE]), (324, 4, [0] * NTILES), (325, 4, [len(b) for b in tiles]),
                (339, 3, [1]), (33550, 12, [1000.0, 1000.0, 0.0]),
                (33922, 12, [0.0, 0.0, 0.0, x0, y0, 0.0]),
                (34736, 12, [53.0, 24.0, 5837287.81977, 2121415.69617, 298.257223563, 6378137.0]),
                (42113, 2, b"255\x00")]
    ifd_off = 8 + len(ghost)
    n = len(entries)
    ext_off = ifd_off + 2 + 12 * n + 4
    ext = bytearray()
    ent_bytes = bytearray(struct.pack("<H", n))
    tile_off_patch = None
    for tag, typ, vals in entries:
        raw = vals if typ == 2 else struct.pack("<%d%s" % (len(vals), _TFMT[typ]), *vals)
        cnt = len(raw) if typ == 2 else len(vals)
        if len(raw) <= 4:
            ent_bytes += struct.pack("<HHI", tag, typ, cnt) + raw.ljust(4, b"\x00")
        else:
            if tag == 324:
                tile_off_patch = ext_off + len(ext)
            ent_bytes += struct.pack("<HHII", tag, typ, cnt, ext_off + len(ext))
            ext += raw
            if len(ext) % 2:
                ext += b"\x00"
    ent_bytes += struct.pack("<I", 0)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_off) + ghost + ent_bytes + ext)
    offs = []
    for b in tiles:
        out += struct.pack("<I", len(b))
        offs.append(len(out))
        out += b
        out += b[-4:] if trailer_ok else b"\x00\x01\x02\x03"
    struct.pack_into("<%dI" % NTILES, out, tile_off_patch, *offs)
    return bytes(out)


def _expect_fail(fn, label: str) -> None:
    try:
        fn()
    except SsmError:
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def selftest() -> None:
    rng = random.Random(20261223)
    # 1. encoder width schedule anchored to libtiff (independent of the decoder):
    #    first 10/11/12-bit codes are data codes number 255, 767, 1791 (1-based).
    data = bytes(rng.randrange(256) for _ in range(6000))
    widths: list[int] = []
    lzw_encode(data, widths)
    dw = widths[1:]  # skip the leading Clear
    for wbits, idx in ((10, 255), (11, 767), (12, 1791)):
        if dw.index(wbits) + 1 != idx:
            raise SystemExit(f"selftest: encoder first {wbits}-bit code at {dw.index(wbits) + 1}, want {idx}")
    # 2. round trips through both decoders
    cases = {
        "single": b"\x07",
        "kwkwk": b"a" * 5000,
        "random_70k": bytes(rng.randrange(256) for _ in range(70000)),   # many Clear codes
        "lowentropy": bytes(min(255, int(abs(rng.gauss(120, 30)))) for _ in range(65536)),
        "runs": b"".join(bytes([rng.choice((251, 255, 100))]) * rng.randrange(1, 400) for _ in range(500)),
    }
    for name, d in cases.items():
        enc = lzw_encode(d)
        if lzw_decode(enc, len(d)) != d or lzw_decode_ref(enc, len(d)) != d:
            raise SystemExit(f"selftest: LZW round trip failed ({name})")
    big = cases["random_70k"]
    enc = lzw_encode(big)
    _expect_fail(lambda: lzw_decode(enc[:-20], len(big)), "truncated LZW stream")
    _expect_fail(lambda: lzw_decode(enc, len(big) - 1), "LZW length mismatch")
    _expect_fail(lambda: lzw_decode(enc + b"\x00\x00\x00", len(big)), "LZW trailing garbage")
    _expect_fail(lambda: lzw_decode(b"\x00\x01" + enc[2:], len(big)), "old-style LZW start")
    bad = bytearray(lzw_encode(b"ab"))  # Clear(9) 'a'(9) 'b'(9) EOI(9)
    bad[1] |= 0x7F  # corrupt the first data code to a code beyond the table
    bad[2] |= 0x80
    _expect_fail(lambda: lzw_decode(bytes(bad), 2), "invalid LZW code")
    # 3. synthetic COG round trip with edge tiles
    tile = "E054N036T6"
    vals = list(range(201)) + list(FLAG_CODES) + [NODATA] * 40
    raster = bytes(vals[(i * 7 + (i // W) * 13 + rng.randrange(3)) % len(vals)] for i in range(NPIX))
    tif = _build_tiff(raster, tile)
    if decode_raster(tif, tile) != raster or decode_raster(tif, tile, ref=True) != raster:
        raise SystemExit("selftest: synthetic COG decode mismatch")
    st1, st2 = stats_hist(raster), stats_count(raster)
    if st1 != st2 or rule_reason(st1) is not None:
        raise SystemExit("selftest: stats implementations disagree or rule rejects a valid raster")
    _expect_fail(lambda: decode_raster(_build_tiff(raster, tile, predictor=2), tile), "predictor 2")
    _expect_fail(lambda: decode_raster(_build_tiff(raster, tile, width=601), tile), "width 601")
    _expect_fail(lambda: decode_raster(_build_tiff(raster, tile, trailer_ok=False), tile), "bad block trailer")
    _expect_fail(lambda: decode_raster(tif, "E054N030T6"), "tie point / tile mismatch")
    _expect_fail(lambda: rule_reason(stats_hist(bytes([254]) + raster[1:])), "undocumented code 254")
    if rule_reason(stats_hist(bytes([NODATA]) * (NPIX - 1000) + raster[:1000])) is None:
        raise SystemExit("selftest: mostly-nodata raster not skipped")
    if rule_reason(stats_hist(bytes([120]) * (NPIX - 1000) + raster[:1000])) is None:
        raise SystemExit("selftest: single-code-dominated raster not skipped")
    print("selftest ok: LZW width schedule 255/767/1791, 5 round trips x 2 decoders, "
          "5 corrupt-stream rejections, synthetic 3x3-tile COG, 6 layout/rule rejections")


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------
def read_sources(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sources.tsv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SsmError("sources.tsv is empty")
    return rows


def read_plan(download_dir: Path) -> dict[str, dict]:
    p = download_dir / "download_plan.tsv"
    if not p.is_file():
        raise SsmError(f"missing {p}; run download.sh first")
    with open(p, encoding="utf-8", newline="") as fh:
        return {r["object_name"]: r for r in csv.DictReader(fh, delimiter="\t")}


def local_path(download_dir: Path, row: dict) -> Path:
    return download_dir / "tiles" / row["tile"] / Path(row["object_name"]).name


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile']}_{row['date']}.bin"


def load_source(download_dir: Path, row: dict, plan: dict) -> bytes:
    p = local_path(download_dir, row)
    data = p.read_bytes()
    if len(data) != int(row["size_bytes"]):
        raise SsmError(f"{p}: size {len(data)} != pinned {row['size_bytes']}")
    if hashlib.md5(data).hexdigest() != row["md5"]:
        raise SsmError(f"{p}: md5 mismatch")
    pr = plan.get(row["object_name"])
    if pr is None or hashlib.sha256(data).hexdigest() != pr["sha256"]:
        raise SsmError(f"{p}: sha256 differs from download_plan.tsv")
    return data


def _build_one(args):
    download_dir, row, plan_row = args
    data = load_source(download_dir, row, {row["object_name"]: plan_row})
    raster = decode_raster(data, row["tile"])
    st = stats_hist(raster)
    return row, raster, st, rule_reason(st), plan_row["sha256"]


def cmd_build(data_root: Path, recipe_dir: Path) -> None:
    t0 = time.time()
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    rows = read_sources(recipe_dir)
    plan = read_plan(download_dir)
    missing = [r["object_name"] for r in rows if r["object_name"] not in plan]
    if missing:
        raise SsmError(f"{len(missing)} pinned objects missing from download_plan.tsv")
    if sample_dir.exists():
        for f in sample_dir.iterdir():
            f.unlink()
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(int(os.environ.get("SSM_WORKERS", "8")), os.cpu_count() or 1))
    jobs = [(download_dir, r, plan[r["object_name"]]) for r in rows]
    index_rows, skipped = [], []
    seen: dict[str, str] = {}
    with multiprocessing.Pool(workers) as pool:
        for row, raster, st, reason, sha in pool.imap(_build_one, jobs, chunksize=4):
            if reason is not None:
                skipped.append({"object_name": row["object_name"], "tile": row["tile"],
                                "date": row["date"], "reason": reason, **st})
                continue
            h = hashlib.sha256(raster).hexdigest()
            if h in seen:
                raise SsmError(f"duplicate raster {row['object_name']} == {seen[h]}")
            seen[h] = row["object_name"]
            rel = sample_rel(row)
            (data_root / rel).write_bytes(raster)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": NPIX, "value_count": NPIX,
                "shape": [H, W], "axes": ["equi7_northing_row_north_to_south", "equi7_easting_col_west_to_east"],
                "equi7_tile": f"EU1K0M_{row['tile']}", "date": row["date"],
                "source_object": row["object_name"], "source_md5": row["md5"], "source_sha256": sha,
                "raster_sha256": h, "min": st["min_code"], "max": st["max_code"],
                "ssm_cells": st["ssm_cells"], "nodata_cells": st["nodata_cells"],
                "flag_cells": st["flag_cells"], "distinct_codes": st["distinct_codes"],
                "mode_code": st["mode_code"], "mode_cells": st["mode_cells"],
                "ssm_mean_code": st["ssm_mean_code"],
            })
            print(f"kept {row['tile']} {row['date']} ssm={st['ssm_cells'] / NPIX:.3f} "
                  f"nodata={st['nodata_cells'] / NPIX:.3f} mode={st['mode_code']}:{st['mode_cells'] / NPIX:.3f}")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot_ssm = sum(r["ssm_cells"] for r in index_rows)
    tot_nd = sum(r["nodata_cells"] for r in index_rows)
    summary = {
        "pinned_objects": len(rows), "kept_samples": len(index_rows), "skipped": len(skipped),
        "total_values": len(index_rows) * NPIX, "total_bytes": len(index_rows) * NPIX,
        "tiles_kept": len({r["equi7_tile"] for r in index_rows}),
        "date_range": [min(r["date"] for r in index_rows), max(r["date"] for r in index_rows)] if index_rows else None,
        "ssm_cell_fraction": round(tot_ssm / max(1, len(index_rows) * NPIX), 4),
        "nodata_cell_fraction": round(tot_nd / max(1, len(index_rows) * NPIX), 4),
        "rule": {"min_ssm_fraction": MIN_SSM_FRACTION, "max_mode_fraction": MAX_MODE_FRACTION,
                 "min_distinct": MIN_DISTINCT},
        "skipped_items": skipped,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build done: kept {len(index_rows)} of {len(rows)} tile-days "
          f"({len(skipped)} skipped by the content rule), {len(index_rows) * NPIX} bytes, "
          f"{summary['tiles_kept']} tiles, ssm fraction {summary['ssm_cell_fraction']}, "
          f"nodata fraction {summary['nodata_cell_fraction']}, {time.time() - t0:.1f} s")


def _verify_one(args):
    data_root, download_dir, row, plan_row, do_ref = args
    data = load_source(download_dir, row, {row["object_name"]: plan_row})
    raster = decode_raster(data, row["tile"])
    if do_ref and decode_raster(data, row["tile"], ref=True) != raster:
        raise SsmError(f"reference decoder disagrees on {row['object_name']}")
    st = stats_count(raster)
    reason = rule_reason(st)
    sample = data_root / sample_rel(row)
    emitted = sample.read_bytes() if sample.is_file() else None
    return row["object_name"], reason, st, emitted == raster if emitted is not None else None, \
        hashlib.sha256(raster).hexdigest()


def read_manifest_series(recipe_dir: Path) -> dict:
    import tomllib
    with open(recipe_dir / "manifest.toml", "rb") as fh:
        m = tomllib.load(fh)
    s = [x for x in m["series"] if x["id"] == SERIES_ID]
    if len(s) != 1 or len(m["series"]) != 1:
        raise SsmError("manifest must have exactly one series")
    return s[0]


def cmd_verify(data_root: Path, recipe_dir: Path) -> None:
    t0 = time.time()
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    rows = read_sources(recipe_dir)
    plan = read_plan(download_dir)
    with open(data_root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8") as fh:
        idx = [json.loads(line) for line in fh]
    by_src = {r["source_object"]: r for r in idx}
    if len(by_src) != len(idx):
        raise SsmError("duplicate source_object in index")
    workers = max(1, min(int(os.environ.get("SSM_WORKERS", "8")), os.cpu_count() or 1))
    # every 10th pinned object is also decoded by the bit-serial reference decoder
    jobs = [(data_root, download_dir, r, plan[r["object_name"]], i % 10 == 0) for i, r in enumerate(rows)]
    kept = 0
    hashes = set()
    gmin, gmax = 255, 0
    ref_n = sum(1 for j in jobs if j[4])
    with multiprocessing.Pool(workers) as pool:
        for name, reason, st, equal, h in pool.imap(_verify_one, jobs, chunksize=4):
            ir = by_src.get(name)
            if reason is not None:
                if ir is not None or equal is not None:
                    raise SsmError(f"{name} fails the content rule ({reason}) but was emitted")
                continue
            if ir is None or equal is None:
                raise SsmError(f"{name} passes the content rule but is missing from samples/index")
            if not equal:
                raise SsmError(f"{name}: emitted sample differs from the re-decoded raster")
            if h in hashes:
                raise SsmError(f"duplicate raster {name}")
            hashes.add(h)
            exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                   "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                   "sample_size_bytes": NPIX, "value_count": NPIX, "raster_sha256": h,
                   "min": st["min_code"], "max": st["max_code"], "ssm_cells": st["ssm_cells"],
                   "nodata_cells": st["nodata_cells"], "flag_cells": st["flag_cells"],
                   "distinct_codes": st["distinct_codes"], "mode_code": st["mode_code"],
                   "mode_cells": st["mode_cells"]}
            for k, v in exp.items():
                if ir.get(k) != v:
                    raise SsmError(f"{name}: index field {k} = {ir.get(k)!r}, expected {v!r}")
            if (data_root / ir["sample_path"]).stat().st_size != NPIX:
                raise SsmError(f"{name}: sample size wrong")
            if st["distinct_codes"] < 2 or st["min_code"] == st["max_code"]:
                raise SsmError(f"{name}: constant raster")
            gmin, gmax = min(gmin, st["min_code"]), max(gmax, st["max_code"])
            kept += 1
    files = sorted(p.name for p in sample_dir.iterdir())
    if len(files) != kept or len(idx) != kept:
        raise SsmError(f"sample files {len(files)} / index rows {len(idx)} / expected {kept} disagree")
    if kept < 50:
        raise SsmError(f"only {kept} samples kept")
    if gmax <= SSM_MAX or gmin > 10:
        raise SsmError(f"series code range {gmin}..{gmax} looks degenerate")
    ms = read_manifest_series(recipe_dir)
    if ms["sample_count"] != kept or ms["total_size_bytes"] != kept * NPIX:
        raise SsmError(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                       f"!= realized {kept}/{kept * NPIX}")
    print(f"verify ok: {kept} samples of {NPIX} uint8 values re-derived byte-exact from {len(rows)} pinned "
          f"objects ({len(rows) - kept} skipped by the same rule), {ref_n} objects cross-checked with the "
          f"reference LZW decoder, codes {gmin}..{gmax}, {time.time() - t0:.1f} s")


def main() -> int:
    if sys.byteorder != "little":
        raise SystemExit("little-endian host required")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check")
    c.add_argument("path")
    c.add_argument("tile")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "check":
            raster = decode_raster(Path(a.path).read_bytes(), a.tile)
            st = stats_hist(raster)
            if st["undocumented_codes"]:
                raise SsmError(f"undocumented codes {st['undocumented_codes']}")
            print(f"ok ssm_cells={st['ssm_cells']} nodata_cells={st['nodata_cells']} distinct={st['distinct_codes']}")
        elif a.cmd == "build":
            cmd_build(Path(a.data_dir), Path(a.recipe_dir))
        else:
            cmd_verify(Path(a.data_dir), Path(a.recipe_dir))
    except SsmError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
