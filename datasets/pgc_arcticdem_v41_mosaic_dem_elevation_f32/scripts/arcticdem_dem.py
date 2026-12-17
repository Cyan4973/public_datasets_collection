#!/usr/bin/env python3
"""ArcticDEM v4.1 32 m mosaic *_dem.tif COGs -> raw little-endian float32 rasters.

Pure standard library. The BigTIFF / TIFF-LZW reader is copied from the
accepted recipe datasets/pgc_arcticdem_v41_mosaic_dem_count_u8 (itself adapted
from the ctrees_ca2020 COG decoder); this file adds the TIFF floating-point
predictor (Predictor = 3, Adobe Photoshop TIFF Technical Note 3, libtiff
fpAcc) and the float32 checks.

Each pinned source is a GDAL Cloud-Optimized GeoTIFF written by PGC:
little-endian BigTIFF (magic 43), IFD 0 = full-resolution band, 3131 x 3131,
float32 (BitsPerSample 32, SampleFormat 3), Compression 5 (LZW), Predictor 3,
512 x 512 tiles, TileOffsets LONG8, GDAL_NODATA "-9999", GDAL block leader
(uint32 size) and trailer (last 4 bytes repeated); IFD 1.. are
reduced-resolution overviews (NewSubfileType 1) that are never decoded.

Predictor 3 (per tile row of W = 512 samples, 4*W bytes after LZW):
  1. undo byte-wise horizontal differencing over the whole 4*W-byte row
     (b[i] = (b[i] + b[i-1]) mod 256);
  2. the row now holds 4 byte planes of W bytes each; plane k is byte k of the
     big-endian float32 (plane 0 = sign/exponent MSB). Sample x is
     big-endian bytes (p0[x], p1[x], p2[x], p3[x]).
The output is written as little-endian float32 (p3[x], p2[x], p1[x], p0[x]).

Subcommands:
  selftest              synthetic LZW / predictor-3 / BigTIFF round trips
  check-file PATH       S3 ETag + layout check of one downloaded file (download.sh)
  select LISTING DENSDIR  apply the pinned selection rule (discover.sh)
  build                 decode every pinned tile into samples + index
  verify                re-derive every sample and check the index/manifest
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import itertools
import json
import math
import multiprocessing
import os
import random
import struct
import sys
import time
from pathlib import Path

DATASET_ID = "pgc_arcticdem_v41_mosaic_dem_elevation_f32"
SERIES_ID = "arcticdem_32m_dem_elevation_f32"
NODATA = -9999.0
NODATA_TEXT = "-9999"
NODATA_BITS = struct.unpack("<I", struct.pack("<f", NODATA))[0]
LATTICE = 128.0          # every valid value v satisfies v * 128 integral
LATTICE_LOG2 = 7
TILE = 512
SIDE = 3131
S3_PART_SIZE = 8 * 1024 * 1024   # multipart upload part size (verified with ?partNumber=1)
# selection rule (documented in manifest/README; applied by `select`)
STRIDE = 64
STRIDE_OFFSET = 32
MIN_DENSITY = 0.95
# semantic checks on the decoded raster
MAX_NODATA_FRACTION = 0.08
DENSITY_TOLERANCE = 0.03
MAX_DOMINANT_FRACTION = 0.50
MIN_DISTINCT = 5000
MIN_VALID_SPAN_M = 20.0
PLAUSIBLE_MIN_M = -1000.0
PLAUSIBLE_MAX_M = 10000.0
XCHECK_TILES_PER_IMAGE = 8

if sys.byteorder != "little" or array.array("I").itemsize != 4 or array.array("f").itemsize != 4:
    raise SystemExit("this script needs a little-endian host with 4-byte array('I') and array('f')")


class CogError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF-LZW (Compression=5): MSB-first codes, 256 = Clear, 257 = EOI, first free
# code 258, 9..12-bit codes, "early change" (the decoder widens the code when
# its table size reaches 2**width - 1).  (copied from the count_u8 recipe)
# --------------------------------------------------------------------------
_BASE_TABLE = [bytes([i]) for i in range(256)] + [b"", b""]


def lzw_decode(data: bytes, expected_len: int) -> bytes:
    """Fast table-of-strings decoder. Requires EOI and the exact output size."""
    table = list(_BASE_TABLE)
    append = table.append
    out = bytearray()
    n = len(data)
    pos = 0
    acc = 0
    nbits = 0
    width = 9
    mask = 511
    limit = 511
    size = 258
    prev = None
    saw_eoi = False
    while True:
        if nbits < width:
            if pos + 1 < n:
                acc = ((acc << 16) | (data[pos] << 8) | data[pos + 1]) & 0xFFFFFFFF
                pos += 2
                nbits += 16
            elif pos < n:
                acc = ((acc << 8) | data[pos]) & 0xFFFFFF
                pos += 1
                nbits += 8
            if nbits < width:
                break
        nbits -= width
        code = (acc >> nbits) & mask
        if code == 256:
            table = list(_BASE_TABLE)
            append = table.append
            size = 258
            width = 9
            mask = 511
            limit = 511
            prev = None
            continue
        if code == 257:
            saw_eoi = True
            break
        if prev is None:
            if code >= 256:
                raise CogError(f"LZW: first code after clear is {code}")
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
            raise CogError(f"LZW: invalid code {code} with table size {size}")
        out += entry
        prev = entry
        if size >= limit and width < 12:
            width += 1
            mask = (1 << width) - 1
            limit = mask
    if not saw_eoi:
        raise CogError("LZW: stream ended without EOI code")
    if len(out) != expected_len:
        raise CogError(f"LZW: decoded {len(out)} bytes, expected {expected_len}")
    if n - pos > 2:
        raise CogError(f"LZW: {n - pos} unused bytes after EOI")
    return bytes(out)


def lzw_decode_ref(data: bytes, expected_len: int) -> bytes:
    """Independent reference decoder: bit-serial reader, prefix/suffix table."""
    prefix = [-1] * 4096
    suffix = [0] * 4096
    first = [0] * 4096
    for i in range(256):
        suffix[i] = i
        first[i] = i
    out = bytearray()
    total_bits = len(data) * 8
    bitpos = 0
    next_code = 258
    width = 9
    old = -1
    saw_eoi = False

    def expand(code: int) -> bytes:
        chars = []
        while code != -1:
            chars.append(suffix[code])
            code = prefix[code]
        chars.reverse()
        return bytes(chars)

    while bitpos + width <= total_bits:
        code = 0
        for _ in range(width):
            byte = data[bitpos >> 3]
            bit = (byte >> (7 - (bitpos & 7))) & 1
            code = (code << 1) | bit
            bitpos += 1
        if code == 256:
            next_code = 258
            width = 9
            old = -1
            continue
        if code == 257:
            saw_eoi = True
            break
        if old == -1:
            if code > 255:
                raise CogError("LZW-ref: bad first code")
            out += expand(code)
            old = code
        else:
            if code < next_code:
                s = expand(code)
                fc = s[0]
            elif code == next_code:
                s = None
                fc = first[old]
            else:
                raise CogError("LZW-ref: code beyond table")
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
        raise CogError("LZW-ref: no EOI")
    if len(out) != expected_len:
        raise CogError(f"LZW-ref: decoded {len(out)} bytes, expected {expected_len}")
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF-LZW encoder (early change), used only by the self-test."""
    out = bytearray()
    acc = 0
    nbits = 0

    def emit(code: int, width: int) -> None:
        nonlocal acc, nbits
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
        emitted = 0
        for byte in data[1:]:
            wc = w + bytes([byte])
            if wc in table:
                w = wc
                continue
            emit(table[w], width)
            emitted += 1
            table[wc] = next_code
            next_code += 1
            if next_code >= (1 << width) and width < 12:
                width += 1
            w = bytes([byte])
            if next_code >= 4094 or (clear_every and emitted % clear_every == 0):
                emit(256, width)
                table, next_code, width = reset()
        emit(table[w], width)
        next_code += 1
        if next_code >= (1 << width) and width < 12:
            width += 1
    emit(257, width)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------
# TIFF floating-point predictor (Predictor = 3)
# --------------------------------------------------------------------------
_AND255 = (255).__and__


def fp_predictor_undo(tile: bytes, width: int, rows: int) -> bytearray:
    """Fast path: LZW output of one tile -> little-endian float32 bytes."""
    rb = 4 * width
    if len(tile) != rb * rows:
        raise CogError(f"predictor-3: tile has {len(tile)} bytes, expected {rb * rows}")
    out = bytearray(rb * rows)
    seg = bytearray(rb)
    w2, w3 = 2 * width, 3 * width
    for r in range(rows):
        o = r * rb
        acc = bytes(map(_AND255, itertools.accumulate(tile[o:o + rb])))
        seg[0::4] = acc[w3:rb]       # LE byte 0 = BE byte 3 (plane 3)
        seg[1::4] = acc[w2:w3]
        seg[2::4] = acc[width:w2]
        seg[3::4] = acc[0:width]     # LE byte 3 = BE byte 0 (plane 0, sign/exponent)
        out[o:o + rb] = seg
    return out


def fp_predictor_undo_ref(tile: bytes, width: int, rows: int) -> list[bytes]:
    """Independent reference: explicit modular loop, struct big-endian unpack.
    Returns one bytes object per row holding little-endian float32 samples."""
    rb = 4 * width
    res = []
    for r in range(rows):
        b = list(tile[r * rb:(r + 1) * rb])
        for i in range(1, rb):
            b[i] = (b[i] + b[i - 1]) % 256
        vals = []
        for x in range(width):
            be = bytes((b[x], b[width + x], b[2 * width + x], b[3 * width + x]))
            vals.append(struct.unpack(">I", be)[0])
        res.append(struct.pack("<%dI" % width, *vals))
    return res


def fp_predictor_encode(le_f32: bytes, width: int, rows: int) -> bytes:
    """Self-test encoder (libtiff fpDiff): LE float32 rows -> predictor-3 bytes."""
    rb = 4 * width
    out = bytearray()
    for r in range(rows):
        row = le_f32[r * rb:(r + 1) * rb]
        planes = bytearray()
        for k in range(4):            # plane k = big-endian byte k = LE byte 3-k
            planes += row[3 - k::4]
        diff = bytearray(rb)
        prev = 0
        for i in range(rb):
            diff[i] = (planes[i] - prev) & 255
            prev = planes[i]
        out += diff
    return bytes(out)


# --------------------------------------------------------------------------
# BigTIFF parsing (copied from the count_u8 recipe)
# --------------------------------------------------------------------------
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
              16: 8, 17: 8, 18: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d",
             16: "Q", 17: "q", 18: "Q"}


def parse_bigtiff(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    if len(data) < 16 or data[:4] != b"II+\x00":
        raise CogError(f"not a little-endian BigTIFF (magic {data[:4]!r})")
    bytesize, zero = struct.unpack_from("<HH", data, 4)
    if bytesize != 8 or zero != 0:
        raise CogError("bad BigTIFF offset size")
    off = struct.unpack_from("<Q", data, 8)[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or len(ifds) >= max_ifds:
            raise CogError("IFD chain loop or too many IFDs")
        seen.add(off)
        if off + 8 > len(data):
            raise CogError(f"IFD offset {off} beyond available data")
        count = struct.unpack_from("<Q", data, off)[0]
        end = off + 8 + 20 * count + 8
        if count == 0 or count > 100 or end > len(data):
            raise CogError(f"bad IFD entry count {count} at {off}")
        tags: dict[int, object] = {}
        for i in range(count):
            tag, typ, cnt = struct.unpack_from("<HHQ", data, off + 8 + 20 * i)
            valfield = data[off + 8 + 20 * i + 12: off + 8 + 20 * i + 20]
            if typ not in _TYPE_SIZE:
                raise CogError(f"tag {tag}: unknown type {typ}")
            nbytes = _TYPE_SIZE[typ] * cnt
            if nbytes <= 8:
                raw = valfield[:nbytes]
            else:
                p = struct.unpack("<Q", valfield)[0]
                if p + nbytes > len(data):
                    raise CogError(f"tag {tag}: value beyond available data")
                raw = data[p:p + nbytes]
            if typ == 2:
                tags[tag] = raw.split(b"\x00", 1)[0].decode("latin-1")
            elif typ in _TYPE_FMT:
                tags[tag] = list(struct.unpack("<%d%s" % (cnt, _TYPE_FMT[typ]), raw))
            else:
                tags[tag] = raw
        ifds.append(tags)
        off = struct.unpack_from("<Q", data, end - 8)[0]
    return ifds


def _one(tags: dict, tag: int, default=None) -> int:
    v = tags.get(tag)
    if v is None:
        if default is None:
            raise CogError(f"missing tag {tag}")
        return default
    if not isinstance(v, list) or len(v) != 1:
        raise CogError(f"tag {tag}: expected one value, got {v!r}")
    return int(v[0])


def check_layout(data: bytes, side: int | None = SIDE, tile: int | None = TILE) -> dict:
    """Validate the pinned COG layout and return IFD 0 tile geometry."""
    ifds = parse_bigtiff(data)
    t = ifds[0]
    w, h = _one(t, 256), _one(t, 257)
    want = {258: 32, 259: 5, 262: 1, 277: 1, 284: 1}
    for tag, val in want.items():
        got = _one(t, tag)
        if got != val:
            raise CogError(f"IFD0 tag {tag} = {got}, expected {val}")
    if _one(t, 317, 1) != 3:
        raise CogError(f"Predictor is {_one(t, 317, 1)}, expected 3 (floating point)")
    if _one(t, 339, 1) != 3:
        raise CogError(f"SampleFormat is {_one(t, 339, 1)}, expected 3 (IEEE float)")
    if _one(t, 254, 0) != 0:
        raise CogError("IFD0 is not the full-resolution image")
    tw, th = _one(t, 322), _one(t, 323)
    if tw != th or (tile is not None and tw != tile):
        raise CogError(f"tile size {tw}x{th}, expected {tile}x{tile}")
    if side is not None and (w, h) != (side, side):
        raise CogError(f"size {w}x{h} differs from pinned {side}x{side}")
    nodata = t.get(42113)
    if not isinstance(nodata, str) or nodata.strip() != NODATA_TEXT:
        raise CogError(f"GDAL_NODATA is {nodata!r}, expected '{NODATA_TEXT}'")
    across = (w + tw - 1) // tw
    down = (h + th - 1) // th
    offsets, counts = t.get(324), t.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list):
        raise CogError("missing TileOffsets / TileByteCounts")
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError(f"{len(offsets)} tiles, expected {across * down}")
    for k, sub in enumerate(ifds[1:], start=1):
        if _one(sub, 254, 0) & 1 != 1:
            raise CogError(f"IFD {k} is not a reduced-resolution overview")
    return {"width": w, "height": h, "tile": tw, "across": across, "down": down,
            "offsets": offsets, "counts": counts, "n_ifds": len(ifds)}


def tile_payload(data: bytes, info: dict, idx: int) -> bytes:
    off, cnt = info["offsets"][idx], info["counts"][idx]
    if cnt == 0:
        return b""
    if off < 4 or off + cnt + 4 > len(data):
        raise CogError(f"tile {idx}: offset/count out of range")
    # GDAL COG: BLOCK_LEADER=SIZE_AS_UINT4, BLOCK_TRAILER=LAST_4_BYTES_REPEATED
    if struct.unpack_from("<I", data, off - 4)[0] != cnt:
        raise CogError(f"tile {idx}: block leader size mismatch")
    if cnt >= 4 and data[off + cnt:off + cnt + 4] != data[off + cnt - 4:off + cnt]:
        raise CogError(f"tile {idx}: block trailer mismatch")
    return data[off:off + cnt]


def decode_tile(data: bytes, info: dict, idx: int) -> bytearray:
    t = info["tile"]
    payload = tile_payload(data, info, idx)
    if not payload:
        raise CogError(f"tile {idx}: sparse (empty) tile not expected")
    return fp_predictor_undo(lzw_decode(payload, 4 * t * t), t, t)


def decode_image(data: bytes, info: dict) -> bytearray:
    """Decode every tile of IFD 0 (row-major) and crop edge padding."""
    w, h, t, across, down = info["width"], info["height"], info["tile"], info["across"], info["down"]
    out = bytearray(4 * w * h)
    for ty in range(down):
        rows = min(t, h - ty * t)
        for tx in range(across):
            idx = ty * across + tx
            tile = decode_tile(data, info, idx)
            cols = min(t, w - tx * t)
            x0 = tx * t
            nb = 4 * cols
            for r in range(rows):
                dst = 4 * ((ty * t + r) * w + x0)
                src = 4 * r * t
                out[dst:dst + nb] = tile[src:src + nb]
    return out


def decode_tile_rows_ref(data: bytes, info: dict, idx: int) -> list[bytes]:
    t = info["tile"]
    return fp_predictor_undo_ref(lzw_decode_ref(tile_payload(data, info, idx), 4 * t * t), t, t)


# --------------------------------------------------------------------------
# Statistics, lattice and semantic checks
# --------------------------------------------------------------------------
def raster_stats(raster: bytes) -> dict:
    """Float-domain statistics (build path). Lattice: (v * 128).is_integer()."""
    a = array.array("f")
    a.frombytes(raster)
    n = len(a)
    nodata = a.count(NODATA)
    mn = math.inf
    mx = -math.inf
    off_lattice = 0
    nonfinite = 0
    integral = 0
    total = 0.0
    for v in a:
        if v == NODATA:
            continue
        if v != v or v in (math.inf, -math.inf):
            nonfinite += 1
            continue
        if v < mn:
            mn = v
        if v > mx:
            mx = v
        total += v
        s = v * LATTICE
        if not s.is_integer():
            off_lattice += 1
        elif v.is_integer():
            integral += 1
    bits = array.array("I")
    bits.frombytes(raster)
    hist = collections.Counter(bits)
    top_bits, top_c = hist.most_common(1)[0]
    valid = n - nodata - nonfinite
    return {
        "value_count": n,
        "nodata_count": nodata,
        "nodata_fraction": nodata / n,
        "nonfinite_count": nonfinite,
        "off_lattice_count": off_lattice,
        "integral_valid_count": integral,
        "valid_count": valid,
        "valid_min": mn if valid else None,
        "valid_max": mx if valid else None,
        "min": NODATA if nodata else (mn if valid else None),
        "max": mx if valid else (NODATA if nodata else None),
        "valid_mean": (total / valid) if valid else None,
        "distinct": len(hist),
        "dominant_value": struct.unpack("<f", struct.pack("<I", top_bits))[0],
        "dominant_fraction": top_c / n,
    }


def lattice_violations_bits(bits: array.array) -> tuple[int, int, int]:
    """Independent integer-domain lattice check (verify path).

    For float32 bits b (not nodata): zero -> on lattice; exponent field 0
    (subnormal) or 255 (inf/nan) -> violation/nonfinite; else with
    m = mantissa | 2**23 and e = exponent - 127, v * 128 = m * 2**(e - 16),
    integral iff e >= 16 or m % 2**(16 - e) == 0.
    Returns (violations, nonfinite, nodata)."""
    viol = 0
    nonfinite = 0
    nodata = 0
    cache: dict[int, int] = {}
    for b in bits:
        if b == NODATA_BITS:
            nodata += 1
            continue
        r = cache.get(b)
        if r is None:
            ef = (b >> 23) & 0xFF
            if ef == 0xFF:
                r = 2
            elif (b & 0x7FFFFFFF) == 0:
                r = 0
            elif ef == 0:
                r = 1
            else:
                e = ef - 127
                m = (b & 0x7FFFFF) | 0x800000
                k = 23 - LATTICE_LOG2 - e     # = 16 - e
                r = 0 if k <= 0 or m % (1 << k) == 0 else 1
            cache[b] = r
        if r == 1:
            viol += 1
        elif r == 2:
            nonfinite += 1
    return viol, nonfinite, nodata


def check_semantics(st: dict, name: str, density: float | None = None) -> None:
    problems = []
    if st["nonfinite_count"]:
        problems.append(f"{st['nonfinite_count']} NaN/inf values (nodata is -9999)")
    if st["off_lattice_count"]:
        problems.append(f"{st['off_lattice_count']} valid values are off the 1/128 m lattice")
    if st["nodata_fraction"] > MAX_NODATA_FRACTION:
        problems.append(f"nodata fraction {st['nodata_fraction']:.4f} > {MAX_NODATA_FRACTION}")
    # PGC density.txt is the strip-DEM coverage fraction; the 32 m DEM layer can
    # be more complete than that (void-filled pixels), never markedly less.
    if density is not None and (1.0 - st["nodata_fraction"]) < density - DENSITY_TOLERANCE:
        problems.append(f"valid fraction {1.0 - st['nodata_fraction']:.4f} is below "
                        f"pinned PGC density {density:.4f} - {DENSITY_TOLERANCE}")
    if st["dominant_fraction"] >= MAX_DOMINANT_FRACTION:
        problems.append(f"value {st['dominant_value']} fills {st['dominant_fraction']:.3f} of the tile")
    if st["distinct"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct']} distinct values")
    if st["valid_min"] is None:
        problems.append("no valid values")
    else:
        if st["valid_max"] - st["valid_min"] < MIN_VALID_SPAN_M:
            problems.append(f"valid span {st['valid_max'] - st['valid_min']:.3f} m < {MIN_VALID_SPAN_M}")
        if st["valid_min"] < PLAUSIBLE_MIN_M or st["valid_max"] > PLAUSIBLE_MAX_M:
            problems.append(f"implausible elevations {st['valid_min']}..{st['valid_max']} m")
    if problems:
        raise CogError(f"{name}: " + "; ".join(problems))


# --------------------------------------------------------------------------
# Paths, sources, manifest, checksums
# --------------------------------------------------------------------------
SOURCE_COLUMNS = ["tile_id", "sorted_index", "key", "size_bytes", "etag", "last_modified",
                  "density", "url"]


def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    if head != SOURCE_COLUMNS:
        raise CogError(f"sources.tsv header {head} != {SOURCE_COLUMNS}")
    rows = []
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(head, line.split("\t")))
            row["size_bytes"] = int(row["size_bytes"])
            row["sorted_index"] = int(row["sorted_index"])
            row["density"] = float(row["density"])
            row["filename"] = row["key"].rsplit("/", 1)[-1]
            rows.append(row)
    names = [r["tile_id"] for r in rows]
    if len(set(names)) != len(names):
        raise CogError("duplicate tile_id in sources.tsv")
    return rows


def s3_etag(data: bytes, part_size: int = S3_PART_SIZE) -> str:
    """S3 ETag: plain md5 for single-part uploads, md5(concat(part md5s))-N otherwise."""
    if len(data) <= part_size:
        return hashlib.md5(data).hexdigest()
    digests = b"".join(hashlib.md5(data[i:i + part_size]).digest()
                       for i in range(0, len(data), part_size))
    nparts = (len(data) + part_size - 1) // part_size
    return f"{hashlib.md5(digests).hexdigest()}-{nparts}"


def manifest_series(recipe_dir: Path) -> dict:
    import tomllib
    man = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise CogError("series missing from manifest")


def load_plan(download_dir: Path) -> dict:
    plan = download_dir / "download_plan.tsv"
    if not plan.is_file():
        raise CogError(f"{plan} missing: run download.sh first")
    lines = plan.read_text().splitlines()
    head = lines[0].split("\t")
    return {r["tile_id"]: r for r in (dict(zip(head, l.split("\t"))) for l in lines[1:] if l)}


def load_source(row: dict, download_dir: Path, plan: dict) -> bytes:
    path = download_dir / "tiles" / row["filename"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise CogError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    want = plan.get(row["tile_id"], {}).get("sha256")
    if hashlib.sha256(data).hexdigest() != want:
        raise CogError(f"{row['filename']}: sha256 differs from download_plan.tsv")
    if s3_etag(data) != row["etag"]:
        raise CogError(f"{row['filename']}: S3 ETag differs from pinned {row['etag']}")
    return data


# --------------------------------------------------------------------------
# Workers
# --------------------------------------------------------------------------
def _build_one(args: tuple) -> dict:
    row, download_dir, out_dir = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data)
    raster = decode_image(data, info)
    del data
    st = raster_stats(raster)
    check_semantics(st, row["filename"], row["density"])
    dst = Path(out_dir) / f"{row['tile_id']}.bin"
    tmp = dst.with_suffix(".bin.tmp")
    with open(tmp, "wb") as f:
        f.write(raster)
    os.replace(tmp, dst)
    return {"row": row, "stats": st, "sha256": hashlib.sha256(raster).hexdigest(),
            "tiles": len(info["offsets"]), "seconds": round(time.time() - t0, 1)}


def _verify_one(args: tuple) -> dict:
    row, download_dir, sample_path = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data)
    sample = Path(sample_path).read_bytes()
    w, h, t = info["width"], info["height"], info["tile"]
    if len(sample) != 4 * w * h:
        raise CogError(f"{sample_path}: {len(sample)} bytes, expected {4 * w * h}")
    if decode_image(data, info) != sample:
        raise CogError(f"{sample_path}: re-derived raster differs from sample")
    # independent cross-check of a fixed pseudo-random set of tiles (always the
    # four corners, i.e. the cropped edge tiles) with the bit-serial reference
    # LZW decoder and the explicit-loop reference predictor-3 undo
    n = info["across"] * info["down"]
    rnd = random.Random(row["tile_id"])
    picks = {0, info["across"] - 1, n - info["across"], n - 1}
    while len(picks) < min(n, XCHECK_TILES_PER_IMAGE):
        picks.add(rnd.randrange(n))
    for idx in sorted(picks):
        ty, tx = divmod(idx, info["across"])
        ref_rows = decode_tile_rows_ref(data, info, idx)
        rows = min(t, h - ty * t)
        cols = min(t, w - tx * t)
        for r in range(rows):
            src = 4 * ((ty * t + r) * w + tx * t)
            if sample[src:src + 4 * cols] != ref_rows[r][:4 * cols]:
                raise CogError(f"{sample_path}: reference decoder mismatch in tile {idx} row {r}")
    del data
    # independent integer-domain lattice / nodata / NaN check
    bits = array.array("I")
    bits.frombytes(sample)
    viol, nonfinite, nodata = lattice_violations_bits(bits)
    if viol or nonfinite:
        raise CogError(f"{sample_path}: {viol} off-lattice and {nonfinite} non-finite values")
    st = raster_stats(sample)
    if (st["nodata_count"], st["off_lattice_count"], st["nonfinite_count"]) != (nodata, 0, 0):
        raise CogError(f"{sample_path}: float/bit statistics disagree")
    check_semantics(st, row["filename"], row["density"])
    return {"tile_id": row["tile_id"], "stats": st, "sha256": hashlib.sha256(sample).hexdigest(),
            "xcheck_tiles": len(picks), "seconds": round(time.time() - t0, 1)}


def _paths(args) -> tuple[Path, Path, Path, Path, Path]:
    data_root = Path(args.data_dir)
    return (data_root / "downloads" / DATASET_ID, data_root / "samples" / DATASET_ID / SERIES_ID,
            data_root / "index" / DATASET_ID, data_root / "filtered" / DATASET_ID, data_root)


def _workers(n: int) -> int:
    return max(1, min(n, os.cpu_count() or 1, int(os.environ.get("ARCTICDEM_WORKERS", "6"))))


def _f32(v):
    """Round-trip a Python float through float32 (stored dtype) for the index."""
    return None if v is None else struct.unpack("<f", struct.pack("<f", v))[0]


def cmd_build(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, filtered_dir, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    load_plan(download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    expected = {f"{r['tile_id']}.bin" for r in rows}
    for p in out_dir.iterdir():
        if p.name not in expected:
            print(f"removing stale output {p.name}")
            p.unlink()
    jobs = [(r, str(download_dir), str(out_dir)) for r in rows]
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_build_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    index_rows = []
    total = 0
    for res in results:
        row, st = res["row"], res["stats"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile_id']}.bin"
        nbytes = 4 * st["value_count"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "float_format": "ieee754", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": nbytes,
            "value_count": st["value_count"], "shape": [SIDE, SIDE],
            "tile_id": row["tile_id"], "source_key": row["key"], "source_url": row["url"],
            "source_etag": row["etag"], "pgc_density": row["density"],
            "min": _f32(st["min"]), "max": _f32(st["max"]),
            "valid_min": _f32(st["valid_min"]), "valid_max": _f32(st["valid_max"]),
            "nodata_value": NODATA, "nodata_count": st["nodata_count"],
            "nodata_fraction": round(st["nodata_fraction"], 6),
            "valid_mean_m": round(st["valid_mean"], 4),
            "distinct_values": st["distinct"], "lattice_m": 1.0 / LATTICE,
            "integral_valid_count": st["integral_valid_count"], "sha256": res["sha256"],
        })
        total += nbytes
        print(f"built {row['tile_id']}: tiles={res['tiles']} nodata={st['nodata_fraction']:.4f} "
              f"(density {row['density']:.4f}) valid={st['valid_min']}..{st['valid_max']} m "
              f"mean={st['valid_mean']:.2f} distinct={st['distinct']} "
              f"integral={st['integral_valid_count'] / max(1, st['valid_count']):.4f} "
              f"dominant={st['dominant_value']}@{st['dominant_fraction']:.4f} t={res['seconds']}s")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {r["row"]["tile_id"]: r["stats"] for r in results}, indent=2, sort_keys=True))
    print(f"samples={len(index_rows)} total_bytes={total} "
          f"manifest sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if len(index_rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError("realized output does not match manifest sample_count/total_size_bytes")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    return 0


def cmd_verify(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, _filtered, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    for key, want in (("numeric_kind", "float"), ("bit_width", 32), ("endianness", "little"),
                      ("role", "primary"), ("representation_class", "native_numeric")):
        if series.get(key) != want:
            raise CogError(f"manifest series {key} = {series.get(key)!r}, expected {want!r}")
    idx_rows = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l]
    if len(idx_rows) != len(rows):
        raise CogError(f"index has {len(idx_rows)} rows, expected {len(rows)}")
    by_tile = {r["tile_id"]: r for r in idx_rows}
    jobs = []
    for row in rows:
        ir = by_tile.get(row["tile_id"])
        if ir is None:
            raise CogError(f"index lacks {row['tile_id']}")
        want_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile_id']}.bin"
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_rel,
                  "numeric_kind": "float", "float_format": "ieee754", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "value_count": SIDE * SIDE,
                  "sample_size_bytes": 4 * SIDE * SIDE}
        for k, v in checks.items():
            if ir.get(k) != v:
                raise CogError(f"index {row['tile_id']}: {k}={ir.get(k)!r}, expected {v!r}")
        p = data_root / want_rel
        if not p.is_file() or p.stat().st_size != ir["sample_size_bytes"]:
            raise CogError(f"{p}: missing or wrong size")
        jobs.append((row, str(download_dir), str(p)))
    extra = {p.name for p in out_dir.iterdir()} - {Path(j[2]).name for j in jobs}
    if extra:
        raise CogError(f"unexpected files in sample dir: {sorted(extra)}")
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_verify_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    total = 0
    for res in results:
        ir, st = by_tile[res["tile_id"]], res["stats"]
        if ir["sha256"] != res["sha256"]:
            raise CogError(f"{res['tile_id']}: index sha256 mismatch")
        got = (ir["min"], ir["max"], ir["valid_min"], ir["valid_max"], ir["nodata_count"],
               ir["distinct_values"])
        want = (_f32(st["min"]), _f32(st["max"]), _f32(st["valid_min"]), _f32(st["valid_max"]),
                st["nodata_count"], st["distinct"])
        if got != want:
            raise CogError(f"{res['tile_id']}: index statistics mismatch {got} != {want}")
        total += 4 * st["value_count"]
        print(f"verified {res['tile_id']}: nodata={st['nodata_fraction']:.4f} distinct={st['distinct']} "
              f"valid={st['valid_min']}..{st['valid_max']} m lattice=ok "
              f"xcheck_tiles={res['xcheck_tiles']} t={res['seconds']}s")
    if len(results) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError(f"realized {len(results)} samples / {total} bytes != manifest "
                       f"{series['sample_count']} / {series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    print(f"verify ok samples={len(results)} total_bytes={total}")
    return 0


def cmd_check_file(args) -> int:
    path = Path(args.path)
    data = path.read_bytes()
    if args.etag and s3_etag(data) != args.etag:
        raise CogError(f"{path.name}: S3 ETag {s3_etag(data)} differs from pinned {args.etag}")
    info = check_layout(data)
    # spot-check the first, a central and the last tile: leader/trailer, full
    # LZW + predictor-3 decode, no NaN, lattice on valid values
    n = len(info["offsets"])
    for idx in (0, n // 2, n - 1):
        tile = decode_tile(data, info, idx)
        a = array.array("f")
        a.frombytes(tile)
        bad = sum(1 for v in a if v != NODATA and (v != v or not (v * LATTICE).is_integer()))
        if bad:
            raise CogError(f"{path.name}: tile {idx} has {bad} NaN/off-lattice values")
    print(json.dumps({"width": info["width"], "height": info["height"],
                      "tiles": n, "ifds": info["n_ifds"]}))
    return 0


def cmd_header(args) -> int:
    """Layout check on a header-only prefix (authoring probe; tile data absent)."""
    data = Path(args.path).read_bytes()
    ifds = parse_bigtiff(data)
    t = ifds[0]
    keys = {256: "width", 257: "height", 258: "bps", 259: "compression", 317: "predictor",
            339: "sampleformat", 322: "tilew", 323: "tileh", 284: "planar", 277: "spp"}
    out = {name: t.get(tag) for tag, name in keys.items()}
    out["nodata"] = t.get(42113)
    out["n_ifds"] = len(ifds)
    out["n_tiles"] = len(t.get(324, []))
    print(json.dumps(out))
    return 0


def cmd_select(args) -> int:
    """Apply the pinned selection rule to a bucket listing.

    LISTING: TSV key<TAB>size<TAB>etag<TAB>last_modified of every
    arcticdem/mosaics/v4.1/32m/*/*_32m_v4.1_dem.tif key.
    DENSDIR: directory holding <tile>_32m_v4.1_density.txt files (missing = skip).
    Rule: sort keys (byte order), take indices i with i % STRIDE == STRIDE_OFFSET,
    keep those whose PGC density (valid-pixel fraction) >= MIN_DENSITY.
    """
    rows = []
    for line in Path(args.listing).read_text().splitlines():
        if not line.strip():
            continue
        key, size, etag, lm = line.split("\t")
        if not key.endswith("_32m_v4.1_dem.tif") or not key.startswith("arcticdem/mosaics/v4.1/32m/"):
            raise CogError(f"unexpected key {key}")
        rows.append((key, int(size), etag, lm))
    rows.sort(key=lambda r: r[0].encode())
    print("\t".join(SOURCE_COLUMNS))
    kept = 0
    for i, (key, size, etag, lm) in enumerate(rows):
        if i % STRIDE != STRIDE_OFFSET:
            continue
        name = key.rsplit("/", 1)[-1]
        tile_id = name[:-len("_32m_v4.1_dem.tif")]
        dpath = Path(args.densdir) / f"{tile_id}_32m_v4.1_density.txt"
        if not dpath.is_file():
            print(f"skip {tile_id}: no density.txt", file=sys.stderr)
            continue
        density = float(dpath.read_text().strip())
        if density < MIN_DENSITY:
            print(f"skip {tile_id}: density {density:.4f} < {MIN_DENSITY}", file=sys.stderr)
            continue
        nparts = (size + S3_PART_SIZE - 1) // S3_PART_SIZE
        want_parts = "1" if nparts == 1 else str(nparts)
        got_parts = etag.split("-")[1] if "-" in etag else "1"
        if got_parts != want_parts:
            raise CogError(f"{key}: ETag part count {got_parts} inconsistent with 8 MiB parts")
        url = f"https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/{key}"
        print("\t".join([tile_id, str(i), key, str(size), etag, lm, f"{density:.6f}", url]))
        kept += 1
    print(f"listing={len(rows)} candidates={len(range(STRIDE_OFFSET, len(rows), STRIDE))} kept={kept}",
          file=sys.stderr)
    return 0


# --------------------------------------------------------------------------
# Self-test: synthetic LZW streams, predictor 3, synthetic BigTIFF COGs
# --------------------------------------------------------------------------
def synthetic_image(width: int, height: int, seed: int) -> bytes:
    """Smooth terrain on the 1/128 m lattice with a -9999 nodata disc."""
    rnd = random.Random(seed)
    vals = []
    for y in range(height):
        for x in range(width):
            z = 800.0 + 600.0 * math.sin(x / 47.0) * math.cos(y / 31.0) + 3.0 * rnd.random() - 40.0
            v = round(z * LATTICE) / LATTICE
            if (x - width // 3) ** 2 + (y - height // 4) ** 2 < (min(width, height) // 6) ** 2:
                v = NODATA
            vals.append(v)
    return struct.pack("<%df" % len(vals), *vals)


def synthetic_cog(width: int, height: int, seed: int, tile: int, img: bytes | None = None,
                  predictor: int = 3, sampleformat: int = 3,
                  nodata: bytes = b"-9999\x00") -> tuple[bytes, bytes]:
    """Tiny GDAL-like COG (BigTIFF, LZW + predictor 3, square tiles,
    leader/trailer, one overview IFD) built with an independent writer."""
    rnd = random.Random(seed)
    if img is None:
        img = synthetic_image(width, height, seed)
    across = (width + tile - 1) // tile
    down = (height + tile - 1) // tile
    pad = struct.pack("<f", NODATA)
    blobs = []
    for ty in range(down):
        for tx in range(across):
            tb = bytearray(pad * (tile * tile))  # padding = nodata, like GDAL
            for r in range(tile):
                y = ty * tile + r
                if y >= height:
                    break
                cols = min(tile, width - tx * tile)
                s = 4 * (y * width + tx * tile)
                tb[4 * r * tile:4 * (r * tile + cols)] = img[s:s + 4 * cols]
            enc = lzw_encode(fp_predictor_encode(bytes(tb), tile, tile),
                             clear_every=rnd.choice([None, 997]))
            blobs.append(enc)

    def ifd_bytes(entries, base):
        entries = sorted(entries)
        head = struct.pack("<Q", len(entries))
        body = b""
        extra = bytearray()
        extra_base = base + 8 + 20 * len(entries) + 8
        for tag, typ, vals in entries:
            raw = vals if isinstance(vals, bytes) else struct.pack(
                "<%d%s" % (len(vals), _TYPE_FMT[typ]), *vals)
            cnt = len(vals) if not isinstance(vals, bytes) else len(raw)
            if len(raw) <= 8:
                body += struct.pack("<HHQ", tag, typ, cnt) + raw.ljust(8, b"\x00")
            else:
                body += struct.pack("<HHQ", tag, typ, cnt) + struct.pack("<Q", extra_base + len(extra))
                extra += raw
                if len(extra) % 2:
                    extra += b"\x00"
        return head, body, bytes(extra)

    def build(offsets, counts, ov_off):
        e0 = [(256, 3, [width]), (257, 3, [height]), (258, 3, [32]), (259, 3, [5]),
              (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [predictor]), (322, 3, [tile]),
              (323, 3, [tile]), (324, 16, offsets), (325, 4, counts), (339, 3, [sampleformat]),
              (42113, 2, nodata)]
        h0, b0, x0 = ifd_bytes(e0, 16)
        ifd0_len = len(h0) + len(b0) + 8 + len(x0)
        ifd1_at = 16 + ifd0_len
        e1 = [(254, 4, [1]), (256, 3, [max(1, width // 2)]), (257, 3, [max(1, height // 2)]),
              (258, 3, [32]), (259, 3, [5]), (322, 3, [tile]), (323, 3, [tile]),
              (324, 16, [ov_off]), (325, 4, [len(blobs[0])])]
        h1, b1, x1 = ifd_bytes(e1, ifd1_at)
        out = b"II+\x00" + struct.pack("<HHQ", 8, 0, 16)
        out += h0 + b0 + struct.pack("<Q", ifd1_at) + x0
        out += h1 + b1 + struct.pack("<Q", 0) + x1
        return out

    n = len(blobs)
    hdr = build([0] * n, [0] * n, 0)
    pos = len(hdr)
    offsets, counts, data = [], [], bytearray()
    for b in blobs:
        data += struct.pack("<I", len(b))
        offsets.append(pos + len(data))
        counts.append(len(b))
        data += b + b[-4:]
    hdr2 = build(offsets, counts, offsets[0])
    if len(hdr2) != len(hdr):
        raise CogError("selftest: header size changed")
    return hdr2 + bytes(data), img


def _expect_error(fn, label: str) -> None:
    try:
        fn()
    except CogError:
        return
    raise SystemExit(f"selftest FAIL {label} accepted")


def cmd_selftest(_args) -> int:
    rnd = random.Random(1234)
    # 1. LZW round trips (fast and reference decoders) and a known vector
    cases = [b"", b"A", b"ABABABABABABAB", bytes(range(256)) * 3, b"\x00" * 70000,
             bytes(rnd.randrange(256) for _ in range(20000)),
             bytes(rnd.choice(b"\x00\x01\x02\x7f\x80") for _ in range(50000))]
    for i, c in enumerate(cases):
        for ce in (None, 300):
            enc = lzw_encode(c, clear_every=ce)
            if lzw_decode(enc, len(c)) != c or lzw_decode_ref(enc, len(c)) != c:
                raise SystemExit(f"selftest FAIL lzw case {i} clear={ce}")
    bits = "".join(format(c, "09b") for c in (256, 65, 66, 258, 260, 257))
    bits += "0" * (-len(bits) % 8)
    vec = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    if lzw_decode(vec, 7) != b"ABABABA" or lzw_decode_ref(vec, 7) != b"ABABABA":
        raise SystemExit("selftest FAIL known LZW vector")
    _expect_error(lambda: lzw_decode(lzw_encode(b"xyz")[:-1], 3), "truncated LZW stream")
    # 2. predictor 3: hand-checked vector. Row of 2 samples, 1.0f = 3F800000,
    #    -2.5f = C0200000 -> planes 3F C0 | 80 20 | 00 00 | 00 00 ->
    #    differences 3F 81 C0 A0 E0 00 00 00
    enc = bytes([0x3F, 0x81, 0xC0, 0xA0, 0xE0, 0x00, 0x00, 0x00])
    want = struct.pack("<2f", 1.0, -2.5)
    if fp_predictor_encode(want, 2, 1) != enc:
        raise SystemExit("selftest FAIL predictor-3 encoder vector")
    if bytes(fp_predictor_undo(enc, 2, 1)) != want or fp_predictor_undo_ref(enc, 2, 1)[0] != want:
        raise SystemExit("selftest FAIL predictor-3 decoder vector")
    #    random floats incl. specials, several rows
    vals = [rnd.choice([0.0, -0.0, NODATA, 1e-30, 3.4e38, -1.5, 8848.0078125])
            if rnd.random() < 0.2 else rnd.uniform(-500, 5000) for _ in range(64 * 5)]
    raw = struct.pack("<%df" % len(vals), *vals)
    penc = fp_predictor_encode(raw, 64, 5)
    ref = b"".join(fp_predictor_undo_ref(penc, 64, 5))
    if bytes(fp_predictor_undo(penc, 64, 5)) != raw or ref != raw:
        raise SystemExit("selftest FAIL predictor-3 random round trip")
    # 3. synthetic COGs: small tiles (fast) with edge tiles, plus one 512 tile COG
    for (w, h, seed, tile) in ((300, 230, 1, 128), (257, 129, 2, 128), (600, 520, 3, 512)):
        cog, img = synthetic_cog(w, h, seed, tile)
        info = check_layout(cog, None, None)
        if (info["width"], info["height"], info["tile"]) != (w, h, tile):
            raise SystemExit("selftest FAIL dims")
        if bytes(decode_image(cog, info)) != img:
            raise SystemExit(f"selftest FAIL synthetic COG {w}x{h}/{tile}")
        n = len(info["offsets"])
        for idx in sorted({0, info["across"] - 1, n - 1}):
            ty, tx = divmod(idx, info["across"])
            ref_rows = decode_tile_rows_ref(cog, info, idx)
            rows, cols = min(tile, h - ty * tile), min(tile, w - tx * tile)
            for r in range(rows):
                s = 4 * ((ty * tile + r) * w + tx * tile)
                if img[s:s + 4 * cols] != ref_rows[r][:4 * cols]:
                    raise SystemExit("selftest FAIL reference tile decode")
        st = raster_stats(img)
        bits_a = array.array("I")
        bits_a.frombytes(img)
        viol, nonfinite, nod = lattice_violations_bits(bits_a)
        if st["value_count"] != w * h or st["off_lattice_count"] or viol or nonfinite \
                or st["nodata_count"] != nod or nod == 0:
            raise SystemExit("selftest FAIL stats/lattice on synthetic image")
    # 4. lattice checks must catch a single off-lattice value (float and bit paths)
    for bad_v in (100.0 + 1.0 / 256.0, 1234.567, 1e-40, float("nan")):
        a = array.array("f")
        a.frombytes(synthetic_image(64, 32, 9))
        a[777] = bad_v
        st = raster_stats(a.tobytes())
        b = array.array("I")
        b.frombytes(a.tobytes())
        viol, nonfinite, _ = lattice_violations_bits(b)
        if st["off_lattice_count"] + st["nonfinite_count"] != 1 or viol + nonfinite != 1:
            raise SystemExit(f"selftest FAIL lattice check missed {bad_v!r}")
        _expect_error(lambda: check_semantics(st, "synthetic"), f"off-lattice value {bad_v!r}")
    for good_v in (0.0, -0.0, 8848.0078125, -45.9921875, 3000.0, 0.0078125):
        b = array.array("I", [struct.unpack("<I", struct.pack("<f", good_v))[0]])
        if lattice_violations_bits(b)[0] or not (good_v * LATTICE).is_integer():
            raise SystemExit(f"selftest FAIL lattice rejected {good_v!r}")
    # 5. layout rejections: pinned size, predictor 1/2, int sample format, nodata, corrupt leader
    cog, _ = synthetic_cog(200, 150, 7, 128)
    _expect_error(lambda: check_layout(cog), "size/tile mismatch")
    for kwargs, label in (({"predictor": 2}, "predictor 2"), ({"predictor": 1}, "predictor 1"),
                          ({"sampleformat": 1}, "sample format 1"),
                          ({"nodata": b"0\x00"}, "nodata 0"), ({"nodata": b"nan\x00"}, "nodata nan")):
        bad_cog, _ = synthetic_cog(200, 150, 8, 128, **kwargs)
        _expect_error(lambda: check_layout(bad_cog, None, None), label)
    info = check_layout(cog, None, None)
    bad = bytearray(cog)
    bad[info["offsets"][1] - 4] ^= 1
    _expect_error(lambda: decode_image(bytes(bad), info), "corrupt block leader")
    _expect_error(lambda: parse_bigtiff(b"II*\x00" + b"\x00" * 64), "classic TIFF")
    # 6. S3 multipart ETag helper
    blob = bytes(rnd.randrange(256) for _ in range(2500))
    if s3_etag(blob, 1000) != hashlib.md5(b"".join(hashlib.md5(blob[i:i + 1000]).digest()
                                                   for i in (0, 1000, 2000))).hexdigest() + "-3":
        raise SystemExit("selftest FAIL s3 etag multipart")
    if s3_etag(blob[:1000], 1000) != hashlib.md5(blob[:1000]).hexdigest():
        raise SystemExit("selftest FAIL s3 etag single part")
    print("selftest ok: lzw (fast + reference), predictor 3 (vector, fast + reference), "
          "synthetic float32 BigTIFF COGs with edge tiles, lattice checks, layout rejections, s3 etag")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("--etag", default="")
    p = sub.add_parser("header")
    p.add_argument("path")
    p = sub.add_parser("select")
    p.add_argument("listing")
    p.add_argument("densdir")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    try:
        return {"selftest": cmd_selftest, "check-file": cmd_check_file, "header": cmd_header,
                "select": cmd_select, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except CogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
