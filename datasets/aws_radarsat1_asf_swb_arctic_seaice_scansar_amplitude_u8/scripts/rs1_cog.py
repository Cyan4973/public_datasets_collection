#!/usr/bin/env python3
"""Pure-stdlib reader for the RADARSAT-1 Level-1 GRF Cloud-Optimized GeoTIFFs
of the AWS Open Data bucket radarsat-r1-l1-cog (ASF-processed ScanSAR Wide B).

Expected layout (checked, any mismatch is an error):
  * classic little-endian TIFF written by GDAL's COG driver
    (LAYOUT=IFDS_BEFORE_DATA, BLOCK_LEADER=SIZE_AS_UINT4,
    BLOCK_TRAILER=LAST_4_BYTES_REPEATED);
  * IFD0 = full-resolution image (NewSubfileType 0), followed by reduced
    resolution overviews (NewSubfileType 1, each strictly smaller); only IFD0
    is decoded;
  * one uint8 sample per pixel (BitsPerSample 8, SampleFormat 1,
    PhotometricInterpretation 1, PlanarConfiguration 1), Compression 5 (LZW),
    Predictor 1 (none), 512 x 512 tiles;
  * GDAL metadata (tag 42112) with CEOS_FACILITY=ASF, CEOS_MISSION_ID=RSAT-1,
    CEOS_PIXEL/LINE_SPACING_METERS=50, CEOS_SENSOR_ID ending in HH;
  * ModelTiepoint (tag 33922) GCPs: (pixel, line, 0, lon, lat, 0) tuples.

TIFF-LZW (TIFF 6.0 section 13): MSB-first codes, 9..12 bits, ClearCode 256,
EndOfInformation 257, first free code 258, code width grows one code early
("early change": when the table reaches 511, 1023, 2047 entries). Tiles with
TileByteCounts = 0 (GDAL sparse tiles) decode to zeros. Right/bottom edge
tiles are padded to 512 x 512 and cropped to ImageWidth/ImageLength.

Usage:
    rs1_cog.py header <file> [--partial]   scene header summary as JSON
    rs1_cog.py etag <file> <pinned_etag>   S3 ETag recomputed in the pinned form
    rs1_cog.py selftest                    synthetic round trips
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import sys

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}
TILE = 512
PART_SIZE = 8 * 1024 * 1024  # S3 multipart part size used by the bucket uploader


class TiffError(ValueError):
    pass


# ---------------------------------------------------------------------------
# TIFF structure

def _entry_value(data: bytes, field_type: int, count: int, raw: bytes, partial: bool):
    size = TYPE_SIZE.get(field_type)
    if size is None:
        raise TiffError(f"unsupported TIFF field type {field_type}")
    nbytes = size * count
    if nbytes <= 4:
        blob = raw[:nbytes]
    else:
        offset = struct.unpack("<I", raw)[0]
        if offset + nbytes > len(data):
            if partial:
                return None
            raise TiffError(f"TIFF value outside data offset={offset} bytes={nbytes}")
        blob = data[offset:offset + nbytes]
    if field_type == 2:
        return blob.split(b"\x00", 1)[0].decode("latin-1")
    fmt = TYPE_FMT.get(field_type)
    if fmt is None:
        return blob
    return list(struct.unpack("<" + fmt * count, blob))


def parse_ifds(data: bytes, partial: bool = False) -> list[dict]:
    if data[:4] in (b"II+\x00", b"MM\x00+"):
        raise TiffError("BigTIFF is not supported (expected classic TIFF)")
    if data[:4] != b"II*\x00":
        raise TiffError(f"not a classic little-endian TIFF (magic={data[:4]!r})")
    offset = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict] = []
    seen: set[int] = set()
    while offset:
        if offset in seen:
            raise TiffError(f"IFD loop at offset {offset}")
        if offset + 2 > len(data):
            raise TiffError(f"IFD offset {offset} beyond available bytes")
        seen.add(offset)
        count = struct.unpack_from("<H", data, offset)[0]
        end = offset + 2 + 12 * count
        if end + 4 > len(data):
            raise TiffError(f"truncated IFD at offset {offset}")
        tags: dict = {}
        for i in range(count):
            pos = offset + 2 + 12 * i
            tag, field_type, n = struct.unpack_from("<HHI", data, pos)
            tags[tag] = _entry_value(data, field_type, n, data[pos + 8:pos + 12], partial)
        ifds.append(tags)
        offset = struct.unpack_from("<I", data, end)[0]
        if len(ifds) > 16:
            raise TiffError("too many IFDs")
    if not ifds:
        raise TiffError("no IFD")
    return ifds


def _ints(tags: dict, tag: int, default: list[int] | None = None) -> list[int]:
    value = tags.get(tag)
    if isinstance(value, list) and value:
        return [int(v) for v in value]
    if value is None and tag in tags:
        raise TiffError(f"TIFF tag {tag} lies outside the available bytes")
    if default is not None:
        return default
    raise TiffError(f"missing TIFF tag {tag}")


def _scalar(tags: dict, tag: int, default: int | None = None) -> int:
    values = _ints(tags, tag, None if default is None else [default])
    if len(values) != 1:
        raise TiffError(f"TIFF tag {tag} has {len(values)} values, expected 1")
    return values[0]


def gdal_metadata(tags: dict) -> dict:
    xml = tags.get(42112)
    if not isinstance(xml, str):
        raise TiffError("missing GDAL metadata (tag 42112)")
    items = {}
    for m in re.finditer(r'<Item name="([A-Z0-9_]+)"[^>]*>([^<]*)</Item>', xml):
        items[m.group(1)] = m.group(2).strip()
    return items


def gcps(tags: dict) -> list[tuple[float, float, float, float]]:
    tp = tags.get(33922)
    if not isinstance(tp, list) or len(tp) % 6 or len(tp) < 24:
        raise TiffError("missing or malformed ModelTiepoint GCPs (tag 33922)")
    out = []
    for i in range(0, len(tp), 6):
        px, ln, _, lon, lat, _ = tp[i:i + 6]
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise TiffError(f"GCP outside lon/lat range: {lon}, {lat}")
        out.append((float(px), float(ln), float(lon), float(lat)))
    return out


def _check_image_ifd(tags: dict, label: str) -> tuple[int, int]:
    width, height = _scalar(tags, 256), _scalar(tags, 257)
    if width <= 0 or height <= 0:
        raise TiffError(f"{label}: invalid image size {width}x{height}")
    checks = {277: (1, "SamplesPerPixel"), 339: (1, "SampleFormat"), 262: (1, "Photometric"),
              284: (1, "PlanarConfiguration"), 259: (5, "Compression (LZW)"), 317: (1, "Predictor")}
    for tag, (want, name) in checks.items():
        got = _scalar(tags, tag, 1 if tag in (277, 339, 284, 317) else None)
        if got != want:
            raise TiffError(f"{label}: {name} = {got}, expected {want}")
    if _ints(tags, 258) != [8]:
        raise TiffError(f"{label}: BitsPerSample {tags.get(258)}, expected [8]")
    if 273 in tags or 279 in tags:
        raise TiffError(f"{label}: strip layout is not supported")
    if (_scalar(tags, 322), _scalar(tags, 323)) != (TILE, TILE):
        raise TiffError(f"{label}: tile size {tags.get(322)}x{tags.get(323)}, expected {TILE}x{TILE}")
    return width, height


def scene_info(data: bytes, partial: bool = False) -> dict:
    """Validate a scene header (or a full file) and return the IFD0 decode plan."""
    if b"LAYOUT=IFDS_BEFORE_DATA" not in data[:512] or b"BLOCK_LEADER=SIZE_AS_UINT4" not in data[:512]:
        raise TiffError("not a GDAL COG with IFDS_BEFORE_DATA / SIZE_AS_UINT4 block leaders")
    ifds = parse_ifds(data, partial)
    tags = ifds[0]
    if _scalar(tags, 254, 0) != 0:
        raise TiffError("IFD0 is not the full-resolution image (NewSubfileType != 0)")
    width, height = _check_image_ifd(tags, "IFD0")
    prev = (width, height)
    for k, ov in enumerate(ifds[1:], start=1):
        if _scalar(ov, 254, 0) != 1:
            raise TiffError(f"IFD{k}: NewSubfileType != 1 (unexpected extra image or mask)")
        w, h = _check_image_ifd(ov, f"IFD{k}")
        if not (w < prev[0] and h < prev[1]):
            raise TiffError(f"IFD{k}: overview {w}x{h} not smaller than {prev[0]}x{prev[1]}")
        prev = (w, h)
    across, down = math.ceil(width / TILE), math.ceil(height / TILE)
    offsets, counts = _ints(tags, 324), _ints(tags, 325)
    if len(offsets) != across * down or len(counts) != across * down:
        raise TiffError(f"IFD0 tile table sizes {len(offsets)}/{len(counts)} != {across * down}")
    for i, (off, cnt) in enumerate(zip(offsets, counts)):
        if cnt < 0 or (cnt > 0 and off < 8):
            raise TiffError(f"IFD0 tile {i} invalid offset={off} bytes={cnt}")
    meta = gdal_metadata(tags)
    want = {"CEOS_FACILITY": "ASF", "CEOS_MISSION_ID": "RSAT-1"}
    for k, v in want.items():
        if meta.get(k) != v:
            raise TiffError(f"GDAL metadata {k} = {meta.get(k)!r}, expected {v!r}")
    for k in ("CEOS_PIXEL_SPACING_METERS", "CEOS_LINE_SPACING_METERS"):
        try:
            if abs(float(meta.get(k, "nan")) - 50.0) > 1e-6:
                raise ValueError
        except ValueError:
            raise TiffError(f"GDAL metadata {k} = {meta.get(k)!r}, expected 50 m") from None
    sensor = meta.get("CEOS_SENSOR_ID", "")
    if not re.fullmatch(r"RSAT-1-C\s*-\s*-HH", sensor):
        raise TiffError(f"CEOS_SENSOR_ID {sensor!r} is not RSAT-1 C-band HH")
    pts = gcps(tags)
    nonzero = [(o, c) for o, c in zip(offsets, counts) if c > 0]
    return {
        "width": width, "height": height, "tiles_across": across, "tiles_down": down,
        "ifd_count": len(ifds), "overviews": [[_scalar(o, 256), _scalar(o, 257)] for o in ifds[1:]],
        "tile_offsets": offsets, "tile_byte_counts": counts,
        "data_start": min(o for o, _ in nonzero) if nonzero else 0,
        "data_end": max(o + c for o, c in nonzero) if nonzero else 0,
        "zero_count_tiles": sum(1 for c in counts if c == 0),
        "metadata": meta, "gcps": pts,
        "gcp_lat_min": min(p[3] for p in pts), "gcp_lat_max": max(p[3] for p in pts),
        "gcp_centre_lat": sum(p[3] for p in pts) / len(pts),
    }


def public_info(info: dict) -> dict:
    return {k: v for k, v in info.items() if k not in ("tile_offsets", "tile_byte_counts")}


# ---------------------------------------------------------------------------
# LZW

def lzw_decode(data: bytes, expected: int) -> bytes:
    """TIFF-LZW decode (MSB-first, early change); exactly `expected` bytes.

    Decoding stops when the tile buffer is full (libtiff semantics); a stream
    that ends (or hits EOI) before the buffer is full is an error."""
    table = [bytes((i,)) for i in range(256)]
    table.append(b"")
    table.append(b"")
    append = table.append
    parts: list[bytes] = []
    push = parts.append
    total = 0
    width = 9
    limit = 511
    mask = 511
    buf = 0
    nbits = 0
    pos = 0
    n = len(data)
    prev = None
    while total < expected:
        while nbits < width:
            if pos >= n:
                raise TiffError(f"LZW: stream ended after {total} of {expected} bytes")
            buf = ((buf & 0xFFFFFF) << 8) | data[pos]
            pos += 1
            nbits += 8
        nbits -= width
        code = (buf >> nbits) & mask
        if code == 256:
            del table[258:]
            width, limit, mask = 9, 511, 511
            prev = None
            continue
        if code == 257:
            raise TiffError(f"LZW: EOI after {total} of {expected} bytes")
        if prev is None:
            if code > 255:
                raise TiffError(f"LZW: first code after clear is {code}")
            entry = table[code]
        else:
            size = len(table)
            if code < size:
                entry = table[code]
                append(prev + entry[:1])
            elif code == size:
                entry = prev + prev[:1]
                append(entry)
            else:
                raise TiffError(f"LZW: code {code} beyond table size {size}")
            if size + 1 >= limit:
                if width < 12:
                    width += 1
                    limit = (1 << width) - 1
                    mask = (1 << width) - 1
                elif size + 1 > 4096:
                    raise TiffError("LZW: table overflow without ClearCode")
        push(entry)
        total += len(entry)
        prev = entry
    out = b"".join(parts)
    return out[:expected] if len(out) > expected else out


ZERO_TILE = bytes(TILE * TILE)


def decode_tile(blob: bytes, off: int, cnt: int, base: int = 0) -> bytes:
    """Decode one IFD0 tile whose bytes start at file offset `off` (`blob`
    holds the file from file offset `base`). Checks the GDAL block leader and
    trailer."""
    if cnt == 0:
        return ZERO_TILE
    s = off - base
    if s < 4 or s + cnt + 4 > len(blob):
        raise TiffError(f"tile at {off} (+{cnt}) outside available bytes")
    if struct.unpack_from("<I", blob, s - 4)[0] != cnt:
        raise TiffError(f"tile at {off}: GDAL block leader != TileByteCount {cnt}")
    if cnt >= 4 and blob[s + cnt:s + cnt + 4] != blob[s + cnt - 4:s + cnt]:
        raise TiffError(f"tile at {off}: GDAL block trailer mismatch")
    return lzw_decode(blob[s:s + cnt], TILE * TILE)


def decode_ifd0(blob: bytes, info: dict, base: int = 0, progress=None) -> bytearray:
    """Rebuild the full-resolution raster as row-major uint8."""
    width, height, across = info["width"], info["height"], info["tiles_across"]
    out = bytearray(width * height)
    for i, (off, cnt) in enumerate(zip(info["tile_offsets"], info["tile_byte_counts"])):
        tile = decode_tile(blob, off, cnt, base)
        tx, ty = i % across, i // across
        x0, y0 = tx * TILE, ty * TILE
        cw, ch = min(TILE, width - x0), min(TILE, height - y0)
        for r in range(ch):
            d = (y0 + r) * width + x0
            out[d:d + cw] = tile[r * TILE:r * TILE + cw]
        if progress is not None:
            progress(i)
    return out


def s3_etag_like(path: str, pinned: str, part_size: int = PART_SIZE) -> str:
    """Recompute the S3 ETag in the form of `pinned`: a plain MD5 for a
    single-part upload, else the multipart form md5(concat(part md5s))-N with
    8 MiB parts."""
    if "-" not in pinned:
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        return h.hexdigest()
    got = s3_multipart_etag(path, part_size)
    if got == pinned:
        return got
    # Fallback: other whole-MiB part sizes (5..64 MiB) consistent with the
    # pinned part count; a match of md5(concat(part md5s)) is equally strong.
    import os
    size, nparts = os.path.getsize(path), int(pinned.rsplit("-", 1)[1])
    for mib in range(5, 65):
        ps = mib * 1024 * 1024
        if ps != part_size and -(-size // ps) == nparts:
            alt = s3_multipart_etag(path, ps)
            if alt == pinned:
                return alt
    return got


def s3_multipart_etag(path: str, part_size: int = PART_SIZE) -> str:
    digests = []
    whole = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(part_size)
            if not chunk:
                break
            digests.append(hashlib.md5(chunk).digest())
            whole.update(chunk)
    if len(digests) <= 1:
        return whole.hexdigest()
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


# ---------------------------------------------------------------------------
# Synthetic self-test: reference TIFF-LZW encoder and a GDAL-like COG writer.

def lzw_encode(raw: bytes, clear_every: int | None = None) -> bytes:
    """libtiff-convention encoder: leading ClearCode, width grows when the
    encoder's next free code reaches 2**width (the decoder, one entry behind,
    sees this as its table reaching 2**width - 1: TIFF "early change"),
    ClearCode when the next free code would be 4094, final EOI."""
    codes: list[tuple[int, int]] = []

    def reset():
        return {bytes((i,)): i for i in range(256)}, 258, 9

    dictionary, next_code, width = reset()
    codes.append((256, 9))
    w = b""
    emitted = 0
    for byte in raw:
        wc = w + bytes((byte,))
        if wc in dictionary:
            w = wc
            continue
        codes.append((dictionary[w], width))
        emitted += 1
        dictionary[wc] = next_code
        next_code += 1
        if next_code == 4094:
            codes.append((256, width))
            dictionary, next_code, width = reset()
        elif next_code == (1 << width) and width < 12:
            width += 1
        elif clear_every and emitted % clear_every == 0:
            codes.append((256, width))
            dictionary, next_code, width = reset()
        w = bytes((byte,))
    if w:
        codes.append((dictionary[w], width))
        next_code += 1
        if next_code == (1 << width) and width < 12:
            width += 1
    codes.append((257, width))
    acc = nacc = 0
    out = bytearray()
    for code, wd in codes:
        acc = (acc << wd) | code
        nacc += wd
        while nacc >= 8:
            nacc -= 8
            out.append((acc >> nacc) & 0xFF)
        acc &= (1 << nacc) - 1
    if nacc:
        out.append((acc << (8 - nacc)) & 0xFF)
    return bytes(out)


def synthetic_cog(width: int, height: int, seed: int, sparse_border: bool = False,
                  sensor: str = "RSAT-1-C -    -HH", spacing: str = "50.0000000",
                  bps: int = 8, predictor: int = 1, facility: str = "ASF") -> tuple[bytes, bytes]:
    """GDAL-COG-like file: IFD0 full res + one 2x overview, block leaders and
    trailers, tiles after all IFDs (overview tiles first, as GDAL does)."""
    import random

    rng = random.Random(seed)
    raster = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            if sparse_border and x >= width - 520:
                continue  # wide zero border: whole tiles become sparse (TileByteCounts = 0)
            if width // 6 < x - y // 5 < width - width // 6:
                v = 30 + ((x // 9 + y // 13) % 5) * 9 + rng.randint(0, 40)
                if rng.random() < 0.002:
                    v = 255
                raster[y * width + x] = v
    ow, oh = (width + 1) // 2, (height + 1) // 2
    ov = bytearray(ow * oh)
    for y in range(oh):
        for x in range(ow):
            ov[y * ow + x] = raster[(2 * y) * width + 2 * x]

    def tiles_of(img: bytes, w: int, h: int) -> list[bytes]:
        out = []
        for ty in range(math.ceil(h / TILE)):
            for tx in range(math.ceil(w / TILE)):
                block = bytearray([9]) * (TILE * TILE)  # padding must be cropped
                for r in range(TILE):
                    y = ty * TILE + r
                    if y >= h:
                        break
                    x0 = tx * TILE
                    cw = min(TILE, w - x0)
                    block[r * TILE:r * TILE + cw] = img[y * w + x0:y * w + x0 + cw]
                x0 = tx * TILE
                cw = min(TILE, w - x0)
                if sparse_border and not any(img[(ty * TILE + r) * w + x0:(ty * TILE + r) * w + x0 + cw].strip(b"\x00")
                                             for r in range(min(TILE, h - ty * TILE))):
                    out.append(b"")
                else:
                    out.append(lzw_encode(bytes(block), clear_every=700 if seed % 2 else None))
        return out

    t0, t1 = tiles_of(raster, width, height), tiles_of(bytes(ov), ow, oh)
    meta = ("<GDALMetadata>\n"
            f'  <Item name="CEOS_FACILITY">{facility}             </Item>\n'
            '  <Item name="CEOS_LINE_SPACING_METERS">50.0000000</Item>\n'
            '  <Item name="CEOS_MISSION_ID">RSAT-1          </Item>\n'
            f'  <Item name="CEOS_PIXEL_SPACING_METERS">{spacing}</Item>\n'
            f'  <Item name="CEOS_SENSOR_ID">{sensor}               </Item>\n'
            "</GDALMetadata>\n").encode() + b"\x00"
    gcp = [0.5, height - 0.5, 0.0, -150.0, 78.0, 0.0, width - 0.5, height - 0.5, 0.0, -140.0, 79.0, 0.0,
           width - 0.5, 0.5, 0.0, -142.0, 82.0, 0.0, 0.5, 0.5, 0.0, -160.0, 81.0, 0.0]
    ghost = (b"GDAL_STRUCTURAL_METADATA_SIZE=000140 bytes\nLAYOUT=IFDS_BEFORE_DATA\nBLOCK_ORDER=ROW_MAJOR\n"
             b"BLOCK_LEADER=SIZE_AS_UINT4\nBLOCK_TRAILER=LAST_4_BYTES_REPEATED\nKNOWN_INCOMPATIBLE_EDITION=NO\n \x00")

    def entries(w, h, ntiles, sub, extra):
        e = [(256, 3, [w]), (257, 3, [h]), (258, 3, [bps]), (259, 3, [5]), (262, 3, [1]), (277, 3, [1]),
             (284, 3, [1]), (317, 3, [predictor]), (322, 3, [TILE]), (323, 3, [TILE]),
             (324, 4, [0] * ntiles), (325, 4, [0] * ntiles), (339, 3, [1])]
        if sub:
            e.append((254, 4, [1]))
        return sorted(e + extra, key=lambda t: t[0])

    e0 = entries(width, height, len(t0), False, [(33922, 12, gcp), (42112, 2, meta)])
    e1 = entries(ow, oh, len(t1), True, [])

    def ifd_size(e):
        return 2 + 12 * len(e) + 4 + sum(len(v) * TYPE_SIZE[t] if t != 2 else len(v)
                                         for _, t, v in e if (len(v) * TYPE_SIZE[t] if t != 2 else len(v)) > 4)

    ifd0_at = 8 + len(ghost)
    ifd1_at = ifd0_at + ifd_size(e0)
    data_at = ifd1_at + ifd_size(e1)
    # tile placement: overview tiles first, then full-res tiles; each with leader+trailer
    blob = bytearray()
    off1, off0 = [], []
    for group, offs in ((t1, off1), (t0, off0)):
        for t in group:
            if not t:
                offs.append(0)
                continue
            blob += struct.pack("<I", len(t))
            offs.append(data_at + len(blob))
            blob += t + t[-4:]

    def write_ifd(at, e, offs, counts, nxt):
        e = [(tag, typ, offs if tag == 324 else counts if tag == 325 else v) for tag, typ, v in e]
        head = bytearray(struct.pack("<H", len(e)))
        extra = bytearray()
        extra_at = at + 2 + 12 * len(e) + 4
        for tag, typ, vals in e:
            raw = vals if typ == 2 else struct.pack("<" + TYPE_FMT[typ] * len(vals), *vals)
            n = len(vals)
            if len(raw) <= 4:
                head += struct.pack("<HHI", tag, typ, n) + raw.ljust(4, b"\x00")
            else:
                head += struct.pack("<HHI", tag, typ, n) + struct.pack("<I", extra_at + len(extra))
                extra += raw
        head += struct.pack("<I", nxt)
        return bytes(head + extra)

    i0 = write_ifd(ifd0_at, e0, off0, [len(t) for t in t0], ifd1_at)
    i1 = write_ifd(ifd1_at, e1, off1, [len(t) for t in t1], 0)
    out = b"II*\x00" + struct.pack("<I", ifd0_at) + ghost + i0 + i1
    assert len(out) == data_at, (len(out), data_at)
    return out + bytes(blob), bytes(raster)


def selftest() -> int:
    import os
    import random
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import rs1_independent as indep  # noqa: E402

    rng = random.Random(7)
    samples = [
        b"\x00", b"ab" * 40, b"abababababababab" * 9,
        bytes(rng.randint(0, 255) for _ in range(9000)),         # crosses 511/1023/2047, reaches 12 bits
        bytes(rng.randint(0, 255) for _ in range(TILE * TILE)),  # many ClearCodes at 4094
        bytes(TILE * TILE),                                      # empty-border tile (all zeros)
        bytes((i * 7 // 300) & 0xFF for i in range(TILE * TILE)),
        bytes(min(255, max(0, int(rng.gauss(55, 18)))) for _ in range(TILE * TILE)),  # SAR-like speckle
    ]
    for raw in samples:
        for clear_every in (None, 257, 1000):
            enc = lzw_encode(raw, clear_every)
            if lzw_decode(enc, len(raw)) != raw:
                raise SystemExit(f"selftest FAIL lzw_decode len={len(raw)} clear_every={clear_every}")
            if indep.lzw_decode(enc, len(raw)) != raw:
                raise SystemExit(f"selftest FAIL independent lzw len={len(raw)} clear_every={clear_every}")
    # Code-width switch boundaries: random bytes emit about one code per byte
    # early on, so lengths around 253, 765, 1789 and 3836 codes end the stream
    # right at the 511/1023/2047 early-change points and at the 4094 clear.
    boundary_streams = 0
    for centre in (253, 765, 1789, 3836):
        for k in range(centre - 6, centre + 7):
            raw = bytes(rng.randint(0, 255) for _ in range(k))
            enc = lzw_encode(raw)
            if lzw_decode(enc, len(raw)) != raw or indep.lzw_decode(enc, len(raw)) != raw:
                raise SystemExit(f"selftest FAIL width-switch boundary len={k}")
            boundary_streams += 1
    for bad in (lzw_encode(samples[6][:-5]),):
        for dec, err in ((lzw_decode, TiffError), (indep.lzw_decode, indep.DecodeError)):
            try:
                dec(bad, TILE * TILE)
            except err:
                continue
            raise SystemExit("selftest FAIL short LZW stream accepted")
    print(f"selftest ok lzw (KwKwK, 9->12-bit early change, {boundary_streams} boundary streams, "
          "ClearCode at 4094 and forced, EOI, short stream)")

    cases = [(1100, 1030, 1, False), (1024, 1024, 2, True), (1300, 700, 3, True), (600, 1537, 4, False)]
    for width, height, seed, sparse in cases:
        cog, expected = synthetic_cog(width, height, seed, sparse_border=sparse)
        t = time.time()
        info = scene_info(cog)
        got = decode_ifd0(cog, info)
        t1 = time.time() - t
        if bytes(got) != expected:
            raise SystemExit(f"selftest FAIL decode {width}x{height} sparse={sparse}")
        hdr = cog[:info["data_start"] - 4]
        if public_info(scene_info(hdr, partial=True)) != public_info(info):
            raise SystemExit("selftest FAIL header-only parse differs")
        span = cog[info["data_start"] - 4:]
        if bytes(decode_ifd0(span, info, base=info["data_start"] - 4)) != expected:
            raise SystemExit("selftest FAIL decode from a byte span")
        t = time.time()
        shape, again = indep.decode_file_bytes(cog)
        t2 = time.time() - t
        if again != expected or shape != (height, width):
            raise SystemExit(f"selftest FAIL independent decode {width}x{height}")
        print(f"selftest ok cog {width}x{height} sparse={sparse} zero_count_tiles={info['zero_count_tiles']} "
              f"fill={expected.count(0)} build_s={t1:.2f} verify_s={t2:.2f}")
    bad_cases = {
        "16-bit": dict(bps=16), "predictor 2": dict(predictor=2), "VV polarisation": dict(sensor="RSAT-1-C -    -VV"),
        "100 m spacing": dict(spacing="100.0000000"), "non-ASF facility": dict(facility="CDPF"),
    }
    for label, kw in bad_cases.items():
        cog, _ = synthetic_cog(520, 515, 5, **kw)
        try:
            scene_info(cog)
        except TiffError:
            continue
        raise SystemExit(f"selftest FAIL: {label} accepted")
    cog, _ = synthetic_cog(520, 515, 5)
    for label, blob in (("BigTIFF", b"II+\x00" + cog[4:]), ("big-endian", b"MM\x00*" + cog[4:])):
        try:
            scene_info(blob)
        except TiffError:
            continue
        raise SystemExit(f"selftest FAIL: {label} accepted")
    info = scene_info(cog)
    corrupt = bytearray(cog)
    o = info["tile_offsets"][0]
    corrupt[o - 4] ^= 1  # block leader
    try:
        decode_ifd0(bytes(corrupt), info)
    except TiffError:
        pass
    else:
        raise SystemExit("selftest FAIL: corrupt block leader accepted")
    try:
        decode_ifd0(cog[:-10], info)
    except TiffError:
        pass
    else:
        raise SystemExit("selftest FAIL: truncated file decoded")
    print("selftest ok rejections (16-bit, predictor 2, VV, 100 m, non-ASF, BigTIFF, big-endian, leader, truncation)")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        return selftest()
    if len(argv) in (3, 4) and argv[1] == "header":
        with open(argv[2], "rb") as fh:
            data = fh.read()
        try:
            print(json.dumps(public_info(scene_info(data, partial=len(argv) == 4)), sort_keys=True))
        except TiffError as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        return 0
    if len(argv) == 4 and argv[1] == "etag":
        print(s3_etag_like(argv[2], argv[3]))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
