#!/usr/bin/env python3
"""Pure-stdlib reader for the CCRS MODIS Snow_GrainSize_1.0km GeoTIFFs.

Decodes IFD 0 only (the full-resolution 5700x4800 grid, never an overview):
classic little-endian TIFF, BitsPerSample 16, SampleFormat 2 (int16),
SamplesPerPixel 1, Compression 50000 (ZSTD, stdlib compression.zstd),
Predictor 2 (horizontal differencing, undone per tile row modulo 2^16),
512x512 tiles. Edge-tile padding is cropped.

Subcommands:
  selftest                         byte-exact round trip on synthetic tiles
  etag FILE                        print the S3 multipart ETag (8 MiB parts)
  check FILE ETAG SIZE             full payload check used by download.sh
  stats FILE                       decode and print value statistics (probe)
"""
import hashlib
import json
import os
import struct
import sys
from array import array
from itertools import accumulate

from compression import zstd

WIDTH = 5700
HEIGHT = 4800
TILE = 512
PART_BYTES = 8 * 1024 * 1024
EXPECTED_BAND = b"MODIS_Snow_GrainSize_1000m"
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}

if sys.byteorder != "little":
    raise SystemExit("FATAL: little-endian host required")


def s3_multipart_etag(path, part_bytes=PART_BYTES):
    digests = []
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(part_bytes)
            if not chunk:
                break
            digests.append(hashlib.md5(chunk).digest())
    if len(digests) == 1:
        # single-part upload: plain MD5 (not used by this bucket, kept for completeness)
        return digests[0].hex()
    return hashlib.md5(b"".join(digests)).hexdigest() + "-%d" % len(digests)


def _tag_values(buf, ty, count, value_field):
    size = TYPE_SIZES.get(ty)
    if size is None:
        raise ValueError("unsupported TIFF tag type %d" % ty)
    nbytes = size * count
    if nbytes <= 4:
        raw = value_field[:nbytes]
    else:
        off = struct.unpack("<I", value_field)[0]
        if off + nbytes > len(buf):
            raise ValueError("tag data beyond end of file")
        raw = buf[off:off + nbytes]
    if ty in (1, 7):
        return list(raw)
    if ty == 2:
        return bytes(raw)
    if ty == 3:
        return list(struct.unpack("<%dH" % count, raw))
    if ty == 4:
        return list(struct.unpack("<%dI" % count, raw))
    if ty == 8:
        return list(struct.unpack("<%dh" % count, raw))
    if ty == 9:
        return list(struct.unpack("<%di" % count, raw))
    if ty == 12:
        return list(struct.unpack("<%dd" % count, raw))
    if ty == 16:
        return list(struct.unpack("<%dQ" % count, raw))
    return bytes(raw)


def parse_ifds(buf):
    """Return the list of IFD tag dicts of a classic little-endian TIFF."""
    if buf[:4] != b"II*\x00":
        if buf[:4] == b"II+\x00":
            raise ValueError("BigTIFF not expected for this product")
        raise ValueError("not a classic little-endian TIFF: %r" % buf[:4])
    off = struct.unpack("<I", buf[4:8])[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or off + 2 > len(buf) or len(ifds) > 64:
            raise ValueError("bad IFD chain")
        seen.add(off)
        n = struct.unpack("<H", buf[off:off + 2])[0]
        tags = {}
        for i in range(n):
            e = off + 2 + 12 * i
            tag, ty, count = struct.unpack("<HHI", buf[e:e + 8])
            tags[tag] = _tag_values(buf, ty, count, buf[e + 8:e + 12])
        ifds.append(tags)
        nxt = off + 2 + 12 * n
        off = struct.unpack("<I", buf[nxt:nxt + 4])[0]
    return ifds


def check_ifd0(tags):
    def one(tag, default=None):
        v = tags.get(tag)
        if v is None:
            return default
        return v[0]

    want = {256: WIDTH, 257: HEIGHT, 258: 16, 259: 50000, 277: 1, 317: 2,
            322: TILE, 323: TILE, 339: 2}
    for tag, val in want.items():
        got = one(tag)
        if got != val:
            raise ValueError("IFD0 tag %d = %r, expected %r" % (tag, got, val))
    if one(284, 1) != 1:
        raise ValueError("IFD0 PlanarConfiguration != 1")
    if one(254, 0) != 0:
        raise ValueError("IFD0 is flagged as a reduced-resolution image")
    meta = tags.get(42112, b"")
    if EXPECTED_BAND not in meta:
        raise ValueError("GDAL metadata does not name %s" % EXPECTED_BAND.decode())
    if 42113 in tags:
        raise ValueError("unexpected GDAL_NODATA tag %r (probe found none)" % tags[42113])
    across = (WIDTH + TILE - 1) // TILE
    down = (HEIGHT + TILE - 1) // TILE
    offs, cnts = tags.get(324), tags.get(325)
    if offs is None or cnts is None or len(offs) != across * down or len(cnts) != across * down:
        raise ValueError("IFD0 tile tables do not hold %d entries" % (across * down))
    return across, down, offs, cnts


def undo_predictor2_tile(raw, tw=TILE, th=TILE):
    """Undo TIFF horizontal differencing (Predictor 2) on a 16-bit tile.

    Each row was stored as d[0]=v[0], d[i]=(v[i]-v[i-1]) mod 2^16 in the file's
    little-endian byte order. Reconstruct v as the running sum modulo 2^16 and
    return it as signed int16 (two's complement)."""
    if len(raw) != tw * th * 2:
        raise ValueError("tile inflated to %d bytes, expected %d" % (len(raw), tw * th * 2))
    diffs = array("h")
    diffs.frombytes(raw)  # signed view of each difference
    out = array("h")
    for r in range(th):
        row = diffs[r * tw:(r + 1) * tw]
        acc = list(accumulate(row))
        if min(acc) >= -32768 and max(acc) <= 32767:
            out.extend(acc)
        else:  # explicit wrap-around (two's complement mod 2^16)
            out.extend(((v + 32768) & 0xFFFF) - 32768 for v in acc)
    return out


def decode_ifd0(path):
    """Decode IFD 0 to a row-major array('h') of HEIGHT*WIDTH values."""
    with open(path, "rb") as fh:
        buf = fh.read()
    ifds = parse_ifds(buf)
    across, down, offs, cnts = check_ifd0(ifds[0])
    grid = array("h", bytes(2 * WIDTH * HEIGHT))
    for ty in range(down):
        rows = min(TILE, HEIGHT - ty * TILE)
        for tx in range(across):
            k = ty * across + tx
            off, cnt = offs[k], cnts[k]
            if cnt == 0:
                raise ValueError("sparse (empty) tile %d not expected" % k)
            if off + cnt > len(buf):
                raise ValueError("tile %d beyond end of file" % k)
            tile = undo_predictor2_tile(zstd.decompress(buf[off:off + cnt]))
            cols = min(TILE, WIDTH - tx * TILE)
            x0 = tx * TILE
            for r in range(rows):
                dst = (ty * TILE + r) * WIDTH + x0
                grid[dst:dst + cols] = tile[r * TILE:r * TILE + cols]
    return grid, ifds


def value_stats(grid):
    from collections import Counter
    n = len(grid)
    hist = Counter(grid)
    zeros = hist.get(0, 0)
    neg = sum(c for v, c in hist.items() if v < 0)
    mode_v, mode_c = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    valid = n - zeros
    mean = sum(v * c for v, c in hist.items()) / n
    var = sum(c * (v - mean) ** 2 for v, c in hist.items()) / n
    return {
        "mean": mean,
        "stddev": var ** 0.5,
        "value_count": n,
        "zero_count": zeros,
        "zero_share": zeros / n,
        "negative_count": neg,
        "min": min(hist),
        "max": max(hist),
        "distinct": len(hist),
        "mode_value": mode_v,
        "mode_share": mode_c / n,
        "count_gt255": sum(c for v, c in hist.items() if v > 255),
        "valid_count": valid,
        "sha256": hashlib.sha256(grid.tobytes()).hexdigest(),
    }


# ---------------------------------------------------------------- selftest
def _encode_predictor2(vals, tw, th):
    out = array("H")
    for r in range(th):
        prev = 0
        for c in range(tw):
            v = vals[r * tw + c] & 0xFFFF
            out.append((v - prev) & 0xFFFF if c else v)
            prev = v
    return out.tobytes()


def _write_tiff(path, width, height, tiles_vals, band=EXPECTED_BAND):
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    blobs = []
    for ty in range(down):
        for tx in range(across):
            blobs.append(zstd.compress(_encode_predictor2(tiles_vals[ty * across + tx], TILE, TILE), 3))
    meta = b"<GDALMetadata><Item name=\"Band_1\">" + band + b"</Item></GDALMetadata>\x00"
    n_tiles = len(blobs)
    entries = []
    extra = bytearray()
    ifd_off = 8
    n_entries = 14
    extra_base = ifd_off + 2 + 12 * n_entries + 4

    def add(tag, ty, count, payload):
        nonlocal extra
        if len(payload) <= 4:
            entries.append(struct.pack("<HHI", tag, ty, count) + payload.ljust(4, b"\0"))
        else:
            pos = extra_base + len(extra)
            extra += payload
            if len(extra) % 2:
                extra += b"\0"
            entries.append(struct.pack("<HHII", tag, ty, count, pos))

    data_base_placeholder = []
    add(256, 3, 1, struct.pack("<H", width))
    add(257, 3, 1, struct.pack("<H", height))
    add(258, 3, 1, struct.pack("<H", 16))
    add(259, 3, 1, struct.pack("<H", 50000))
    add(262, 3, 1, struct.pack("<H", 1))
    add(277, 3, 1, struct.pack("<H", 1))
    add(284, 3, 1, struct.pack("<H", 1))
    add(317, 3, 1, struct.pack("<H", 2))
    add(322, 3, 1, struct.pack("<H", TILE))
    add(323, 3, 1, struct.pack("<H", TILE))
    # offsets are filled after the layout is known
    off_entry_index = len(entries)
    add(324, 4, n_tiles, bytes(4 * n_tiles) if n_tiles > 1 else bytes(4))
    off_pos = extra_base + len(extra) - 4 * n_tiles if n_tiles > 1 else None
    add(325, 4, n_tiles, struct.pack("<%dI" % n_tiles, *[len(b) for b in blobs]))
    add(339, 3, 1, struct.pack("<H", 2))
    add(42112, 2, len(meta), meta)
    assert len(entries) == n_entries
    data_base = extra_base + len(extra)
    offsets = []
    pos = data_base
    for b in blobs:
        offsets.append(pos)
        pos += len(b)
    if n_tiles > 1:
        extra[off_pos - extra_base:off_pos - extra_base + 4 * n_tiles] = struct.pack("<%dI" % n_tiles, *offsets)
    else:
        entries[off_entry_index] = struct.pack("<HHII", 324, 4, 1, offsets[0])
    del data_base_placeholder
    with open(path, "wb") as fh:
        fh.write(b"II*\x00" + struct.pack("<I", ifd_off))
        fh.write(struct.pack("<H", n_entries) + b"".join(entries) + struct.pack("<I", 0))
        fh.write(bytes(extra))
        for b in blobs:
            fh.write(b)


def selftest():
    import random
    import tempfile
    rng = random.Random(20261222)
    # 1) predictor round trip with wrap-around extremes on one tile
    vals = []
    for i in range(TILE * TILE):
        m = i % 7
        if m == 0:
            vals.append(-32768)
        elif m == 1:
            vals.append(32767)
        elif m == 2:
            vals.append(0)
        else:
            vals.append(rng.randint(-32768, 32767))
    got = undo_predictor2_tile(_encode_predictor2(vals, TILE, TILE))
    if list(got) != vals:
        raise SystemExit("selftest FAILED: predictor-2 round trip")
    # 2) full synthetic file with the production geometry: edge padding must be cropped
    global WIDTH, HEIGHT
    saved = (WIDTH, HEIGHT)
    try:
        WIDTH, HEIGHT = 700, 600  # 2x2 tiles with right/bottom padding
        truth = array("h", [rng.choice((0, 0, 0, 5, 12, 300, 412, 450, 2480, rng.randint(-32768, 32767)))
                            for _ in range(WIDTH * HEIGHT)])
        tiles = []
        for ty in range(2):
            for tx in range(2):
                t = []
                for r in range(TILE):
                    for c in range(TILE):
                        y, x = ty * TILE + r, tx * TILE + c
                        t.append(truth[y * WIDTH + x] if (y < HEIGHT and x < WIDTH) else 7777)
                tiles.append(t)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "synthetic.tif")
            _write_tiff(p, WIDTH, HEIGHT, tiles)
            grid, _ = decode_ifd0(p)
        if grid.tobytes() != truth.tobytes():
            raise SystemExit("selftest FAILED: synthetic ZSTD+predictor-2 TIFF decode")
    finally:
        WIDTH, HEIGHT = saved
    # 3) multipart ETag helper against a known construction
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "blob")
        data = bytes(rng.getrandbits(8) for _ in range(1000)) * 20000  # 20 MB -> 3 parts
        with open(p, "wb") as fh:
            fh.write(data)
        parts = [hashlib.md5(data[i:i + PART_BYTES]).digest() for i in range(0, len(data), PART_BYTES)]
        want = hashlib.md5(b"".join(parts)).hexdigest() + "-3"
        if s3_multipart_etag(p) != want:
            raise SystemExit("selftest FAILED: multipart etag")
    print("selftest ok: predictor-2 wrap-around, synthetic 2x2-tile ZSTD COG decode with edge crop, multipart ETag")


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "etag":
        print(s3_multipart_etag(argv[2]))
    elif cmd == "check":
        path, etag, size = argv[2], argv[3], int(argv[4])
        if os.path.getsize(path) != size:
            raise SystemExit("FATAL: %s size %d != pinned %d" % (path, os.path.getsize(path), size))
        got = s3_multipart_etag(path)
        if got != etag:
            raise SystemExit("FATAL: %s multipart ETag %s != pinned %s" % (path, got, etag))
        with open(path, "rb") as fh:
            buf = fh.read()
        ifds = parse_ifds(buf)
        check_ifd0(ifds[0])
        print("check ok %s size=%d etag=%s ifds=%d" % (os.path.basename(path), size, etag, len(ifds)))
    elif cmd == "stats":
        grid, _ = decode_ifd0(argv[2])
        st = value_stats(grid)
        print(json.dumps(st, sort_keys=True))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
