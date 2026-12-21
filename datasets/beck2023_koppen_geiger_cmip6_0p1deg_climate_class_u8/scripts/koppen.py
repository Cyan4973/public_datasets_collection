#!/usr/bin/env python3
"""Pure-stdlib decoder, builder and verifier for the Beck et al. (2023)
Koppen-Geiger 0.1-degree GeoTIFF maps (figshare 21789074 v1, HF mirror
serenia-science/koppen-geiger-classification @ 7b32837c).

Each pinned file is a little-endian classic TIFF: 3600 x 1800, uint8, 1 band,
LZW (compression 5), predictor 1, 256 x 256 tiles (15 x 8 = 120), GDAL_NODATA
"0", geographic grid with the upper-left corner at (-180, 90) and 0.1-degree
pixels. The recipe undoes the LZW compression and the tiling, crops the
right/bottom edge-tile padding and writes the class codes unchanged.

Subcommands:
  selftest                          synthetic LZW / TIFF round trips
  check FILE                        layout + full decode check (download.sh)
  build  --data-dir D --recipe-dir R
  verify --data-dir D --recipe-dir R
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "beck2023_koppen_geiger_cmip6_0p1deg_climate_class_u8"
SERIES_ID = "koppen_geiger_class_u8"
WIDTH = 3600
HEIGHT = 1800
TILE = 256
TILES_ACROSS = (WIDTH + TILE - 1) // TILE  # 15
TILES_DOWN = (HEIGHT + TILE - 1) // TILE  # 8
N_TILES = TILES_ACROSS * TILES_DOWN  # 120
MAX_CLASS = 30
PIXEL_DEG = 0.1
# Fill (ocean / no data, value 0) share bounds per map. Expected ~0.7.
ZERO_FAIL_MIN = 0.55
ZERO_WARN = 0.80
ZERO_FAIL_MAX = 0.85
MIN_DISTINCT_CLASSES = 20

# Geographic sanity points (lat, lon, allowed codes) checked on every map.
# They pin the grid orientation and the legend: ocean, tropical rainforest,
# hot desert, ice cap.
SPOT_CHECKS = [
    ("central Pacific", 0.05, -150.05, {0}),
    ("southern Indian Ocean", -40.05, 80.05, {0}),
    ("central Amazon", -3.05, -60.05, {1, 2, 3}),
    ("central Sahara", 23.05, 10.05, {4}),
    ("Greenland ice sheet", 75.05, -40.05, {30}),
    ("East Antarctica", -80.05, 100.05, {30}),
]

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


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
        if tags.get(42113, ("",))[0].strip() != "0":
            raise DecodeError(f"GDAL_NODATA = {tags.get(42113)}, expected '0'")
        scale = tags.get(33550)
        tie = tags.get(33922)
        if not scale or abs(scale[0] - PIXEL_DEG) > 1e-9 or abs(scale[1] - PIXEL_DEG) > 1e-9:
            raise DecodeError(f"ModelPixelScale {scale}")
        if not tie or tie[0] != 0 or tie[1] != 0 or abs(tie[3] + 180) > 1e-9 or abs(tie[4] - 90) > 1e-9:
            raise DecodeError(f"ModelTiepoint {tie}")


def decode_raster(data: bytes, decoder=lzw_decode, width: int = WIDTH, height: int = HEIGHT,
                  georef: bool = True, tiles: list[int] | None = None) -> bytearray:
    """Decode the full raster (or only `tiles`, leaving others zero)."""
    tags = read_ifd(data)
    check_layout(tags, width, height, georef)
    offsets = tags[324]
    counts = tags[325]
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    raster = bytearray(width * height)
    wanted = range(across * down) if tiles is None else tiles
    for t in wanted:
        off, cnt = offsets[t], counts[t]
        if cnt == 0 or off + cnt > len(data):
            raise DecodeError(f"tile {t}: sparse or out of range ({off}, {cnt})")
        block = decoder(data[off:off + cnt], TILE * TILE)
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
    rng = random.Random(20231221)
    cases = [
        b"",
        b"A",
        b"ABABABA",  # KwKwK
        b"\x00" * 70000,  # long runs, grows to 12-bit codes
        bytes(rng.randrange(256) for _ in range(20000)),  # forces table-full clears
        bytes(rng.randrange(4) for _ in range(65536)),
        bytes((i * 7 + (i >> 9)) & 0x1F for i in range(65536)),
    ]
    for idx, case in enumerate(cases):
        for clear_every in (None, 300):
            enc = lzw_encode(case, clear_every)
            if case:
                got = lzw_decode(enc, len(case))
                ref = lzw_decode_ref(enc, len(case))
                if got != case or ref != case:
                    raise SystemExit(f"selftest: LZW round trip failed case={idx} clear={clear_every}")
    # Known vector: first code must be Clear (256) -> first byte 0x80 in MSB-first order.
    if lzw_encode(b"A")[0] != 0x80:
        raise SystemExit("selftest: first code is not an MSB-first Clear code")
    # Early change vector: 'ABABAB...' produces codes up to 511 width transition.
    seq = bytes(rng.randrange(3) for _ in range(5000))
    if lzw_decode(lzw_encode(seq), len(seq)) != seq:
        raise SystemExit("selftest: early-change sequence failed")
    # Truncated stream must be rejected.
    enc = lzw_encode(cases[5])
    try:
        lzw_decode(enc[: len(enc) // 2], len(cases[5]))
        raise SystemExit("selftest: truncated stream accepted")
    except DecodeError:
        pass
    # Synthetic tiled TIFF with right/bottom edge padding (600 x 300 -> 3 x 2 tiles).
    w, h = 600, 300
    raster = bytes(((x // 37) + (y // 23) * 3) % 31 for y in range(h) for x in range(w))
    tif = make_tiff(raster, w, h, clear_every=500)
    if decode_raster(tif, lzw_decode, w, h, georef=False) != raster:
        raise SystemExit("selftest: tiled TIFF decode (fast) mismatch")
    if decode_raster(tif, lzw_decode_ref, w, h, georef=False) != raster:
        raise SystemExit("selftest: tiled TIFF decode (ref) mismatch")
    print("selftest ok: LZW round trips (KwKwK, 12-bit growth, table-full and explicit clears, "
          "truncation rejected), tiled TIFF with edge-tile cropping (fast and reference decoders)")


# --------------------------------------------------------------------------
# Raster statistics and checks
# --------------------------------------------------------------------------

def raster_stats(raster: bytes) -> dict:
    hist = [raster.count(bytes((v,))) for v in range(256)]
    if sum(hist) != len(raster):
        raise DecodeError("histogram does not cover raster")
    bad = [v for v in range(MAX_CLASS + 1, 256) if hist[v]]
    if bad:
        raise DecodeError(f"values outside 0..{MAX_CLASS}: {bad[:10]}")
    present = [v for v in range(1, MAX_CLASS + 1) if hist[v]]
    return {
        "zero_fraction": hist[0] / len(raster),
        "histogram": hist[: MAX_CLASS + 1],
        "distinct_land_classes": len(present),
        "min": min(v for v in range(256) if hist[v]),
        "max": max(v for v in range(256) if hist[v]),
        "mode_share": max(hist) / len(raster),
    }


def check_raster(name: str, raster: bytes, stats: dict) -> list[str]:
    warnings = []
    if len(raster) != WIDTH * HEIGHT:
        raise DecodeError(f"{name}: raster size {len(raster)}")
    z = stats["zero_fraction"]
    if not (ZERO_FAIL_MIN <= z < ZERO_FAIL_MAX):
        raise DecodeError(f"{name}: zero (ocean/no data) fraction {z:.4f} outside [{ZERO_FAIL_MIN}, {ZERO_FAIL_MAX})")
    if z >= ZERO_WARN:
        warnings.append(f"{name}: zero fraction {z:.4f} >= {ZERO_WARN}")
    if stats["distinct_land_classes"] < MIN_DISTINCT_CLASSES:
        raise DecodeError(f"{name}: only {stats['distinct_land_classes']} land classes present")
    for label, lat, lon, allowed in SPOT_CHECKS:
        row = int((90.0 - lat) / PIXEL_DEG)
        col = int((lon + 180.0) / PIXEL_DEG)
        v = raster[row * WIDTH + col]
        if v not in allowed:
            raise DecodeError(f"{name}: spot check {label} (lat {lat}, lon {lon}) = {v}, expected {sorted(allowed)}")
    return warnings


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def load_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    if len(rows) != 18:
        raise SystemExit(f"sources.tsv: expected 18 rows, got {len(rows)}")
    return rows


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_path(data_dir: Path, row: dict) -> Path:
    return data_dir / "downloads" / DATASET_ID / "maps" / row["relative_path"]


def load_pinned_source(data_dir: Path, row: dict) -> bytes:
    path = source_path(data_dir, row)
    if not path.is_file():
        raise SystemExit(f"missing local source {path}; run download.sh first")
    data = path.read_bytes()
    if len(data) != int(row["size_bytes"]) or hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise SystemExit(f"{path}: size/sha256 does not match sources.tsv pin")
    return data


def manifest_series(recipe_dir: Path) -> dict:
    doc = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    for s in doc.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise SystemExit("manifest: series not found")


def legend_check(data_dir: Path) -> None:
    text = (data_dir / "downloads" / DATASET_ID / "legend.txt").read_text(encoding="utf-8")
    codes = []
    for line in text.splitlines():
        parts = line.split(":", 1)
        if len(parts) == 2 and parts[0].strip().isdigit():
            codes.append(int(parts[0]))
    if codes != list(range(1, MAX_CLASS + 1)):
        raise SystemExit(f"legend.txt: class codes {codes} != 1..{MAX_CLASS}")


def summarize(results: list[tuple[str, bytes, dict]]) -> dict:
    union = [0] * (MAX_CLASS + 1)
    for _, _, st in results:
        for v, c in enumerate(st["histogram"]):
            union[v] += c
    absent = [v for v in range(1, MAX_CLASS + 1) if union[v] == 0]
    if absent:
        raise DecodeError(f"classes absent from every map: {absent}")
    masks = {}
    for name, raster, _ in results:
        masks[name] = hashlib.sha256(bytes(1 if b else 0 for b in raster[::7])).hexdigest()
    digests = [hashlib.sha256(r).hexdigest() for _, r, _ in results]
    if len(set(digests)) != len(digests):
        raise DecodeError("duplicate rasters among maps")
    # Pairwise cell agreement with the 1991-2020 reference (documentation of near-duplication).
    ref = dict((n, r) for n, r, _ in results).get("1991_2020")
    agreement = {}
    if ref is not None:
        step = 13
        refs = ref[::step]
        land = [i for i, v in enumerate(refs) if v]
        for name, raster, _ in results:
            sub = raster[::step]
            same = sum(1 for i in land if sub[i] == refs[i])
            agreement[name] = round(same / len(land), 4)
    return {
        "union_histogram": union,
        "distinct_land_masks_sampled": len(set(masks.values())),
        "land_cell_agreement_with_1991_2020_sampled": agreement,
    }


def build(data_dir: Path, recipe_dir: Path) -> None:
    rows = load_sources(recipe_dir)
    legend_check(data_dir)
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    results = []
    index_rows = []
    warnings = []
    for row in rows:
        data = load_pinned_source(data_dir, row)
        raster = bytes(decode_raster(data))
        st = raster_stats(raster)
        warnings += check_raster(row["sample_name"], raster, st)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['sample_name']}.bin"
        tmp = data_dir / (rel + ".tmp")
        tmp.write_bytes(raster)
        os.replace(tmp, data_dir / rel)
        results.append((row["sample_name"], raster, st))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": row["sample_name"],
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raster),
            "value_count": len(raster),
            "shape": [HEIGHT, WIDTH],
            "axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
            "period": row["period"],
            "scenario": row["scenario"],
            "climate_input": row["climate_input"],
            "source_relative_path": row["relative_path"],
            "source_sha256": row["sha256"],
            "sample_sha256": hashlib.sha256(raster).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "distinct_land_classes": st["distinct_land_classes"],
        })
        print(f"built {row['sample_name']}: zero_fraction={st['zero_fraction']:.4f} "
              f"land_classes={st['distinct_land_classes']} mode_share={st['mode_share']:.4f}", flush=True)
    summary = summarize(results)
    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    stats = {
        "samples": len(index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "per_map": {n: {"zero_fraction": round(st["zero_fraction"], 6),
                        "distinct_land_classes": st["distinct_land_classes"],
                        "histogram": st["histogram"]} for n, _, st in results},
        "warnings": warnings,
        **summary,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"summary: {stats['samples']} samples, {stats['total_bytes']} bytes, "
          f"sampled land masks distinct={summary['distinct_land_masks_sampled']}")
    print("agreement with 1991_2020 (land cells, sampled):",
          json.dumps(summary["land_cell_agreement_with_1991_2020_sampled"]))
    for w in warnings:
        print("WARNING:", w)
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != stats["samples"] or series.get("total_size_bytes") != stats["total_bytes"]:
        raise SystemExit(f"manifest totals ({series.get('sample_count')}, {series.get('total_size_bytes')}) "
                         f"!= realized ({stats['samples']}, {stats['total_bytes']})")


def verify(data_dir: Path, recipe_dir: Path) -> None:
    rows = load_sources(recipe_dir)
    legend_check(data_dir)
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, expected {len(rows)}")
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_files = sorted(f"{r['sample_name']}.bin" for r in rows)
    if on_disk != expected_files:
        raise SystemExit(f"sample directory contents {on_disk} != expected {expected_files}")
    results = []
    total = 0
    for row, rec in zip(rows, index):
        name = row["sample_name"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        want_fields = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": WIDTH * HEIGHT, "value_count": WIDTH * HEIGHT,
            "source_sha256": row["sha256"], "period": row["period"], "scenario": row["scenario"],
        }
        for key, val in want_fields.items():
            if rec.get(key) != val:
                raise SystemExit(f"index row {name}: {key}={rec.get(key)!r}, expected {val!r}")
        sample = (data_dir / rel).read_bytes()
        if len(sample) != WIDTH * HEIGHT:
            raise SystemExit(f"{rel}: size {len(sample)}")
        if hashlib.sha256(sample).hexdigest() != rec.get("sample_sha256"):
            raise SystemExit(f"{rel}: sha256 differs from index")
        data = load_pinned_source(data_dir, row)
        fresh = decode_raster(data)
        if bytes(fresh) != sample:
            raise SystemExit(f"{rel}: re-decoded raster differs from emitted sample")
        # Independent bit-serial reference decoder over all 120 tiles.
        ref = decode_raster(data, lzw_decode_ref)
        if bytes(ref) != sample:
            for t in range(N_TILES):
                ty, tx = divmod(t, TILES_ACROSS)
                for r in range(min(TILE, HEIGHT - ty * TILE)):
                    a = (ty * TILE + r) * WIDTH + tx * TILE
                    b = a + min(TILE, WIDTH - tx * TILE)
                    if ref[a:b] != sample[a:b]:
                        raise SystemExit(f"{rel}: reference decoder disagrees in tile {t}")
            raise SystemExit(f"{rel}: reference decoder disagrees")
        tiles = range(N_TILES)
        st = raster_stats(sample)
        check_raster(name, sample, st)
        if st["min"] != rec.get("min") or st["max"] != rec.get("max"):
            raise SystemExit(f"{rel}: min/max differ from index")
        if abs(st["zero_fraction"] - rec.get("zero_fraction", -1)) > 1e-6:
            raise SystemExit(f"{rel}: zero_fraction differs from index")
        if st["mode_share"] >= 0.999 or st["max"] == st["min"]:
            raise SystemExit(f"{rel}: degenerate raster")
        total += len(sample)
        results.append((name, sample, st))
        print(f"verified {name}: zero_fraction={st['zero_fraction']:.4f} classes={st['distinct_land_classes']} "
              f"ref_tiles={len(tiles)}", flush=True)
    summary = summarize(results)
    series = manifest_series(recipe_dir)
    if series.get("sample_count") != len(results) or series.get("total_size_bytes") != total:
        raise SystemExit("manifest totals do not match realized output")
    print(f"verify ok: {len(results)} samples, {total} bytes, union of classes 1..30 present, "
          f"no duplicate rasters, sampled land masks distinct={summary['distinct_land_masks_sampled']}")


def check_file(path: Path) -> None:
    data = path.read_bytes()
    raster = decode_raster(data)
    st = raster_stats(raster)
    check_raster(path.name, raster, st)
    print(f"ok {path}: zero_fraction={st['zero_fraction']:.4f} land_classes={st['distinct_land_classes']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check")
    c.add_argument("path", type=Path)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "check":
            check_file(args.path)
        elif args.cmd == "build":
            build(args.data_dir, args.recipe_dir)
        else:
            verify(args.data_dir, args.recipe_dir)
    except DecodeError as exc:
        raise SystemExit(f"{args.cmd} failed: {exc}")


if __name__ == "__main__":
    main()
