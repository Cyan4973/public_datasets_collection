#!/usr/bin/env python3
"""Pure-stdlib reader for Capella Space SLC GeoTIFFs (CInt16).

Capella SLC products are classic little-endian TIFFs (magic 42) holding one
image of complex 16-bit integer pixels: BitsPerSample=32, SamplesPerPixel=1,
SampleFormat=5 (complex signed integer, GDAL CInt16), Deflate compression
(259=8) without predictor, 512x512 tiles.  Each pixel is two little-endian
int16 words, real (I) first then imaginary (Q).  The IFD sits at the end of
the file in processor 2.61+ products.

This module parses the IFD with a random-access reader, checks the layout,
and yields the I (real) plane row-major, cropping TIFF edge-tile padding.
"""
from __future__ import annotations

import array
import json
import struct
import sys
import zlib
from typing import Callable, Iterator

if sys.byteorder != "little":  # array('h') reinterpretation assumes LE host
    raise SystemExit("little-endian host required")

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}

TAG_WIDTH, TAG_HEIGHT, TAG_BPS, TAG_COMPRESSION = 256, 257, 258, 259
TAG_PHOTOMETRIC, TAG_DESCRIPTION, TAG_SPP, TAG_PLANAR = 262, 270, 277, 284
TAG_PREDICTOR, TAG_TILE_W, TAG_TILE_H = 317, 322, 323
TAG_TILE_OFFSETS, TAG_TILE_COUNTS, TAG_SAMPLE_FORMAT = 324, 325, 339
TAG_STRIP_OFFSETS = 273


class LayoutError(ValueError):
    pass


def parse_ifd(read_at: Callable[[int, int], bytes]) -> dict:
    """Parse the first IFD.  read_at(offset, n) must return exactly n bytes."""
    hdr = read_at(0, 8)
    if hdr[:4] != b"II*\x00":
        raise LayoutError(f"not a classic little-endian TIFF: {hdr[:4]!r}")
    off = struct.unpack("<I", hdr[4:8])[0]
    n = struct.unpack("<H", read_at(off, 2))[0]
    if not 5 <= n <= 200:
        raise LayoutError(f"implausible IFD entry count {n}")
    raw = read_at(off + 2, 12 * n + 4)
    tags: dict[int, object] = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack("<HHI4s", raw[12 * i:12 * i + 12])
        if typ not in TYPE_SIZE:
            continue
        size = TYPE_SIZE[typ] * cnt
        data = val[:size] if size <= 4 else read_at(struct.unpack("<I", val)[0], size)
        if typ == 2:
            tags[tag] = data.rstrip(b"\x00").decode("utf-8", "replace")
        elif typ in (5, 10):
            tags[tag] = struct.unpack(f"<{2 * cnt}{'I' if typ == 5 else 'i'}", data)
        else:
            tags[tag] = struct.unpack(f"<{cnt}{TYPE_FMT[typ]}", data)
    next_ifd = struct.unpack("<I", raw[12 * n:12 * n + 4])[0]
    return {"ifd_offset": off, "tags": tags, "next_ifd": next_ifd}


def _one(tags: dict, tag: int, default=None):
    v = tags.get(tag, default)
    if isinstance(v, tuple):
        if len(v) != 1:
            raise LayoutError(f"tag {tag} has {len(v)} values, expected 1")
        return v[0]
    return v


def layout(ifd: dict) -> dict:
    """Validate the CInt16 tiled-Deflate layout and return its parameters."""
    t = ifd["tags"]
    if ifd["next_ifd"] != 0:
        raise LayoutError("more than one IFD (overviews/sub-images not expected)")
    w, h = _one(t, TAG_WIDTH), _one(t, TAG_HEIGHT)
    checks = {
        "BitsPerSample": (_one(t, TAG_BPS), 32),
        "SampleFormat": (_one(t, TAG_SAMPLE_FORMAT), 5),
        "SamplesPerPixel": (_one(t, TAG_SPP, 1), 1),
        "Compression": (_one(t, TAG_COMPRESSION), 8),
        "Predictor": (_one(t, TAG_PREDICTOR, 1), 1),
        "PlanarConfiguration": (_one(t, TAG_PLANAR, 1), 1),
    }
    for name, (got, want) in checks.items():
        if got != want:
            raise LayoutError(f"{name}={got}, expected {want}")
    if TAG_STRIP_OFFSETS in t:
        raise LayoutError("stripped TIFF, tiles expected")
    tw, th = _one(t, TAG_TILE_W), _one(t, TAG_TILE_H)
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
        raise LayoutError("bad image size")
    if not tw or not th or tw % 16 or th % 16:
        raise LayoutError(f"bad tile size {tw}x{th}")
    across, down = -(-w // tw), -(-h // th)
    offs, cnts = t.get(TAG_TILE_OFFSETS), t.get(TAG_TILE_COUNTS)
    if not isinstance(offs, tuple) or not isinstance(cnts, tuple) or len(offs) != across * down or len(cnts) != len(offs):
        raise LayoutError("tile offset/bytecount table does not match the tile grid")
    desc = t.get(TAG_DESCRIPTION, "")
    try:
        meta = json.loads(desc) if isinstance(desc, str) and desc else {}
    except json.JSONDecodeError:
        meta = {}
    return {
        "width": w, "height": h, "tile_w": tw, "tile_h": th,
        "tiles_across": across, "tiles_down": down,
        "offsets": offs, "counts": cnts, "ifd_offset": ifd["ifd_offset"],
        "meta": meta,
    }


def file_reader(fh) -> Callable[[int, int], bytes]:
    def read_at(off: int, n: int) -> bytes:
        fh.seek(off)
        b = fh.read(n)
        if len(b) != n:
            raise LayoutError(f"short read at {off} (+{n})")
        return b
    return read_at


def open_layout(path: str):
    fh = open(path, "rb")
    lay = layout(parse_ifd(file_reader(fh)))
    return fh, lay


def iter_bands(fh, lay: dict) -> Iterator[tuple[bytes, bytes, int]]:
    """Yield (i_band_bytes, cint_band_bytes, rows) per tile row.

    i_band_bytes: rows*width int16 LE real parts, row-major, padding cropped.
    cint_band_bytes: the same rows as complex pixels (4 bytes each), used only
    for statistics (joint I=Q=0 fill) and for verification.
    """
    w, h, tw, th = lay["width"], lay["height"], lay["tile_w"], lay["tile_h"]
    across = lay["tiles_across"]
    tile_bytes = tw * th * 4
    for ty in range(lay["tiles_down"]):
        rows = min(th, h - ty * th)
        tiles = []
        for tx in range(across):
            k = ty * across + tx
            fh.seek(lay["offsets"][k])
            comp = fh.read(lay["counts"][k])
            if len(comp) != lay["counts"][k]:
                raise LayoutError(f"tile {k} truncated")
            raw = zlib.decompress(comp)
            if len(raw) != tile_bytes:
                raise LayoutError(f"tile {k} inflated to {len(raw)} bytes, expected {tile_bytes}")
            tiles.append(raw)
        i_parts = []
        c_parts = []
        for r in range(rows):
            for tx in range(across):
                vw = min(tw, w - tx * tw)
                row = memoryview(tiles[tx])[r * tw * 4:(r * tw + vw) * 4]
                c_parts.append(row)
                i_parts.append(row.cast("h")[0::2])
        cband = b"".join(c_parts)
        iband = b"".join(p.tobytes() for p in i_parts)
        yield iband, cband, rows


def band_stats(iband: bytes, cband: bytes) -> dict:
    a = array.array("h")
    a.frombytes(iband)
    c = array.array("i")
    c.frombytes(cband)
    return {"n": len(a), "min": min(a), "max": max(a), "i_zero": a.count(0),
            "iq_zero": c.count(0), "sum": sum(a), "sumsq": sum(x * x for x in a)}


# ---------------------------------------------------------------- self-test
def write_synthetic(path: str, w: int, h: int, tw: int, th: int, seed: int = 1,
                    ifd_at_end: bool = True, pad_fill: int = 7) -> bytes:
    """Write a synthetic CInt16 tiled Deflate TIFF; return the expected I plane."""
    import random
    rnd = random.Random(seed)
    across, down = -(-w // tw), -(-h // th)
    img_i = [[rnd.randint(-32768, 32767) for _ in range(w)] for _ in range(h)]
    img_q = [[rnd.randint(-32768, 32767) for _ in range(w)] for _ in range(h)]
    tiles = []
    for ty in range(down):
        for tx in range(across):
            a = array.array("h")
            for r in range(th):
                for cidx in range(tw):
                    y, x = ty * th + r, tx * tw + cidx
                    if y < h and x < w:
                        a.extend((img_i[y][x], img_q[y][x]))
                    else:
                        a.extend((pad_fill, -pad_fill))  # padding must be cropped
            tiles.append(zlib.compress(a.tobytes(), 6))
    desc = json.dumps({"product_type": "SLC", "synthetic": True}).encode() + b"\x00"
    # Layout: header, [IFD], tiles..., [IFD]
    tile_blob_offsets = []
    blob = bytearray()
    for tdata in tiles:
        tile_blob_offsets.append(len(blob))
        blob += tdata
    def build_ifd(ifd_off, tiles_base):
        add_entries = []
        add_entries.append((256, 4, 1, struct.pack("<I", w)))
        add_entries.append((257, 4, 1, struct.pack("<I", h)))
        add_entries.append((258, 3, 1, struct.pack("<H", 32)))
        add_entries.append((259, 3, 1, struct.pack("<H", 8)))
        add_entries.append((262, 3, 1, struct.pack("<H", 1)))
        add_entries.append((270, 2, len(desc), desc))
        add_entries.append((277, 3, 1, struct.pack("<H", 1)))
        add_entries.append((284, 3, 1, struct.pack("<H", 1)))
        add_entries.append((317, 3, 1, struct.pack("<H", 1)))
        add_entries.append((322, 3, 1, struct.pack("<H", tw)))
        add_entries.append((323, 3, 1, struct.pack("<H", th)))
        add_entries.append((324, 4, len(tiles), struct.pack(f"<{len(tiles)}I", *[tiles_base + o for o in tile_blob_offsets])))
        add_entries.append((325, 4, len(tiles), struct.pack(f"<{len(tiles)}I", *[len(x) for x in tiles])))
        add_entries.append((339, 3, 1, struct.pack("<H", 5)))
        n = len(add_entries)
        extra_off = ifd_off + 2 + 12 * n + 4
        head = bytearray(struct.pack("<H", n))
        extra = bytearray()
        for tag, typ, cnt, payload in add_entries:
            if len(payload) <= 4:
                head += struct.pack("<HHI", tag, typ, cnt) + payload.ljust(4, b"\x00")
            else:
                head += struct.pack("<HHII", tag, typ, cnt, extra_off + len(extra))
                extra += payload
                if len(extra) % 2:
                    extra += b"\x00"
        head += struct.pack("<I", 0)
        return bytes(head + extra)
    if ifd_at_end:
        tiles_base = 8
        ifd_off = 8 + len(blob)
        ifd = build_ifd(ifd_off, tiles_base)
        data = b"II*\x00" + struct.pack("<I", ifd_off) + bytes(blob) + ifd
    else:
        probe = build_ifd(8, 0)
        tiles_base = 8 + len(probe)
        ifd = build_ifd(8, tiles_base)
        data = b"II*\x00" + struct.pack("<I", 8) + ifd + bytes(blob)
    with open(path, "wb") as fh:
        fh.write(data)
    exp = array.array("h")
    for row in img_i:
        exp.extend(row)
    return exp.tobytes()


def self_test(tmpdir: str) -> None:
    import os
    cases = [(37, 50, 16, 16, True), (64, 32, 32, 16, False), (16, 16, 16, 16, True), (100, 17, 48, 16, False)]
    for k, (w, h, tw, th, at_end) in enumerate(cases):
        p = os.path.join(tmpdir, f"synthetic_{k}.tif")
        expected = write_synthetic(p, w, h, tw, th, seed=k + 1, ifd_at_end=at_end)
        fh, lay = open_layout(p)
        got = b"".join(b for b, _, _ in iter_bands(fh, lay))
        fh.close()
        assert lay["width"] == w and lay["height"] == h, (lay["width"], lay["height"])
        assert got == expected, f"case {k}: I plane mismatch"
    print(f"capella_slc self-test OK ({len(cases)} synthetic TIFFs, edge padding cropped)")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "selftest":
        self_test(sys.argv[2])
    else:
        print("usage: capella_slc.py selftest <tmpdir>", file=sys.stderr)
        sys.exit(2)
