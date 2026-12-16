#!/usr/bin/env python3
"""HRSL v1.5 general-population COG tiles -> positive float64 cell streams.

Pure standard library. Subcommands:
  selftest        synthetic BigTIFF/classic TIFF round trip through the decoder
  check-download  validate pinned downloads (size, TIFF tags) and record SHA-256
  build           decode IFD0 (full resolution) of every pinned tile, drop NaN
                  and exact-0 cells, apply the fill rule, write samples + index

Output order of one sample: internal 256x256 tiles in TIFF tile-index order
(row-major over the tile grid, north to south, west to east), cells row-major
inside each tile, with the right/bottom edge padding outside the raster
trimmed. Only finite cells > 0 are kept (see README for the missing-value
policy). Overview IFDs (IFD1..) are never read.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import struct
import sys
import zlib

DATASET_ID = "dataforgood_hrsl_v15_population_density_f64"
SERIES_ID = "hrsl_general_v15_population_f64"
TILE = 256
TILE_BYTES = TILE * TILE * 8
FILL_LIMIT = 0.80          # a tile whose most common value is >= 80% of kept cells is excluded
MIN_VALUES = 100_000       # per kept tile
MIN_DISTINCT = 5           # per kept tile
MIN_KEPT_TILES = 16
MAX_TOTAL_BYTES = 1_000_000_000
PIXEL = 1.0 / 3600.0

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8,
             11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f",
            12: "d", 16: "Q", 17: "q", 18: "Q"}


def log(msg):
    print(msg, flush=True)


def fatal(msg):
    print("FATAL: " + msg, file=sys.stderr, flush=True)
    sys.exit(1)


# --------------------------------------------------------------------------
# TIFF IFD0 parser (classic and BigTIFF, little-endian only)
# --------------------------------------------------------------------------
def parse_ifd0(buf):
    if buf[:2] != b"II":
        raise ValueError("not a little-endian TIFF")
    magic = struct.unpack_from("<H", buf, 2)[0]
    if magic == 43:
        bsize, zero = struct.unpack_from("<HH", buf, 4)
        if bsize != 8 or zero != 0:
            raise ValueError("bad BigTIFF header")
        off = struct.unpack_from("<Q", buf, 8)[0]
        cnt_fmt, ent_fmt, esz, inline, ptr_fmt = "<Q", "<HHQ", 20, 8, "<Q"
    elif magic == 42:
        off = struct.unpack_from("<I", buf, 4)[0]
        cnt_fmt, ent_fmt, esz, inline, ptr_fmt = "<H", "<HHI", 12, 4, "<I"
    else:
        raise ValueError("bad TIFF magic %d" % magic)
    n = struct.unpack_from(cnt_fmt, buf, off)[0]
    base = off + struct.calcsize(cnt_fmt)
    tags = {}
    for i in range(n):
        e = base + i * esz
        tag, typ, count = struct.unpack_from(ent_fmt, buf, e)
        voff = e + struct.calcsize(ent_fmt)
        size = TYPE_SIZE[typ] * count
        if size > inline:
            voff = struct.unpack_from(ptr_fmt, buf, voff)[0]
        if voff + size > len(buf):
            raise ValueError("tag %d data outside file" % tag)
        if typ == 2:
            tags[tag] = bytes(buf[voff:voff + size]).rstrip(b"\0").decode("latin-1")
        elif typ in (5, 10):
            tags[tag] = struct.unpack_from("<%d%s" % (2 * count, "I" if typ == 5 else "i"), buf, voff)
        else:
            tags[tag] = struct.unpack_from("<%d%s" % (count, TYPE_FMT[typ]), buf, voff)
    return tags


def check_tags(tags, width, height, file_size):
    """Assert the IFD0 layout this recipe relies on. Returns (offsets, counts, tiles_x, tiles_y)."""
    def one(tag, default=None):
        v = tags.get(tag)
        if v is None:
            return default
        if len(v) != 1:
            raise ValueError("tag %d has %d values" % (tag, len(v)))
        return v[0]
    problems = []
    if one(254, 0) != 0:
        problems.append("NewSubfileType != 0 (not a full-resolution image)")
    if one(256) != width or one(257) != height:
        problems.append("size %sx%s != pinned %dx%d" % (one(256), one(257), width, height))
    if one(258) != 64:
        problems.append("BitsPerSample %s != 64" % one(258))
    if one(339) != 3:
        problems.append("SampleFormat %s != 3 (IEEE float)" % one(339))
    if one(259) != 8:
        problems.append("Compression %s != 8 (Deflate)" % one(259))
    if one(317) != 1:
        problems.append("Predictor %s != 1" % one(317))
    if one(277, 1) != 1:
        problems.append("SamplesPerPixel %s != 1" % one(277))
    if one(284, 1) != 1:
        problems.append("PlanarConfiguration %s != 1" % one(284))
    if one(322) != TILE or one(323) != TILE:
        problems.append("tile size %sx%s != 256x256" % (one(322), one(323)))
    if tags.get(42113, "").strip().lower() != "nan":
        problems.append("GDAL_NODATA %r != nan" % tags.get(42113))
    scale = tags.get(33550)
    if not scale or abs(scale[0] - PIXEL) > 1e-9 or abs(scale[1] - PIXEL) > 1e-9:
        problems.append("ModelPixelScale %r is not 1 arcsecond" % (scale,))
    tiles_x = (width + TILE - 1) // TILE
    tiles_y = (height + TILE - 1) // TILE
    offs, cnts = tags.get(324), tags.get(325)
    if offs is None or cnts is None or len(offs) != tiles_x * tiles_y or len(cnts) != len(offs):
        problems.append("TileOffsets/TileByteCounts missing or not %d entries" % (tiles_x * tiles_y))
    else:
        for o, c in zip(offs, cnts):
            if o + c > file_size:
                problems.append("tile data beyond end of file")
                break
    if problems:
        raise ValueError("; ".join(problems))
    return offs, cnts, tiles_x, tiles_y


# --------------------------------------------------------------------------
# Decoder
# --------------------------------------------------------------------------
NAN8 = struct.pack("<d", float("nan"))
NAN_ROW = NAN8 * TILE
NAN_TILE = NAN_ROW * TILE


class Stats:
    def __init__(self):
        self.nan = 0
        self.zero = 0
        self.kept = 0
        self.counter = collections.Counter()
        self.tiles_all_nan = 0
        self.tiles_with_data = 0
        self.sparse_tiles = 0


def decode_tile_values(buf, offs, cnts, tiles_x, width, height, stats, sink):
    """Decode IFD0 tiles in tile-index order; call sink(list_of_positive_floats) per row run."""
    nan_blobs = set()
    for ti in range(len(offs)):
        ty, tx = divmod(ti, tiles_x)
        h = min(TILE, height - ty * TILE)
        w = min(TILE, width - tx * TILE)
        o, c = offs[ti], cnts[ti]
        if c == 0:
            # GDAL sparse tile: whole tile is nodata
            stats.sparse_tiles += 1
            stats.nan += h * w
            continue
        blob = bytes(buf[o:o + c])
        if blob in nan_blobs:
            stats.tiles_all_nan += 1
            stats.nan += h * w
            continue
        raw = zlib.decompress(blob)
        if len(raw) != TILE_BYTES:
            raise ValueError("tile %d inflates to %d bytes, expected %d" % (ti, len(raw), TILE_BYTES))
        if raw == NAN_TILE:
            nan_blobs.add(blob)
            stats.tiles_all_nan += 1
            stats.nan += h * w
            continue
        stats.tiles_with_data += 1
        nan_prefix = NAN_ROW[:w * 8]
        fmt = "<%dd" % w
        for r in range(h):
            start = r * TILE * 8
            row = raw[start:start + w * 8]
            if row == nan_prefix:
                stats.nan += w
                continue
            vals = struct.unpack(fmt, row)
            pos = [v for v in vals if v > 0.0]
            if len(pos) != w:
                for v in vals:
                    if v > 0.0:
                        continue
                    if v != v:
                        stats.nan += 1
                    elif v == 0.0:
                        stats.zero += 1
                    else:
                        raise ValueError("negative value %r in tile %d row %d" % (v, ti, r))
            if pos:
                if math.inf in pos:
                    raise ValueError("infinite value in tile %d row %d" % (ti, r))
                stats.kept += len(pos)
                stats.counter.update(pos)
                sink(pos)


def f32_exact(v):
    return struct.unpack("<f", struct.pack("<f", v))[0] == v


def decode_file(path, width, height):
    with open(path, "rb") as fh:
        buf = fh.read()
    tags = parse_ifd0(buf)
    offs, cnts, tiles_x, tiles_y = check_tags(tags, width, height, len(buf))
    stats = Stats()
    out = array.array("d")
    decode_tile_values(buf, offs, cnts, tiles_x, width, height, stats, out.extend)
    if sys.byteorder != "little":
        out.byteswap()
    return tags, stats, out


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def read_sources(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def paths(args):
    root = os.path.join(args.repo_root, args.data_dir)
    return {
        "root": root,
        "downloads": os.path.join(root, "downloads", DATASET_ID),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def load_sha_record(p):
    rec = {}
    path = os.path.join(p["downloads"], "sha256.tsv")
    if not os.path.exists(path):
        fatal("missing %s (run download.sh)" % path)
    with open(path) as fh:
        for line in fh:
            name, digest, size = line.rstrip("\n").split("\t")
            rec[name] = (digest, int(size))
    return rec


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------
def cmd_check_download(args):
    p = paths(args)
    rows = read_sources(args.sources)
    lines = []
    for row in rows:
        path = os.path.join(p["downloads"], "tiles", row["file_name"])
        size = os.path.getsize(path)
        if size != int(row["size_bytes"]):
            fatal("%s size %d != pinned %s" % (row["file_name"], size, row["size_bytes"]))
        with open(path, "rb") as fh:
            head = fh.read(4 << 20)
        try:
            tags = parse_ifd0(head)
            offs, cnts, tx, ty = check_tags(tags, int(row["width"]), int(row["height"]), size)
        except (ValueError, struct.error, KeyError) as exc:
            fatal("%s: invalid TIFF IFD0: %s" % (row["file_name"], exc))
        nonempty = [c for c in cnts if c > 791]
        if len(cnts) != int(row["ifd0_tiles"]) or len(nonempty) != int(row["ifd0_nonempty_tiles"]) \
                or sum(nonempty) != int(row["ifd0_nonempty_bytes"]):
            fatal("%s: IFD0 tile table differs from the pinned probe" % row["file_name"])
        digest = sha256_file(path)
        lines.append("%s\t%s\t%d" % (row["file_name"], digest, size))
        log("ok %s size=%d tiles=%d nonempty=%d sha256=%s" % (row["file_name"], size, len(cnts), len(nonempty), digest))
    with open(os.path.join(p["downloads"], "sha256.tsv"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    log("check-download ok files=%d" % len(rows))


def cmd_build(args):
    p = paths(args)
    rows = read_sources(args.sources)
    shas = load_sha_record(p)
    os.makedirs(p["samples"], exist_ok=True)
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    for name in os.listdir(p["samples"]):
        if name.endswith(".bin") or name.endswith(".part"):
            os.remove(os.path.join(p["samples"], name))
    index_rows, excluded, total = [], [], 0
    for row in rows:
        path = os.path.join(p["downloads"], "tiles", row["file_name"])
        digest, size = shas[row["file_name"]]
        if os.path.getsize(path) != size or sha256_file(path) != digest:
            fatal("%s does not match the SHA-256 recorded by download.sh" % row["file_name"])
        width, height = int(row["width"]), int(row["height"])
        try:
            tags, st, out = decode_file(path, width, height)
        except (ValueError, struct.error, zlib.error) as exc:
            fatal("%s: %s" % (row["file_name"], exc))
        cells = width * height
        if st.nan + st.zero + st.kept != cells:
            fatal("%s: cell accounting %d+%d+%d != %d" % (row["file_name"], st.nan, st.zero, st.kept, cells))
        top_value, top_count = st.counter.most_common(1)[0] if st.kept else (None, 0)
        top_frac = top_count / st.kept if st.kept else 1.0
        f32 = sum(n for v, n in st.counter.items() if f32_exact(v))
        info = {
            "tile_key": row["tile_key"], "source_file": row["file_name"],
            "region": row["region"], "width": width, "height": height,
            "lon_west": float(row["lon_west"]), "lat_north": float(row["lat_north"]),
            "cells": cells, "nan_cells_dropped": st.nan, "zero_cells_dropped": st.zero,
            "value_count": st.kept, "distinct_values": len(st.counter),
            "top_value": top_value, "top_value_fraction": round(top_frac, 6),
            "float32_exact_values": f32,
            "tiles_with_data": st.tiles_with_data, "tiles_all_nan": st.tiles_all_nan,
            "sparse_tiles": st.sparse_tiles,
        }
        reason = None
        if top_frac >= FILL_LIMIT:
            reason = "fill: top value covers %.3f >= %.2f of kept cells" % (top_frac, FILL_LIMIT)
        elif st.kept < MIN_VALUES:
            reason = "too few positive cells (%d < %d)" % (st.kept, MIN_VALUES)
        elif len(st.counter) < MIN_DISTINCT:
            reason = "too few distinct values (%d < %d)" % (len(st.counter), MIN_DISTINCT)
        if reason:
            info["excluded_reason"] = reason
            excluded.append(info)
            log("EXCLUDE %s %s" % (row["tile_key"], reason))
            continue
        data = out.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, row["tile_key"] + ".bin")
        dst = os.path.join(p["root"], rel)
        with open(dst + ".part", "wb") as fh:
            fh.write(data)
        os.replace(dst + ".part", dst)
        total += len(data)
        info.update({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "min": min(out), "max": max(out),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        index_rows.append(info)
        log("sample %s values=%d distinct=%d top=%.4f zeros=%d f32exact=%d min=%r max=%r bytes=%d"
            % (row["tile_key"], st.kept, len(st.counter), top_frac, st.zero, f32,
               info["min"], info["max"], len(data)))
    if len(index_rows) < MIN_KEPT_TILES:
        fatal("only %d tiles kept (< %d)" % (len(index_rows), MIN_KEPT_TILES))
    if total > MAX_TOTAL_BYTES:
        fatal("primary output %d bytes exceeds %d" % (total, MAX_TOTAL_BYTES))
    order = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
             "float_format", "endianness", "element_size_bytes", "sample_size_bytes",
             "value_count"]
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for r in index_rows:
            rec = {k: r[k] for k in order}
            rec.update({k: v for k, v in r.items() if k not in rec})
            fh.write(json.dumps(rec, sort_keys=False) + "\n")
    with open(os.path.join(p["filtered"], "ingest_stats.json"), "w") as fh:
        json.dump({"kept": len(index_rows), "excluded": excluded,
                   "total_size_bytes": total,
                   "total_values": sum(r["value_count"] for r in index_rows),
                   "fill_limit": FILL_LIMIT}, fh, indent=1)
    log("build ok samples=%d excluded=%d total_bytes=%d values=%d"
        % (len(index_rows), len(excluded), total, total // 8))


# --------------------------------------------------------------------------
# self-test on a synthetic tiled float64 TIFF
# --------------------------------------------------------------------------
def make_tiff(width, height, cells, big=True, sparse=()):
    """cells: dict (y, x) -> float; others NaN. Returns TIFF bytes with deflate 256x256 tiles."""
    tiles_x = (width + TILE - 1) // TILE
    tiles_y = (height + TILE - 1) // TILE
    blobs = []
    for ty in range(tiles_y):
        for tx in range(tiles_x):
            if (ty, tx) in sparse:
                blobs.append(b"")
                continue
            vals = array.array("d", [float("nan")]) * (TILE * TILE)
            for (y, x), v in cells.items():
                if y // TILE == ty and x // TILE == tx:
                    vals[(y % TILE) * TILE + (x % TILE)] = v
            if sys.byteorder != "little":
                vals.byteswap()
            blobs.append(zlib.compress(vals.tobytes(), 6))
    entries = [
        (256, 4, [width]), (257, 4, [height]), (258, 3, [64]), (259, 3, [8]),
        (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [1]),
        (322, 3, [TILE]), (323, 3, [TILE]), (339, 3, [3]),
        (33550, 12, [PIXEL, PIXEL, 0.0]),
        (42113, 2, b"nan\0"),
    ]
    ntiles = len(blobs)
    off_type, cnt_type = (16, 16) if big else (4, 4)
    entries.append((324, off_type, [0] * ntiles))
    entries.append((325, cnt_type, [len(b) for b in blobs]))
    entries.sort()
    hdr_size = 16 if big else 8
    esz, cnt_sz, inline = (20, 8, 8) if big else (12, 2, 4)
    ifd_size = cnt_sz + len(entries) * esz + (8 if big else 4)
    extra_off = hdr_size + ifd_size
    extra = bytearray()
    layout = []
    for tag, typ, vals in entries:
        if typ == 2:
            payload = bytes(vals)
            count = len(payload)
        else:
            payload = None
            count = len(vals)
        size = TYPE_SIZE[typ] * count
        layout.append((tag, typ, vals, count, size, None if size <= inline else extra_off + len(extra)))
        if size > inline:
            extra += b"\0" * size
            if len(extra) % 2:
                extra += b"\0"
    data_off = extra_off + len(extra)
    offsets, pos = [], data_off
    for b in blobs:
        offsets.append(pos if b else 0)
        pos += len(b)
    out = bytearray()
    out += b"II" + (struct.pack("<HHHQ", 43, 8, 0, hdr_size) if big else struct.pack("<HI", 42, hdr_size))
    out += struct.pack("<Q" if big else "<H", len(entries))
    extra_buf = bytearray(extra)
    for tag, typ, vals, count, size, where in layout:
        if tag == 324:
            vals = offsets
        if typ == 2:
            payload = bytes(vals)
        else:
            payload = struct.pack("<%d%s" % (count, TYPE_FMT[typ]), *vals)
        if where is None:
            field = payload + b"\0" * (inline - len(payload))
        else:
            field = struct.pack("<Q" if big else "<I", where)
            extra_buf[where - extra_off:where - extra_off + size] = payload
        out += struct.pack("<HHQ" if big else "<HHI", tag, typ, count) + field
    out += struct.pack("<Q" if big else "<I", 0)
    assert len(out) == extra_off
    out += extra_buf
    for b in blobs:
        out += b
    return bytes(out)


def synthetic_case():
    width, height = 300, 270    # 2x2 tiles, padded edges
    cells = {}
    # tile (0,0): run of identical values + a zero
    for x in range(10, 60):
        cells[(5, x)] = 4.778292
    cells[(6, 11)] = 0.0
    cells[(255, 255)] = 1.5
    # tile (0,1): values at the right edge, inside the raster (x < 300)
    cells[(0, 299)] = 2.25
    cells[(100, 256)] = 1e-6
    # tile (1,1): bottom-right corner
    cells[(269, 299)] = 123.456789
    cells[(260, 270)] = 0.36466000000000004
    # tile (1,0) left all NaN
    expected = []
    tiles_x = 2
    for ti in range(4):
        ty, tx = divmod(ti, tiles_x)
        for r in range(TILE):
            for c in range(TILE):
                y, x = ty * TILE + r, tx * TILE + c
                if y < height and x < width and cells.get((y, x), 0.0) > 0:
                    expected.append(cells[(y, x)])
    return width, height, cells, expected


def cmd_selftest(_args=None):
    import tempfile
    width, height, cells, expected = synthetic_case()
    for big in (True, False):
        for sparse in ((), ((1, 0),)):
            blob = make_tiff(width, height, cells, big=big, sparse=sparse)
            with tempfile.NamedTemporaryFile(suffix=".tif", delete=False) as fh:
                fh.write(blob)
                tmp = fh.name
            try:
                tags, st, out = decode_file(tmp, width, height)
            finally:
                os.remove(tmp)
            if list(out) != expected:
                fatal("selftest: decoded values differ (big=%s sparse=%s)" % (big, sparse))
            if st.zero != 1 or st.kept != len(expected) or st.nan + st.zero + st.kept != width * height:
                fatal("selftest: cell accounting wrong (big=%s): %d %d %d" % (big, st.nan, st.zero, st.kept))
    # negative and inf must be fatal
    for bad in (-1.0, float("inf")):
        c2 = dict(cells)
        c2[(7, 7)] = bad
        blob = make_tiff(width, height, c2)
        with tempfile.NamedTemporaryFile(suffix=".tif", delete=False) as fh:
            fh.write(blob)
            tmp = fh.name
        try:
            decode_file(tmp, width, height)
        except ValueError:
            pass
        else:
            fatal("selftest: value %r was not rejected" % bad)
        finally:
            os.remove(tmp)
    # predictor != 1 must be rejected
    blob = bytearray(make_tiff(width, height, cells))
    tags = parse_ifd0(blob)
    try:
        bad = dict(tags)
        bad[317] = (2,)
        check_tags(bad, width, height, len(blob))
    except ValueError:
        pass
    else:
        fatal("selftest: Predictor=2 not rejected")
    log("selftest ok (BigTIFF + classic, sparse tile, edge trim, zero/NaN drop, bad values rejected, %d values)" % len(expected))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "check-download", "build"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources")
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-download": cmd_check_download, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
