#!/usr/bin/env python3
"""JRC / CEMS GloFAS global river flood hazard maps v2.1.2, RP100 water depth.

Each pinned tile <IDn>_<lat>_<lon>_RP100_depth.tif is a classic little-endian
GeoTIFF: 11999 x 11999 pixels, one band, IEEE float32 (SampleFormat 3,
BitsPerSample 32), Deflate (Compression 8), Predictor 1, 256 x 256 tiles
(47 x 47 = 2209 blocks), GDAL_NODATA "-9999". Blocks with TileByteCount 0 are
sparse (all nodata). Edge blocks are padded to 256 and clipped to 11999.

The sample of a tile is every valid (non -9999) depth pixel, in raster
row-major order (north row first, west column first), written unchanged as
little-endian float32. Nodata pixels are dropped (missing-value policy).

Subcommands
  selftest                                   synthetic TIFF round trips
  check-file  --plan --tile --file           download-time semantic check
  build       --data-dir --recipe-dir
  verify      --data-dir --recipe-dir
  stats       --file                         decode one tile, print stats

Pure standard library. build and verify use two different decode/filter
implementations (per-block-row segments vs whole-image-row filter).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from array import array
from pathlib import Path

DATASET_ID = "jrc_glofas_flood_hazard_rp100_water_depth_f32"
SERIES_ID = "rp100_water_depth_f32"
WIDTH = HEIGHT = 11999
BLOCK = 256
BLOCKS_PER_SIDE = (WIDTH + BLOCK - 1) // BLOCK  # 47
NBLOCKS = BLOCKS_PER_SIDE * BLOCKS_PER_SIDE      # 2209
BLOCK_BYTES = BLOCK * BLOCK * 4
NODATA = -9999.0
ND_U32 = struct.unpack("<I", struct.pack("<f", NODATA))[0]
ND_BLOCK = struct.pack("<f", NODATA) * (BLOCK * BLOCK)
ND_ROW = struct.pack("<f", NODATA) * BLOCK

PRIMARY_CAP_BYTES = 1_000_000_000
BUILD_CAP_BYTES = 950_000_000
MIN_VALID = 100_000
MIN_DISTINCT = 100
DOMINANT_MAX_FRACTION = 0.80
HEADER_BYTES = 24576
MASK_BLOCK_BYTES = BLOCK * BLOCK
MASK_WATER = 1                  # Permanent_WaterBodies: 1 = permanent water
MASK_ALLOWED = frozenset((0, 1, 255))   # 255 = GDAL nodata (not water)
WATER_FF = bytes(255 if i == MASK_WATER else 0 for i in range(256))   # decoder A
WATER_01 = bytes(1 if i == MASK_WATER else 0 for i in range(256))     # decoder B
KEEP_01 = bytes(0 if i == MASK_WATER else 1 for i in range(256))      # decoder B

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}

if array("I").itemsize != 4 or array("f").itemsize != 4:
    raise SystemExit("array('I')/array('f') are not 32-bit on this platform")
LITTLE = sys.byteorder == "little"


class LayoutError(ValueError):
    pass


# ------------------------------------------------------------------ TIFF layout

def parse_header(buf: bytes, kind: str = "depth") -> dict:
    """Parse the first IFD; return the layout. Raises LayoutError on anything
    other than the expected GloFAS tile layout. kind="depth": float32 band,
    GDAL_NODATA -9999; kind="mask": Permanent_WaterBodies uint8 band (1 =
    permanent water), GDAL_NODATA 255."""
    if len(buf) < 8 or buf[:4] != b"II*\x00":
        raise LayoutError("not a classic little-endian TIFF (II*\\0)")
    (ifd,) = struct.unpack_from("<I", buf, 4)
    if ifd + 2 > len(buf):
        raise LayoutError(f"IFD offset {ifd} beyond header buffer ({len(buf)} bytes)")
    (n,) = struct.unpack_from("<H", buf, ifd)
    if ifd + 2 + 12 * n + 4 > len(buf):
        raise LayoutError("IFD beyond header buffer")
    tags: dict[int, tuple] = {}
    for i in range(n):
        tag, typ, cnt, voff = struct.unpack_from("<HHII", buf, ifd + 2 + 12 * i)
        size = TYPE_SIZES.get(typ)
        if size is None:
            raise LayoutError(f"tag {tag}: unknown type {typ}")
        nbytes = size * cnt
        start = ifd + 2 + 12 * i + 8 if nbytes <= 4 else voff
        if start + nbytes > len(buf):
            raise LayoutError(f"tag {tag} value beyond header buffer")
        raw = buf[start:start + nbytes]
        if typ == 3:
            tags[tag] = struct.unpack(f"<{cnt}H", raw)
        elif typ == 4:
            tags[tag] = struct.unpack(f"<{cnt}I", raw)
        elif typ == 12:
            tags[tag] = struct.unpack(f"<{cnt}d", raw)
        elif typ == 2:
            tags[tag] = (raw.rstrip(b"\0").decode("latin1"),)
        else:
            tags[tag] = (raw,)
    (next_ifd,) = struct.unpack_from("<I", buf, ifd + 2 + 12 * n)

    def one(tag, default=None):
        if tag not in tags:
            if default is None:
                raise LayoutError(f"required tag {tag} missing")
            return default
        v = tags[tag]
        if len(v) != 1:
            raise LayoutError(f"tag {tag} has {len(v)} values")
        return v[0]

    if kind == "depth":
        want = {256: WIDTH, 257: HEIGHT, 258: 32, 259: 8, 277: 1, 339: 3, 322: BLOCK, 323: BLOCK}
    elif kind == "mask":
        want = {256: WIDTH, 257: HEIGHT, 258: 8, 259: 8, 277: 1, 339: 1, 322: BLOCK, 323: BLOCK}
    else:
        raise ValueError(kind)
    for tag, val in want.items():
        got = one(tag, 1) if (tag == 339 and kind == "mask") else one(tag)
        if got != val:
            raise LayoutError(f"tag {tag} = {got}, expected {val}")
    if one(284, 1) != 1:
        raise LayoutError("PlanarConfiguration != 1")
    if one(317, 1) != 1:
        raise LayoutError("Predictor != 1")
    nod = tags.get(42113)
    want_nod = ("-9999", "-9999.0") if kind == "depth" else ("255",)
    if nod is None or nod[0].strip() not in want_nod:
        raise LayoutError(f"GDAL_NODATA {nod!r} is not {want_nod[0]}")
    offs, cnts = tags.get(324), tags.get(325)
    if offs is None or cnts is None or len(offs) != NBLOCKS or len(cnts) != NBLOCKS:
        raise LayoutError("TileOffsets/TileByteCounts missing or not 2209 entries")
    if 273 in tags or 279 in tags:
        raise LayoutError("strip tags present in a tiled TIFF")
    if next_ifd != 0:
        raise LayoutError("more than one IFD (overviews) not expected")
    tp = tags.get(33922)
    ps = tags.get(33550)
    return {"offsets": list(offs), "counts": list(cnts), "next_ifd": next_ifd,
            "tiepoint_lon": tp[3] if tp else None, "tiepoint_lat": tp[4] if tp else None,
            "pixel_deg": ps[0] if ps else None}


def read_layout(path: Path, kind: str = "depth") -> dict:
    with open(path, "rb") as fh:
        buf = fh.read(HEADER_BYTES)
    lay = parse_header(buf, kind)
    size = path.stat().st_size
    for o, c in zip(lay["offsets"], lay["counts"]):
        if c and o + c > size:
            raise LayoutError(f"block at {o}+{c} beyond file size {size}")
    return lay


def inflate_block(fh, off: int, cnt: int) -> bytes | None:
    """Return the 262,144 raw bytes of one block, or None for an all-nodata block."""
    if cnt == 0:
        return None
    fh.seek(off)
    comp = fh.read(cnt)
    if len(comp) != cnt:
        raise LayoutError(f"short read at {off}")
    raw = zlib.decompress(comp)
    if len(raw) != BLOCK_BYTES:
        raise LayoutError(f"block at {off} inflated to {len(raw)} bytes, expected {BLOCK_BYTES}")
    if raw == ND_BLOCK:
        return None
    return raw


def inflate_mask_block(fh, off: int, cnt: int) -> bytes | None:
    """Return the 65,536 raw bytes of one Permanent_WaterBodies block, or None
    for a sparse block (all nodata = no permanent water)."""
    if cnt == 0:
        return None
    fh.seek(off)
    comp = fh.read(cnt)
    if len(comp) != cnt:
        raise LayoutError(f"short mask read at {off}")
    raw = zlib.decompress(comp)
    if len(raw) != MASK_BLOCK_BYTES:
        raise LayoutError(f"mask block at {off} inflated to {len(raw)} bytes, expected {MASK_BLOCK_BYTES}")
    return raw


# --------------------------------------------- decoder A (build): block segments

def _water_to_nodata(raw: bytes, m: bytes) -> tuple[bytes, bytes]:
    """Decoder A masking, whole-block integer arithmetic: return (raw with
    every permanent-water pixel replaced by the -9999 pattern, raw with every
    NON-water pixel replaced by -9999)."""
    mb = m.translate(WATER_FF)
    ba = bytearray(BLOCK_BYTES)
    for j in range(4):
        ba[j::4] = mb
    msk = int.from_bytes(ba, "little")
    allb = (1 << (8 * BLOCK_BYTES)) - 1
    v = int.from_bytes(raw, "little")
    nd = int.from_bytes(ND_BLOCK, "little")
    keep = ((v & (allb ^ msk)) | (nd & msk)).to_bytes(BLOCK_BYTES, "little")
    water = ((v & msk) | (nd & (allb ^ msk))).to_bytes(BLOCK_BYTES, "little")
    return keep, water


def iter_valid_a(path: Path, lay: dict | None = None, mask_path: Path | None = None,
                 mask_lay: dict | None = None, acc: dict | None = None):
    """Yield array('I') chunks (float32 bit patterns) of the valid pixels in
    raster row-major order, one chunk per block row. Implementation A.
    With mask_path, pixels flagged permanent water (mask value 1) are dropped
    too; acc["water_dropped"] counts valid-depth pixels removed that way."""
    lay = lay or read_layout(path)
    offs, cnts = lay["offsets"], lay["counts"]
    if mask_path is not None:
        mask_lay = mask_lay or read_layout(mask_path, "mask")
    if acc is not None:
        acc.setdefault("water_dropped", 0)
    fm = open(mask_path, "rb") if mask_path is not None else None
    try:
        with open(path, "rb") as fh:
            for br in range(BLOCKS_PER_SIDE):
                rows = min(BLOCK, HEIGHT - br * BLOCK)
                blocks = []
                wblocks = []
                for bc in range(BLOCKS_PER_SIDE):
                    k = br * BLOCKS_PER_SIDE + bc
                    raw = inflate_block(fh, offs[k], cnts[k])
                    if raw is None:
                        continue
                    cols = min(BLOCK, WIDTH - bc * BLOCK)
                    if fm is not None:
                        m = inflate_mask_block(fm, mask_lay["offsets"][k], mask_lay["counts"][k])
                        if m is not None and MASK_WATER in m:
                            raw, wraw = _water_to_nodata(raw, m)
                            aw = array("I")
                            aw.frombytes(wraw)
                            if not LITTLE:
                                aw.byteswap()
                            wblocks.append((cols, aw))
                            if raw == ND_BLOCK:
                                continue
                    a = array("I")
                    a.frombytes(raw)
                    if not LITTLE:
                        a.byteswap()
                    blocks.append((cols, raw, a))
                if acc is not None:
                    for cols, aw in wblocks:
                        for r in range(rows):
                            seg = aw[r * BLOCK:r * BLOCK + cols]
                            acc["water_dropped"] += cols - seg.count(ND_U32)
                out = array("I")
                if not blocks:
                    yield out
                    continue
                ndrow = ND_ROW
                for r in range(rows):
                    base = r * BLOCK
                    for cols, raw, a in blocks:
                        if raw[base * 4:(base + cols) * 4] == ndrow[:cols * 4]:
                            continue
                        seg = a[base:base + cols]
                        if ND_U32 in seg:
                            out.extend([x for x in seg if x != ND_U32])
                        else:
                            out.extend(seg)
                yield out
    finally:
        if fm is not None:
            fm.close()


# ------------------------------------- decoder B (verify): whole image rows

def iter_valid_b(path: Path, lay: dict | None = None, mask_path: Path | None = None,
                 acc: dict | None = None):
    """Independent implementation B: stitch each full 11999-pixel image row
    (depth and, optionally, permanent-water mask) from clipped block rows,
    drop water pixels with itertools.compress and nodata with a C-level filter."""
    import itertools
    lay = lay or read_layout(path)
    offs, cnts = lay["offsets"], lay["counts"]
    nd_row_full = struct.pack("<f", NODATA) * WIDTH
    mlay = read_layout(mask_path, "mask") if mask_path is not None else None
    if acc is not None:
        acc.setdefault("water_dropped", 0)
    fm = open(mask_path, "rb") if mask_path is not None else None
    try:
        with open(path, "rb") as fh:
            for br in range(BLOCKS_PER_SIDE):
                rows = min(BLOCK, HEIGHT - br * BLOCK)
                raws = []
                mraws = []
                for bc in range(BLOCKS_PER_SIDE):
                    k = br * BLOCKS_PER_SIDE + bc
                    cols = min(BLOCK, WIDTH - bc * BLOCK)
                    if fm is not None:
                        if mlay["counts"][k] == 0:
                            mraws.append((cols, None))
                        else:
                            fm.seek(mlay["offsets"][k])
                            mr = zlib.decompress(fm.read(mlay["counts"][k]))
                            if len(mr) != MASK_BLOCK_BYTES:
                                raise LayoutError("bad mask block size")
                            mraws.append((cols, mr))
                    if cnts[k] == 0:
                        raws.append((cols, None))
                        continue
                    fh.seek(offs[k])
                    raw = zlib.decompress(fh.read(cnts[k]))
                    if len(raw) != BLOCK_BYTES:
                        raise LayoutError("bad block size")
                    raws.append((cols, memoryview(raw)))
                out = array("I")
                if all(r is None for _, r in raws):
                    yield out
                    continue
                for r in range(rows):
                    parts = []
                    for cols, mv in raws:
                        if mv is None:
                            parts.append(nd_row_full[:cols * 4])
                        else:
                            parts.append(mv[r * BLOCK * 4:(r * BLOCK + cols) * 4])
                    line = b"".join(parts)
                    if line == nd_row_full:
                        continue
                    a = array("I")
                    a.frombytes(line)
                    if not LITTLE:
                        a.byteswap()
                    if fm is not None:
                        mline = b"".join(b"\xff" * cols if mr is None else mr[r * BLOCK:r * BLOCK + cols]
                                         for cols, mr in mraws)
                        if len(mline) != WIDTH:
                            raise LayoutError("mask row length")
                        if MASK_WATER in mline:
                            wsel = mline.translate(WATER_01)
                            if acc is not None:
                                wa = array("I", itertools.compress(a, wsel))
                                acc["water_dropped"] += len(wa) - wa.count(ND_U32)
                            a = array("I", itertools.compress(a, mline.translate(KEEP_01)))
                    out.extend(filter(ND_U32.__ne__, a))
                yield out
    finally:
        if fm is not None:
            fm.close()


# ------------------------------------------------------------- value statistics

def f32(u: int) -> float:
    return struct.unpack("<f", struct.pack("<I", u))[0]


def value_stats(counter: collections.Counter) -> dict:
    """Statistics over the stored float32 bit patterns of one sample."""
    n = sum(counter.values())
    nonfinite = negative = zero = off_lattice = below_floor = 0
    f16_exact = int_mm = ge10 = ge100 = 0
    vmin = math.inf
    vmax = -math.inf
    for u, c in counter.items():
        if (u & 0x7F800000) == 0x7F800000:
            nonfinite += c
            continue
        v = f32(u)
        if v == 0.0:
            zero += c
        if v < 0.0:
            negative += c
        vmin = min(vmin, v)
        vmax = max(vmax, v)
        k = round(v * 1000.0)
        if f32(struct.unpack("<I", struct.pack("<f", k / 1000.0))[0]) == v:
            int_mm += c
        else:
            off_lattice += c
        if v < 0.1:
            below_floor += c
        if v >= 10.0:
            ge10 += c
        if v >= 100.0:
            ge100 += c
        try:
            if struct.unpack("<e", struct.pack("<e", v))[0] == v:
                f16_exact += c
        except (OverflowError, struct.error):
            pass
    dom = max(counter.values()) if counter else 0
    top = counter.most_common(1)
    return {
        "valid_count": n, "distinct_values": len(counter),
        "nonfinite_count": nonfinite, "negative_count": negative, "zero_count": zero,
        "off_mm_lattice_count": off_lattice, "mm_lattice_count": int_mm,
        "below_0p1_count": below_floor, "ge_10m_count": ge10, "ge_100m_count": ge100,
        "f16_exact_count": f16_exact,
        "dominant_fraction": (dom / n) if n else 1.0,
        "dominant_value": f32(top[0][0]) if top else None,
        "min": vmin if n else None, "max": vmax if n else None,
    }


def degenerate_reason(st: dict) -> str | None:
    if st["nonfinite_count"]:
        return f"{st['nonfinite_count']} non-finite values (NaN/inf fill not expected)"
    if st["negative_count"]:
        return f"{st['negative_count']} negative depths (unexpected fill)"
    if st["zero_count"] > 0.01 * max(st["valid_count"], 1):
        return f"{st['zero_count']} exact-zero depths (> 1%, fill-like)"
    if st["valid_count"] < MIN_VALID:
        return f"only {st['valid_count']} valid pixels (< {MIN_VALID})"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"only {st['distinct_values']} distinct values (< {MIN_DISTINCT})"
    if st["dominant_fraction"] >= DOMINANT_MAX_FRACTION:
        return f"one value fills {st['dominant_fraction']:.3f} of the sample"
    if st["min"] == st["max"]:
        return "constant sample"
    return None


# -------------------------------------------------------------------- plan I/O

def load_plan(recipe_dir: Path, name: str = "sources.tsv") -> list[dict]:
    rows = []
    with open(recipe_dir / name, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip() and not line.startswith("#"):
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    if not rows:
        raise SystemExit("sources.tsv has no rows")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def tile_path(data_dir: Path, row: dict) -> Path:
    return data_dir / "downloads" / DATASET_ID / "RP100" / row["file"]


def mask_path(data_dir: Path, row: dict) -> Path:
    return data_dir / "downloads" / DATASET_ID / "Permanent_WaterBodies" / row["file"]


def load_plans(recipe_dir: Path) -> tuple[list[dict], dict]:
    """Depth plan (sources.tsv) and the matching Permanent_WaterBodies plan
    (sources_pwb.tsv), keyed by tile_id; both must list the same tiles."""
    plan = load_plan(recipe_dir)
    pwb = {r["tile_id"]: r for r in load_plan(recipe_dir, "sources_pwb.tsv")}
    if set(pwb) != {r["tile_id"] for r in plan} or len(pwb) != len(plan):
        raise SystemExit("sources_pwb.tsv does not list exactly the tiles of sources.tsv")
    for t, r in pwb.items():
        if r["file"] != f"{t}_permanent_water.tif":
            raise SystemExit(f"bad mask file name {r['file']}")
    return plan, pwb


def check_mask_file(path: Path, row: dict) -> dict:
    """Semantic check of one downloaded Permanent_WaterBodies tile: pinned size,
    header SHA-256, block count/bytes, every stored block inflates to 65,536
    bytes and holds only the values 0, 1 (permanent water) or 255 (nodata)."""
    size = path.stat().st_size
    if size != int(row["size_bytes"]):
        raise LayoutError(f"{path.name}: size {size} != pinned {row['size_bytes']}")
    with open(path, "rb") as fh:
        hsha = hashlib.sha256(fh.read(HEADER_BYTES)).hexdigest()
    if hsha != row["header_sha256"]:
        raise LayoutError(f"{path.name}: header sha256 {hsha} != pinned {row['header_sha256']}")
    lay = read_layout(path, "mask")
    nonempty = sum(1 for c in lay["counts"] if c)
    comp = sum(lay["counts"])
    if nonempty != int(row["nonempty_blocks"]) or comp != int(row["block_bytes"]):
        raise LayoutError(f"{path.name}: {nonempty} blocks / {comp} bytes, pinned "
                          f"{row['nonempty_blocks']} / {row['block_bytes']}")
    water = 0
    with open(path, "rb") as fh:
        for k, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):
            m = inflate_mask_block(fh, o, c)
            if m is None:
                continue
            bad = set(m) - MASK_ALLOWED
            if bad:
                raise LayoutError(f"{path.name}: block {k} has mask values {sorted(bad)[:5]}")
            water += m.count(MASK_WATER)
    return {"nonempty_blocks": nonempty, "block_bytes": comp, "water_pixels_incl_padding": water}


def check_tile_file(path: Path, row: dict, inflate_all: bool = True) -> dict:
    """Semantic check of one downloaded tile against its plan row."""
    size = path.stat().st_size
    if size != int(row["size_bytes"]):
        raise LayoutError(f"{path.name}: size {size} != pinned {row['size_bytes']}")
    with open(path, "rb") as fh:
        hsha = hashlib.sha256(fh.read(HEADER_BYTES)).hexdigest()
    if hsha != row["header_sha256"]:
        raise LayoutError(f"{path.name}: header sha256 {hsha} != pinned {row['header_sha256']}")
    lay = read_layout(path)
    nonempty = sum(1 for c in lay["counts"] if c)
    comp = sum(lay["counts"])
    if nonempty != int(row["nonempty_blocks"]) or comp != int(row["block_bytes"]):
        raise LayoutError(f"{path.name}: {nonempty} blocks / {comp} bytes, pinned "
                          f"{row['nonempty_blocks']} / {row['block_bytes']}")
    data_blocks = 0
    if inflate_all:
        with open(path, "rb") as fh:
            for o, c in zip(lay["offsets"], lay["counts"]):
                if inflate_block(fh, o, c) is not None:
                    data_blocks += 1
        if data_blocks == 0:
            raise LayoutError(f"{path.name}: every block is nodata")
    return {"nonempty_blocks": nonempty, "data_blocks": data_blocks, "block_bytes": comp}


# ------------------------------------------------------------------ selftest

def make_tiff(width: int, height: int, block: int, grid: list[list[float]],
              sparse: set[int], nodata: str = "-9999", kind: str = "depth", pad=0.0) -> bytes:
    """Synthetic tiled Deflate TIFF (test helper): float32 depth or uint8 mask."""
    fmt, bps, sfmt = ("f", 32, 3) if kind == "depth" else ("B", 8, 1)
    bpr = (width + block - 1) // block
    bpc = (height + block - 1) // block
    blocks = []
    for br in range(bpc):
        for bc in range(bpr):
            k = br * bpr + bc
            if k in sparse:
                blocks.append(b"")
                continue
            vals = []
            for r in range(block):
                for c in range(block):
                    y, x = br * block + r, bc * block + c
                    vals.append(grid[y][x] if y < height and x < width else pad)
            blocks.append(zlib.compress(struct.pack(f"<{len(vals)}{fmt}", *vals)))
    nod = nodata.encode() + b"\0"
    entries = []
    ntags = 13
    ifd_off = 8
    extra = ifd_off + 2 + 12 * ntags + 4
    nb = len(blocks)
    off_arr_at = extra
    cnt_arr_at = off_arr_at + 4 * nb
    nod_at = cnt_arr_at + 4 * nb
    data_at = nod_at + len(nod)
    offsets, counts, pos = [], [], data_at
    for b in blocks:
        offsets.append(pos if b else 0)
        counts.append(len(b))
        pos += len(b)

    def ent(tag, typ, cnt, val):
        entries.append(struct.pack("<HHII", tag, typ, cnt, val) if typ == 4 or cnt * TYPE_SIZES[typ] > 4
                       else struct.pack("<HHIHH", tag, typ, cnt, val, 0))
    ent(256, 3, 1, width)
    ent(257, 3, 1, height)
    ent(258, 3, 1, bps)
    ent(259, 3, 1, 8)
    ent(262, 3, 1, 1)
    ent(277, 3, 1, 1)
    ent(284, 3, 1, 1)
    ent(317, 3, 1, 1)
    ent(322, 3, 1, block)
    ent(323, 3, 1, block)
    entries.append(struct.pack("<HHII", 324, 4, nb, off_arr_at) if nb > 1 else struct.pack("<HHII", 324, 4, 1, offsets[0]))
    entries.append(struct.pack("<HHII", 325, 4, nb, cnt_arr_at) if nb > 1 else struct.pack("<HHII", 325, 4, 1, counts[0]))
    ent(339, 3, 1, sfmt)
    # GDAL_NODATA as 14th? keep 13 tags: replace PhotometricInterpretation slot
    entries[4] = (struct.pack("<HHI", 42113, 2, len(nod)) + nod.ljust(4, b"\0") if len(nod) <= 4
                  else struct.pack("<HHII", 42113, 2, len(nod), nod_at))
    entries.sort(key=lambda e: struct.unpack_from("<H", e)[0])
    hdr = b"II*\x00" + struct.pack("<I", ifd_off) + struct.pack("<H", ntags) + b"".join(entries) + struct.pack("<I", 0)
    assert len(hdr) == extra
    body = struct.pack(f"<{nb}I", *offsets) + struct.pack(f"<{nb}I", *counts) + nod + b"".join(blocks)
    return hdr + body


def cmd_selftest(_args) -> None:
    import random
    import tempfile
    global WIDTH, HEIGHT, BLOCK, BLOCKS_PER_SIDE, NBLOCKS, BLOCK_BYTES, ND_BLOCK, ND_ROW, MASK_BLOCK_BYTES
    saved = (WIDTH, HEIGHT, BLOCK, BLOCKS_PER_SIDE, NBLOCKS, BLOCK_BYTES, ND_BLOCK, ND_ROW, MASK_BLOCK_BYTES)
    try:
        WIDTH = HEIGHT = 37
        BLOCK = 16
        BLOCKS_PER_SIDE = 3
        NBLOCKS = 9
        BLOCK_BYTES = BLOCK * BLOCK * 4
        MASK_BLOCK_BYTES = BLOCK * BLOCK
        ND_BLOCK = struct.pack("<f", NODATA) * (BLOCK * BLOCK)
        ND_ROW = struct.pack("<f", NODATA) * BLOCK
        rng = random.Random(7)
        grid = []
        for y in range(HEIGHT):
            row = []
            for x in range(WIDTH):
                if y < 16 and x >= 16 and x < 32:
                    row.append(NODATA)            # block 1 stored but all nodata
                elif rng.random() < 0.4:
                    row.append(NODATA)
                else:
                    row.append(struct.unpack("<f", struct.pack("<f", rng.randint(100, 25000) / 1000.0))[0])
            grid.append(row)
        sparse = {4}  # block (1,1) sparse: its pixels must be nodata
        for y in range(16, 32):
            for x in range(16, 32):
                grid[y][x] = NODATA
        grid[3][3] = NODATA
        for x in range(WIDTH):
            grid[20][x] = NODATA                  # a full nodata image row
        expect = [v for row in grid for v in row if v != NODATA]
        exp_u = array("I", struct.unpack(f"<{len(expect)}I", struct.pack(f"<{len(expect)}f", *expect)))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.tif"
            p.write_bytes(make_tiff(WIDTH, HEIGHT, BLOCK, grid, sparse))
            lay = read_layout(p)
            assert lay["counts"][4] == 0
            a = array("I")
            for ch in iter_valid_a(p, lay):
                a.extend(ch)
            b = array("I")
            for ch in iter_valid_b(p, lay):
                b.extend(ch)
            assert a == exp_u, "decoder A mismatch"
            assert b == exp_u, "decoder B mismatch"
            st = value_stats(collections.Counter(a))
            assert st["off_mm_lattice_count"] == 0 and st["valid_count"] == len(expect)
            # permanent-water mask: random water pixels (1), nodata 255, some 0,
            # a fully-water stored block (block 0 rows/cols < 16 partly), a
            # sparse mask block, and padding = 1 (water) that must be clipped
            mgrid = []
            for y in range(HEIGHT):
                mgrid.append([1 if rng.random() < 0.3 else rng.choice((255, 255, 0)) for _ in range(WIDTH)])
            for y in range(16, 32):           # block 7 (row 2? no: block (1,0)) fully water
                for x in range(0, 16):
                    mgrid[y][x] = 1
            msparse = {8}                     # bottom-right mask block sparse -> not water
            for y in range(32, HEIGHT):
                for x in range(32, WIDTH):
                    mgrid[y][x] = 255
            mp = Path(td) / "m.tif"
            mp.write_bytes(make_tiff(WIDTH, HEIGHT, BLOCK, mgrid, msparse, nodata="255", kind="mask", pad=1))
            mlay = read_layout(mp, "mask")
            assert mlay["counts"][8] == 0
            mexp = [grid[y][x] for y in range(HEIGHT) for x in range(WIDTH)
                    if grid[y][x] != NODATA and mgrid[y][x] != 1]
            wexp = sum(1 for y in range(HEIGHT) for x in range(WIDTH)
                       if grid[y][x] != NODATA and mgrid[y][x] == 1)
            mexp_u = array("I", struct.unpack(f"<{len(mexp)}I", struct.pack(f"<{len(mexp)}f", *mexp)))
            acc_a, acc_b = {}, {}
            a = array("I")
            for ch in iter_valid_a(p, lay, mask_path=mp, acc=acc_a):
                a.extend(ch)
            b = array("I")
            for ch in iter_valid_b(p, lay, mask_path=mp, acc=acc_b):
                b.extend(ch)
            assert a == mexp_u, "decoder A (masked) mismatch"
            assert b == mexp_u, "decoder B (masked) mismatch"
            assert acc_a["water_dropped"] == wexp == acc_b["water_dropped"], (acc_a, acc_b, wexp)
            assert 0 < wexp and len(mexp) < len(expect)
            prow = {"size_bytes": str(mp.stat().st_size), "nonempty_blocks": "8",
                    "block_bytes": str(sum(mlay["counts"])),
                    "header_sha256": hashlib.sha256(mp.read_bytes()[:HEADER_BYTES]).hexdigest()}
            check_mask_file(mp, prow)
            mgrid[0][0] = 7
            mq = Path(td) / "mbad.tif"
            mq.write_bytes(make_tiff(WIDTH, HEIGHT, BLOCK, mgrid, msparse, nodata="255", kind="mask", pad=1))
            prow["size_bytes"] = str(mq.stat().st_size)
            prow["block_bytes"] = str(sum(read_layout(mq, "mask")["counts"]))
            prow["header_sha256"] = hashlib.sha256(mq.read_bytes()[:HEADER_BYTES]).hexdigest()
            try:
                check_mask_file(mq, prow)
                raise AssertionError("mask value 7 accepted")
            except LayoutError:
                pass
            try:
                read_layout(mp, "depth")
                raise AssertionError("uint8 mask accepted as depth")
            except LayoutError:
                pass
            # padding beyond 37 is 0.0 in the synthetic file: clipping must drop it
            assert st["zero_count"] == 0
            # rejects: predictor 2, wrong nodata
            bad = bytearray(p.read_bytes())
            q = Path(td) / "bad.tif"
            q.write_bytes(make_tiff(WIDTH, HEIGHT, BLOCK, grid, sparse, nodata="nan"))
            try:
                read_layout(q)
                raise AssertionError("nodata=nan accepted")
            except LayoutError:
                pass
            i = bytes(bad).find(struct.pack("<HHI", 317, 3, 1))
            bad[i + 8:i + 10] = struct.pack("<H", 2)
            q.write_bytes(bytes(bad))
            try:
                read_layout(q)
                raise AssertionError("predictor 2 accepted")
            except LayoutError:
                pass
    finally:
        WIDTH, HEIGHT, BLOCK, BLOCKS_PER_SIDE, NBLOCKS, BLOCK_BYTES, ND_BLOCK, ND_ROW, MASK_BLOCK_BYTES = saved
    # lattice / f16 stats on known values
    vals = [0.1, 1.0, 2.557, 6.925, 70.25, 0.5]
    c = collections.Counter(struct.unpack(f"<{len(vals)}I", struct.pack(f"<{len(vals)}f", *vals)))
    st = value_stats(c)
    assert st["off_mm_lattice_count"] == 0 and st["f16_exact_count"] == 3, st  # 1.0, 70.25, 0.5
    c[struct.unpack("<I", struct.pack("<f", 1.0004))[0]] += 1
    assert value_stats(c)["off_mm_lattice_count"] == 1
    print("selftest ok")


# ---------------------------------------------------------- download-time check

def cmd_check_file(args) -> None:
    name = "sources.tsv" if args.kind == "depth" else "sources_pwb.tsv"
    plan = {r["tile_id"]: r for r in load_plan(Path(args.recipe_dir), name)}
    row = plan.get(args.tile)
    if row is None:
        raise SystemExit(f"tile {args.tile} not in {name}")
    path = Path(args.file)
    if args.kind == "mask":
        info = check_mask_file(path, row)
        if row.get("sha256", "-") not in ("", "-"):
            got = sha256_file(path)
            if got != row["sha256"]:
                raise SystemExit(f"{path.name}: sha256 {got} != pinned {row['sha256']}")
        print(f"check_ok mask={args.tile} nonempty_blocks={info['nonempty_blocks']} "
              f"water_pixels_incl_padding={info['water_pixels_incl_padding']}")
        return
    info = check_tile_file(path, row, inflate_all=True)
    if row.get("sha256", "-") not in ("", "-"):
        got = sha256_file(path)
        if got != row["sha256"]:
            raise SystemExit(f"{path.name}: sha256 {got} != pinned {row['sha256']}")
    print(f"check_ok tile={args.tile} nonempty_blocks={info['nonempty_blocks']} "
          f"data_blocks={info['data_blocks']} block_bytes={info['block_bytes']}")


def cmd_check_docs(args) -> None:
    """Semantic checks of the publisher's README, copyright, CHANGELOG and tile index."""
    d = Path(args.dir)
    readme = (d / "README.txt").read_text(encoding="utf-8", errors="replace")
    cpy = (d / "copyright.txt").read_text(encoding="utf-8", errors="replace")
    chg = (d / "CHANGELOG.txt").read_text(encoding="utf-8", errors="replace")
    need = [
        (readme, "Dataset version 2.1.2", "README version 2.1.2"),
        (readme, "Units: meters", "README units"),
        (readme, "Open Data Commons Open Database License", "README A02 license line"),
        (cpy, "Creative Commons Attribution 4.0 International (CC BY 4.0)", "copyright CC BY 4.0 grant"),
        (chg, "V2.1.2 (2026-01-12)", "CHANGELOG V2.1.2 entry"),
    ]
    for text, s, what in need:
        if s not in " ".join(text.split()):
            raise SystemExit(f"FATAL: {what} not found ({s!r}); upstream changed, re-review the recipe")
    gj = json.loads((d / "tile_extents.geojson").read_text(encoding="utf-8"))
    if len(gj.get("features", [])) != 271:
        raise SystemExit("FATAL: tile_extents.geojson does not list 271 tiles")
    names = {f["properties"].get("name") for f in gj["features"]}
    for row in load_plan(Path(args.recipe_dir)):
        nm = row["tile_id"].split("_", 1)[1]
        if nm not in names:
            raise SystemExit(f"FATAL: tile {nm} not in tile_extents.geojson")
    newest = re.findall(r"^V(\d+\.\d+\.\d+) \(", chg, flags=re.M)
    if newest and newest[0] != "2.1.2":
        print(f"WARNING: CHANGELOG newest version is {newest[0]}; the recipe pins 2.1.2 files by "
              f"size/ETag/header sha256 and will fail per file if they were regenerated", file=sys.stderr)
    print("docs_ok version=2.1.2 license=CC-BY-4.0 (copyright.txt) tiles_indexed=271")


def cmd_stats(args) -> None:
    path = Path(args.file)
    cnt = collections.Counter()
    n = 0
    for ch in iter_valid_a(path):
        cnt.update(ch)
        n += len(ch)
    st = value_stats(cnt)
    print(json.dumps(st))


# ---------------------------------------------------------------------- build

def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile_id']}_RP100_depth.f32"


def check_receipts(data_dir: Path, plan: list[dict], name: str = "download_receipts.tsv",
                   path_fn=None) -> dict:
    path_fn = path_fn or tile_path
    rec_path = data_dir / "downloads" / DATASET_ID / name
    if not rec_path.is_file():
        raise SystemExit(f"missing {rec_path}; run download.sh")
    rec = {}
    lines = rec_path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        d = dict(zip(head, line.split("\t")))
        rec[d["tile_id"]] = d
    for row in plan:
        d = rec.get(row["tile_id"])
        if d is None:
            raise SystemExit(f"{row['tile_id']} missing from download receipts")
        if d.get("file") != row["file"]:
            raise SystemExit(f"{row['tile_id']}: receipt file {d.get('file')} != plan {row['file']}")
        if row.get("sha256", "-") not in ("", "-") and d["sha256"] != row["sha256"]:
            raise SystemExit(f"{row['tile_id']}: receipt sha256 != pinned")
        p = path_fn(data_dir, row)
        if not p.is_file() or p.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"{p}: missing or wrong size")
    return rec


def cmd_build(args) -> None:
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    plan, pwb = load_plans(recipe_dir)
    rec = check_receipts(data_dir, plan)
    mrec = check_receipts(data_dir, list(pwb.values()), "download_receipts_pwb.tsv", mask_path)
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    flt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.iterdir():
        old.unlink()
    rows = []
    total = 0
    agg = collections.Counter()
    for row in plan:
        src = tile_path(data_dir, row)
        got = sha256_file(src)
        if got != rec[row["tile_id"]]["sha256"]:
            raise SystemExit(f"{src.name}: sha256 changed since download")
        mrow = pwb[row["tile_id"]]
        msrc = mask_path(data_dir, mrow)
        mgot = sha256_file(msrc)
        if mgot != mrec[row["tile_id"]]["sha256"]:
            raise SystemExit(f"{msrc.name}: sha256 changed since download")
        lay = read_layout(src)
        mlay = read_layout(msrc, "mask")
        acc: dict = {}
        rel = sample_rel(row)
        out = data_dir / rel
        part = out.with_suffix(".part")
        cnt = collections.Counter()
        h = hashlib.sha256()
        n = 0
        with open(part, "wb") as fh:
            for ch in iter_valid_a(src, lay, mask_path=msrc, mask_lay=mlay, acc=acc):
                if not ch:
                    continue
                cnt.update(ch)
                n += len(ch)
                if not LITTLE:
                    ch.byteswap()
                b = ch.tobytes()
                h.update(b)
                fh.write(b)
        st = value_stats(cnt)
        why = degenerate_reason(st)
        if why:
            part.unlink()
            raise SystemExit(f"FATAL {row['tile_id']}: {why}")
        os.replace(part, out)
        total += n * 4
        if total > BUILD_CAP_BYTES:
            raise SystemExit(f"FATAL: primary output {total} exceeds build cap {BUILD_CAP_BYTES}")
        agg.update(cnt)
        r = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": n * 4, "value_count": n,
            "tile_id": row["tile_id"], "source_file": f"RP100/{row['file']}",
            "source_sha256": got, "source_shape": [HEIGHT, WIDTH],
            "mask_file": f"Permanent_WaterBodies/{mrow['file']}", "mask_sha256": mgot,
            "order": ("valid pixels in raster row-major order (north row first, west column first); "
                      "nodata -9999 and permanent-water (mask value 1) pixels dropped"),
            "nodata_dropped": HEIGHT * WIDTH - n - acc["water_dropped"],
            "permanent_water_dropped": acc["water_dropped"],
            "sha256": h.hexdigest(),
        }
        r.update({k: v for k, v in st.items() if k != "valid_count"})
        rows.append(r)
        print(f"sample tile={row['tile_id']} values={n} water_dropped={acc['water_dropped']} distinct={st['distinct_values']} "
              f"min={st['min']} max={st['max']} f16_exact={st['f16_exact_count'] / n:.4f} "
              f"off_lattice={st['off_mm_lattice_count']} below_0.1={st['below_0p1_count']} "
              f"ge10m={st['ge_10m_count']} dominant={st['dominant_value']}@{st['dominant_fraction']:.4f}",
              flush=True)
    with open(idx_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.part", idx_dir / "samples.jsonl")
    ag = value_stats(agg)
    summary = {"sample_count": len(rows), "total_size_bytes": total, "value_count": total // 4,
               "permanent_water_dropped": sum(r["permanent_water_dropped"] for r in rows),
               "aggregate": ag,
               "f16_exact_fraction": ag["f16_exact_count"] / ag["valid_count"],
               "mm_lattice_fraction": ag["mm_lattice_count"] / ag["valid_count"]}
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(rows)} bytes={total} values={total // 4} "
          f"distinct={ag['distinct_values']} min={ag['min']} max={ag['max']} "
          f"f16_exact={summary['f16_exact_fraction']:.4f} mm_lattice={summary['mm_lattice_fraction']:.4f} "
          f"ge10m={ag['ge_10m_count']} ge100m={ag['ge_100m_count']}")


# --------------------------------------------------------------------- verify

def read_manifest_series(recipe_dir: Path) -> tuple[int, int]:
    import tomllib
    m = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    s = [x for x in m["series"] if x["id"] == SERIES_ID]
    if len(s) != 1:
        raise SystemExit("manifest must declare exactly one series " + SERIES_ID)
    return int(s[0]["sample_count"]), int(s[0]["total_size_bytes"])


def cmd_verify(args) -> None:
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    plan, pwb = load_plans(recipe_dir)
    rec = check_receipts(data_dir, plan)
    mrec = check_receipts(data_dir, list(pwb.values()), "download_receipts_pwb.tsv", mask_path)
    idx = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(plan):
        raise SystemExit(f"index has {len(rows)} rows, plan has {len(plan)}")
    by_tile = {r["tile_id"]: r for r in rows}
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    expected_files = {Path(sample_rel(p)).name for p in plan}
    present = {p.name for p in out_dir.iterdir()}
    if present != expected_files:
        raise SystemExit(f"stray/missing sample files: {sorted(present ^ expected_files)[:5]}")
    total = 0
    hashes = set()
    for row in plan:
        r = by_tile.get(row["tile_id"])
        if r is None:
            raise SystemExit(f"{row['tile_id']} missing from index")
        src = tile_path(data_dir, row)
        if sha256_file(src) != rec[row["tile_id"]]["sha256"]:
            raise SystemExit(f"{src.name}: source sha256 changed")
        msrc = mask_path(data_dir, pwb[row["tile_id"]])
        if sha256_file(msrc) != mrec[row["tile_id"]]["sha256"] or r.get("mask_sha256") != mrec[row["tile_id"]]["sha256"]:
            raise SystemExit(f"{msrc.name}: mask sha256 changed or not recorded in the index")
        acc: dict = {}
        sp = data_dir / r["sample_path"]
        if r["sample_path"] != sample_rel(row):
            raise SystemExit(f"{row['tile_id']}: unexpected sample_path")
        size = sp.stat().st_size
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                     ("float_format", "ieee754")):
            if r.get(k) != v:
                raise SystemExit(f"{row['tile_id']}: index {k}={r.get(k)!r}")
        if size != r["sample_size_bytes"] or size != 4 * r["value_count"]:
            raise SystemExit(f"{sp.name}: size {size} vs index {r['sample_size_bytes']}/{r['value_count']}")
        cnt = collections.Counter()
        n = 0
        h = hashlib.sha256()
        with open(sp, "rb") as fh:
            for ch in iter_valid_b(src, mask_path=msrc, acc=acc):
                if not ch:
                    continue
                if LITTLE:
                    b = ch.tobytes()
                else:
                    c2 = array("I", ch)
                    c2.byteswap()
                    b = c2.tobytes()
                got = fh.read(len(b))
                if got != b:
                    raise SystemExit(f"{sp.name}: bytes differ from independent re-decode near value {n}")
                h.update(b)
                cnt.update(ch)
                n += len(ch)
            if fh.read(1):
                raise SystemExit(f"{sp.name}: trailing bytes beyond re-decoded values")
        if n != r["value_count"] or h.hexdigest() != r["sha256"]:
            raise SystemExit(f"{sp.name}: count/sha mismatch")
        if acc["water_dropped"] != r["permanent_water_dropped"] or \
                n + acc["water_dropped"] + r["nodata_dropped"] != HEIGHT * WIDTH:
            raise SystemExit(f"{sp.name}: permanent-water/nodata drop counts disagree with the index")
        # stats from the stored float32 file itself
        stored = array("f")
        with open(sp, "rb") as fh:
            stored.frombytes(fh.read())
        if not LITTLE:
            stored.byteswap()
        smin, smax = min(stored), max(stored)
        del stored
        st = value_stats(cnt)
        why = degenerate_reason(st)
        if why:
            raise SystemExit(f"{sp.name}: {why}")
        if NODATA in (smin, smax) or smin != r["min"] or smax != r["max"] or st["min"] != smin:
            raise SystemExit(f"{sp.name}: min/max {smin}/{smax} vs index {r['min']}/{r['max']}")
        for k in ("distinct_values", "off_mm_lattice_count", "f16_exact_count", "below_0p1_count",
                  "ge_10m_count", "ge_100m_count", "mm_lattice_count", "zero_count", "nonfinite_count",
                  "dominant_fraction"):
            if st[k] != r[k]:
                raise SystemExit(f"{sp.name}: {k} {st[k]} != index {r[k]}")
        if r["sha256"] in hashes:
            raise SystemExit(f"{sp.name}: duplicate sample content")
        hashes.add(r["sha256"])
        total += size
        print(f"verified tile={row['tile_id']} values={n} water_dropped={acc['water_dropped']} min={smin} max={smax} "
              f"distinct={st['distinct_values']}", flush=True)
    if total > PRIMARY_CAP_BYTES:
        raise SystemExit(f"primary total {total} exceeds 1 GB cap")
    msc, mtot = read_manifest_series(recipe_dir)
    if msc != len(rows) or mtot != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {msc}/{mtot} != realized {len(rows)}/{total}")
    print(f"verify_ok samples={len(rows)} bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-file")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--tile", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--kind", choices=("depth", "mask"), default="depth")
    p = sub.add_parser("check-docs")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--dir", required=True)
    p = sub.add_parser("stats")
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-file": cmd_check_file, "check-docs": cmd_check_docs, "stats": cmd_stats,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
