#!/usr/bin/env python3
"""Pure-stdlib decoder, builder and verifier for the NOAA NHC SLOSH
Maximum-of-MEOWs (MOM) storm-surge inundation rasters (high-tide scenario,
v3/v4 '_HIGH' releases) published under https://www.nhc.noaa.gov/gis/hazardmaps/.

Each raster is a little-endian classic GeoTIFF: uint8, 1 band, LZW
(compression 5), predictor 1, 128 x 128 tiles, GDAL_NODATA "255", ESRI raster
attribute table (.tif.vat.dbf) mapping codes 1..21 to 1-foot depth bins
(1 = 0-1 ft above ground ... 20 = 19-20 ft, 21 = > 20 ft) and, in the Jamaica
v4 release only, 100 = "Area not mapped for inundation".

The recipe undoes the LZW compression and the tiling, clips the right/bottom
tile padding, walks the raster in native row-major order and keeps every cell
whose code is a depth bin (1..21). Cells equal to 255 (nodata: outside the
SLOSH basin or not inundated) and 100 (inside the basin but not mapped) are
dropped. Codes are written unchanged as uint8.

Subcommands:
  selftest                              synthetic LZW / tiled TIFF round trips
  check-zip ZIP --recipe-dir R          download-time member/CRC/layout check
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
import time
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "nhc_slosh_mom_storm_surge_inundation_feet_u8"
SERIES_ID = "slosh_mom_inundation_depth_ft_bin_u8"
TILE = 128
TILE_BYTES = TILE * TILE
NODATA = 255
NOT_MAPPED = 100
DEPTH_CODES = range(1, 22)  # 1..21
DELETE = bytes((NODATA, NOT_MAPPED))
MEMO_MAX = 1024  # compressed tiles up to this size are memoised (all-nodata tiles are 206 bytes)
REF_TILES_PER_RASTER = 200  # verify: tiles re-decoded with the independent reference decoder
MODE_SHARE_FAIL = 0.95
MIN_DISTINCT_CODES = 4
MIN_SAMPLE_VALUES = 10000
EXPECTED_SAMPLES = 42

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}
MEMBER_RE = re.compile(r"^(?P<dir>[^/]+)/(?P<prefix>[A-Za-z0-9]+)_Category(?P<cat>[1-5])_MOM_Inundation_HIGH\.tif$")


class DecodeError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF LZW (MSB-first, 9..12-bit codes, Clear 256, EOI 257, early change)
# --------------------------------------------------------------------------

def lzw_decode(data: bytes, expected: int) -> bytes:
    """Table-based TIFF LZW decoder. Returns exactly `expected` bytes."""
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
    saw_eoi = False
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
            saw_eoi = True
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
        if produced >= expected:
            break
    result = b"".join(out)
    if len(result) < expected:
        raise DecodeError(f"LZW stream short: {len(result)} < {expected} (eoi={saw_eoi})")
    return result[:expected]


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
            value = (value << 1) | ((byte >> (7 - (bitpos & 7))) & 1)
            bitpos += 1
        return value

    def emit(code: int) -> None:
        stack = []
        while code >= 0:
            stack.append(suffix[code])
            code = prefix[code]
        out.extend(reversed(stack))

    while len(out) < expected and bitpos + width <= total_bits:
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
    if len(out) < expected:
        raise DecodeError("ref: LZW stream short")
    return bytes(out[:expected])


def lzw_encode(data: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF LZW encoder (self-test only), early change, MSB-first."""
    bits = []
    width = 9
    table = {bytes((i,)): i for i in range(256)}
    next_code = 258
    bits.append((256, width))
    w = b""
    emitted = 0
    for byte in data:
        wc = w + bytes((byte,))
        if wc in table:
            w = wc
            continue
        bits.append((table[w], width))
        emitted += 1
        table[wc] = next_code
        next_code += 1
        if next_code + 1 > (1 << width) and width < 12:
            width += 1
        w = bytes((byte,))
        if next_code >= 4094 or (clear_every and emitted >= clear_every):
            bits.append((256, width))
            table = {bytes((i,)): i for i in range(256)}
            next_code = 258
            width = 9
            emitted = 0
    if w:
        bits.append((table[w], width))
        next_code += 1
        if next_code + 1 > (1 << width) and width < 12:
            width += 1
    bits.append((257, width))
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
            tags[tag] = (payload.rstrip(b"\x00").decode("ascii", "replace"),)
        elif typ in (5, 10):
            v = struct.unpack("<" + ("I" if typ == 5 else "i") * (2 * cnt), payload)
            tags[tag] = tuple(v[k] / v[k + 1] if v[k + 1] else 0.0 for k in range(0, len(v), 2))
        else:
            tags[tag] = struct.unpack("<" + TYPE_FMT[typ] * cnt, payload)
    return tags


def check_layout(tags: dict[int, tuple], georef: bool = True) -> tuple[int, int]:
    def want(tag: int, value, name: str) -> None:
        got = tags.get(tag)
        if got is None or got[0] != value:
            raise DecodeError(f"{name} (tag {tag}) = {got}, expected {value}")

    want(258, 8, "BitsPerSample")
    want(259, 5, "Compression (LZW)")
    want(322, TILE, "TileWidth")
    want(323, TILE, "TileLength")
    if tags.get(277, (1,))[0] != 1:
        raise DecodeError("SamplesPerPixel != 1")
    if tags.get(284, (1,))[0] != 1:
        raise DecodeError("PlanarConfiguration != 1")
    if tags.get(317, (1,))[0] != 1:
        raise DecodeError(f"Predictor = {tags.get(317)}, expected 1 (none)")
    if tags.get(339, (1,))[0] != 1:
        raise DecodeError("SampleFormat != 1 (uint)")
    width = tags.get(256, (0,))[0]
    height = tags.get(257, (0,))[0]
    if width <= 0 or height <= 0:
        raise DecodeError("bad raster dimensions")
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    for tag, name in ((324, "TileOffsets"), (325, "TileByteCounts")):
        if len(tags.get(tag, ())) != across * down:
            raise DecodeError(f"{name} count {len(tags.get(tag, ()))} != {across * down}")
    if georef:
        if tags.get(42113, ("",))[0].strip() != "255":
            raise DecodeError(f"GDAL_NODATA = {tags.get(42113)}, expected '255'")
        model = geo_model(tags)
        scale = tags.get(33550)
        tie = tags.get(33922)
        if not scale or len(scale) < 2 or abs(scale[0] - scale[1]) > 1e-6 * max(scale[0], 1e-12):
            raise DecodeError(f"ModelPixelScale {scale}")
        if model is None:  # no GTModelTypeGeoKey: infer degrees vs metres from the cell size
            model = 2 if scale[0] < 0.001 else 1
        if not tie or len(tie) < 6:
            raise DecodeError(f"ModelTiepoint {tie}")
        if model == 2:  # geographic: degrees, sub-0.001 deg cells, lon/lat tiepoint
            if not (0 < scale[0] < 0.001):
                raise DecodeError(f"ModelPixelScale {scale} (geographic)")
            if not (-180 <= tie[3] <= 180) or not (-90 <= tie[4] <= 90):
                raise DecodeError(f"ModelTiepoint {tie} (geographic)")
        elif model == 1:  # projected (e.g. Grand Cayman v4): metre cells
            if not (0.1 <= scale[0] <= 100.0):
                raise DecodeError(f"ModelPixelScale {scale} (projected)")
            if not all(abs(v) < 1e8 for v in tie[3:5]):
                raise DecodeError(f"ModelTiepoint {tie} (projected)")
        else:
            raise DecodeError(f"GTModelTypeGeoKey = {model}, expected 1 (projected) or 2 (geographic)")
    return width, height


def geo_model(tags: dict[int, tuple]) -> int | None:
    """GTModelTypeGeoKey (1024) from the GeoKeyDirectory tag 34735:
    1 = projected, 2 = geographic. None when absent."""
    d = tags.get(34735)
    if not d or len(d) < 4:
        return None
    n = d[3]
    for k in range(n):
        e = d[4 + 4 * k: 8 + 4 * k]
        if len(e) == 4 and e[0] == 1024 and e[1] == 0:
            return e[3]
    return None


def decode_mapped(data: bytes, decoder=lzw_decode, georef: bool = True) -> dict:
    """Decode a raster; return the depth-bin cells (1..21) in row-major order.

    Cells equal to 255 (nodata) and 100 (not mapped) are dropped; the count of
    100 cells is returned. Right/bottom tile padding is clipped before
    filtering. All-nodata tiles contribute nothing after the drop, so they are
    detected (exactly, by decoding) and skipped when assembling rows.
    """
    tags = read_ifd(data)
    width, height = check_layout(tags, georef)
    offsets = tags[324]
    counts = tags[325]
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    last_cols = width - (across - 1) * TILE
    memo: dict[bytes, bytes | None] = {}
    parts: list[bytes] = []
    n100 = 0
    nodata_tiles = 0
    decoded_tiles = 0
    for ty in range(down):
        live: list[tuple[bytes, int]] = []  # (block, usable columns)
        for tx in range(across):
            t = ty * across + tx
            off, cnt = offsets[t], counts[t]
            if cnt == 0 or off + cnt > len(data):
                raise DecodeError(f"tile {t}: sparse or out of range ({off}, {cnt})")
            raw = data[off:off + cnt]
            if cnt <= MEMO_MAX and raw in memo:
                blk = memo[raw]
            else:
                blk = decoder(raw, TILE_BYTES)
                decoded_tiles += 1
                if blk.count(NODATA) == TILE_BYTES:
                    blk = None
                if cnt <= MEMO_MAX:
                    memo[raw] = blk
            if blk is None:
                nodata_tiles += 1
                continue
            live.append((blk, TILE if tx < across - 1 else last_cols))
        if not live:
            continue
        rows = min(TILE, height - ty * TILE)
        for r in range(rows):
            a = r * TILE
            row = b"".join(blk[a:a + cols] for blk, cols in live)
            n100 += row.count(NOT_MAPPED)
            kept = row.translate(None, DELETE)
            if kept:
                parts.append(kept)
    out = b"".join(parts)
    hist = {v: out.count(v) for v in DEPTH_CODES}
    other = len(out) - sum(hist.values())
    if other:
        raise DecodeError(f"{other} cells carry codes outside 1..21/100/255 (e.g. 0)")
    return {
        "values": out,
        "hist": hist,
        "n100": n100,
        "width": width,
        "height": height,
        "tiles": across * down,
        "nodata_tiles": nodata_tiles,
        "decoded_tiles": decoded_tiles,
        "pixel_scale": tags.get(33550, (0.0, 0.0))[:2],
        "tiepoint_xy": tags.get(33922, (0, 0, 0, 0.0, 0.0))[3:5],
        "crs_model": {1: "projected_m", 2: "geographic_deg"}.get(
            geo_model(tags) or (2 if tags.get(33550, (0.0,))[0] < 0.001 else 1), "unknown"),
    }


def ref_check_tiles(data: bytes, max_tiles: int) -> int:
    """Re-decode an even spread of non-trivial tiles with both decoders and
    require byte equality. Returns the number of tiles compared."""
    tags = read_ifd(data)
    check_layout(tags)
    offsets, counts = tags[324], tags[325]
    big = [t for t, c in enumerate(counts) if c > MEMO_MAX]
    small = sorted({counts[t]: t for t in range(len(counts)) if counts[t] <= MEMO_MAX}.values())
    pick = []
    if big:
        step = max(1, len(big) // max_tiles)
        pick = big[::step][:max_tiles]
    pick += small[:4]
    for t in pick:
        raw = data[offsets[t]:offsets[t] + counts[t]]
        if lzw_decode(raw, TILE_BYTES) != lzw_decode_ref(raw, TILE_BYTES):
            raise DecodeError(f"tile {t}: reference decoder disagrees")
    return len(pick)


def make_tiff(raster: bytes, width: int, height: int, clear_every: int | None = None,
              pad: int = 0) -> bytes:
    """Write a minimal tiled LZW TIFF (self-test only)."""
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    blocks = []
    for ty in range(down):
        for tx in range(across):
            tile = bytearray([pad]) * TILE_BYTES
            for r in range(TILE):
                y = ty * TILE + r
                if y >= height:
                    break
                x0 = tx * TILE
                cols = min(TILE, width - x0)
                tile[r * TILE:r * TILE + cols] = raster[y * width + x0:y * width + x0 + cols]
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
        (256, 4, 1, struct.pack("<I", width)),
        (257, 4, 1, struct.pack("<I", height)),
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
        b"\xff" * 70000,  # long runs, 12-bit growth
        bytes(rng.randrange(256) for _ in range(20000)),  # table-full clears
        bytes(rng.randrange(4) for _ in range(TILE_BYTES)),
        bytes((i * 7 + (i >> 9)) & 0x1F for i in range(TILE_BYTES)),
    ]
    for idx, case in enumerate(cases):
        for clear_every in (None, 300):
            enc = lzw_encode(case, clear_every)
            if lzw_decode(enc, len(case)) != case or lzw_decode_ref(enc, len(case)) != case:
                raise SystemExit(f"selftest: LZW round trip failed case={idx} clear={clear_every}")
    if lzw_encode(b"A")[0] != 0x80:
        raise SystemExit("selftest: first code is not an MSB-first Clear code")
    enc = lzw_encode(cases[4])
    try:
        lzw_decode(enc[: len(enc) // 2], len(cases[4]))
        raise SystemExit("selftest: truncated stream accepted")
    except DecodeError:
        pass
    # Synthetic SLOSH-like raster: 300 x 270 (3 x 3 tiles, right/bottom padding
    # filled with 0 as GDAL does), mostly 255 with a coastal band of depth codes
    # 1..21, a 100 patch, and a fully nodata tile.
    w, h = 300, 270
    raster = bytearray([NODATA]) * (w * h)
    for y in range(h):
        for x in range(w):
            if x < 128 and y < 128:
                continue  # tile 0 stays all-nodata
            d = (x - 2 * y) % 97
            if d < 40:
                raster[y * w + x] = 1 + (d + y // 9) % 21
            elif 200 <= x < 230 and 150 <= y < 170:
                raster[y * w + x] = NOT_MAPPED
    raster = bytes(raster)
    expect = raster.translate(None, DELETE)
    expect100 = raster.count(NOT_MAPPED)
    tif = make_tiff(raster, w, h, clear_every=500, pad=0)
    for dec in (lzw_decode, lzw_decode_ref):
        res = decode_mapped(tif, dec, georef=False)
        if res["values"] != expect or res["n100"] != expect100:
            raise SystemExit(f"selftest: tiled TIFF decode mismatch ({dec.__name__})")
        if res["nodata_tiles"] != 1:
            raise SystemExit(f"selftest: all-nodata tile not detected ({res['nodata_tiles']})")
    # Padding garbage must never leak: a nonzero pad value outside the image
    # would raise or alter the output if clipping were wrong.
    tif2 = make_tiff(raster, w, h, pad=7)
    if decode_mapped(tif2, georef=False)["values"] != expect:
        raise SystemExit("selftest: edge padding leaked into output")
    # A stray 0 inside the image must be rejected.
    bad = bytearray(raster)
    bad[w * 200 + 150] = 0
    try:
        decode_mapped(make_tiff(bytes(bad), w, h), georef=False)
        raise SystemExit("selftest: code 0 inside the image accepted")
    except DecodeError:
        pass
    # Predictor 2 must be rejected.
    try:
        check_layout({258: (8,), 259: (5,), 322: (TILE,), 323: (TILE,), 317: (2,), 256: (10,), 257: (10,),
                      324: (0,), 325: (1,)}, georef=False)
        raise SystemExit("selftest: predictor 2 accepted")
    except DecodeError:
        pass
    # dBase parser round trip.
    dbf = make_dbf([(1, 12.0, "00 to 01 foot above ground"), (21, 3.0, "Greater than 20 feet above ground"),
                    (100, 5.0, "Area not mapped for inundation")])
    if read_vat_dbf(dbf) != {1: (12, "00 to 01 foot above ground"), 21: (3, "Greater than 20 feet above ground"),
                             100: (5, "Area not mapped for inundation")}:
        raise SystemExit("selftest: dbf parser mismatch")
    print("selftest ok: LZW round trips (KwKwK, 12-bit growth, table-full and explicit clears, truncation "
          "rejected), synthetic tiled TIFF (edge clipping, all-nodata tile skip, 255/100 drop, stray 0 "
          "rejected, predictor 2 rejected) through both decoders, dBase VAT parser")


# --------------------------------------------------------------------------
# Producer statistics: .tif.aux.xml histogram and .tif.vat.dbf RAT
# --------------------------------------------------------------------------

def read_aux_hist(xml: bytes) -> dict[int, int]:
    text = xml.decode("utf-8", "replace")
    m = re.search(r"<HistCounts>([^<]*)</HistCounts>", text)
    mn = re.search(r"<HistMin>([^<]*)</HistMin>", text)
    mx = re.search(r"<HistMax>([^<]*)</HistMax>", text)
    bc = re.search(r"<BucketCount>([^<]*)</BucketCount>", text)
    if not (m and mn and mx and bc):
        raise DecodeError("aux.xml: no histogram")
    hmin, hmax, nb = float(mn.group(1)), float(mx.group(1)), int(bc.group(1))
    counts = [int(v) for v in m.group(1).split("|")]
    if len(counts) != nb or abs(hmin + 0.5) > 1e-9 or abs((hmax - hmin) / nb - 1.0) > 1e-9:
        raise DecodeError(f"aux.xml: unexpected histogram layout min={hmin} max={hmax} buckets={nb}")
    return {v: c for v, c in enumerate(counts) if c}


def read_vat_dbf(data: bytes) -> dict[int, tuple[int, str]]:
    if len(data) < 32 or data[0] not in (3, 0x83):
        raise DecodeError("vat.dbf: not a dBase III file")
    nrec, hlen, rlen = struct.unpack_from("<IHH", data, 4)
    fields = []
    o = 32
    while data[o] != 0x0D:
        name = data[o:o + 11].split(b"\0")[0].decode("ascii")
        fields.append((name, chr(data[o + 11]), data[o + 16]))
        o += 32
    names = [f[0] for f in fields]
    for need in ("Value", "Count"):
        if need not in names:
            raise DecodeError(f"vat.dbf: no {need} field ({names})")
    out = {}
    for i in range(nrec):
        rec = data[hlen + i * rlen:hlen + (i + 1) * rlen]
        if rec[:1] == b"*":
            continue
        q = 1
        vals = {}
        for name, _typ, ln in fields:
            vals[name] = rec[q:q + ln].decode("latin-1").strip()
            q += ln
        value = int(vals["Value"])
        count = float(vals["Count"])
        if count != int(count):
            raise DecodeError(f"vat.dbf: non-integer count {vals['Count']}")
        label = next((vals[n] for n in names if n not in ("Value", "Count")), "")
        out[value] = (int(count), label)
    return out


def make_dbf(rows: list[tuple[int, float, str]]) -> bytes:
    """Write a minimal dBase III VAT like the producer's (self-test only)."""
    fields = [(b"Value", b"N", 10, 0), (b"Count", b"F", 19, 11), (b"data_range", b"C", 254, 0)]
    rlen = 1 + sum(f[2] for f in fields)
    hlen = 32 + 32 * len(fields) + 1
    head = struct.pack("<B3BIHH20x", 3, 126, 1, 1, len(rows), hlen, rlen)
    desc = b"".join(n.ljust(11, b"\0") + t + b"\0" * 4 + bytes((ln, dc)) + b"\0" * 14 for n, t, ln, dc in fields)
    body = b""
    for v, c, lab in rows:
        body += b" " + str(v).rjust(10).encode() + f"{c:.11e}".rjust(19).encode() + lab.ljust(254).encode()
    return head + desc + b"\r" + body + b"\x1a"


def label_ok(code: int, label: str) -> bool:
    if code == NOT_MAPPED:
        return label == "Area not mapped for inundation"
    if code == 21:
        return label == "Greater than 20 feet above ground"
    unit = "foot" if code == 1 else "feet"
    return label == f"{code - 1:02d} to {code:02d} {unit} above ground"


def check_producer_stats(name: str, res: dict, aux: dict[int, int], vat: dict[int, tuple[int, str]]) -> None:
    mine = {v: c for v, c in res["hist"].items() if c}
    if res["n100"]:
        mine[NOT_MAPPED] = res["n100"]
    if mine != aux:
        raise DecodeError(f"{name}: decoded code counts {mine} != aux.xml HistCounts {aux}")
    vat_counts = {v: c for v, (c, _) in vat.items() if c}
    if vat_counts != mine:
        raise DecodeError(f"{name}: decoded code counts != vat.dbf Count column {vat_counts}")
    for v, (_, lab) in vat.items():
        if not (v in DEPTH_CODES or v == NOT_MAPPED) or not label_ok(v, lab):
            raise DecodeError(f"{name}: unexpected RAT row Value={v} label={lab!r}")


# --------------------------------------------------------------------------
# Sources and zip members
# --------------------------------------------------------------------------

def load_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def load_plan(recipe_dir: Path) -> list[dict]:
    """One entry per raster (zip x category), in sources.tsv order."""
    sources = load_tsv(recipe_dir / "sources.tsv")
    members = load_tsv(recipe_dir / "members.tsv")
    by_zip: dict[str, dict[str, dict]] = {}
    for m in members:
        by_zip.setdefault(m["zip_file"], {})[m["member"]] = m
    plan = []
    for src in sources:
        tifs = sorted(n for n in by_zip.get(src["zip_file"], {}) if MEMBER_RE.match(n))
        cats = [int(c) for c in src["categories"].split(",")]
        found = [int(MEMBER_RE.match(n).group("cat")) for n in tifs]
        if found != cats:
            raise SystemExit(f"members.tsv: {src['zip_file']} categories {found} != sources.tsv {cats}")
        for tif in tifs:
            cat = int(MEMBER_RE.match(tif).group("cat"))
            entry = {
                "source": src,
                "category": cat,
                "sample_name": f"{src['basin_key']}_cat{cat}",
                "tif": by_zip[src["zip_file"]][tif],
                "aux": by_zip[src["zip_file"]].get(tif + ".aux.xml"),
                "vat": by_zip[src["zip_file"]].get(tif + ".vat.dbf"),
            }
            if not entry["aux"] or not entry["vat"]:
                raise SystemExit(f"members.tsv: {tif} lacks aux.xml or vat.dbf pin")
            plan.append(entry)
    if len(plan) != EXPECTED_SAMPLES:
        raise SystemExit(f"plan has {len(plan)} rasters, expected {EXPECTED_SAMPLES}")
    return plan


def read_member(zf: zipfile.ZipFile, pin: dict) -> bytes:
    info = zf.getinfo(pin["member"])
    if info.file_size != int(pin["size_bytes"]) or f"{info.CRC:08x}" != pin["crc32"]:
        raise DecodeError(f"{pin['member']}: size/CRC differ from members.tsv pin")
    data = zf.read(info)  # zipfile checks the CRC on read
    if len(data) != int(pin["size_bytes"]):
        raise DecodeError(f"{pin['member']}: short read")
    return data


def zip_path(data_dir: Path, src: dict) -> Path:
    return data_dir / "downloads" / DATASET_ID / src["zip_file"]


def check_zip(path: Path, recipe_dir: Path) -> None:
    """download.sh semantic check: pinned members (size + CRC32 via full
    read), TIFF layout of every kept raster, producer RAT sanity."""
    members = [m for m in load_tsv(recipe_dir / "members.tsv") if m["zip_file"] == path.name.removesuffix(".part")]
    if not members:
        raise SystemExit(f"check-zip: {path.name} is not a pinned zip")
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        for m in members:
            if m["member"] not in names:
                raise SystemExit(f"check-zip: {path.name} lacks member {m['member']}")
            data = read_member(zf, m)
            if m["member"].endswith(".tif"):
                w, h = check_layout(read_ifd(data))
                print(f"  ok {m['member'].split('/')[-1]}: {w} x {h}, LZW, 128x128 tiles, predictor 1, nodata 255")
            elif m["member"].endswith(".vat.dbf"):
                vat = read_vat_dbf(data)
                for v, (_, lab) in vat.items():
                    if not (v in DEPTH_CODES or v == NOT_MAPPED) or not label_ok(v, lab):
                        raise SystemExit(f"check-zip: {m['member']}: unexpected RAT row {v} {lab!r}")
            else:
                read_aux_hist(data)
    print(f"check-zip ok: {path.name} ({len(members)} pinned members)")


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def manifest_series(recipe_dir: Path) -> dict:
    doc = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    for s in doc.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise SystemExit("manifest: series not found")


def sample_checks(name: str, res: dict) -> None:
    n = len(res["values"])
    if n < MIN_SAMPLE_VALUES:
        raise DecodeError(f"{name}: only {n} depth cells")
    present = [v for v, c in res["hist"].items() if c]
    if len(present) < MIN_DISTINCT_CODES:
        raise DecodeError(f"{name}: only {len(present)} distinct depth codes")
    mode = max(res["hist"].values()) / n
    if mode >= MODE_SHARE_FAIL:
        raise DecodeError(f"{name}: degenerate, mode share {mode:.3f}")


def pair_checks(results: list[tuple[dict, dict]]) -> list[str]:
    """Reject duplicate samples; report category-to-category differences."""
    notes = []
    digests = [r["sha256"] for _, r in results]
    if len(set(digests)) != len(digests):
        raise DecodeError("duplicate samples")
    by_basin: dict[str, list[tuple[dict, dict]]] = {}
    for e, r in results:
        by_basin.setdefault(e["source"]["basin_key"], []).append((e, r))
    for basin, items in by_basin.items():
        for (e1, r1), (e2, r2) in zip(items, items[1:]):
            h1, h2 = r1["hist"], r2["hist"]
            n1, n2 = sum(h1.values()), sum(h2.values())
            l1 = sum(abs(h1.get(v, 0) / n1 - h2.get(v, 0) / n2) for v in DEPTH_CODES)
            mean1 = sum(v * c for v, c in h1.items()) / n1
            mean2 = sum(v * c for v, c in h2.items()) / n2
            if l1 < 0.05:
                raise DecodeError(f"{basin}: cat{e1['category']} and cat{e2['category']} histograms nearly identical")
            notes.append(f"{basin} cat{e1['category']}->cat{e2['category']}: cells {n1}->{n2}, "
                         f"mean code {mean1:.2f}->{mean2:.2f}, histogram L1 {l1:.3f}")
    return notes


def build(data_dir: Path, recipe_dir: Path) -> None:
    plan = load_plan(recipe_dir)
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    index_rows = []
    results = []
    open_zip: tuple[str, zipfile.ZipFile] | None = None
    for e in plan:
        src = e["source"]
        zp = zip_path(data_dir, src)
        if open_zip is None or open_zip[0] != src["zip_file"]:
            if open_zip:
                open_zip[1].close()
            if not zp.is_file() or zp.stat().st_size != int(src["size_bytes"]):
                raise SystemExit(f"missing or wrong-size local zip {zp}; run download.sh first")
            open_zip = (src["zip_file"], zipfile.ZipFile(zp))
        zf = open_zip[1]
        t0 = time.time()
        tif = read_member(zf, e["tif"])
        aux = read_aux_hist(read_member(zf, e["aux"]))
        vat = read_vat_dbf(read_member(zf, e["vat"]))
        res = decode_mapped(tif)
        check_producer_stats(e["sample_name"], res, aux, vat)
        sample_checks(e["sample_name"], res)
        values = res["values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{e['sample_name']}.bin"
        tmp = data_dir / (rel + ".tmp")
        tmp.write_bytes(values)
        os.replace(tmp, data_dir / rel)
        present = [v for v, c in res["hist"].items() if c]
        res["sha256"] = hashlib.sha256(values).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": e["sample_name"],
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(values),
            "value_count": len(values),
            "basin": src["basin_key"],
            "hurricane_category": e["category"],
            "release": src["release"],
            "source_zip": src["zip_file"],
            "source_member": e["tif"]["member"],
            "source_member_crc32": e["tif"]["crc32"],
            "raster_width": res["width"],
            "raster_height": res["height"],
            "pixel_size": res["pixel_scale"][0],
            "crs_model": res["crs_model"],
            "upper_left_xy": list(res["tiepoint_xy"]),
            "dropped_not_mapped_100_cells": res["n100"],
            "code_counts": {str(v): c for v, c in res["hist"].items() if c},
            "min": min(present),
            "max": max(present),
            "sample_sha256": res["sha256"],
        }
        index_rows.append(row)
        results.append((e, {"hist": res["hist"], "sha256": res["sha256"]}))
        print(f"built {e['sample_name']}: {res['width']}x{res['height']} raster, {len(values)} depth cells "
              f"(codes {row['min']}..{row['max']}), dropped 100={res['n100']}, tiles {res['tiles']} "
              f"(all-nodata {res['nodata_tiles']}, LZW-decoded {res['decoded_tiles']}), "
              f"{time.time() - t0:.1f}s; matches aux.xml HistCounts and vat.dbf Count", flush=True)
        del tif, res, values
    if open_zip:
        open_zip[1].close()
    notes = pair_checks(results)
    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    sizes = sorted(r["value_count"] for r in index_rows)
    total = sum(sizes)
    union = {v: sum(r["code_counts"].get(str(v), 0) for r in index_rows) for v in DEPTH_CODES}
    stats = {
        "samples": len(index_rows),
        "total_bytes": total,
        "median_values": sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2,
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "union_code_counts": union,
        "category_progressions": notes,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    for n in notes:
        print(n)
    print(f"summary: {stats['samples']} samples, {total} bytes, median {stats['median_values']} values, "
          f"min {sizes[0]}, max {sizes[-1]}; union code counts {union}")
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != stats["samples"] or series.get("total_size_bytes") != total:
        raise SystemExit(f"manifest totals ({series.get('sample_count')}, {series.get('total_size_bytes')}) "
                         f"!= realized ({stats['samples']}, {total})")


def verify(data_dir: Path, recipe_dir: Path) -> None:
    plan = load_plan(recipe_dir)
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(plan):
        raise SystemExit(f"index has {len(index)} rows, expected {len(plan)}")
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_files = sorted(f"{e['sample_name']}.bin" for e in plan)
    if on_disk != expected_files:
        raise SystemExit(f"sample directory contents differ from plan: {on_disk[:5]}...")
    total = 0
    results = []
    open_zip: tuple[str, zipfile.ZipFile] | None = None
    ref_tiles = 0
    for e, rec in zip(plan, index):
        src = e["source"]
        name = e["sample_name"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        sample = (data_dir / rel).read_bytes()
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_id": name, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(sample), "value_count": len(sample),
            "source_member": e["tif"]["member"], "hurricane_category": e["category"], "basin": src["basin_key"],
        }
        for key, val in want.items():
            if rec.get(key) != val:
                raise SystemExit(f"index row {name}: {key}={rec.get(key)!r}, expected {val!r}")
        if hashlib.sha256(sample).hexdigest() != rec.get("sample_sha256"):
            raise SystemExit(f"{rel}: sha256 differs from index")
        # Recount codes directly from the emitted bytes (same 1..21 policy).
        hist = {v: sample.count(v) for v in DEPTH_CODES}
        if sum(hist.values()) != len(sample):
            raise SystemExit(f"{rel}: contains codes outside 1..21 (255/100/0 must be absent)")
        if {str(v): c for v, c in hist.items() if c} != rec.get("code_counts"):
            raise SystemExit(f"{rel}: code counts differ from index")
        present = [v for v, c in hist.items() if c]
        if min(present) != rec.get("min") or max(present) != rec.get("max"):
            raise SystemExit(f"{rel}: min/max differ from index")
        zp = zip_path(data_dir, src)
        if open_zip is None or open_zip[0] != src["zip_file"]:
            if open_zip:
                open_zip[1].close()
            open_zip = (src["zip_file"], zipfile.ZipFile(zp))
        zf = open_zip[1]
        tif = read_member(zf, e["tif"])
        aux = read_aux_hist(read_member(zf, e["aux"]))
        vat = read_vat_dbf(read_member(zf, e["vat"]))
        # Producer statistics vs the emitted bytes (100 count from the index,
        # re-derived below by the full re-decode).
        res = decode_mapped(tif)
        if res["values"] != sample:
            raise SystemExit(f"{rel}: re-decoded raster differs from emitted sample")
        if res["n100"] != rec.get("dropped_not_mapped_100_cells"):
            raise SystemExit(f"{rel}: dropped-100 count differs from index")
        res["hist"] = hist
        check_producer_stats(name, res, aux, vat)
        sample_checks(name, res)
        ref_tiles += ref_check_tiles(tif, REF_TILES_PER_RASTER)
        total += len(sample)
        results.append((e, {"hist": hist, "sha256": rec["sample_sha256"]}))
        print(f"verified {name}: {len(sample)} depth cells, codes {min(present)}..{max(present)}, "
              f"aux.xml + vat.dbf counts match", flush=True)
        del tif, res, sample
    if open_zip:
        open_zip[1].close()
    pair_checks(results)
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2]
    if median < 1000:
        raise SystemExit(f"median sample {median} values < 1000")
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != len(results) or series.get("total_size_bytes") != total:
        raise SystemExit("manifest totals do not match realized output")
    print(f"verify ok: {len(results)} samples, {total} bytes, median {median} values, "
          f"{ref_tiles} tiles cross-checked with the independent bit-serial LZW decoder, no duplicates, "
          f"consecutive categories distinct")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-zip")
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
        elif args.cmd == "check-zip":
            check_zip(args.path, args.recipe_dir)
        elif args.cmd == "build":
            build(args.data_dir, args.recipe_dir)
        else:
            verify(args.data_dir, args.recipe_dir)
    except DecodeError as exc:
        raise SystemExit(f"{args.cmd} failed: {exc}")


if __name__ == "__main__":
    main()
