#!/usr/bin/env python3
"""HydroSHEDS v1 30 arc-second flow accumulation (ACC) -> raw uint32 valid-cell streams.

Pure standard-library Python. Subcommands:

  selftest                 round-trip synthetic TIFF-LZW streams and a synthetic
                           tiled GeoTIFF (edge padding, nodata, predictor 1/2,
                           compression 1/5) packed in a stored ZIP through the
                           exact region decoder used by build
  check-zip ZIP REGION     validate one downloaded zip (member list, stored
                           method, member size/CRC32, pinned GeoTIFF layout,
                           decode of the largest tile); used by download.sh
  build                    decode the six pinned local zips into one sample per
                           region + index + ingest stats

Only local files are read; all network I/O lives in download.sh. The
independent re-derivation lives in verify_hydroacc.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import struct
import sys
import tomllib
import zipfile
from array import array
import multiprocessing
from pathlib import Path

DATASET_ID = "hydrosheds_v1_flow_accumulation_30s_u32"
SERIES_ID = "acc_30s_valid_cells_u32"
NODATA = 0xFFFFFFFF
NODATA_STR = "4294967295"
PIXEL_DEG = 1.0 / 120.0
PDF_MEMBER = "HydroSHEDS_TechDoc_v1_4.pdf"
PDF_SIZE = 475_736
PDF_CRC = 0x18E9CB12

# Pinned per-region facts (HEAD + 64 KB tail range GET of each zip + IFD range
# GETs, 2026-11-29). sha1 = Backblaze x-bz-content-sha1 of the whole zip.
REGIONS = {
    "af": dict(zip_size=32_036_819, sha1="b37aab7b766352bc9ca739b7a066eb73af5ab0aa",
               tif_size=31_560_819, crc=0x43C2A0E0, width=8880, height=8760,
               lon0=-19.0, lat0=38.0, tiles=4830),
    "as": dict(zip_size=26_953_393, sha1="44db2fb8a10a2961f7053d991fd9ec80ab511686",
               tif_size=26_477_393, crc=0x85CC0966, width=11400, height=6840,
               lon0=57.0, lat0=57.0, tiles=4860),
    "au": dict(zip_size=14_876_849, sha1="3fa7cb06a15f1f3c971421b0417c883d347c5d17",
               tif_size=14_400_849, crc=0x008ABB3D, width=10320, height=9720,
               lon0=94.0, lat0=25.0, tiles=6156),
    "eu": dict(zip_size=29_417_889, sha1="71a2535bfd380e0f22a05023ffc45adbed7bfe00",
               tif_size=28_941_889, crc=0x38F9F8E9, width=11400, height=8640,
               lon0=-25.0, lat0=84.0, tiles=6120),
    "na": dict(zip_size=23_043_980, sha1="b40060e3fc6a34d07947e14e64cf6a302c68094e",
               tif_size=22_567_980, crc=0xC0D63D59, width=10320, height=6960,
               lon0=-138.0, lat0=63.0, tiles=4455),
    "sa": dict(zip_size=19_947_429, sha1="e02a0ac759a5697e8cfaf52e9b32678e3317d2bb",
               tif_size=19_471_429, crc=0x865479DF, width=7320, height=8520,
               lon0=-93.0, lat0=15.0, tiles=3886),
}
REGION_ORDER = ["af", "as", "au", "eu", "na", "sa"]


def zip_name(region: str) -> str:
    return f"hyd_{region}_acc_30s.zip"


def tif_name(region: str) -> str:
    return f"hyd_{region}_acc_30s.tif"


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
    """Read every layout-relevant tag from the IFD; fail on anything unsupported."""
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
    if any(b != 32 for b in bps) or len(bps) != lay["spp"]:
        raise ValueError(f"{name}: BitsPerSample {bps}, expected 32")
    lay["bits_per_sample"] = 32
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
def decode_tile(raw: bytes, lay: dict) -> array:
    nbytes = lay["tile_w"] * lay["tile_h"] * 4
    if lay["compression"] == 5:
        buf = lzw_decode(raw, nbytes)
    else:
        if len(raw) != nbytes:
            raise ValueError(f"uncompressed tile has {len(raw)} bytes, expected {nbytes}")
        buf = raw
    arr = array("I", buf)
    if arr.itemsize != 4:
        raise RuntimeError("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        arr.byteswap()
    if lay["predictor"] == 2:
        tw = lay["tile_w"]
        for r in range(lay["tile_h"]):
            base = r * tw
            acc = arr[base]
            for i in range(base + 1, base + tw):
                acc = (acc + arr[i]) & 0xFFFFFFFF
                arr[i] = acc
    return arr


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
    out = array("I")
    rows = min(th, H - ty * th)
    nodata = 0
    for r in range(rows):
        row = array("I")
        for tx in range(ta):
            cols = min(tw, W - tx * tw)
            row.extend(tiles[tx][r * tw : r * tw + cols])
        nd = row.count(NODATA)
        nodata += nd
        if nd == 0:
            out.extend(row)
        elif nd != len(row):
            out.extend([v for v in row if v != NODATA])
    st = band_stats(out)
    st["nodata"] = nodata
    st["cells"] = rows * W
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), st


def band_stats(vals: array) -> dict:
    st = {"valid": len(vals), "min": None, "max": None, "bitlen_hist": [0] * 33}
    if vals:
        st["min"] = min(vals)
        st["max"] = max(vals)
        h = st["bitlen_hist"]
        for v in vals:
            h[v.bit_length()] += 1
    return st


def merge_stats(acc: dict, st: dict) -> None:
    for k in ("valid", "nodata", "cells"):
        acc[k] = acc.get(k, 0) + st[k]
    if st["min"] is not None:
        acc["min"] = st["min"] if acc.get("min") is None else min(acc["min"], st["min"])
        acc["max"] = st["max"] if acc.get("max") is None else max(acc["max"], st["max"])
    h = acc.setdefault("bitlen_hist", [0] * 33)
    for i, c in enumerate(st["bitlen_hist"]):
        h[i] += c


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
    acc: dict = {"min": None, "max": None}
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


def check_semantics(st: dict, name: str) -> None:
    if st["valid"] < 1_000_000:
        raise ValueError(f"{name}: only {st['valid']} valid cells")
    if st["min"] < 1:
        raise ValueError(f"{name}: min ACC {st['min']} < 1 (TechDoc: counts start at 1 at the source)")
    if st["max"] <= 65535:
        raise ValueError(f"{name}: max ACC {st['max']} never leaves the uint16 range")
    if st["max"] >= NODATA:
        raise ValueError(f"{name}: nodata value survived")
    ones = st["bitlen_hist"][1]
    if ones > 0.9 * st["valid"]:
        raise ValueError(f"{name}: {ones}/{st['valid']} cells equal 1 (degenerate)")
    if st["nodata"] > 0.9 * st["cells"]:
        raise ValueError(f"{name}: more than 90% nodata")


def worker_count() -> int:
    env = os.environ.get("HYDROACC_WORKERS")
    if env:
        return max(1, int(env))
    return max(1, min(24, (os.cpu_count() or 1)))


# --------------------------------------------------------------------------
# Synthetic input for self-tests (shared with verify_hydroacc.py)
# --------------------------------------------------------------------------
def make_synthetic_tiff(raster: list[int], W: int, H: int, tw: int, th: int,
                        compression: int, predictor: int, lon0: float, lat0: float,
                        clear_every: int | None = None) -> bytes:
    ta, td = -(-W // tw), -(-H // th)
    blobs = []
    for ty in range(td):
        for tx in range(ta):
            tile = array("I", [0] * (tw * th))
            for r in range(th):
                for c in range(tw):
                    y, x = ty * th + r, tx * tw + c
                    # edge padding: deliberately junk values (not nodata) beyond the raster
                    tile[r * tw + c] = raster[y * W + x] if (y < H and x < W) else 0xABCD1234
            if predictor == 2:
                for r in range(th):
                    for c in range(tw - 1, 0, -1):
                        i = r * tw + c
                        tile[i] = (tile[i] - tile[i - 1]) & 0xFFFFFFFF
            if sys.byteorder != "little":
                tile.byteswap()
            raw = tile.tobytes()
            blobs.append(lzw_encode(raw, clear_every) if compression == 5 else raw)
    entries = []  # (tag, type, values)

    def add(tag, typ, vals):
        entries.append((tag, typ, vals))

    add(T_WIDTH, 4, [W]); add(T_LENGTH, 4, [H]); add(T_BPS, 3, [32])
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
    # tile data placed after the IFD extras, in reverse order to exercise non-monotone offsets
    ext_items = {}
    for tag, typ, vals in entries:
        if tag == T_TILE_OFFSETS:
            n = len(blobs)
            nbytes = 4 * n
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
    for k in reversed(range(len(blobs))):
        offsets[k] = data_start + len(data)
        data += blobs[k]
    body = bytearray()
    body += struct.pack("<H", len(entries))
    for tag, typ, vals in entries:
        if tag == T_TILE_OFFSETS:
            vals = offsets
        payload = vals if typ == 2 else struct.pack(f"<{len(vals)}{TYPE_FMT[typ]}", *vals)
        count = len(vals) if typ != 2 else len(vals)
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
                   clear_every: int | None = None) -> tuple[bytes, list[int], int]:
    """Return (tiff bytes, expected valid stream, expected nodata count)."""
    rng = random.Random(seed)
    raster = []
    for y in range(H):
        for x in range(W):
            if x < W // 5 or (y > H * 2 // 3 and x > W // 2) or rng.random() < 0.03:
                raster.append(NODATA)
            elif rng.random() < 0.02:
                raster.append(rng.randrange(65536, 8_000_000))
            else:
                raster.append(1 + int(rng.paretovariate(1.2)) % 5000)
    tiff = make_synthetic_tiff(raster, W, H, tw, th, compression, predictor, -19.0, 38.0, clear_every)
    valid = [v for v in raster if v != NODATA]
    return tiff, valid, len(raster) - len(valid)


def make_synthetic_zip(path: Path, member: str, tiff: bytes) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(member, tiff)
        zf.writestr(PDF_MEMBER, b"%PDF-1.4 synthetic\n")


def cmd_selftest(_args) -> int:
    import tempfile

    rng = random.Random(7)
    cases = [b"", b"a", b"abababababababab", b"\x00" * 70000, bytes(rng.randrange(256) for _ in range(20000)),
             bytes(rng.choice(b"\x00\x01\x02\xff") for _ in range(65536))]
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
    with tempfile.TemporaryDirectory(prefix="hydroacc_selftest_") as td:
        for i, (W, H, tw, th, comp, pred, ce) in enumerate([
            (37, 21, 16, 16, 5, 1, None),
            (50, 33, 32, 16, 5, 2, 11),
            (16, 16, 16, 16, 1, 1, None),
            (45, 40, 16, 32, 1, 2, None),
        ]):
            tiff, valid, nod = synthetic_case(100 + i, W, H, tw, th, comp, pred, ce)
            zp = Path(td) / f"syn{i}.zip"
            make_synthetic_zip(zp, "hyd_xx_acc_30s.tif", tiff)
            outp = Path(td) / f"syn{i}.bin"
            pool = make_pool(1 if i % 2 == 0 else 2)
            try:
                with open(outp, "wb") as fh:
                    st = decode_region(zp, "hyd_xx_acc_30s.tif", None, fh, pool)
            finally:
                if pool is not None:
                    pool.terminate()
                    pool.join()
            got = array("I", outp.read_bytes())
            if sys.byteorder != "little":
                got.byteswap()
            if list(got) != valid or st["valid"] != len(valid) or st["nodata"] != nod:
                raise AssertionError(f"synthetic GeoTIFF case {i} mismatch")
            if NODATA in got:
                raise AssertionError("nodata leaked")
    print(f"selftest_ok lzw_cases={n} synthetic_geotiff_cases=4")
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
        if names != [tif_name(region), PDF_MEMBER]:
            raise SystemExit(f"{path}: members {names}")
        ti = zf.getinfo(tif_name(region))
        pi = zf.getinfo(PDF_MEMBER)
        if ti.file_size != spec["tif_size"] or ti.CRC != spec["crc"]:
            raise SystemExit(f"{path}: tif size/crc {ti.file_size}/{ti.CRC:#x} != pinned")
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
    vals = [v for v in tile if v != NODATA]
    if not vals or min(vals) < 1 or len(set(vals)) < 10:
        raise SystemExit(f"{path}: largest tile {k} decodes to implausible ACC values")
    print(f"check_zip_ok region={region} {lay['width']}x{lay['height']} tiles={len(lay['counts'])} "
          f"compression={lay['compression']} predictor={lay['predictor']} probe_tile={k} "
          f"valid={len(vals)} max={max(vals)}")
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
    workers = worker_count()
    rows = []
    stats_out = {}
    pool = make_pool(workers)
    try:
        _build_regions(data, dl, sdir, pool, rows, stats_out)
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    _write_outputs(args, data, idir, fdir, rows, stats_out)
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
        outp = sdir / f"hyd_{region}_acc_30s.bin"
        tmp = outp.with_suffix(".bin.tmp")
        with open(tmp, "wb") as fh:
            st = decode_region(zp, tif_name(region), spec, fh, pool)
        check_semantics(st, region)
        tmp.rename(outp)
        nbytes = outp.stat().st_size
        if nbytes != 4 * st["valid"]:
            raise SystemExit(f"{outp}: size {nbytes} != 4 x {st['valid']}")
        h = st["bitlen_hist"]
        gt16 = sum(h[17:])
        gt24 = sum(h[25:])
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(outp.relative_to(data)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": nbytes,
            "value_count": st["valid"],
            "region": region,
            "source_zip": zip_name(region),
            "source_member": tif_name(region),
            "raster_width": spec["width"],
            "raster_height": spec["height"],
            "nodata_count": st["nodata"],
            "min": st["min"],
            "max": st["max"],
            "count_gt_65535": gt16,
            "count_gt_16777215": gt24,
            "sha256": st["sha256"],
        }
        rows.append(row)
        stats_out[region] = {k: v for k, v in st.items()}
        print(f"region={region} valid={st['valid']} nodata={st['nodata']} "
              f"valid_frac={st['valid'] / st['cells']:.4f} min={st['min']} max={st['max']} "
              f"gt_u16={gt16} ({gt16 / st['valid']:.5%}) gt_u24={gt24} bytes={nbytes} sha256={st['sha256']}",
              flush=True)


def _write_outputs(args, data: Path, idir: Path, fdir: Path, rows: list, stats_out: dict) -> None:
    with open(idir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    hist = [0] * 33
    for st in stats_out.values():
        for i, c in enumerate(st["bitlen_hist"]):
            hist[i] += c
    summary = {
        "dataset_id": DATASET_ID,
        "regions": stats_out,
        "total_values": total_vals,
        "total_bytes": total_bytes,
        "bitlen_hist_total": hist,
        "frac_gt_65535": sum(hist[17:]) / total_vals,
        "frac_eq_1": hist[1] / total_vals,
    }
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    series = manifest_series(Path(args.recipe_dir))
    print(f"build_total samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"frac_gt_65535={summary['frac_gt_65535']:.5%} frac_eq_1={summary['frac_eq_1']:.4f}")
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
