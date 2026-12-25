#!/usr/bin/env python3
"""Build-side decoder for the EarthStat / Monfreda 2008 YieldPerHectare zip.

Pure standard library. Pieces:
  * ZIP: hand-rolled EOCD + central-directory parser and raw-deflate member
    reader with CRC-32 and size checks (verify_samples.py uses the stdlib
    zipfile module instead, as an independent reader).
  * TIFF: classic little-endian IFD parser; the Monfreda geometry is checked
    separately (4320x2160, float32, PackBits, 432x224 tiles).
  * PackBits (TIFF compression 32773) decoder: literal runs are slice copies,
    repeat runs use bytes multiplication, -128 is a no-op.
  * Valid-cell extraction: untile into raster row-major order (north to south,
    west to east), drop the padded rows of the last tile row (10*224 = 2240 >
    2160), keep cells whose float32 value is > 0 and finite, emit their
    original 4 bytes (byte-identical little-endian float32).

Commands:
  selftest
  check-zip  ZIP CROPS_TSV            (download-time payload validation)
  discover   ZIP_OR_TAIL TOTAL_SIZE   (print the rule-derived crop table)
  build      ZIP CROPS_TSV DATA_ROOT
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from array import array
from collections import Counter

DATASET_ID = "ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32"
SERIES_ID = "yield_t_ha_f32"
ZIP_SIZE = 20_209_410
ZIP_ENTRIES = 173
CD_OFFSET = 20_196_698
CD_SIZE = 12_690
CD_SHA256 = "9524145a47985cb4d413d2963a28e464dd5a081e92bb288e8c3e1e8caa609549"
MEMBER_SUFFIX = "_YieldPerHectare.tif"
MIN_COMPRESSED_MEMBER = 100_000  # content-blind crop rule (compressed size)
EXPECTED_CROPS = 80

WIDTH = 4320
HEIGHT = 2160
TILE_W = 432
TILE_H = 224

# Shared degeneracy bounds (verify_samples.py repeats them).
MIN_VALUES = 1_000
MIN_DISTINCT = 16
MAX_MODAL_SHARE = 0.80

TAG_NAMES = {
    256: "ImageWidth", 257: "ImageLength", 258: "BitsPerSample", 259: "Compression",
    262: "Photometric", 277: "SamplesPerPixel", 284: "PlanarConfiguration",
    317: "Predictor", 322: "TileWidth", 323: "TileLength", 324: "TileOffsets",
    325: "TileByteCounts", 339: "SampleFormat",
}
TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 5: "II", 6: "b", 7: "B", 8: "h", 9: "i",
            10: "ii", 11: "f", 12: "d", 16: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}


class DecodeError(Exception):
    pass


# --------------------------------------------------------------------------
# ZIP
# --------------------------------------------------------------------------
def parse_central_directory(tail: bytes, total_size: int) -> dict:
    """Parse EOCD + central directory from the last len(tail) bytes of a zip."""
    base = total_size - len(tail)
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(tail):
        raise DecodeError("no end-of-central-directory record")
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len = struct.unpack(
        "<IHHHHIIH", tail[pos:pos + 22])
    if base + pos + 22 + comment_len != total_size:
        raise DecodeError("EOCD is not at the end of the file")
    if disk or cd_disk or n_disk != n_total:
        raise DecodeError("multi-disk zip not supported")
    if cd_off < base or cd_off + cd_size != base + pos:
        raise DecodeError("central directory outside the supplied tail")
    cd = tail[cd_off - base: cd_off - base + cd_size]
    entries = []
    p = 0
    for _ in range(n_total):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise DecodeError(f"bad central-directory signature at {p}")
        (_sig, _vmade, _vneed, flags, method, _mtime, _mdate, crc, csize, usize,
         nlen, elen, clen, _dstart, _iattr, _eattr, loff) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nlen].decode("utf-8")
        entries.append({"name": name, "flags": flags, "method": method, "crc32": crc,
                        "compressed_size": csize, "uncompressed_size": usize, "local_offset": loff})
        p += 46 + nlen + elen + clen
    if p != cd_size:
        raise DecodeError("central directory length mismatch")
    return {"entries": entries, "cd_offset": cd_off, "cd_size": cd_size,
            "cd_sha256": hashlib.sha256(cd).hexdigest(), "n_entries": n_total}


def read_zip_directory(path: str) -> dict:
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - 65_536 - 22 - CD_SIZE))
        tail = fh.read()
    return parse_central_directory(tail, size)


def select_crops(entries: list[dict]) -> list[dict]:
    """Content-blind rule: *_YieldPerHectare.tif members whose compressed size
    is >= 100,000 bytes, in central-directory order."""
    return [e for e in entries
            if e["name"].endswith(MEMBER_SUFFIX) and "/" not in e["name"]
            and e["compressed_size"] >= MIN_COMPRESSED_MEMBER]


def read_member(fh, entry: dict) -> bytes:
    fh.seek(entry["local_offset"])
    hdr = fh.read(30)
    if len(hdr) != 30 or hdr[:4] != b"PK\x03\x04":
        raise DecodeError(f"{entry['name']}: bad local header")
    _sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nlen, elen = struct.unpack("<IHHHHHIIIHH", hdr)
    name = fh.read(nlen).decode("utf-8")
    if name != entry["name"]:
        raise DecodeError(f"local name {name!r} != central {entry['name']!r}")
    fh.read(elen)
    if method != 8 or entry["method"] != 8:
        raise DecodeError(f"{name}: compression method {method} (expected deflate 8)")
    if flags & 1:
        raise DecodeError(f"{name}: encrypted member")
    raw = fh.read(entry["compressed_size"])
    if len(raw) != entry["compressed_size"]:
        raise DecodeError(f"{name}: truncated member data")
    d = zlib.decompressobj(-15)
    data = d.decompress(raw) + d.flush()
    if not d.eof:
        raise DecodeError(f"{name}: deflate stream did not end")
    if len(data) != entry["uncompressed_size"]:
        raise DecodeError(f"{name}: inflated {len(data)} != {entry['uncompressed_size']}")
    if (zlib.crc32(data) & 0xFFFFFFFF) != entry["crc32"]:
        raise DecodeError(f"{name}: CRC-32 mismatch")
    return data


# --------------------------------------------------------------------------
# TIFF
# --------------------------------------------------------------------------
def parse_tiff(buf: bytes) -> dict[int, tuple]:
    if buf[:4] != b"II*\x00":
        raise DecodeError("not a classic little-endian TIFF")
    (ifd,) = struct.unpack_from("<I", buf, 4)
    if ifd < 8 or ifd + 2 > len(buf):
        raise DecodeError("bad first IFD offset")
    (n,) = struct.unpack_from("<H", buf, ifd)
    tags: dict[int, tuple] = {}
    for i in range(n):
        tag, typ, count, voff = struct.unpack_from("<HHII", buf, ifd + 2 + 12 * i)
        if typ not in TYPE_FMT:
            continue
        nbytes = TYPE_SIZE[typ] * count
        start = ifd + 2 + 12 * i + 8 if nbytes <= 4 else voff
        if start + nbytes > len(buf):
            raise DecodeError(f"tag {tag} value outside file")
        if typ == 2:
            tags[tag] = (buf[start:start + nbytes],)
        else:
            per = TYPE_FMT[typ]
            tags[tag] = struct.unpack_from("<" + per * count, buf, start)
    return tags


def tiff_geometry(tags: dict[int, tuple]) -> dict:
    def one(tag, default=None):
        v = tags.get(tag)
        if v is None:
            if default is None:
                raise DecodeError(f"missing TIFF tag {TAG_NAMES.get(tag, tag)}")
            return default
        if len(v) != 1:
            raise DecodeError(f"tag {tag} has {len(v)} values")
        return v[0]
    g = {
        "width": one(256), "height": one(257), "bits": one(258), "compression": one(259),
        "spp": one(277, 1), "planar": one(284, 1), "predictor": one(317, 1),
        "tile_w": one(322), "tile_h": one(323), "sample_format": one(339, 1),
        "offsets": tags.get(324), "counts": tags.get(325),
    }
    if g["offsets"] is None or g["counts"] is None:
        raise DecodeError("missing TileOffsets/TileByteCounts")
    across = -(-g["width"] // g["tile_w"])
    down = -(-g["height"] // g["tile_h"])
    if len(g["offsets"]) != across * down or len(g["counts"]) != across * down:
        raise DecodeError("tile table size mismatch")
    g["across"], g["down"] = across, down
    return g


def check_monfreda_geometry(g: dict) -> None:
    want = {"width": WIDTH, "height": HEIGHT, "bits": 32, "compression": 32773, "spp": 1,
            "planar": 1, "predictor": 1, "tile_w": TILE_W, "tile_h": TILE_H, "sample_format": 3,
            "across": 10, "down": 10}
    for key, value in want.items():
        if g[key] != value:
            raise DecodeError(f"TIFF {key}={g[key]} expected {value}")


# --------------------------------------------------------------------------
# PackBits
# --------------------------------------------------------------------------
def packbits_decode(src: bytes, expected: int) -> bytes:
    out = []
    n_out = 0
    i = 0
    n = len(src)
    while i < n and n_out < expected:
        h = src[i]
        i += 1
        if h < 128:  # literal run of h+1 bytes
            k = h + 1
            if i + k > n:
                raise DecodeError("PackBits literal run past end of input")
            out.append(src[i:i + k])
            i += k
            n_out += k
        elif h > 128:  # repeat next byte 257-h times
            if i >= n:
                raise DecodeError("PackBits repeat run past end of input")
            k = 257 - h
            out.append(src[i:i + 1] * k)
            i += 1
            n_out += k
        # h == 128 (-128): no-op
    data = b"".join(out)
    if len(data) != expected:
        raise DecodeError(f"PackBits produced {len(data)} bytes, expected {expected}")
    return data


def packbits_encode_for_test(data: bytes) -> bytes:
    """Simple encoder used only by the self-test (emits literals, repeats and
    a -128 no-op)."""
    out = bytearray([128])
    i = 0
    while i < len(data):
        j = i
        while j < len(data) and j - i < 128 and data[j] == data[i]:
            j += 1
        if j - i >= 3:
            out += bytes([257 - (j - i), data[i]])
            i = j
            continue
        j = i
        while j < len(data) and j - i < 128 and not (j + 2 < len(data) and data[j] == data[j + 1] == data[j + 2]):
            j += 1
        if j == i:
            j = i + 1
        out += bytes([j - i - 1]) + data[i:j]
        i = j
        if i % 7 == 0:
            out.append(128)
    return bytes(out)


# --------------------------------------------------------------------------
# Raster -> valid cells
# --------------------------------------------------------------------------
ZERO_RUN = re.compile(rb"\x00{4,}")


def decode_tiles(buf: bytes, g: dict) -> list[bytes]:
    size = g["tile_w"] * g["tile_h"] * 4
    tiles = []
    for off, cnt in zip(g["offsets"], g["counts"]):
        if off + cnt > len(buf):
            raise DecodeError("tile outside file")
        tiles.append(packbits_decode(buf[off:off + cnt], size))
    return tiles


def raster_rows(tiles: list[bytes], g: dict):
    """Yield the raster rows (bytes, width*4) north to south; rows of the last
    tile row beyond the image height (padding) are never produced."""
    tw4 = g["tile_w"] * 4
    last_w4 = (g["width"] - (g["across"] - 1) * g["tile_w"]) * 4
    for r in range(g["height"]):
        tr, rr = divmod(r, g["tile_h"])
        parts = []
        for tc in range(g["across"]):
            t = tiles[tr * g["across"] + tc]
            w4 = last_w4 if tc == g["across"] - 1 else tw4
            parts.append(t[rr * tw4: rr * tw4 + w4])
        yield b"".join(parts)


def valid_cells(buf: bytes, g: dict) -> tuple[bytes, dict]:
    """Return the kept cells (value > 0 and finite) as LE float32 bytes in
    row-major order, plus drop counters."""
    out = []
    dropped = Counter()
    for row in raster_rows(decode_tiles(buf, g), g):
        if row.count(0) == len(row):
            continue
        ncell = len(row) // 4
        # Every aligned all-zero cell lies inside a maximal run of >= 4 zero
        # bytes; everything outside those cells is non-zero and is checked.
        spans = []
        cur = 0
        for m in ZERO_RUN.finditer(row):
            a = -(-m.start() // 4)
            b = m.end() // 4
            if b > a:
                if a > cur:
                    spans.append((cur, a))
                cur = b
        if cur < ncell:
            spans.append((cur, ncell))
        for a, b in spans:
            chunk = row[a * 4:b * 4]
            vals = array("f")
            vals.frombytes(chunk)
            if sys.byteorder != "little":
                vals.byteswap()
            if all(v > 0.0 and v != math.inf for v in vals):
                out.append(chunk)
                continue
            for k, v in enumerate(vals):
                if v != v:
                    dropped["nan"] += 1
                elif v == math.inf or v == -math.inf:
                    dropped["inf"] += 1
                elif v > 0.0:
                    out.append(chunk[4 * k:4 * k + 4])
                elif v == 0.0:
                    dropped["negative_zero_or_zero"] += 1
                else:
                    dropped["negative"] += 1
    return b"".join(out), dict(dropped)


def sample_stats(data: bytes) -> dict:
    vals = array("f")
    vals.frombytes(data)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    counts = Counter(vals)
    modal_value, modal_n = counts.most_common(1)[0] if n else (None, 0)
    runs = 1 + sum(1 for i in range(1, n) if vals[i] != vals[i - 1]) if n else 0
    return {
        "value_count": n,
        "min": min(vals) if n else None,
        "max": max(vals) if n else None,
        "distinct_values": len(counts),
        "modal_value": modal_value,
        "modal_share": round(modal_n / n, 6) if n else None,
        "run_count": runs,
        "values_below_1e-3": sum(1 for v in vals if v < 1e-3),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def check_degenerate(name: str, st: dict) -> None:
    if st["value_count"] < MIN_VALUES:
        raise DecodeError(f"{name}: only {st['value_count']} kept cells")
    if st["distinct_values"] < MIN_DISTINCT:
        raise DecodeError(f"{name}: only {st['distinct_values']} distinct values")
    if st["modal_share"] >= MAX_MODAL_SHARE:
        raise DecodeError(f"{name}: modal share {st['modal_share']} >= {MAX_MODAL_SHARE}")
    if not (st["min"] > 0 and math.isfinite(st["max"])):
        raise DecodeError(f"{name}: kept values outside (0, inf)")


# --------------------------------------------------------------------------
# Crop table
# --------------------------------------------------------------------------
CROP_COLUMNS = ["crop", "member", "compressed_size", "uncompressed_size", "crc32", "local_offset"]


def crop_rows(directory: dict) -> list[dict]:
    rows = []
    for e in select_crops(directory["entries"]):
        rows.append({"crop": e["name"][:-len(MEMBER_SUFFIX)], "member": e["name"],
                     "compressed_size": e["compressed_size"], "uncompressed_size": e["uncompressed_size"],
                     "crc32": f"{e['crc32']:08x}", "local_offset": e["local_offset"]})
    return rows


def load_crops(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    if lines[0].split("\t") != CROP_COLUMNS:
        raise DecodeError("unexpected crops.tsv header")
    rows = []
    for ln in lines[1:]:
        f = ln.split("\t")
        rows.append({"crop": f[0], "member": f[1], "compressed_size": int(f[2]),
                     "uncompressed_size": int(f[3]), "crc32": f[4], "local_offset": int(f[5])})
    return rows


def check_directory(directory: dict, crops_tsv: str) -> list[dict]:
    if directory["n_entries"] != ZIP_ENTRIES:
        raise DecodeError(f"zip has {directory['n_entries']} entries, expected {ZIP_ENTRIES}")
    if directory["cd_offset"] != CD_OFFSET or directory["cd_size"] != CD_SIZE:
        raise DecodeError("central directory offset/size differ from the pinned values")
    if directory["cd_sha256"] != CD_SHA256:
        raise DecodeError("central directory sha256 differs from the pinned value")
    names = [e["name"] for e in directory["entries"]]
    n_tif = sum(1 for x in names if x.endswith(MEMBER_SUFFIX))
    if n_tif != ZIP_ENTRIES - 1:
        raise DecodeError(f"{n_tif} YieldPerHectare members, expected {ZIP_ENTRIES - 1}")
    derived = crop_rows(directory)
    pinned = load_crops(crops_tsv)
    if derived != pinned:
        raise DecodeError("rule-derived crop list differs from crops.tsv")
    if len(derived) != EXPECTED_CROPS:
        raise DecodeError(f"{len(derived)} crops selected, expected {EXPECTED_CROPS}")
    return derived


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def make_tiff(width, height, tw, th, values) -> bytes:
    """Little-endian tiled float32 PackBits TIFF (padding cells filled with a
    marker that must never appear in the output)."""
    across, down = -(-width // tw), -(-height // th)
    tiles = []
    for tr in range(down):
        for tc in range(across):
            cells = []
            for rr in range(th):
                for cc in range(tw):
                    r, c = tr * th + rr, tc * tw + cc
                    cells.append(values[r * width + c] if r < height and c < width else 777.0)
            tiles.append(packbits_encode_for_test(struct.pack("<%df" % len(cells), *cells)))
    entries = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 32), (259, 3, 1, 32773),
               (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (322, 3, 1, tw), (323, 3, 1, th),
               (324, 4, len(tiles), None), (325, 4, len(tiles), None), (339, 3, 1, 3)]
    n = len(entries)
    ifd_off = 8
    extra_off = ifd_off + 2 + 12 * n + 4
    offs_pos = extra_off
    cnts_pos = offs_pos + 4 * len(tiles)
    data_pos = cnts_pos + 4 * len(tiles)
    offsets, pos = [], data_pos
    for t in tiles:
        offsets.append(pos)
        pos += len(t)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_off) + struct.pack("<H", n))
    for tag, typ, count, val in entries:
        if tag == 324:
            out += struct.pack("<HHII", tag, typ, count, offs_pos)
        elif tag == 325:
            out += struct.pack("<HHII", tag, typ, count, cnts_pos)
        elif typ == 3:
            out += struct.pack("<HHIHH", tag, typ, count, val, 0)
        else:
            out += struct.pack("<HHII", tag, typ, count, val)
    out += struct.pack("<I", 0)
    out += struct.pack("<%dI" % len(tiles), *offsets)
    out += struct.pack("<%dI" % len(tiles), *[len(t) for t in tiles])
    for t in tiles:
        out += t
    return bytes(out)


def selftest() -> None:
    # PackBits: hand-made stream with literal, repeat and -128 no-op.
    stream = bytes([2, 1, 2, 3, 128, 0xFD, 9, 0, 7, 128, 0x81, 5])
    want = bytes([1, 2, 3, 9, 9, 9, 9, 7]) + bytes([5]) * 128
    assert packbits_decode(stream, len(want)) == want
    for bad in (bytes([5, 1, 2]), bytes([0xFE])):
        try:
            packbits_decode(bad, 10)
        except DecodeError:
            pass
        else:
            raise AssertionError("truncated PackBits accepted")
    try:
        packbits_decode(bytes([0xFE, 1]), 4)
    except DecodeError:
        pass
    else:
        raise AssertionError("short PackBits output accepted")
    import random
    rng = random.Random(7)
    for _ in range(50):
        data = bytes(rng.choice([0, 0, 0, 1, 2, 255, rng.randrange(256)]) for _ in range(rng.randrange(1, 900)))
        enc = packbits_encode_for_test(data)
        assert 128 in enc and packbits_decode(enc, len(data)) == data
    # Tiled raster with a clipped last tile row/column, zeros, -0.0, NaN,
    # inf, negatives, tiny positives and runs.
    width, height, tw, th = 13, 11, 4, 3   # 4x4 tiles, last row/col clipped
    vals = []
    for r in range(height):
        for c in range(width):
            k = r * width + c
            if r == 0:
                v = 0.0
            elif k % 17 == 0:
                v = -0.0
            elif k % 19 == 0:
                v = float("nan")
            elif k % 23 == 0:
                v = float("inf")
            elif k % 29 == 0:
                v = -1.5
            elif k % 31 == 0:
                v = 8.9e-20
            else:
                v = round(0.01 * (k // 5 + 1), 2) if c % 6 else 0.0
            vals.append(v)
    buf = make_tiff(width, height, tw, th, vals)
    g = tiff_geometry(parse_tiff(buf))
    assert (g["width"], g["height"], g["across"], g["down"]) == (width, height, 4, 4)
    got, dropped = valid_cells(buf, g)
    expect = b"".join(struct.pack("<f", v) for v in vals if v == v and v > 0 and v != math.inf)
    assert got == expect, "valid-cell stream mismatch"
    assert dropped.get("nan", 0) > 0 and dropped.get("inf", 0) > 0 and dropped.get("negative", 0) > 0
    assert dropped.get("negative_zero_or_zero", 0) > 0
    assert struct.pack("<f", 777.0) not in [got[i:i + 4] for i in range(0, len(got), 4)]
    try:
        check_monfreda_geometry(g)
    except DecodeError:
        pass
    else:
        raise AssertionError("geometry check accepted a non-Monfreda raster")
    # ZIP: build a tiny archive with zipfile and parse it by hand.
    import io
    import zipfile
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a" + MEMBER_SUFFIX, buf)
        zf.writestr("README.pdf", b"x" * 1000)
    raw = bio.getvalue()
    d = parse_central_directory(raw[-4096:] if len(raw) > 4096 else raw, len(raw))
    assert [e["name"] for e in d["entries"]] == ["a" + MEMBER_SUFFIX, "README.pdf"]
    fh = io.BytesIO(raw)
    assert read_member(fh, d["entries"][0]) == buf
    corrupt = dict(d["entries"][0], crc32=d["entries"][0]["crc32"] ^ 1)
    try:
        read_member(fh, corrupt)
    except DecodeError:
        pass
    else:
        raise AssertionError("CRC mismatch accepted")
    print("selftest ok")


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def cmd_check_zip(zip_path: str, crops_tsv: str) -> None:
    size = os.path.getsize(zip_path)
    if size != ZIP_SIZE:
        raise DecodeError(f"zip size {size} != {ZIP_SIZE}")
    with open(zip_path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            raise DecodeError("not a zip (no local header at offset 0)")
    directory = read_zip_directory(zip_path)
    crops = check_directory(directory, crops_tsv)
    by_name = {e["name"]: e for e in directory["entries"]}
    with open(zip_path, "rb") as fh:
        for row in crops:
            data = read_member(fh, by_name[row["member"]])
            check_monfreda_geometry(tiff_geometry(parse_tiff(data)))
    print(f"zip ok size={size} entries={directory['n_entries']} crops={len(crops)} "
          f"cd_sha256={directory['cd_sha256']}")


def cmd_discover(path: str, total: int) -> None:
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) > total:
        tail = tail[-total:]
    d = parse_central_directory(tail, total)
    print(f"# entries={d['n_entries']} cd_offset={d['cd_offset']} cd_size={d['cd_size']} cd_sha256={d['cd_sha256']}",
          file=sys.stderr)
    print("\t".join(CROP_COLUMNS))
    for r in crop_rows(d):
        print("\t".join(str(r[c]) for c in CROP_COLUMNS))


def cmd_build(zip_path: str, crops_tsv: str, data_root: str) -> None:
    directory = read_zip_directory(zip_path)
    crops = check_directory(directory, crops_tsv)
    by_name = {e["name"]: e for e in directory["entries"]}
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".bin.tmp"):
            os.remove(os.path.join(out_dir, name))
    rows, stats_all = [], []
    total_bytes = total_values = 0
    with open(zip_path, "rb") as fh:
        for row in crops:
            data = read_member(fh, by_name[row["member"]])
            g = tiff_geometry(parse_tiff(data))
            check_monfreda_geometry(g)
            kept, dropped = valid_cells(data, g)
            st = sample_stats(kept)
            check_degenerate(row["crop"], st)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['crop']}.bin"
            tmp = os.path.join(data_root, rel + ".tmp")
            with open(tmp, "wb") as out:
                out.write(kept)
            os.replace(tmp, os.path.join(data_root, rel))
            total_bytes += len(kept)
            total_values += st["value_count"]
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(kept),
                "value_count": st["value_count"], "crop": row["crop"], "source_member": row["member"],
                "source_member_crc32": row["crc32"], "min": st["min"], "max": st["max"],
                "distinct_values": st["distinct_values"], "modal_share": st["modal_share"],
                "sha256": st["sha256"],
            })
            stats_all.append(dict(st, crop=row["crop"], dropped=dropped))
            print(f"sample crop={row['crop']} values={st['value_count']} distinct={st['distinct_values']} "
                  f"modal_share={st['modal_share']} runs={st['run_count']} min={st['min']:.6g} "
                  f"max={st['max']:.6g} dropped={dropped}", flush=True)
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"samples": len(rows), "total_values": total_values, "total_size_bytes": total_bytes,
                   "per_sample": stats_all}, fh, indent=1, sort_keys=True)
    print(f"build ok samples={len(rows)} values={total_values} bytes={total_bytes}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if argv[0] == "selftest":
            selftest()
        elif argv[0] == "check-zip":
            cmd_check_zip(argv[1], argv[2])
        elif argv[0] == "discover":
            cmd_discover(argv[1], int(argv[2]))
        elif argv[0] == "build":
            cmd_build(argv[1], argv[2], argv[3])
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except DecodeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
