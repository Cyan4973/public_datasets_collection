"""Pure-stdlib helpers for the Luke MS-NFI tiled GeoTIFF rasters.

* classic little-endian TIFF IFD parsing (first IFD = full resolution)
* TIFF LZW decoding (MSB-first codes, ClearCode 256, EOI 257, early change)
* ETRS-TM35FIN map-sheet geometry (JHS 197 / NLS TM35 sheet division)

No network access happens here; download.sh fetches the bytes with curl.
"""

import struct

TILE = 512
TILE_BYTES = TILE * TILE * 2

# ---------------------------------------------------------------- TIFF IFD

_TSIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8,
          11: 4, 12: 8, 16: 8}
_TFMT = {3: "H", 4: "I", 12: "d", 16: "Q"}


def parse_first_ifd(head):
    """Parse the first IFD of a classic little-endian TIFF held in `head`.

    Every referenced array must lie inside `head`. Returns a dict with the
    geometry, tile arrays and georeferencing needed by the recipe.
    """
    if head[:4] != b"II*\x00":
        raise ValueError("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", head, 4)[0]
    n = struct.unpack_from("<H", head, off)[0]
    tags = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", head, off + 2 + 12 * i)
        size = _TSIZE[typ] * cnt
        if size <= 4:
            raw = head[off + 10 + 12 * i: off + 10 + 12 * i + size]
        else:
            if val + size > len(head):
                raise ValueError("tag %d array outside header buffer" % tag)
            raw = head[val: val + size]
        if typ == 2:
            tags[tag] = raw.rstrip(b"\x00").decode("ascii", "replace")
        else:
            fmt = _TFMT.get(typ)
            if fmt is None:
                tags[tag] = raw
            else:
                tags[tag] = struct.unpack("<%d%s" % (cnt, fmt), raw)
    info = {
        "width": tags[256][0],
        "height": tags[257][0],
        "bits_per_sample": tags[258][0],
        "compression": tags[259][0],
        "samples_per_pixel": tags.get(277, (1,))[0],
        "planar": tags.get(284, (1,))[0],
        "predictor": tags.get(317, (1,))[0],
        "tile_width": tags[322][0],
        "tile_length": tags[323][0],
        "tile_offsets": tags[324],
        "tile_byte_counts": tags[325],
        "sample_format": tags.get(339, (1,))[0],
        "pixel_scale": tags[33550],
        "tiepoint": tags[33922],
        "nodata": tags.get(42113),
        "geo_ascii": tags.get(34737),
    }
    return info


def check_layout(info):
    """Reject any layout other than the documented MS-NFI one."""
    want = {"bits_per_sample": 16, "compression": 5, "samples_per_pixel": 1,
            "planar": 1, "predictor": 1, "tile_width": TILE,
            "tile_length": TILE, "sample_format": 1}
    for k, v in want.items():
        if info[k] != v:
            raise ValueError("unexpected %s=%r (want %r)" % (k, info[k], v))
    if tuple(info["pixel_scale"][:2]) != (16.0, 16.0):
        raise ValueError("unexpected pixel scale %r" % (info["pixel_scale"],))
    tp = info["tiepoint"]
    if tp[0] != 0.0 or tp[1] != 0.0:
        raise ValueError("tiepoint not anchored at raster (0,0)")
    if info["nodata"] != "32767":
        raise ValueError("unexpected GDAL nodata %r" % (info["nodata"],))
    if not info["geo_ascii"] or "TM35FIN" not in info["geo_ascii"]:
        raise ValueError("CRS is not ETRS-TM35FIN")
    tx = (info["width"] + TILE - 1) // TILE
    ty = (info["height"] + TILE - 1) // TILE
    if len(info["tile_offsets"]) != tx * ty or len(info["tile_byte_counts"]) != tx * ty:
        raise ValueError("tile array length mismatch")
    return tx, ty


# ---------------------------------------------------------------- LZW

def lzw_decode(data, expected=None):
    """Decode one TIFF LZW strip/tile (MSB-first, early change).

    Requires an explicit EOI code; raises on malformed streams. If
    `expected` is given, the decoded length must match exactly.
    """
    tbl = [bytes((i,)) for i in range(256)]
    tbl.append(b"")  # 256 ClearCode
    tbl.append(b"")  # 257 EOI
    out = bytearray()
    ext = out.extend
    append = tbl.append
    buf = 0
    nb = 0
    width = 9
    mask = 511
    limit = 511  # switch width when len(tbl) reaches (1 << width) - 1
    prev = None
    i = 0
    n = len(data)
    eoi = False
    while True:
        while nb < width:
            if i >= n:
                raise ValueError("LZW stream ended without EOI")
            buf = ((buf << 8) | data[i]) & 0xFFFFFF
            i += 1
            nb += 8
        nb -= width
        code = (buf >> nb) & mask
        if code == 256:
            del tbl[258:]
            width = 9
            mask = 511
            limit = 511
            prev = None
            continue
        if code == 257:
            eoi = True
            break
        if prev is None:
            if code > 255:
                raise ValueError("first code after Clear is not a literal")
            s = tbl[code]
            ext(s)
            prev = s
            continue
        ntbl = len(tbl)
        if code < ntbl:
            s = tbl[code]
            append(prev + s[:1])
        elif code == ntbl:
            s = prev + prev[:1]
            append(s)
        else:
            raise ValueError("LZW code %d beyond table size %d" % (code, ntbl))
        ext(s)
        prev = s
        if len(tbl) >= limit and width < 12:
            width += 1
            mask = (1 << width) - 1
            limit = mask
    if not eoi:
        raise ValueError("missing EOI")
    if expected is not None and len(out) != expected:
        raise ValueError("decoded %d bytes, expected %d" % (len(out), expected))
    return bytes(out)


def lzw_encode(data):
    """Reference TIFF LZW encoder (MSB-first, early change); self-test only."""
    out = bytearray()
    acc = 0
    nacc = 0

    def put(code, width):
        nonlocal acc, nacc
        acc = (acc << width) | code
        nacc += width
        while nacc >= 8:
            nacc -= 8
            out.append((acc >> nacc) & 0xFF)
        acc &= (1 << nacc) - 1

    def reset():
        return {bytes((i,)): i for i in range(256)}

    width = 9
    table = reset()
    nxt = 258
    put(256, width)
    w = b""
    for byte in data:
        wc = w + bytes((byte,))
        if wc in table:
            w = wc
            continue
        put(table[w], width)
        table[wc] = nxt
        nxt += 1
        if width == 12 and nxt >= 4094:
            put(256, width)
            table = reset()
            nxt = 258
            width = 9
        elif nxt >= (1 << width):
            width += 1
        w = bytes((byte,))
    if w:
        put(table[w], width)
        # the decoder adds one more entry after this code; mirror its width
        nxt += 1
        if nxt >= (1 << width) and width < 12:
            width += 1
    put(257, width)
    if nacc:
        out.append((acc << (8 - nacc)) & 0xFF)
    return bytes(out)


# ---------------------------------------------------------------- TM35 sheets

ROWS = "KLMNPQRSTUVWX"  # 96 km rows, no 'O'
ORIGIN_E = -76000       # JHS 197 TM35 division origin (west edge of column 2)
ORIGIN_N = 6570000      # south edge of row K


def sheet_bounds(code):
    """(E_min, N_min, width_m, height_m) of a TM35 sheet code.

    1:200 000 sheet = row letter + column digit (192 km x 96 km); each
    further digit 1..4 picks a quarter: 1 SW, 2 NW, 3 SE, 4 NE.
    """
    r = ROWS.index(code[0])
    c = int(code[1])
    if not 2 <= c <= 6:
        raise ValueError(code)
    e = ORIGIN_E + (c - 2) * 192000
    nn = ORIGIN_N + r * 96000
    w, h = 192000, 96000
    for q in code[2:]:
        q = int(q)
        if q not in (1, 2, 3, 4):
            raise ValueError(code)
        w //= 2
        h //= 2
        if q in (3, 4):
            e += w
        if q in (2, 4):
            nn += h
    return e, nn, w, h


def sheet_window(code, info):
    """Pixel window (x0, y0, nx, ny) of a sheet in the raster grid."""
    e, nn, w, h = sheet_bounds(code)
    e0, n0 = info["tiepoint"][3], info["tiepoint"][4]
    px = info["pixel_scale"][0]
    fx = (e - e0) / px
    fy = (n0 - (nn + h)) / px
    if fx != int(fx) or fy != int(fy) or w % px or h % px:
        raise ValueError("sheet %s not aligned to the 16 m grid" % code)
    x0, y0, nx, ny = int(fx), int(fy), int(w // px), int(h // px)
    if x0 < 0 or y0 < 0 or x0 + nx > info["width"] or y0 + ny > info["height"]:
        raise ValueError("sheet %s outside raster" % code)
    return x0, y0, nx, ny


def window_tiles(x0, y0, nx, ny):
    """(tile_row, first_tile_col, last_tile_col) runs covering a window."""
    c0 = x0 // TILE
    c1 = (x0 + nx - 1) // TILE
    return [(r, c0, c1) for r in range(y0 // TILE, (y0 + ny - 1) // TILE + 1)]


def crop_into(out, tile, r, c, x0, y0, nx, ny, tsize=TILE):
    """Copy the part of decoded tile (r, c) inside window (x0, y0, nx, ny)
    into the row-major uint16 byte buffer `out` (nx * ny * 2 bytes)."""
    ya, yb = max(y0, r * tsize), min(y0 + ny, (r + 1) * tsize)
    xa, xb = max(x0, c * tsize), min(x0 + nx, (c + 1) * tsize)
    w = (xb - xa) * 2
    for y in range(ya, yb):
        src = (y - r * tsize) * tsize * 2 + (xa - c * tsize) * 2
        dst = ((y - y0) * nx + (xa - x0)) * 2
        out[dst: dst + w] = tile[src: src + w]
