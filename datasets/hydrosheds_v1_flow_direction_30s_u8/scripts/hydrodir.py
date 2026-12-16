#!/usr/bin/env python3
"""HydroSHEDS v1 30 arc-second flow direction (DIR) -> raw uint8 valid-cell streams.

Pure standard-library Python, adapted from the accepted sibling recipe
datasets/hydrosheds_v1_flow_accumulation_30s_u32/scripts/hydroacc.py (same
tiled LZW GeoTIFF container, here at BitsPerSample 8). Subcommands:

  selftest                 round-trip synthetic TIFF-LZW streams and synthetic
                           tiled 8-bit GeoTIFFs (junk edge padding, nodata,
                           predictor 1/2, compression 1/5) packed in a stored
                           ZIP through the exact region decoder used by build;
                           also checks that an out-of-alphabet code is fatal
  check-zip ZIP REGION     validate one downloaded zip (member list, stored
                           method, member size/CRC32, pinned GeoTIFF layout,
                           decode of the largest tile); used by download.sh
  build                    decode the six pinned local zips into one sample per
                           region + index + ingest stats

Only local files are read; all network I/O lives in download.sh. The
independent re-derivation lives in verify_hydrodir.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import random
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "hydrosheds_v1_flow_direction_30s_u8"
SERIES_ID = "dir_30s_valid_cells_u8"
NODATA = 255
NODATA_STR = "255"
# D8 codes (TechDoc v1.4 section 5.3): 1=E 2=SE 4=S 8=SW 16=W 32=NW 64=N 128=NE;
# 0 = sink / outlet to the ocean (and inland endorheic sinks).
DIRECTION_CODES = (1, 2, 4, 8, 16, 32, 64, 128)
VALID_CODES = (0,) + DIRECTION_CODES
_KEEP_SET = bytes(VALID_CODES) + bytes([NODATA])
_NODATA_B = bytes([NODATA])
PIXEL_DEG = 1.0 / 120.0
PDF_MEMBER = "HydroSHEDS_TechDoc_v1_4.pdf"
PDF_SIZE = 475_736
PDF_CRC = 0x18E9CB12
MAX_CODE_FRACTION = 0.80

# Pinned per-region facts (HEAD + 64 KB tail range GET of each zip + IFD range
# GETs via discover.sh / probe_layout.py, 2026-12-16). sha1 = Backblaze
# x-bz-content-sha1 of the whole zip. acc_valid = realized valid-cell count of
# the accepted ACC sibling on the same 30 s grid (cross-check only).
def _members(region: str) -> list[str]:
    return [f"hyd_{region}_dir_30s.tif", PDF_MEMBER]


REGIONS: dict[str, dict] = {
    "af": dict(zip_size=14_601_343, sha1="a61f55c56f88bce83105a9cee0622bab89eebdb8",
               tif_size=14_125_343, crc=0x5A581155, width=8880, height=8760,
               lon0=-19.0, lat0=38.0, tiles=4830, acc_valid=36_805_018, members=_members("af")),
    "as": dict(zip_size=12_215_300, sha1="b381e8ca9ad168251a15a949bfe657e29a3cc193",
               tif_size=11_739_300, crc=0x91998FA6, width=11400, height=6840,
               lon0=57.0, lat0=57.0, tiles=4860, acc_valid=30_269_829, members=_members("as")),
    "au": dict(zip_size=7_179_698, sha1="d842e6513e08b1ada21f93201e46f34bc647bff8",
               tif_size=6_703_698, crc=0x55A7966A, width=10320, height=9720,
               lon0=94.0, lat0=25.0, tiles=6156, acc_valid=14_066_119, members=_members("au")),
    "eu": dict(zip_size=12_603_455, sha1="8cdef70bd90f44368c70bef6c68668ac1d666a67",
               tif_size=12_127_455, crc=0xE8791EF7, width=11400, height=8640,
               lon0=-25.0, lat0=84.0, tiles=6120, acc_valid=31_985_951, members=_members("eu")),
    "na": dict(zip_size=10_475_242, sha1="06b72a5502fb25dedc9c028a9754b1f6d3717f1b",
               tif_size=9_999_242, crc=0xC825A508, width=10320, height=6960,
               lon0=-138.0, lat0=63.0, tiles=4455, acc_valid=25_670_141, members=_members("na")),
    "sa": dict(zip_size=9_349_529, sha1="592b9e2fe001589e0ae6df0c713abba8fb067a04",
               tif_size=8_873_529, crc=0x09A49AD9, width=7320, height=8520,
               lon0=-93.0, lat0=15.0, tiles=3886, acc_valid=22_340_069, members=_members("sa")),
}
REGION_ORDER = ["af", "as", "au", "eu", "na", "sa"]


def zip_name(region: str) -> str:
    return f"hyd_{region}_dir_30s.zip"


def tif_name(region: str) -> str:
    return f"hyd_{region}_dir_30s.tif"


def sample_name(region: str) -> str:
    return f"hyd_{region}_dir_30s.bin"


# TIFF tag ids
T_WIDTH, T_LENGTH, T_BPS, T_COMPRESSION, T_PHOTOMETRIC = 256, 257, 258, 259, 262
T_STRIP_OFFSETS, T_SPP, T_PLANAR, T_PREDICTOR = 273, 277, 284, 317
T_TILE_WIDTH, T_TILE_LENGTH, T_TILE_OFFSETS, T_TILE_BYTE_COUNTS = 322, 323, 324, 325
T_SAMPLE_FORMAT = 339
T_PIXEL_SCALE, T_TIEPOINT, T_GDAL_NODATA = 33550, 33922, 42113

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


# --------------------------------------------------------------------------
# TIFF-LZW (Compression=5): MSB-first codes, 256=Clear, 257=EOI, first free
# code 258, 9..12-bit codes with "early change".
# --------------------------------------------------------------------------
_BASE_TABLE = [bytes([i]) for i in range(256)] + [b"", b""]


def lzw_decode(data: bytes, expected_len: int) -> bytes:
    """Decode one TIFF-LZW tile. Requires an EOI code and exact output size."""
    table = list(_BASE_TABLE)
    out = bytearray()
    n = len(data)
    pos = 0
    acc = 0
    nbits = 0
    width = 9
    limit = 511
    prev = b""
    saw_eoi = False
    while True:
        while nbits < width:
            if pos >= n:
                break
            acc = (acc << 8) | data[pos]
            pos += 1
            nbits += 8
        if nbits < width:
            break
        nbits -= width
        code = acc >> nbits
        acc &= (1 << nbits) - 1
        if code == 256:
            table = list(_BASE_TABLE)
            width = 9
            limit = 511
            prev = b""
            continue
        if code == 257:
            saw_eoi = True
            break
        size = len(table)
        if not prev:
            if code >= 256:
                raise ValueError(f"LZW: first code after clear is {code}")
            entry = table[code]
        elif code < size:
            entry = table[code]
            if size < 4096:
                table.append(prev + entry[:1])
        elif code == size and size < 4096:
            entry = prev + prev[:1]
            table.append(entry)
        else:
            raise ValueError(f"LZW: invalid code {code} with table size {size}")
        out += entry
        prev = entry
        if len(table) >= limit and width < 12:
            width += 1
            limit = (1 << width) - 1
    if not saw_eoi:
        raise ValueError("LZW: tile ended without EOI code")
    if len(out) != expected_len:
        raise ValueError(f"LZW: decoded {len(out)} bytes, expected {expected_len}")
    if pos < n - 1:
        raise ValueError(f"LZW: {n - pos} unused bytes after EOI")
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF-LZW encoder (early change); selftest only."""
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

    def reset() -> tuple[dict, int, int]:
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
# Stored ZIP member access and classic little-endian TIFF parsing
# --------------------------------------------------------------------------
def stored_member(zip_path: Path, member: str) -> tuple[int, int, int]:
    """Return (data_offset, size, crc) of a STORED member, via zipfile + local header."""
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(member)
        if info.compress_type != zipfile.ZIP_STORED:
            raise ValueError(f"{zip_path.name}:{member}: compress_type {info.compress_type}, expected stored")
        if info.compress_size != info.file_size:
            raise ValueError(f"{zip_path.name}:{member}: stored sizes differ")
        hdr_off = info.header_offset
    with open(zip_path, "rb") as fh:
        fh.seek(hdr_off)
        lh = fh.read(30)
    sig, _ver, _flag, meth, _t, _d, _crc, _cs, _us, fnl, exl = struct.unpack("<IHHHHHIIIHH", lh)
    if sig != 0x04034B50 or meth != 0:
        raise ValueError(f"{zip_path.name}:{member}: bad local header")
    return hdr_off + 30 + fnl + exl, info.file_size, info.CRC


class MemberReader:
    def __init__(self, path: Path, base: int, size: int):
        self.fh = open(path, "rb")
        self.base = base
        self.size = size

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or off + n > self.size:
            raise ValueError(f"TIFF read [{off}, {off + n}) outside member of {self.size} bytes")
        self.fh.seek(self.base + off)
        b = self.fh.read(n)
        if len(b) != n:
            raise ValueError("short read")
        return b

    def close(self) -> None:
        self.fh.close()


def parse_ifd(rd, name: str) -> tuple[dict, int]:
    head = rd.read(0, 8)
    if head[:4] != b"II*\x00":
        raise ValueError(f"{name}: not a classic little-endian TIFF (magic {head[:4]!r})")
    (ifd_off,) = struct.unpack_from("<I", head, 4)
    (count,) = struct.unpack("<H", rd.read(ifd_off, 2))
    body = rd.read(ifd_off + 2, 12 * count + 4)
    tags: dict[int, tuple] = {}
    for i in range(count):
        tag, typ, n, _raw = struct.unpack_from("<HHII", body, 12 * i)
        if typ not in TYPE_SIZES:
            raise ValueError(f"{name}: tag {tag} has unknown type {typ}")
        nbytes = TYPE_SIZES[typ] * n
        data = body[12 * i + 8 : 12 * i + 8 + nbytes] if nbytes <= 4 else rd.read(_raw, nbytes)
        if typ == 2:
            tags[tag] = (data.rstrip(b"\x00").decode("ascii", "replace"),)
        elif typ in TYPE_FMT:
            tags[tag] = struct.unpack(f"<{n}{TYPE_FMT[typ]}", data)
        else:
            tags[tag] = (data,)
    (next_ifd,) = struct.unpack_from("<I", body, 12 * count)
    return tags, next_ifd


def read_layout(rd, name: str, spec: dict | None) -> dict:
    """Read every layout-relevant tag from the IFD; fail on anything unexpected.

    Real files must be BitsPerSample 8, SampleFormat 1, Compression 5 (LZW),
    Predictor 1 and GDAL_NODATA 255 (the pinned spec enforces compression and
    predictor); the synthetic self-test also exercises compression 1 and
    predictor 2 with spec=None.
    """
    tags, next_ifd = parse_ifd(rd, name)

    def one(tag: int, label: str, default=None):
        if tag not in tags:
            if default is None:
                raise ValueError(f"{name}: missing {label} tag {tag}")
            return default
        vals = tags[tag]
        if len(vals) != 1:
            raise ValueError(f"{name}: {label} has {len(vals)} values")
        return vals[0]

    if next_ifd != 0:
        raise ValueError(f"{name}: unexpected second IFD at {next_ifd} (overviews not supported)")
    lay = dict(
        width=one(T_WIDTH, "ImageWidth"),
        height=one(T_LENGTH, "ImageLength"),
        spp=one(T_SPP, "SamplesPerPixel", 1),
        compression=one(T_COMPRESSION, "Compression", 1),
        predictor=one(T_PREDICTOR, "Predictor", 1),
        planar=one(T_PLANAR, "PlanarConfiguration", 1),
        sample_format=one(T_SAMPLE_FORMAT, "SampleFormat", 1),
    )
    bps = tags.get(T_BPS, (1,))
    if any(b != 8 for b in bps) or len(bps) != lay["spp"]:
        raise ValueError(f"{name}: BitsPerSample {bps}, expected 8")
    lay["bits_per_sample"] = 8
    if lay["spp"] != 1 or lay["planar"] != 1:
        raise ValueError(f"{name}: SamplesPerPixel {lay['spp']} / Planar {lay['planar']} unsupported")
    if lay["sample_format"] != 1:
        raise ValueError(f"{name}: SampleFormat {lay['sample_format']}, expected 1 (unsigned int)")
    if lay["compression"] not in (1, 5):
        raise ValueError(f"{name}: Compression {lay['compression']} unsupported (1 or 5 only)")
    if lay["predictor"] not in (1, 2):
        raise ValueError(f"{name}: Predictor {lay['predictor']} unsupported (1 or 2 only)")
    if T_STRIP_OFFSETS in tags or T_TILE_OFFSETS not in tags:
        raise ValueError(f"{name}: strip layout unsupported; tiled GeoTIFF expected")
    lay["tile_w"] = one(T_TILE_WIDTH, "TileWidth")
    lay["tile_h"] = one(T_TILE_LENGTH, "TileLength")
    if lay["tile_w"] % 16 or lay["tile_h"] % 16 or lay["tile_w"] <= 0 or lay["tile_h"] <= 0:
        raise ValueError(f"{name}: tile size {lay['tile_w']}x{lay['tile_h']} not a multiple of 16")
    lay["tiles_across"] = -(-lay["width"] // lay["tile_w"])
    lay["tiles_down"] = -(-lay["height"] // lay["tile_h"])
    offs = list(tags[T_TILE_OFFSETS])
    cnts = list(tags.get(T_TILE_BYTE_COUNTS, ()))
    ntiles = lay["tiles_across"] * lay["tiles_down"]
    if len(offs) != ntiles or len(cnts) != ntiles:
        raise ValueError(f"{name}: {len(offs)} offsets / {len(cnts)} counts, expected {ntiles} tiles")
    for o, c in zip(offs, cnts):
        if c <= 0 or o + c > rd.size:
            raise ValueError(f"{name}: tile [{o}, {o + c}) outside member")
    lay["offsets"] = offs
    lay["counts"] = cnts
    nod = tags.get(T_GDAL_NODATA, ("",))[0]
    if str(nod).strip() != NODATA_STR:
        raise ValueError(f"{name}: GDAL_NODATA {nod!r}, expected {NODATA_STR!r}")
    scale = tags.get(T_PIXEL_SCALE)
    tie = tags.get(T_TIEPOINT)
    if scale is None or tie is None or len(tie) != 6:
        raise ValueError(f"{name}: missing ModelPixelScale/ModelTiepoint")
    if abs(scale[0] - PIXEL_DEG) > 1e-9 or abs(scale[1] - PIXEL_DEG) > 1e-9:
        raise ValueError(f"{name}: pixel scale {scale[:2]}, expected 1/120 degree")
    if tie[0] != 0 or tie[1] != 0:
        raise ValueError(f"{name}: tiepoint raster coords {tie[:2]}, expected (0, 0)")
    lay["lon0"], lay["lat0"] = tie[3], tie[4]
    if spec is not None:
        if lay["compression"] != 5 or lay["predictor"] != 1:
            raise ValueError(f"{name}: compression/predictor {lay['compression']}/{lay['predictor']}, pinned 5/1")
        if (lay["tile_w"], lay["tile_h"]) != (128, 128):
            raise ValueError(f"{name}: tile size {lay['tile_w']}x{lay['tile_h']}, pinned 128x128")
        for key in ("width", "height"):
            if lay[key] != spec[key]:
                raise ValueError(f"{name}: {key} {lay[key]}, pinned {spec[key]}")
        if ntiles != spec["tiles"]:
            raise ValueError(f"{name}: {ntiles} tiles, pinned {spec['tiles']}")
        if abs(lay["lon0"] - spec["lon0"]) > 1e-6 or abs(lay["lat0"] - spec["lat0"]) > 1e-6:
            raise ValueError(f"{name}: origin ({lay['lon0']}, {lay['lat0']}), pinned ({spec['lon0']}, {spec['lat0']})")
    return lay


# --------------------------------------------------------------------------
# Tile decode + valid-cell extraction (row-major over the full raster)
# --------------------------------------------------------------------------
def decode_tile(raw: bytes, lay: dict) -> bytes:
    nbytes = lay["tile_w"] * lay["tile_h"]
    if lay["compression"] == 5:
        buf = lzw_decode(raw, nbytes)
    else:
        if len(raw) != nbytes:
            raise ValueError(f"uncompressed tile has {len(raw)} bytes, expected {nbytes}")
        buf = bytes(raw)
    if lay["predictor"] == 2:
        tw = lay["tile_w"]
        arr = bytearray(buf)
        for r in range(lay["tile_h"]):
            base = r * tw
            acc = arr[base]
            for i in range(base + 1, base + tw):
                acc = (acc + arr[i]) & 0xFF
                arr[i] = acc
        buf = bytes(arr)
    return buf


def empty_stats() -> dict:
    return {"valid": 0, "nodata": 0, "cells": 0, "code_counts": [0] * len(VALID_CODES), "pad_values": []}


def decode_band(path: Path, base: int, size: int, lay: dict, ty: int) -> tuple[bytes, dict]:
    """Decode tile row ty; return the valid cells of its pixel rows (row-major) + stats."""
    rd = MemberReader(path, base, size)
    try:
        tw, th, W, H = lay["tile_w"], lay["tile_h"], lay["width"], lay["height"]
        ta = lay["tiles_across"]
        tiles = []
        for tx in range(ta):
            k = ty * ta + tx
            tiles.append(decode_tile(rd.read(lay["offsets"][k], lay["counts"][k]), lay))
    finally:
        rd.close()
    out = bytearray()
    rows = min(th, H - ty * th)
    nodata = 0
    pad = set()
    last_cols = W - (ta - 1) * tw
    for r in range(th):
        if r >= rows:  # bottom padding rows (outside the raster): cropped
            for t in tiles:
                pad.update(t[r * tw : (r + 1) * tw])
            continue
        parts = [tiles[tx][r * tw : r * tw + tw] for tx in range(ta - 1)]
        last = tiles[ta - 1][r * tw : r * tw + tw]
        parts.append(last[:last_cols])
        if last_cols < tw:
            pad.update(last[last_cols:])
        row = b"".join(parts)
        if len(row) != W:
            raise ValueError("row assembly length mismatch")
        bad = row.translate(None, _KEEP_SET)
        if bad:
            raise ValueError(f"tile row {ty} pixel row {r}: out-of-alphabet DIR code {bad[0]} "
                             f"(allowed {VALID_CODES} + nodata {NODATA})")
        nd = row.count(_NODATA_B)
        nodata += nd
        out += row if nd == 0 else row.translate(None, _NODATA_B)
    st = empty_stats()
    blob = bytes(out)
    st["valid"] = len(blob)
    st["nodata"] = nodata
    st["cells"] = rows * W
    st["code_counts"] = [blob.count(bytes([c])) for c in VALID_CODES]
    st["pad_values"] = sorted(pad)
    if sum(st["code_counts"]) != st["valid"]:
        raise ValueError("code histogram does not cover every kept cell")
    return blob, st


def merge_stats(acc: dict, st: dict) -> None:
    for k in ("valid", "nodata", "cells"):
        acc[k] += st[k]
    for i, c in enumerate(st["code_counts"]):
        acc["code_counts"][i] += c
    acc["pad_values"] = sorted(set(acc["pad_values"]) | set(st["pad_values"]))


def _band_job(args):
    return decode_band(*args)


BAND_TIMEOUT_S = 1800  # a tile row decodes in seconds; fail loudly instead of hanging


def make_pool(workers: int):
    """One fork-context pool per run (created before any helper threads exist)."""
    return multiprocessing.get_context("fork").Pool(workers) if workers > 1 else None


def ordered_map(pool, fn, jobs):
    """Yield fn(job) in job order, serially or on the pool, with a per-result timeout."""
    if pool is None:
        for job in jobs:
            yield fn(job)
        return
    it = pool.imap(fn, jobs, chunksize=1)
    for _ in range(len(jobs)):
        yield it.next(timeout=BAND_TIMEOUT_S)


def decode_region(path: Path, member: str, spec: dict | None, out_fh, pool) -> dict:
    """Decode one stored GeoTIFF member; stream valid cells to out_fh; return stats."""
    base, size, _crc = stored_member(path, member)
    rd = MemberReader(path, base, size)
    try:
        lay = read_layout(rd, f"{path.name}:{member}", spec)
    finally:
        rd.close()
    sha = hashlib.sha256()
    acc = empty_stats()
    jobs = [(path, base, size, lay, ty) for ty in range(lay["tiles_down"])]
    for blob, st in ordered_map(pool, _band_job, jobs):
        out_fh.write(blob)
        sha.update(blob)
        merge_stats(acc, st)
    if acc["cells"] != lay["width"] * lay["height"] or acc["valid"] + acc["nodata"] != acc["cells"]:
        raise ValueError(f"{member}: cell accounting mismatch {acc}")
    acc["sha256"] = sha.hexdigest()
    acc["layout"] = {k: v for k, v in lay.items() if k not in ("offsets", "counts")}
    return acc


def code_fractions(st: dict) -> dict:
    v = st["valid"]
    return {str(c): (n / v if v else 0.0) for c, n in zip(VALID_CODES, st["code_counts"])}


def check_semantics(st: dict, name: str, spec: dict | None) -> list[str]:
    """Fatal checks on one region; returns non-fatal notes."""
    notes = []
    if st["valid"] < 1_000_000:
        raise ValueError(f"{name}: only {st['valid']} valid cells")
    if st["nodata"] > 0.9 * st["cells"]:
        raise ValueError(f"{name}: more than 90% nodata")
    counts = dict(zip(VALID_CODES, st["code_counts"]))
    missing = [c for c in DIRECTION_CODES if counts[c] == 0]
    if missing:
        raise ValueError(f"{name}: direction codes {missing} never occur (degenerate)")
    top_code, top = max(counts.items(), key=lambda kv: kv[1])
    if top >= MAX_CODE_FRACTION * st["valid"]:
        raise ValueError(f"{name}: code {top_code} fills {top / st['valid']:.2%} of valid cells (>= 80%)")
    if spec is not None and spec.get("acc_valid"):
        ref = spec["acc_valid"]
        if abs(st["valid"] - ref) > 0.01 * ref:
            raise ValueError(f"{name}: {st['valid']} valid cells vs {ref} in the ACC sibling (>1% off: nodata/crop bug?)")
        if st["valid"] != ref:
            notes.append(f"valid_cells_differ_from_acc_by={st['valid'] - ref}")
    return notes


def worker_count() -> int:
    env = os.environ.get("HYDRODIR_WORKERS")
    if env:
        return max(1, int(env))
    return max(1, min(24, (os.cpu_count() or 1)))


# --------------------------------------------------------------------------
# Synthetic input for self-tests (shared with verify_hydrodir.py)
# --------------------------------------------------------------------------
PAD_JUNK = 0x77  # deliberately out-of-alphabet: an uncropped pad cell would be fatal


def make_synthetic_tiff(raster: bytes, W: int, H: int, tw: int, th: int,
                        compression: int, predictor: int, lon0: float, lat0: float,
                        clear_every: int | None = None) -> bytes:
    ta, td = -(-W // tw), -(-H // th)
    blobs = []
    for ty in range(td):
        for tx in range(ta):
            tile = bytearray(tw * th)
            for r in range(th):
                for c in range(tw):
                    y, x = ty * th + r, tx * tw + c
                    tile[r * tw + c] = raster[y * W + x] if (y < H and x < W) else PAD_JUNK
            if predictor == 2:
                for r in range(th):
                    for c in range(tw - 1, 0, -1):
                        i = r * tw + c
                        tile[i] = (tile[i] - tile[i - 1]) & 0xFF
            raw = bytes(tile)
            blobs.append(lzw_encode(raw, clear_every) if compression == 5 else raw)
    entries = []  # (tag, type, values)

    def add(tag, typ, vals):
        entries.append((tag, typ, vals))

    add(T_WIDTH, 4, [W]); add(T_LENGTH, 4, [H]); add(T_BPS, 3, [8])
    add(T_COMPRESSION, 3, [compression]); add(T_PHOTOMETRIC, 3, [1]); add(T_SPP, 3, [1])
    add(T_PLANAR, 3, [1]); add(T_PREDICTOR, 3, [predictor]); add(T_TILE_WIDTH, 3, [tw])
    add(T_TILE_LENGTH, 3, [th]); add(T_TILE_OFFSETS, 4, None); add(T_TILE_BYTE_COUNTS, 4, [len(b) for b in blobs])
    add(T_SAMPLE_FORMAT, 3, [1]); add(T_PIXEL_SCALE, 12, [PIXEL_DEG, PIXEL_DEG, 0.0])
    add(T_TIEPOINT, 12, [0.0, 0.0, 0.0, lon0, lat0, 0.0]); add(T_GDAL_NODATA, 2, NODATA_STR.encode() + b"\x00")
    entries.sort(key=lambda e: e[0])
    ifd_off = 8
    ifd_len = 2 + 12 * len(entries) + 4
    cursor = ifd_off + ifd_len
    extra = bytearray()
    ext_items = {}
    for tag, typ, vals in entries:
        if tag == T_TILE_OFFSETS:
            nbytes = 4 * len(blobs)
        elif typ == 2:
            nbytes = len(vals)
        else:
            nbytes = TYPE_SIZES[typ] * len(vals)
        if nbytes > 4:
            ext_items[tag] = cursor + len(extra)
            extra += b"\x00" * (nbytes + (nbytes & 1))
    data_start = cursor + len(extra)
    offsets = [0] * len(blobs)
    data = bytearray()
    # tile data in reverse order to exercise non-monotone offsets
    for k in reversed(range(len(blobs))):
        offsets[k] = data_start + len(data)
        data += blobs[k]
    body = bytearray()
    body += struct.pack("<H", len(entries))
    for tag, typ, vals in entries:
        if tag == T_TILE_OFFSETS:
            vals = offsets
        payload = vals if typ == 2 else struct.pack(f"<{len(vals)}{TYPE_FMT[typ]}", *vals)
        count = len(vals)
        if len(payload) <= 4:
            body += struct.pack("<HHI", tag, typ, count) + payload.ljust(4, b"\x00")
        else:
            off = ext_items[tag]
            body += struct.pack("<HHII", tag, typ, count, off)
            rel = off - cursor
            extra[rel : rel + len(payload)] = payload
    body += struct.pack("<I", 0)
    return b"II*\x00" + struct.pack("<I", ifd_off) + bytes(body) + bytes(extra) + bytes(data)


def synthetic_case(seed: int, W: int, H: int, tw: int, th: int, compression: int, predictor: int,
                   clear_every: int | None = None, bad_code: int | None = None) -> tuple[bytes, bytes, int]:
    """Return (tiff bytes, expected valid stream, expected nodata count).

    Rasters mimic DIR: runs of a few dominant directions, scattered sinks (0),
    an ocean block of nodata and isolated nodata cells. bad_code, if given, is
    planted once inside the raster (must make the decoder fail).
    """
    rng = random.Random(seed)
    raster = bytearray()
    cur = rng.choice(DIRECTION_CODES)
    for y in range(H):
        for x in range(W):
            if x < W // 5 or (y > H * 2 // 3 and x > W // 2) or rng.random() < 0.03:
                raster.append(NODATA)
                continue
            if rng.random() < 0.3:
                cur = rng.choice(DIRECTION_CODES)
            raster.append(0 if rng.random() < 0.02 else cur)
    if bad_code is not None:
        raster[(H // 2) * W + W // 3] = bad_code
    tiff = make_synthetic_tiff(bytes(raster), W, H, tw, th, compression, predictor, -19.0, 38.0, clear_every)
    valid = bytes(raster).translate(None, _NODATA_B)
    return tiff, valid, len(raster) - len(valid)


def make_synthetic_zip(path: Path, member: str, tiff: bytes) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(member, tiff)
        zf.writestr(PDF_MEMBER, b"%PDF-1.4 synthetic\n")


SELFTEST_CASES = [  # (W, H, tw, th, compression, predictor, clear_every)
    (37, 21, 16, 16, 5, 1, None),
    (50, 33, 32, 16, 5, 2, 11),
    (16, 16, 16, 16, 1, 1, None),
    (45, 40, 16, 32, 1, 2, None),
    (130, 70, 32, 32, 5, 1, 29),
]


def cmd_selftest(_args) -> int:
    import tempfile

    rng = random.Random(7)
    cases = [b"", b"a", b"abababababababab", b"\x00" * 70000, bytes(rng.randrange(256) for _ in range(20000)),
             bytes(rng.choice(b"\x00\x01\x02\x04\x40\xff") for _ in range(16384))]
    n = 0
    for c in cases:
        for ce in (None, 37):
            enc = lzw_encode(c, ce)
            if lzw_decode(enc, len(c)) != c:
                raise AssertionError(f"LZW round trip failed len={len(c)} clear_every={ce}")
            n += 1
    try:
        lzw_decode(lzw_encode(b"abcabcabc")[:-2], 9)
        raise AssertionError("truncated LZW stream accepted")
    except ValueError:
        pass
    member = "hyd_xx_dir_30s.tif"
    with tempfile.TemporaryDirectory(prefix="hydrodir_selftest_") as td:
        for i, (W, H, tw, th, comp, pred, ce) in enumerate(SELFTEST_CASES):
            tiff, valid, nod = synthetic_case(100 + i, W, H, tw, th, comp, pred, ce)
            zp = Path(td) / f"syn{i}.zip"
            make_synthetic_zip(zp, member, tiff)
            outp = Path(td) / f"syn{i}.bin"
            pool = make_pool(1 if i % 2 == 0 else 2)
            try:
                with open(outp, "wb") as fh:
                    st = decode_region(zp, member, None, fh, pool)
            finally:
                if pool is not None:
                    pool.terminate()
                    pool.join()
            got = outp.read_bytes()
            if got != valid or st["valid"] != len(valid) or st["nodata"] != nod:
                raise AssertionError(f"synthetic GeoTIFF case {i} mismatch")
            if _NODATA_B in got:
                raise AssertionError("nodata leaked")
            want_counts = [valid.count(bytes([c])) for c in VALID_CODES]
            if st["code_counts"] != want_counts:
                raise AssertionError(f"synthetic case {i}: code histogram mismatch")
            if (W % tw or H % th) and st["pad_values"] != [PAD_JUNK]:
                raise AssertionError(f"synthetic case {i}: padding not seen/cropped ({st['pad_values']})")
        # out-of-alphabet codes must be fatal
        for bad in (3, 254, 100):
            tiff, _valid, _nod = synthetic_case(900 + bad, 37, 21, 16, 16, 5, 1, None, bad_code=bad)
            zp = Path(td) / f"bad{bad}.zip"
            make_synthetic_zip(zp, member, tiff)
            try:
                with open(Path(td) / "bad.bin", "wb") as fh:
                    decode_region(zp, member, None, fh, None)
                raise AssertionError(f"out-of-alphabet code {bad} accepted")
            except ValueError:
                pass
    print(f"selftest_ok lzw_cases={n} synthetic_geotiff_cases={len(SELFTEST_CASES)} bad_code_cases=3")
    return 0


# --------------------------------------------------------------------------
# download-time check
# --------------------------------------------------------------------------
def cmd_check_zip(args) -> int:
    path = Path(args.zip)
    region = args.region
    spec = REGIONS[region]
    if path.stat().st_size != spec["zip_size"]:
        raise SystemExit(f"{path}: size {path.stat().st_size}, pinned {spec['zip_size']}")
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if names != spec["members"]:
            raise SystemExit(f"{path}: members {names}, pinned {spec['members']}")
        ti = zf.getinfo(tif_name(region))
        if ti.file_size != spec["tif_size"] or ti.CRC != spec["crc"]:
            raise SystemExit(f"{path}: tif size/crc {ti.file_size}/{ti.CRC:#x} != pinned")
        if PDF_MEMBER in names:
            pi = zf.getinfo(PDF_MEMBER)
            if pi.file_size != PDF_SIZE or pi.CRC != PDF_CRC:
                raise SystemExit(f"{path}: TechDoc size/crc mismatch")
        bad = zf.testzip()  # reads every member and checks CRC32
        if bad is not None:
            raise SystemExit(f"{path}: CRC failure in {bad}")
    base, size, _ = stored_member(path, tif_name(region))
    rd = MemberReader(path, base, size)
    try:
        lay = read_layout(rd, f"{path.name}", spec)
        k = max(range(len(lay["counts"])), key=lambda i: lay["counts"][i])
        tile = decode_tile(rd.read(lay["offsets"][k], lay["counts"][k]), lay)
    finally:
        rd.close()
    bad = tile.translate(None, _KEEP_SET)
    vals = tile.translate(None, _NODATA_B)
    distinct = {b for b in vals}
    if bad or len(vals) < 1000 or len(distinct & set(DIRECTION_CODES)) < 6:
        raise SystemExit(f"{path}: largest tile {k} decodes to implausible DIR codes "
                         f"(bad={sorted(set(bad))[:5]} valid={len(vals)} distinct={sorted(distinct)})")
    print(f"check_zip_ok region={region} {lay['width']}x{lay['height']} tiles={len(lay['counts'])} "
          f"compression={lay['compression']} predictor={lay['predictor']} probe_tile={k} "
          f"valid={len(vals)} codes={sorted(distinct)}")
    return 0


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def manifest_series(recipe_dir: Path) -> dict:
    m = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in m["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise SystemExit("series missing from manifest")


def cmd_build(args) -> int:
    data = Path(args.data_dir)
    dl = data / "downloads" / DATASET_ID
    sdir = data / "samples" / DATASET_ID / SERIES_ID
    idir = data / "index" / DATASET_ID
    fdir = data / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in sdir.glob("*"):
        stale.unlink()
    rows: list = []
    stats_out: dict = {}
    pool = make_pool(worker_count())
    try:
        _build_regions(data, dl, sdir, pool, rows, stats_out)
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    _write_outputs(args, idir, fdir, rows, stats_out)
    return 0


def _build_regions(data: Path, dl: Path, sdir: Path, pool, rows: list, stats_out: dict) -> None:
    for region in REGION_ORDER:
        spec = REGIONS[region]
        zp = dl / zip_name(region)
        if not zp.is_file() or zp.stat().st_size != spec["zip_size"]:
            raise SystemExit(f"missing or wrong-size local file {zp}; run download.sh")
        base, size, crc = stored_member(zp, tif_name(region))
        if size != spec["tif_size"] or crc != spec["crc"]:
            raise SystemExit(f"{zp}: member size/crc differs from pin")
        outp = sdir / sample_name(region)
        tmp = outp.with_suffix(".bin.tmp")
        with open(tmp, "wb") as fh:
            st = decode_region(zp, tif_name(region), spec, fh, pool)
        notes = check_semantics(st, region, spec)
        tmp.rename(outp)
        nbytes = outp.stat().st_size
        if nbytes != st["valid"]:
            raise SystemExit(f"{outp}: size {nbytes} != {st['valid']} valid cells")
        fr = code_fractions(st)
        top_code = max(fr, key=fr.get)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(outp.relative_to(data)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": nbytes,
            "value_count": st["valid"],
            "region": region,
            "source_zip": zip_name(region),
            "source_member": tif_name(region),
            "raster_width": spec["width"],
            "raster_height": spec["height"],
            "nodata_count": st["nodata"],
            "min": min(c for c, n in zip(VALID_CODES, st["code_counts"]) if n),
            "max": max(c for c, n in zip(VALID_CODES, st["code_counts"]) if n),
            "code_counts": {str(c): n for c, n in zip(VALID_CODES, st["code_counts"])},
            "dominant_code": int(top_code),
            "dominant_fraction": round(fr[top_code], 6),
            "sha256": st["sha256"],
        }
        rows.append(row)
        stats_out[region] = dict(st, notes=notes)
        print(f"region={region} valid={st['valid']} nodata={st['nodata']} "
              f"valid_frac={st['valid'] / st['cells']:.4f} acc_valid={spec.get('acc_valid')} "
              f"codes={row['code_counts']} dominant={top_code}@{fr[top_code]:.4f} "
              f"pad_values={st['pad_values']} notes={notes} bytes={nbytes} sha256={st['sha256']}",
              flush=True)


def _write_outputs(args, idir: Path, fdir: Path, rows: list, stats_out: dict) -> None:
    with open(idir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    totals = [0] * len(VALID_CODES)
    for st in stats_out.values():
        for i, c in enumerate(st["code_counts"]):
            totals[i] += c
    summary = {
        "dataset_id": DATASET_ID,
        "regions": stats_out,
        "total_values": total_vals,
        "total_bytes": total_bytes,
        "code_counts_total": {str(c): n for c, n in zip(VALID_CODES, totals)},
        "code_fractions_total": {str(c): n / total_vals for c, n in zip(VALID_CODES, totals)},
    }
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    series = manifest_series(Path(args.recipe_dir))
    print(f"build_total samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"code_fractions={ {k: round(v, 4) for k, v in summary['code_fractions_total'].items()} }")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        print(f"WARNING manifest sample_count/total_size_bytes ({series.get('sample_count')}, "
              f"{series.get('total_size_bytes')}) differ from realized ({len(rows)}, {total_bytes})")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest").set_defaults(func=cmd_selftest)
    p = sub.add_parser("check-zip")
    p.add_argument("zip")
    p.add_argument("region", choices=REGION_ORDER)
    p.set_defaults(func=cmd_check_zip)
    p = sub.add_parser("build")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p.set_defaults(func=cmd_build)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
