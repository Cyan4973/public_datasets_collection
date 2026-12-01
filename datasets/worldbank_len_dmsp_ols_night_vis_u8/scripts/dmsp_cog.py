#!/usr/bin/env python3
"""World Bank Light Every Night: DMSP F18 2013 nightly OIS vis COGs -> uint8 DN.

Pure standard library. Each pinned source F182013/<prefix>.night.OIS.vis.co.tif
is a classic little-endian TIFF ("II*\\0") written by IDL and re-laid-out as a
COG: IFD 0 = full-resolution 30-arcsec lat/lon grid, uint8, 1 sample,
Compression 5 (LZW), Predictor 1 (none), 256x256 tiles, no GDAL block leaders;
IFD 1..6 are reduced-resolution overviews (NewSubfileType 1, 128x128 tiles)
that the build never uses.  Values: 0..63 = OLS PMT visible DN, 255 = no data
(outside the swath).  No GDAL_NODATA tag is present; 255 comes from the
World Bank Light Every Night README ("Data range: [0, 63]  No-data value: 255").

The primary sample of a segment is every non-255 pixel of IFD 0 in row-major
order (north to south, west to east).

Subcommands:
  selftest                synthetic LZW and synthetic classic-TIFF COG round trips
  check-file PATH W H     layout check of one downloaded file (download.sh)
  overview-hist PATH IFD  histogram of an overview IFD from a header-range file
                          (discovery only; used by scripts/select_segments.py)
  build / verify          decode the pinned segments into samples + index
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import multiprocessing
import os
import random
import struct
import sys
import time
from pathlib import Path

DATASET_ID = "worldbank_len_dmsp_ols_night_vis_u8"
SERIES_ID = "dmsp_f18_2013_ols_vis_dn_u8"
NODATA = 255
DN_MAX = 63
TILE = 256
PIXEL_DEG = 1.0 / 120.0           # 30 arc-seconds
MAX_MODE_FRACTION = 0.35          # single-value limit per sample (valid pixels)
MIN_DISTINCT = 32                 # distinct DN values per sample
MIN_VALID = 20_000_000            # valid pixels per sample
XCHECK_TILES_PER_IMAGE = 24
MIN_OVERVIEW_AGREEMENT = 1.0      # IFD1 (GDAL nearest overview) vs IFD0 via gdal_nearest_index: exact

if sys.byteorder != "little":
    raise SystemExit("this script needs a little-endian host")


class CogError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF-LZW (Compression=5): MSB-first codes, 256 = Clear, 257 = EOI, first free
# code 258, 9..12-bit codes, "early change" (the code width grows when the
# table size reaches 2**width - 1).
# --------------------------------------------------------------------------
_BASE_TABLE = [bytes([i]) for i in range(256)] + [b"", b""]
#
# Trailer quirk: the libtiff LZW encoder (as used by GDAL for these files)
# writes the final data code and then EOI at the *old* code width, even when
# the decoder's table has just reached the early-change threshold and a
# strict decoder would read the next code one bit wider. libtiff's own
# decoder never notices because it stops as soon as the output buffer is
# full. Observed on real data: F18201302150207 tile 74 ends at exactly 65536
# pixels with table size 1023, and its trailer reads 257 at 10 bits (514 at
# 11). Both decoders below therefore stop at the expected output size and
# then require an EOI code at the current width or at the width in force
# before the last increment (optionally preceded by a Clear code, which
# libtiff emits when the table is full); nothing else is tolerated.


def _read_code(data: bytes, bitpos: int, width: int) -> int | None:
    if bitpos + width > len(data) * 8:
        return None
    code = 0
    for k in range(bitpos, bitpos + width):
        code = (code << 1) | ((data[k >> 3] >> (7 - (k & 7))) & 1)
    return code


def _check_trailer(data: bytes, bitpos: int, width: int, prev_width: int, tag: str) -> int:
    """Accept EOI at `width` or `prev_width` after the last data code; return
    the bit position after EOI."""
    for w in dict.fromkeys((width, prev_width)):
        code = _read_code(data, bitpos, w)
        if code == 257:
            return bitpos + w
        # libtiff also emits Clear before EOI when the table is (nearly) full
        if code == 256 and _read_code(data, bitpos + w, 9) == 257:
            return bitpos + w + 9
    raise CogError(f"{tag}: output complete but no EOI code follows")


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
    end_bit = -1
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
        prev_width = width
        if size >= limit and width < 12:
            width += 1
            mask = (1 << width) - 1
            limit = mask
        if len(out) >= expected_len:
            if len(out) > expected_len:
                raise CogError(f"LZW: decoded more than {expected_len} bytes")
            end_bit = _check_trailer(data, pos * 8 - nbits, width, prev_width, "LZW")
            saw_eoi = True
            break
    if not saw_eoi:
        raise CogError("LZW: stream ended without EOI code")
    if len(out) != expected_len:
        raise CogError(f"LZW: decoded {len(out)} bytes, expected {expected_len}")
    if end_bit < 0:
        end_bit = pos * 8 - nbits
    if n - (end_bit + 7) // 8 > 2:
        raise CogError(f"LZW: {n - (end_bit + 7) // 8} unused bytes after EOI")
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
            code = (code << 1) | ((byte >> (7 - (bitpos & 7))) & 1)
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
        prev_width = width
        if next_code + 1 >= (1 << width) and width < 12:
            width += 1
        if len(out) >= expected_len:
            if len(out) > expected_len:
                raise CogError(f"LZW-ref: decoded more than {expected_len} bytes")
            bitpos = _check_trailer(data, bitpos, width, prev_width, "LZW-ref")
            saw_eoi = True
            break
    if not saw_eoi:
        raise CogError("LZW-ref: no EOI")
    if len(out) != expected_len:
        raise CogError(f"LZW-ref: decoded {len(out)} bytes, expected {expected_len}")
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None, libtiff_trailer: bool = False) -> bytes:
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
        if next_code >= (1 << width) and width < 12 and not libtiff_trailer:
            width += 1
    if libtiff_trailer == "clear":
        emit(256, width)
        width = 9
    emit(257, width)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------
# Classic little-endian TIFF parsing
# --------------------------------------------------------------------------
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d"}


def parse_tiff(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise CogError(f"not a little-endian classic TIFF (magic {data[:4]!r})")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or len(ifds) >= max_ifds:
            raise CogError("IFD chain loop or too many IFDs")
        seen.add(off)
        if off + 2 > len(data):
            raise CogError(f"IFD offset {off} beyond available data")
        count = struct.unpack_from("<H", data, off)[0]
        end = off + 2 + 12 * count + 4
        if count == 0 or count > 100 or end > len(data):
            raise CogError(f"bad IFD entry count {count} at {off}")
        tags: dict[int, object] = {}
        for i in range(count):
            e = off + 2 + 12 * i
            tag, typ, cnt = struct.unpack_from("<HHI", data, e)
            if typ not in _TYPE_SIZE:
                raise CogError(f"tag {tag}: unknown type {typ}")
            nbytes = _TYPE_SIZE[typ] * cnt
            if nbytes <= 4:
                raw = data[e + 8:e + 8 + nbytes]
            else:
                p = struct.unpack_from("<I", data, e + 8)[0]
                if p + nbytes > len(data):
                    raise CogError(f"tag {tag}: value beyond available data")
                raw = data[p:p + nbytes]
            if typ == 2:
                tags[tag] = raw.split(b"\x00", 1)[0].decode("latin-1")
            elif typ in (5, 10):
                vals = struct.unpack("<%d%s" % (2 * cnt, "I" if typ == 5 else "i"), raw)
                tags[tag] = [vals[2 * k] / vals[2 * k + 1] if vals[2 * k + 1] else 0.0
                             for k in range(cnt)]
            elif typ in _TYPE_FMT:
                tags[tag] = list(struct.unpack("<%d%s" % (cnt, _TYPE_FMT[typ]), raw))
            else:
                tags[tag] = raw
        ifds.append(tags)
        off = struct.unpack_from("<I", data, end - 4)[0]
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


def ifd_geometry(tags: dict, label: str) -> dict:
    """Common checks for any IFD (full resolution or overview)."""
    w, h = _one(tags, 256), _one(tags, 257)
    want = {258: 8, 259: 5, 277: 1}
    for tag, val in want.items():
        got = _one(tags, tag)
        if got != val:
            raise CogError(f"{label} tag {tag} = {got}, expected {val}")
    if _one(tags, 317, 1) != 1:
        raise CogError(f"{label}: predictor is not 1 (none)")
    if _one(tags, 339, 1) != 1:
        raise CogError(f"{label}: SampleFormat is not unsigned integer")
    if _one(tags, 284, 1) != 1:
        raise CogError(f"{label}: PlanarConfiguration is not 1")
    tw, th = _one(tags, 322), _one(tags, 323)
    across = (w + tw - 1) // tw
    down = (h + th - 1) // th
    offsets, counts = tags.get(324), tags.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list):
        raise CogError(f"{label}: missing TileOffsets / TileByteCounts")
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError(f"{label}: {len(offsets)} tiles, expected {across * down}")
    return {"width": w, "height": h, "tw": tw, "th": th, "across": across, "down": down,
            "offsets": offsets, "counts": counts}


def check_layout(data: bytes, width: int | None = None, height: int | None = None) -> dict:
    """Validate the pinned layout of a full file and return IFD 0 geometry."""
    ifds = parse_tiff(data)
    t = ifds[0]
    info = ifd_geometry(t, "IFD0")
    if (info["tw"], info["th"]) != (TILE, TILE):
        raise CogError(f"IFD0 tile size {info['tw']}x{info['th']}, expected {TILE}")
    if _one(t, 262) != 1:
        raise CogError("IFD0 is not BlackIsZero grayscale")
    if _one(t, 254, 0) != 0:
        raise CogError("IFD0 is not the full-resolution image")
    if width is not None and (info["width"], info["height"]) != (width, height):
        raise CogError(f"size {info['width']}x{info['height']} differs from pinned {width}x{height}")
    scale = t.get(33550)
    if not isinstance(scale, list) or len(scale) < 2 or \
            abs(scale[0] - PIXEL_DEG) > 1e-8 or abs(scale[1] - PIXEL_DEG) > 1e-8:
        raise CogError(f"ModelPixelScale {scale!r} is not 30 arc-seconds")
    tie = t.get(33922)
    if not isinstance(tie, list) or len(tie) != 6:
        raise CogError("missing ModelTiepoint")
    for k, sub in enumerate(ifds[1:], start=1):
        if _one(sub, 254, 0) & 1 != 1:
            raise CogError(f"IFD {k} is not a reduced-resolution overview")
    for k, (o, c) in enumerate(zip(info["offsets"], info["counts"])):
        if c <= 0 or o < 8 or o + c > len(data):
            raise CogError(f"IFD0 tile {k}: offset/count out of range")
    info["n_ifds"] = len(ifds)
    info["west"] = tie[3]
    info["north"] = tie[4]
    return info


def tile_bytes(data: bytes, info: dict, idx: int) -> bytes:
    off, cnt = info["offsets"][idx], info["counts"][idx]
    if cnt <= 0 or off + cnt > len(data):
        raise CogError(f"tile {idx}: offset/count out of range")
    return data[off:off + cnt]


def decode_tile(data: bytes, info: dict, idx: int, ref: bool = False) -> bytes:
    n = info["tw"] * info["th"]
    payload = tile_bytes(data, info, idx)
    return (lzw_decode_ref if ref else lzw_decode)(payload, n)


def decode_valid(data: bytes, info: dict) -> tuple[bytes, collections.Counter, int]:
    """Decode IFD 0, crop edge tiles to W x H, and return the row-major stream
    of non-255 pixels, the full-grid histogram, and the number of grid rows
    holding at least one valid pixel."""
    w, h = info["width"], info["height"]
    tw, th, across, down = info["tw"], info["th"], info["across"], info["down"]
    out = bytearray()
    hist: collections.Counter = collections.Counter()
    rows_with_data = 0
    fill_row = bytes([NODATA]) * w
    for ty in range(down):
        rows = min(th, h - ty * th)
        band = bytearray(w * rows)
        for tx in range(across):
            tile = decode_tile(data, info, ty * across + tx)
            cols = min(tw, w - tx * tw)
            x0 = tx * tw
            for r in range(rows):
                band[r * w + x0:r * w + x0 + cols] = tile[r * tw:r * tw + cols]
        hist.update(band)
        for r in range(rows):
            row = band[r * w:(r + 1) * w]
            if row == fill_row:
                continue
            rows_with_data += 1
            out += row.replace(b"\xff", b"")
    return bytes(out), hist, rows_with_data


def stream_stats(stream: bytes) -> dict:
    hist = collections.Counter(stream)
    n = len(stream)
    if n == 0:
        raise CogError("empty valid-pixel stream")
    top_v, top_c = hist.most_common(1)[0]
    s = sum(v * c for v, c in hist.items())
    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "distinct": len(hist),
        "mean": s / n,
        "mode_value": top_v,
        "mode_fraction": top_c / n,
        "saturated_fraction": hist.get(DN_MAX, 0) / n,
        "histogram": [hist.get(v, 0) for v in range(DN_MAX + 1)],
    }


def check_semantics(st: dict, name: str) -> None:
    problems = []
    if st["max"] > DN_MAX:
        problems.append(f"value {st['max']} above {DN_MAX} in the valid stream")
    if st["value_count"] < MIN_VALID:
        problems.append(f"only {st['value_count']} valid pixels (< {MIN_VALID})")
    if st["distinct"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct']} distinct DN values")
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        problems.append(f"mode DN {st['mode_value']} covers {st['mode_fraction']:.3f} "
                        f"> {MAX_MODE_FRACTION} of the sample")
    if problems:
        raise CogError(f"{name}: " + "; ".join(problems))


def gdal_nearest_index(n_src: int, n_dst: int) -> list[int]:
    """Source index of each overview pixel in GDAL's legacy nearest-neighbour
    overview resampling: src = int(0.5 + i * (n_src / n_dst)).  For the odd
    grid sizes here n_dst = (n_src + 1) / 2, so the ratio is slightly below 2
    and the source index drifts from 2i to 2i - 1 about half-way across the
    grid.  Established empirically on F18201308151404: with this mapping the
    whole IFD 1 overview matches IFD 0 exactly, with (2r, 2c) it agrees on only
    ~83% of pixels."""
    ratio = n_src / n_dst
    return [min(n_src - 1, int(0.5 + i * ratio)) for i in range(n_dst)]


def overview_agreement(data: bytes, grid: bytearray, w: int, h: int) -> tuple[int, int]:
    """Compare overview IFD 1 (a 2x nearest-neighbour reduction written by
    GDAL when the COG was made, i.e. an independent upstream decode of the same
    raster) with the decoded full grid resampled with GDAL's nearest index
    (gdal_nearest_index).  Returns (mismatching pixels, overview pixels not
    fill in both)."""
    ov = ifd_geometry(parse_tiff(data)[1], "IFD1")
    ow, oh = ov["width"], ov["height"]
    if ow != (w + 1) // 2 or oh != (h + 1) // 2:
        raise CogError(f"IFD1 size {ow}x{oh} is not half of {w}x{h}")
    xs = gdal_nearest_index(w, ow)
    ys = gdal_nearest_index(h, oh)
    mism = 0
    counted = 0
    tw, th = ov["tw"], ov["th"]
    for idx in range(ov["across"] * ov["down"]):
        ty, tx = divmod(idx, ov["across"])
        tile = decode_tile(data, ov, idx)
        rows, cols = min(th, oh - ty * th), min(tw, ow - tx * tw)
        xsel = xs[tx * tw:tx * tw + cols]
        for r in range(rows):
            base = ys[ty * th + r] * w
            full = bytes(grid[base + x] for x in xsel)
            part = tile[r * tw:r * tw + cols]
            if full == part:
                counted += cols - full.count(NODATA)
                continue
            for a, b in zip(full, part):
                if a != NODATA or b != NODATA:
                    counted += 1
                    if a != b:
                        mism += 1
    return mism, counted


# --------------------------------------------------------------------------
# Sources, plan, manifest
# --------------------------------------------------------------------------
def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(head, line.split("\t")))
            for k in ("size_bytes", "width", "height"):
                row[k] = int(row[k])
            for k in ("west", "north"):
                row[k] = float(row[k])
            rows.append(row)
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names):
        raise CogError("duplicate filename in sources.tsv")
    return rows


def segment_name(filename: str) -> str:
    suffix = ".night.OIS.vis.co.tif"
    if not filename.endswith(suffix):
        raise CogError(f"unexpected filename {filename}")
    return filename[:-len(suffix)]


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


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
    return {r["filename"]: r for r in (dict(zip(head, l.split("\t"))) for l in lines[1:] if l)}


def load_source(row: dict, download_dir: Path, plan: dict) -> bytes:
    path = download_dir / "segments" / row["filename"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise CogError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    if hashlib.md5(data).hexdigest() != row["etag"]:
        raise CogError(f"{row['filename']}: md5 differs from pinned ETag")
    want = plan.get(row["filename"], {}).get("sha256")
    if want != hashlib.sha256(data).hexdigest():
        raise CogError(f"{row['filename']}: sha256 differs from download_plan.tsv")
    return data


# --------------------------------------------------------------------------
# Workers
# --------------------------------------------------------------------------
def _build_one(args: tuple) -> dict:
    row, download_dir, out_dir = args
    t0 = time.time()
    data = load_source(row, Path(download_dir), load_plan(Path(download_dir)))
    info = check_layout(data, row["width"], row["height"])
    stream, grid_hist, rows_with_data = decode_valid(data, info)
    bad = sorted(v for v in grid_hist if v > DN_MAX and v != NODATA)
    if bad:
        raise CogError(f"{row['filename']}: grid holds values {bad} outside 0..{DN_MAX} and {NODATA}")
    st = stream_stats(stream)
    check_semantics(st, row["filename"])
    name = segment_name(row["filename"])
    dst = Path(out_dir) / f"{name}.bin"
    tmp = dst.with_suffix(".bin.tmp")
    with open(tmp, "wb") as f:
        f.write(stream)
    os.replace(tmp, dst)
    return {"row": row, "name": name, "stats": st, "sha256": hashlib.sha256(stream).hexdigest(),
            "grid_pixels": info["width"] * info["height"], "fill_pixels": grid_hist.get(NODATA, 0),
            "rows_with_data": rows_with_data, "seconds": round(time.time() - t0, 1)}


def _verify_one(args: tuple) -> dict:
    """Independent re-derivation: decode every tile into a full W x H grid
    (separate code path from decode_valid), filter 255 pixel by pixel, compare
    with the sample, and cross-check a fixed tile subset (all four corner
    tiles included) with the bit-serial reference LZW decoder."""
    row, download_dir, sample_path = args
    t0 = time.time()
    data = load_source(row, Path(download_dir), load_plan(Path(download_dir)))
    info = check_layout(data, row["width"], row["height"])
    w, h, tw, th, across = info["width"], info["height"], info["tw"], info["th"], info["across"]
    grid = bytearray(w * h)
    for idx in range(across * info["down"]):
        ty, tx = divmod(idx, across)
        tile = decode_tile(data, info, idx)
        rows, cols = min(th, h - ty * th), min(tw, w - tx * tw)
        for r in range(rows):
            dst = (ty * th + r) * w + tx * tw
            grid[dst:dst + cols] = tile[r * tw:r * tw + cols]
    n = across * info["down"]
    rnd = random.Random(row["filename"])
    picks = {0, across - 1, n - across, n - 1}
    data_tiles = [k for k in range(n) if info["counts"][k] > 1000 and k not in picks]
    rnd.shuffle(data_tiles)
    picks.update(data_tiles[:max(0, XCHECK_TILES_PER_IMAGE - len(picks))])
    for idx in sorted(picks):
        ty, tx = divmod(idx, across)
        tile = decode_tile(data, info, idx, ref=True)
        rows, cols = min(th, h - ty * th), min(tw, w - tx * tw)
        for r in range(rows):
            src = (ty * th + r) * w + tx * tw
            if grid[src:src + cols] != tile[r * tw:r * tw + cols]:
                raise CogError(f"{row['filename']}: reference decoder mismatch in tile {idx} row {r}")
    ov_mism, ov_counted = overview_agreement(data, grid, w, h)
    if ov_counted == 0 or 1 - ov_mism / ov_counted < MIN_OVERVIEW_AGREEMENT:
        raise CogError(f"{row['filename']}: IFD1 overview agrees on only "
                       f"{ov_counted - ov_mism}/{ov_counted} pixels")
    hist = collections.Counter(grid)
    bad = sorted(v for v in hist if v > DN_MAX and v != NODATA)
    if bad:
        raise CogError(f"{row['filename']}: grid holds values {bad} outside 0..{DN_MAX} and {NODATA}")
    expect = grid.translate(None, bytes([NODATA]))
    sample = Path(sample_path).read_bytes()
    if sample != expect:
        raise CogError(f"{sample_path}: re-derived valid-pixel stream differs from sample")
    if len(sample) != w * h - hist.get(NODATA, 0):
        raise CogError(f"{sample_path}: length differs from grid valid count")
    st = stream_stats(sample)
    check_semantics(st, row["filename"])
    return {"filename": row["filename"], "stats": st, "sha256": hashlib.sha256(sample).hexdigest(),
            "xcheck_tiles": len(picks), "fill_pixels": hist.get(NODATA, 0),
            "overview_mismatch": ov_mism, "overview_counted": ov_counted,
            "seconds": round(time.time() - t0, 1)}


def _paths(args) -> tuple[Path, Path, Path, Path, Path]:
    data_root = Path(args.data_dir)
    return (data_root / "downloads" / DATASET_ID, data_root / "samples" / DATASET_ID / SERIES_ID,
            data_root / "index" / DATASET_ID, data_root / "filtered" / DATASET_ID, data_root)


def _workers(n: int) -> int:
    return max(1, min(n, os.cpu_count() or 1, int(os.environ.get("DMSP_WORKERS", "12"))))


def cmd_build(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, filtered_dir, _root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    load_plan(download_dir)
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    expected = {f"{segment_name(r['filename'])}.bin" for r in rows}
    for p in out_dir.iterdir():
        if p.name not in expected:
            print(f"removing stale output {p.name}")
            p.unlink()
    jobs = [(r, str(download_dir), str(out_dir)) for r in rows]
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_build_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate samples")
    index_rows = []
    total = 0
    for res in results:
        row, st = res["row"], res["stats"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{res['name']}.bin"
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": st["value_count"],
            "value_count": st["value_count"],
            "segment": res["name"], "segment_start_utc": row["start_utc"],
            "source_file": row["filename"], "source_url": row["url"],
            "grid_width": row["width"], "grid_height": row["height"],
            "grid_west_deg": row["west"], "grid_north_deg": row["north"],
            "grid_fill_pixels": res["fill_pixels"], "grid_rows_with_data": res["rows_with_data"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "mean": round(st["mean"], 4), "mode_value": st["mode_value"],
            "mode_fraction": round(st["mode_fraction"], 6),
            "saturated_fraction": round(st["saturated_fraction"], 6),
            "sha256": res["sha256"],
        })
        total += st["value_count"]
        print(f"built {res['name']}: grid {row['width']}x{row['height']} valid={st['value_count']} "
              f"fill={res['fill_pixels'] / res['grid_pixels']:.3f} min={st['min']} max={st['max']} "
              f"distinct={st['distinct']} mean={st['mean']:.2f} "
              f"mode={st['mode_value']}@{st['mode_fraction']:.3f} sat63={st['saturated_fraction']:.4f} "
              f"t={res['seconds']}s")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {r["name"]: r["stats"] for r in results}, indent=2, sort_keys=True))
    print(f"samples={len(index_rows)} total_bytes={total} "
          f"manifest sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    if len(index_rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError("realized output does not match manifest sample_count/total_size_bytes")
    return 0


def cmd_verify(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, _filtered, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    for key, want in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                      ("role", "primary"), ("representation_class", "native_numeric")):
        if series.get(key) != want:
            raise CogError(f"manifest series {key} = {series.get(key)!r}, expected {want!r}")
    idx_rows = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l]
    if len(idx_rows) != len(rows):
        raise CogError(f"index has {len(idx_rows)} rows, expected {len(rows)}")
    by_src = {r["source_file"]: r for r in idx_rows}
    jobs = []
    for row in rows:
        ir = by_src.get(row["filename"])
        if ir is None:
            raise CogError(f"index lacks {row['filename']}")
        want_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{segment_name(row['filename'])}.bin"
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_rel,
                  "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                  "element_size_bytes": 1}
        for k, v in checks.items():
            if ir.get(k) != v:
                raise CogError(f"index {row['filename']}: {k}={ir.get(k)!r}, expected {v!r}")
        if ir.get("value_count") != ir.get("sample_size_bytes"):
            raise CogError(f"index {row['filename']}: value_count != sample_size_bytes")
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
        raise CogError("duplicate samples")
    total = 0
    for res in results:
        ir, st = by_src[res["filename"]], res["stats"]
        if ir["sha256"] != res["sha256"]:
            raise CogError(f"{res['filename']}: index sha256 mismatch")
        if (ir["min"], ir["max"], ir["distinct_values"], ir["mode_value"], ir["grid_fill_pixels"]) != \
                (st["min"], st["max"], st["distinct"], st["mode_value"], res["fill_pixels"]):
            raise CogError(f"{res['filename']}: index statistics mismatch")
        if not (0 <= ir["min"] <= ir["max"] <= DN_MAX):
            raise CogError(f"{res['filename']}: index min/max outside 0..{DN_MAX}")
        total += st["value_count"]
        print(f"verified {res['filename']}: valid={st['value_count']} distinct={st['distinct']} "
              f"mode={st['mode_value']}@{st['mode_fraction']:.3f} xcheck_tiles={res['xcheck_tiles']} "
              f"ifd1_mismatch={res['overview_mismatch']}/{res['overview_counted']} t={res['seconds']}s")
    if len(results) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError(f"realized {len(results)} samples / {total} bytes != manifest "
                       f"{series['sample_count']} / {series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    print(f"verify ok samples={len(results)} total_bytes={total}")
    return 0


def cmd_check_file(args) -> int:
    data = Path(args.path).read_bytes()
    info = check_layout(data, args.width, args.height)
    n = len(info["offsets"])
    # decode the four corner tiles and the largest tile
    biggest = max(range(n), key=lambda k: info["counts"][k])
    for idx in sorted({0, info["across"] - 1, n - info["across"], n - 1, biggest}):
        tile = decode_tile(data, info, idx)
        bad = set(tile) - set(range(DN_MAX + 1)) - {NODATA}
        if bad:
            raise CogError(f"tile {idx}: values {sorted(bad)} outside 0..{DN_MAX}/{NODATA}")
    print(json.dumps({"width": info["width"], "height": info["height"], "tiles": n,
                      "ifds": info["n_ifds"]}))
    return 0


def cmd_overview_hist(args) -> int:
    """Histogram of one overview IFD from a (possibly truncated) header range.
    Discovery only: overviews are reduced-resolution products and never
    enter the samples."""
    data = Path(args.path).read_bytes()
    ifds = parse_tiff(data)
    full = ifd_geometry(ifds[0], "IFD0")
    ov = ifd_geometry(ifds[args.ifd], f"IFD{args.ifd}")
    hist: collections.Counter = collections.Counter()
    for idx in range(ov["across"] * ov["down"]):
        ty, tx = divmod(idx, ov["across"])
        tile = decode_tile(data, ov, idx)
        rows, cols = min(ov["th"], ov["height"] - ty * ov["th"]), min(ov["tw"], ov["width"] - tx * ov["tw"])
        for r in range(rows):
            hist.update(tile[r * ov["tw"]:r * ov["tw"] + cols])
    n = sum(hist.values())
    valid = n - hist.get(NODATA, 0)
    vh = {v: c for v, c in hist.items() if v != NODATA}
    mode_v, mode_c = max(vh.items(), key=lambda kv: kv[1]) if vh else (None, 0)
    print(json.dumps({
        "width": full["width"], "height": full["height"],
        "ov_width": ov["width"], "ov_height": ov["height"],
        "valid_fraction": valid / n if n else 0.0,
        "est_valid_px": round(valid / n * full["width"] * full["height"]) if n else 0,
        "mode_value": mode_v, "mode_fraction": mode_c / valid if valid else 1.0,
        "max_valid": max(vh) if vh else None, "distinct": len(vh),
        "off_lattice_values": sorted(v for v in hist if v > DN_MAX and v != NODATA),
        "mean": sum(v * c for v, c in vh.items()) / valid if valid else 0.0,
        "sat63_fraction": vh.get(DN_MAX, 0) / valid if valid else 0.0,
    }))
    return 0


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _tile_blobs(img: bytes, width: int, height: int, tile: int, pad: int, rnd) -> list[bytes]:
    across = (width + tile - 1) // tile
    down = (height + tile - 1) // tile
    blobs = []
    for ty in range(down):
        for tx in range(across):
            buf = bytearray([pad]) * (tile * tile)
            for r in range(tile):
                y = ty * tile + r
                if y >= height:
                    break
                cols = min(tile, width - tx * tile)
                buf[r * tile:r * tile + cols] = img[y * width + tx * tile:y * width + tx * tile + cols]
            blobs.append(lzw_encode(bytes(buf), clear_every=rnd.choice([None, 997])))
    return blobs


def synthetic_cog(width: int, height: int, seed: int) -> tuple[bytes, bytes]:
    """Tiny classic-TIFF COG like the upstream files: LZW, predictor 1,
    256x256 tiles whose edge padding is 0 (as in the upstream IFD 0, so an
    unclipped decode would leak fake DN 0 into the stream), a diagonal swath
    of DN 0..63 surrounded by 255, fully-fill tiles, plus overview IFD 1 =
    2x nearest reduction (GDAL legacy index) in 128x128 tiles."""
    rnd = random.Random(seed)
    img = bytearray([NODATA]) * (width * height)
    for y in range(height):
        x_lo = int(0.6 * y) % width
        x_hi = min(width, x_lo + width // 3)
        for x in range(x_lo, x_hi):
            v = rnd.choice((2, 3, 3, 4, 5, 9)) if rnd.random() < 0.8 else rnd.randint(0, DN_MAX)
            img[y * width + x] = v
    w1, h1 = (width + 1) // 2, (height + 1) // 2
    ovimg = bytearray()
    oxs = gdal_nearest_index(width, w1)
    for y in gdal_nearest_index(height, h1):
        ovimg += bytes(img[y * width + x] for x in oxs)
    blobs = _tile_blobs(bytes(img), width, height, TILE, 0, rnd)
    oblobs = _tile_blobs(bytes(ovimg), w1, h1, 128, 0, rnd)

    def ifd_bytes(entries, base):
        entries = sorted(entries)
        head = struct.pack("<H", len(entries))
        body = b""
        extra = bytearray()
        extra_base = base + 2 + 12 * len(entries) + 4
        for tag, typ, vals in entries:
            if isinstance(vals, bytes):
                raw, cnt = vals, len(vals)
            elif typ == 5:
                raw = b"".join(struct.pack("<II", int(v * 1000), 1000) for v in vals)
                cnt = len(vals)
            else:
                raw, cnt = struct.pack("<%d%s" % (len(vals), _TYPE_FMT[typ]), *vals), len(vals)
            if len(raw) <= 4:
                body += struct.pack("<HHI", tag, typ, cnt) + raw.ljust(4, b"\x00")
            else:
                body += struct.pack("<HHI", tag, typ, cnt) + struct.pack("<I", extra_base + len(extra))
                extra += raw
                if len(extra) % 2:
                    extra += b"\x00"
        return head, body, bytes(extra)

    def build(offsets, counts, ooffsets, ocounts):
        e0 = [(256, 3, [width]), (257, 3, [height]), (258, 3, [8]), (259, 3, [5]),
              (262, 3, [1]), (270, 2, b"IDL TIFF file\x00"), (277, 3, [1]), (282, 5, [1.0]),
              (284, 3, [1]), (296, 3, [2]), (317, 3, [1]), (322, 3, [TILE]), (323, 3, [TILE]),
              (324, 4, offsets), (325, 4, counts), (339, 3, [1]),
              (33550, 12, [PIXEL_DEG, PIXEL_DEG, 0.0]),
              (33922, 12, [0.0, 0.0, 0.0, -110.004166665, 38.004166665, 0.0])]
        h0, b0, x0 = ifd_bytes(e0, 8)
        ifd1_at = 8 + len(h0) + len(b0) + 4 + len(x0)
        e1 = [(254, 4, [1]), (256, 3, [w1]), (257, 3, [h1]),
              (258, 3, [8]), (259, 3, [5]), (262, 3, [1]), (277, 3, [1]), (322, 3, [128]),
              (323, 3, [128]), (324, 4, ooffsets), (325, 4, ocounts), (339, 3, [1])]
        h1_, b1, x1 = ifd_bytes(e1, ifd1_at)
        out = b"II*\x00" + struct.pack("<I", 8)
        out += h0 + b0 + struct.pack("<I", ifd1_at) + x0
        out += h1_ + b1 + struct.pack("<I", 0) + x1
        return out

    n, m = len(blobs), len(oblobs)
    hdr = build([0] * n, [0] * n, [0] * m, [0] * m)
    pos = len(hdr)
    data = bytearray()
    ooffsets, ocounts = [], []
    for b in oblobs:  # overviews first, as in the upstream COG layout
        ooffsets.append(pos + len(data))
        ocounts.append(len(b))
        data += b
    offsets, counts = [], []
    for b in blobs:
        offsets.append(pos + len(data))
        counts.append(len(b))
        data += b
    hdr2 = build(offsets, counts, ooffsets, ocounts)
    if len(hdr2) != len(hdr):
        raise CogError("selftest: header size changed")
    return hdr2 + bytes(data), bytes(img)


def cmd_selftest(_args) -> int:
    rnd = random.Random(1234)
    cases = [b"", b"A", b"ABABABABABABAB", bytes(range(256)) * 3, b"\xff" * 70000,
             bytes(rnd.randrange(64) for _ in range(20000)),
             bytes(rnd.choice(b"\x00\x02\x03\x04\x3f\xff") for _ in range(65536))]
    for i, c in enumerate(cases):
        for ce in (None, 300):
            enc = lzw_encode(c, clear_every=ce)
            if lzw_decode(enc, len(c)) != c:
                raise SystemExit(f"selftest FAIL lzw_decode case {i} clear={ce}")
            if lzw_decode_ref(enc, len(c)) != c:
                raise SystemExit(f"selftest FAIL lzw_decode_ref case {i} clear={ce}")
    # libtiff trailer quirk (EOI at the pre-increment width) must decode, and
    # prefixes where it changes the bitstream must actually be exercised
    quirk_hits = 0
    base = bytes(rnd.randrange(64) for _ in range(8000))
    for ln in range(1, len(base)):
        c = base[:ln]
        q = lzw_encode(c, libtiff_trailer=True)
        if q == lzw_encode(c):
            continue
        quirk_hits += 1
        if lzw_decode(q, ln) != c or lzw_decode_ref(q, ln) != c:
            raise SystemExit(f"selftest FAIL libtiff trailer quirk at length {ln}")
    for c in (base[:3000], base[:7777], b"Q"):
        q = lzw_encode(c, libtiff_trailer="clear")
        if lzw_decode(q, len(c)) != c or lzw_decode_ref(q, len(c)) != c:
            raise SystemExit("selftest FAIL clear-before-EOI trailer")
    if quirk_hits == 0:
        raise SystemExit("selftest FAIL libtiff trailer quirk never exercised")
    # a stream whose trailer is neither EOI width must still fail
    try:
        bad_tail = bytearray(lzw_encode(base[:5000]))
        bad_tail[-1] ^= 0xFF
        bad_tail[-2] ^= 0xFF
        lzw_decode(bytes(bad_tail), 5000)
        raise SystemExit("selftest FAIL bad trailer accepted")
    except CogError:
        pass
    # known TIFF-LZW early-change vector: "ABABABA" = codes 256 65 66 258 260 257 (9 bit)
    bits = "".join(format(c, "09b") for c in (256, 65, 66, 258, 260, 257))
    bits += "0" * (-len(bits) % 8)
    vec = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    if lzw_decode(vec, 7) != b"ABABABA" or lzw_decode_ref(vec, 7) != b"ABABABA":
        raise SystemExit("selftest FAIL known vector")
    try:
        lzw_decode(lzw_encode(b"xyz")[:-1], 3)
        raise SystemExit("selftest FAIL truncated stream accepted")
    except CogError:
        pass
    for (w, h, seed) in ((700, 530, 1), (512, 512, 2), (1100, 600, 3), (300, 257, 4)):
        cog, img = synthetic_cog(w, h, seed)
        info = check_layout(cog, w, h)
        stream, hist, rows_with_data = decode_valid(cog, info)
        want = bytes(v for v in img if v != NODATA)
        if stream != want:
            raise SystemExit(f"selftest FAIL synthetic COG {w}x{h} valid stream")
        if hist != collections.Counter(img):
            raise SystemExit(f"selftest FAIL synthetic COG {w}x{h} grid histogram")
        if rows_with_data != sum(1 for y in range(h) if any(v != NODATA for v in img[y * w:(y + 1) * w])):
            raise SystemExit("selftest FAIL rows_with_data")
        for idx in range(len(info["offsets"])):
            ty, tx = divmod(idx, info["across"])
            tile = decode_tile(cog, info, idx, ref=True)
            rows, cols = min(TILE, h - ty * TILE), min(TILE, w - tx * TILE)
            for r in range(rows):
                src = (ty * TILE + r) * w + tx * TILE
                if img[src:src + cols] != tile[r * TILE:r * TILE + cols]:
                    raise SystemExit("selftest FAIL reference tile decode")
        st = stream_stats(stream)
        if st["value_count"] != len(want) or st["max"] > DN_MAX:
            raise SystemExit("selftest FAIL stats")
        grid = bytearray(img)
        mism, counted = overview_agreement(cog, grid, w, h)
        if mism != 0 or counted == 0:
            raise SystemExit(f"selftest FAIL overview agreement {mism}/{counted}")
        grid2 = bytearray(b if b == NODATA else (b + 1) % (DN_MAX + 1) for b in img)
        mism, counted = overview_agreement(cog, grid2, w, h)
        if mism < counted * 0.9:
            raise SystemExit("selftest FAIL overview check does not detect a wrong grid")
        # an unclipped decode (whole tiles incl. 0 padding) would differ when edges are partial
        if w % TILE or h % TILE:
            unclipped = b"".join(decode_tile(cog, info, k) for k in range(len(info["offsets"])))
            if unclipped.replace(b"\xff", b"").count(0) == stream.count(0):
                raise SystemExit("selftest FAIL synthetic padding is not 0")
    # an off-lattice value inside the stream must fail the semantic check
    try:
        check_semantics({"max": 64, "value_count": MIN_VALID, "distinct": 64,
                         "mode_fraction": 0.1, "mode_value": 3}, "synthetic")
        raise SystemExit("selftest FAIL value 64 accepted")
    except CogError:
        pass
    try:
        check_semantics({"max": 63, "value_count": MIN_VALID, "distinct": 64,
                         "mode_fraction": 0.5, "mode_value": 3}, "synthetic")
        raise SystemExit("selftest FAIL mode fraction 0.5 accepted")
    except CogError:
        pass
    # a corrupted tile must be rejected
    cog, _ = synthetic_cog(600, 520, 5)
    info = check_layout(cog, 600, 520)
    bad = bytearray(cog)
    bad[info["offsets"][1] + info["counts"][1] // 2] ^= 0x5A
    try:
        decode_valid(bytes(bad), info)
        raise SystemExit("selftest FAIL corrupt tile accepted")
    except CogError:
        pass
    print("selftest ok: lzw (fast + reference), synthetic classic-TIFF COGs with fill, edge tiles, valid-pixel filter")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("width", type=int)
    p.add_argument("height", type=int)
    p = sub.add_parser("overview-hist")
    p.add_argument("path")
    p.add_argument("ifd", type=int)
    p = sub.add_parser("md5")
    p.add_argument("path")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "md5":
            print(file_md5(Path(args.path)))
            return 0
        return {"selftest": cmd_selftest, "check-file": cmd_check_file,
                "overview-hist": cmd_overview_hist, "build": cmd_build,
                "verify": cmd_verify}[args.cmd](args)
    except CogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
