#!/usr/bin/env python3
"""Geomorpho90m 3-arcsec geomorphon tiles -> raw uint8 rasters (builder side).

Pure standard library. Subcommands:
  selftest                      decode synthetic GeoTIFFs (classic + BigTIFF,
                                LONG/LONG8/SHORT strip arrays, multi-row strips)
  check-tar <path> <block>      download-time payload check: gzip CRC, tar
                                member names/bounds, GeoTIFF tags of every
                                member, decode of every member to 0..10 codes
  build --data-dir D --recipe-dir R

Selection rule (shared constants, re-implemented independently by
verify_geom.py): stream every member of the pinned blocks, keep tiles with
>= 95% nonzero cells and no single class above 60% of the tile, sort by tile
name, take all if <= MAX_TILES else MAX_TILES evenly spaced picks
(index floor((i + 0.5) * n / MAX_TILES)).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
import tarfile
import zlib
from concurrent.futures import ProcessPoolExecutor

DATASET_ID = "opentopography_geomorpho90m_geomorphon_landform_u8"
SERIES_ID = "geom_3s_tile_u8"
BLOCKS = ["n30e060", "n30e090", "n30w120"]
SIZE = 6000
CELLS = SIZE * SIZE
MAX_CODE = 10
MIN_NONZERO_FRAC = 0.95
MAX_CLASS_FRAC = 0.60
MAX_TILES = 24
MIN_TILES = 12
PIXEL_DEG = 5.0 / SIZE
TILE_RE = re.compile(r"^geom_90M_([ns])(\d{2})([ew])(\d{3})\.tif$")
BLOCK_RE = re.compile(r"^([ns])(\d{2})([ew])(\d{3})$")

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q", 17: "q", 18: "Q"}


class TiffError(Exception):
    pass


def parse_corner(prefix_ns, lat, prefix_ew, lon):
    la = int(lat) * (1 if prefix_ns == "n" else -1)
    lo = int(lon) * (1 if prefix_ew == "e" else -1)
    return la, lo


def tile_corner(name):
    m = TILE_RE.match(name)
    if not m:
        raise TiffError(f"unexpected tile name {name!r}")
    return parse_corner(*m.groups())


def block_corner(block):
    m = BLOCK_RE.match(block)
    if not m:
        raise TiffError(f"bad block {block!r}")
    return parse_corner(*m.groups())


def read_ifd(buf):
    """Return (tags dict tag->tuple|bytes) for the first IFD of a TIFF/BigTIFF."""
    if len(buf) < 16:
        raise TiffError("short file")
    bo = buf[:2]
    if bo == b"II":
        e = "<"
    elif bo == b"MM":
        e = ">"
    else:
        raise TiffError("not a TIFF")
    magic = struct.unpack_from(e + "H", buf, 2)[0]
    if magic == 42:
        big = False
        off = struct.unpack_from(e + "I", buf, 4)[0]
    elif magic == 43:
        big = True
        bsz, zero, off = struct.unpack_from(e + "HHQ", buf, 4)
        if bsz != 8 or zero != 0:
            raise TiffError("bad BigTIFF header")
    else:
        raise TiffError(f"bad TIFF magic {magic}")
    if off <= 0 or off >= len(buf):
        raise TiffError("IFD offset out of range")
    if big:
        n = struct.unpack_from(e + "Q", buf, off)[0]
        pos, esz, cfmt, inline = off + 8, 20, "Q", 8
    else:
        n = struct.unpack_from(e + "H", buf, off)[0]
        pos, esz, cfmt, inline = off + 2, 12, "I", 4
    if n == 0 or n > 4096:
        raise TiffError("implausible IFD entry count")
    tags = {}
    for i in range(n):
        p = pos + i * esz
        tag, typ = struct.unpack_from(e + "HH", buf, p)
        count = struct.unpack_from(e + cfmt, buf, p + 4)[0]
        tsz = TYPE_SIZES.get(typ)
        if tsz is None:
            continue
        nbytes = tsz * count
        vpos = p + 4 + (8 if big else 4)
        if nbytes > inline:
            vpos = struct.unpack_from(e + cfmt, buf, vpos)[0]
        if vpos + nbytes > len(buf):
            raise TiffError(f"tag {tag} data out of range")
        raw = buf[vpos:vpos + nbytes]
        if typ in (2, 7):
            tags[tag] = bytes(raw)
        elif typ in (5, 10):
            f = "I" if typ == 5 else "i"
            vals = struct.unpack(e + f * (2 * count), raw)
            tags[tag] = tuple(vals[k] / vals[k + 1] if vals[k + 1] else math.nan for k in range(0, len(vals), 2))
        else:
            tags[tag] = struct.unpack(e + TYPE_FMT[typ] * count, raw)
    return tags


def one(tags, tag, default=None):
    v = tags.get(tag)
    if v is None:
        if default is None:
            raise TiffError(f"missing tag {tag}")
        return default
    if len(v) != 1:
        raise TiffError(f"tag {tag} expected 1 value, got {len(v)}")
    return v[0]


def check_tags(tags, name=None, size=SIZE):
    """Validate the GeoTIFF layout; return (offsets, counts, rows_per_strip)."""
    w, h = one(tags, 256), one(tags, 257)
    if (w, h) != (size, size):
        raise TiffError(f"raster {w}x{h}, want {size}x{size}")
    if tags.get(258) != (8,):
        raise TiffError(f"BitsPerSample {tags.get(258)}")
    if one(tags, 277, 1) != 1:
        raise TiffError("SamplesPerPixel != 1")
    if one(tags, 339, 1) != 1:
        raise TiffError("SampleFormat != 1 (unsigned int)")
    if one(tags, 259) != 8:
        raise TiffError(f"Compression {one(tags, 259)} != 8 (Deflate)")
    if one(tags, 317, 1) != 1:
        raise TiffError(f"Predictor {one(tags, 317, 1)} != 1")
    if one(tags, 284, 1) not in (1, 2):  # GDAL writes 2 (separate) for single-band rasters; identical layout
        raise TiffError("PlanarConfiguration not 1/2")
    desc = tags.get(270)
    if desc is not None and not desc.startswith(b"geom "):
        raise TiffError(f"ImageDescription {desc[:60]!r} is not the geom variable")
    if 322 in tags or 324 in tags:
        raise TiffError("tiled TIFF not expected")
    nodata = tags.get(42113)
    if nodata is None or nodata.rstrip(b"\x00").strip() != b"0":
        raise TiffError(f"GDAL_NODATA {nodata!r} != '0'")
    rps = one(tags, 278, h)
    rps = min(rps, h)
    offs, cnts = tags.get(273), tags.get(279)
    nstrips = (h + rps - 1) // rps
    if offs is None or cnts is None or len(offs) != nstrips or len(cnts) != nstrips:
        raise TiffError(f"strip arrays do not match {nstrips} strips")
    if name is not None:
        lat0, lon0 = tile_corner(name)
        scale = tags.get(33550)
        tie = tags.get(33922)
        if scale is None or tie is None or len(tie) < 6:
            raise TiffError("missing georeferencing tags")
        px = 5.0 / size
        if abs(scale[0] - px) > 1e-9 or abs(scale[1] - px) > 1e-9:
            raise TiffError(f"pixel scale {scale[:2]}")
        if tie[0] != 0 or tie[1] != 0 or abs(tie[3] - lon0) > 1e-6 or abs(tie[4] - (lat0 + 5)) > 1e-6:
            raise TiffError(f"tie point {tie[:6]} does not match tile {name} (UL {lon0},{lat0 + 5})")
    return offs, cnts, rps


def decode_tiff(buf, name=None, size=SIZE):
    tags = read_ifd(buf)
    offs, cnts, rps = check_tags(tags, name, size)
    parts = []
    for i, (o, c) in enumerate(zip(offs, cnts)):
        rows = min(rps, size - i * rps)
        if o + c > len(buf):
            raise TiffError(f"strip {i} out of range")
        d = zlib.decompress(buf[o:o + c])
        if len(d) != rows * size:
            raise TiffError(f"strip {i} decoded to {len(d)} bytes, want {rows * size}")
        parts.append(d)
    raster = b"".join(parts)
    if len(raster) != size * size:
        raise TiffError("raster length mismatch")
    if raster.translate(None, bytes(range(MAX_CODE + 1))):
        raise TiffError(f"value above {MAX_CODE} present")
    return raster


def histogram(raster):
    return [raster.count(bytes([v])) for v in range(MAX_CODE + 1)]


def qualifies(hist, cells=CELLS):
    nonzero = cells - hist[0]
    return nonzero >= MIN_NONZERO_FRAC * cells and max(hist[1:]) <= MAX_CLASS_FRAC * cells


def select(names):
    names = sorted(names)
    n = len(names)
    if n <= MAX_TILES:
        return names
    return [names[int((i + 0.5) * n / MAX_TILES)] for i in range(MAX_TILES)]


def iter_block(path, block):
    """Yield (member_name, tiff_bytes) for every member; verifies the gzip CRC."""
    blat, blon = block_corner(block)
    seen = set()
    with open(path, "rb") as fh, gzip.GzipFile(fileobj=fh, mode="rb") as gz:
        with tarfile.open(fileobj=gz, mode="r|") as tf:
            for m in tf:
                base = os.path.basename(m.name)
                if m.isdir():
                    continue
                if m.islnk():
                    # Some upstream tars repeat a tile as a hard link to itself
                    # (same name, type '1', size 0); it adds no data.
                    if m.linkname in (m.name, base, "./" + base) and base in seen:
                        continue
                    raise TiffError(f"unexpected hard link {m.name!r} -> {m.linkname!r}")
                if not m.isfile():
                    raise TiffError(f"unexpected tar member type {m.name!r}")
                if m.name not in (base, "./" + base):
                    raise TiffError(f"unexpected tar member path {m.name!r}")
                lat, lon = tile_corner(base)
                if not (blat <= lat < blat + 30 and blon <= lon < blon + 30) or lat % 5 or lon % 5:
                    raise TiffError(f"tile {base} outside block {block}")
                if base in seen:
                    raise TiffError(f"duplicate member {base}")
                seen.add(base)
                data = tf.extractfile(m).read()
                if len(data) != m.size:
                    raise TiffError(f"short member {base}")
                yield base, data
        while gz.read(1 << 20):
            pass
    if not seen:
        raise TiffError(f"no members in {path}")


def scan_block(args):
    path, block = args
    out = []
    for name, data in iter_block(path, block):
        raster = decode_tiff(data, name)
        hist = histogram(raster)
        out.append({
            "tile": name[:-4], "block": block, "member": name, "member_bytes": len(data),
            "histogram": hist, "nonzero_frac": (CELLS - hist[0]) / CELLS,
            "max_class_frac": max(hist[1:]) / CELLS, "qualifies": qualifies(hist),
            "raster_sha256": hashlib.sha256(raster).hexdigest(),
        })
    return out


def write_block(args):
    path, block, wanted, outdir = args
    written = {}
    for name, data in iter_block(path, block):
        tile = name[:-4]
        if tile not in wanted:
            continue
        raster = decode_tiff(data, name)
        dst = os.path.join(outdir, tile + ".bin")
        with open(dst + ".tmp", "wb") as f:
            f.write(raster)
        os.replace(dst + ".tmp", dst)
        written[tile] = hashlib.sha256(raster).hexdigest()
    return written


def cmd_check_tar(path, block):
    n = 0
    for name, data in iter_block(path, block):
        raster = decode_tiff(data, name)
        hist = histogram(raster)
        n += 1
        print(f"  ok {name} bytes={len(data)} nonzero={(CELLS - hist[0]) / CELLS:.4f} max_class={max(hist[1:]) / CELLS:.4f}")
    print(f"check-tar ok block={block} members={n}")


def cmd_build(data_dir, recipe_dir):
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    out_root = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_root, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    jobs = []
    for b in BLOCKS:
        p = os.path.join(dl, f"geom_90M_{b}.tar.gz")
        if not os.path.isfile(p):
            raise SystemExit(f"missing local download {p}; run download.sh first")
        jobs.append((p, b))
    workers = min(len(jobs), int(os.environ.get("GEOM_WORKERS", "3")))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        stats = [r for rs in ex.map(scan_block, jobs) for r in rs]
    stats.sort(key=lambda r: r["tile"])
    qual = [r["tile"] for r in stats if r["qualifies"]]
    chosen = select(qual)
    print(f"scanned tiles={len(stats)} qualifying={len(qual)} selected={len(chosen)}")
    for r in stats:
        flag = "SELECTED" if r["tile"] in chosen else ("qualifies" if r["qualifies"] else "rejected")
        print(f"  {r['tile']} nonzero={r['nonzero_frac']:.4f} max_class={r['max_class_frac']:.4f} {flag} hist={r['histogram']}")
    if len(chosen) < MIN_TILES:
        raise SystemExit(f"only {len(chosen)} qualifying tiles (< {MIN_TILES}); recipe needs another block")
    chosen_set = set(chosen)
    for fn in os.listdir(out_root):
        if fn.endswith(".bin") and fn[:-4] not in chosen_set or fn.endswith(".tmp"):
            os.remove(os.path.join(out_root, fn))
    wjobs = [(p, b, chosen_set, out_root) for p, b in jobs]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        written = {}
        for w in ex.map(write_block, wjobs):
            written.update(w)
    by_tile = {r["tile"]: r for r in stats}
    rows = []
    for t in chosen:
        r = by_tile[t]
        if written.get(t) != r["raster_sha256"]:
            raise SystemExit(f"second-pass decode of {t} differs from first pass")
        path = os.path.join(out_root, t + ".bin")
        if os.path.getsize(path) != CELLS:
            raise SystemExit(f"bad size for {path}")
        lat, lon = tile_corner(t + ".tif")
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, data_dir),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": CELLS, "value_count": CELLS,
            "shape": [SIZE, SIZE], "axes": ["row_north_to_south", "col_west_to_east"],
            "tile": t, "block": r["block"], "lat_min": lat, "lon_min": lon,
            "nodata_value": 0, "nodata_cells": r["histogram"][0],
            "histogram": r["histogram"], "min": min(v for v in range(MAX_CODE + 1) if r["histogram"][v]),
            "max": max(v for v in range(MAX_CODE + 1) if r["histogram"][v]),
            "sha256": r["raster_sha256"],
        })
    idx = os.path.join(idx_dir, "samples.jsonl")
    with open(idx + ".tmp", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    with open(os.path.join(filt_dir, "tile_stats.json"), "w") as f:
        json.dump({"blocks": BLOCKS, "rule": {"min_nonzero_frac": MIN_NONZERO_FRAC, "max_class_frac": MAX_CLASS_FRAC,
                   "max_tiles": MAX_TILES}, "selected": chosen, "tiles": stats}, f, indent=1)
    total = len(rows) * CELLS
    agg = [sum(r["histogram"][v] for r in rows) for v in range(MAX_CODE + 1)]
    print(f"build ok samples={len(rows)} total_bytes={total}")
    print("aggregate class shares: " + " ".join(f"{v}:{agg[v] / total:.4f}" for v in range(MAX_CODE + 1)))


# ---------------------------------------------------------------- self-test

def make_tiff(raster, size, rps=1, big=False, strip_type=4, nodata=b"0\x00", name=None, comp=8, predictor=1,
              bits=8):
    e = "<"
    nstrips = (size + rps - 1) // rps
    strips = [zlib.compress(raster[i * rps * size:min(size, (i + 1) * rps) * size], 6) for i in range(nstrips)]
    entries = []  # (tag, type, count, payload bytes)

    def add(tag, typ, vals):
        if typ == 2:
            payload = vals
            cnt = len(vals)
        else:
            payload = struct.pack(e + TYPE_FMT[typ] * len(vals), *vals)
            cnt = len(vals)
        entries.append((tag, typ, cnt, payload))

    add(256, 3, [size]); add(257, 3, [size]); add(258, 3, [bits]); add(259, 3, [comp])
    add(262, 3, [1]); add(277, 3, [1]); add(278, 3, [rps]); add(284, 3, [2]); add(317, 3, [predictor])
    add(339, 3, [1])
    if name:
        lat0, lon0 = tile_corner(name)
        add(33550, 12, [5.0 / size, 5.0 / size, 0.0])
        add(33922, 12, [0.0, 0.0, 0.0, float(lon0), float(lat0 + 5), 0.0])
    add(270, 2, b"geom geomorphometry variable derived from MERIT-DEM - resolution 3 arc-seconds\x00")
    add(42113, 2, nodata)
    add(273, strip_type, [0] * nstrips)
    add(279, strip_type, [len(s) for s in strips])
    entries.sort()
    hdr = 16 if big else 8
    esz, inline = (20, 8) if big else (12, 4)
    ifd_size = (8 if big else 2) + len(entries) * esz + (8 if big else 4)
    data_pos = hdr + ifd_size
    blobs = []
    loc = {}
    for tag, typ, cnt, payload in entries:
        if len(payload) > inline:
            loc[tag] = data_pos + sum(len(b) for b in blobs)
            blobs.append(payload + (b"\x00" if len(payload) % 2 else b""))
    strip_pos = data_pos + sum(len(b) for b in blobs)
    offsets = []
    p = strip_pos
    for s in strips:
        offsets.append(p)
        p += len(s)
    # re-pack offsets now that they are known
    new_entries = []
    for tag, typ, cnt, payload in entries:
        if tag == 273:
            payload = struct.pack(e + TYPE_FMT[typ] * cnt, *offsets)
        new_entries.append((tag, typ, cnt, payload))
    blobs = []
    for tag, typ, cnt, payload in new_entries:
        if len(payload) > inline:
            blobs.append(payload + (b"\x00" if len(payload) % 2 else b""))
    out = bytearray()
    if big:
        out += b"II" + struct.pack(e + "HHHQ", 43, 8, 0, hdr)
        out += struct.pack(e + "Q", len(new_entries))
    else:
        out += b"II" + struct.pack(e + "HI", 42, hdr)
        out += struct.pack(e + "H", len(new_entries))
    for tag, typ, cnt, payload in new_entries:
        if big:
            out += struct.pack(e + "HHQ", tag, typ, cnt)
            out += struct.pack(e + "Q", loc[tag]) if len(payload) > inline else payload.ljust(8, b"\x00")
        else:
            out += struct.pack(e + "HHI", tag, typ, cnt)
            out += struct.pack(e + "I", loc[tag]) if len(payload) > inline else payload.ljust(4, b"\x00")
    out += b"\x00" * (8 if big else 4)
    assert len(out) == data_pos, (len(out), data_pos)
    for b in blobs:
        out += b
    assert len(out) == strip_pos
    for s in strips:
        out += s
    return bytes(out)


def selftest():
    import random
    rng = random.Random(1234)
    size = 60
    raster = bytes(rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) for _ in range(size * size))
    name = "geom_90M_n35w115.tif"
    cases = [dict(), dict(big=True, strip_type=16), dict(strip_type=3), dict(rps=7), dict(big=True, rps=16, strip_type=4)]
    for c in cases:
        t = make_tiff(raster, size, name=name, **c)
        got = decode_tiff(t, name=name, size=size)
        assert got == raster, f"roundtrip failed {c}"
    bad = [
        (dict(comp=1), "Compression"), (dict(predictor=2), "Predictor"), (dict(bits=16), "BitsPerSample"),
        (dict(nodata=b"255\x00"), "GDAL_NODATA"),
    ]
    for kw, why in bad:
        t = make_tiff(raster, size, name=name, **kw)
        try:
            decode_tiff(t, name=name, size=size)
        except TiffError as exc:
            assert why in str(exc), (why, str(exc))
        else:
            raise AssertionError(f"accepted bad TIFF ({why})")
    # wrong georeference
    t = make_tiff(raster, size, name="geom_90M_n40w115.tif")
    try:
        decode_tiff(t, name=name, size=size)
        raise AssertionError("accepted mismatched tie point")
    except TiffError:
        pass
    # out-of-range code
    r2 = bytearray(raster); r2[1234] = 11
    try:
        decode_tiff(make_tiff(bytes(r2), size, name=name), name=name, size=size)
        raise AssertionError("accepted code 11")
    except TiffError:
        pass
    # selection / qualification
    assert qualifies([4, 60, 36] + [0] * 8, cells=100)
    assert not qualifies([6, 60, 34] + [0] * 8, cells=100)
    assert not qualifies([0, 61, 39] + [0] * 8, cells=100)
    names = [f"t{i:03d}" for i in range(50)]
    s = select(names)
    assert len(s) == MAX_TILES and len(set(s)) == MAX_TILES and s[0] == "t001" and s[-1] == "t048", s
    assert select(names[:10]) == names[:10]
    # tar + gzip streaming
    import io
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            data = make_tiff(raster, size, name=name)
            ti = tarfile.TarInfo(name); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
            ln = tarfile.TarInfo(name); ln.type = tarfile.LNKTYPE; ln.linkname = name
            tf.addfile(ln)
    p = "/tmp/autocollect_geom_selftest.tar.gz"
    with open(p, "wb") as f:
        f.write(buf.getvalue())
    got = list(iter_block(p, "n30w120"))
    assert len(got) == 1 and decode_tiff(got[0][1], got[0][0], size=size) == raster
    try:
        list(iter_block(p, "n30e060"))
        raise AssertionError("accepted out-of-block tile")
    except TiffError:
        pass
    os.remove(p)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-tar"); c.add_argument("path"); c.add_argument("block")
    b = sub.add_parser("build"); b.add_argument("--data-dir", required=True); b.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-tar":
        try:
            cmd_check_tar(a.path, a.block)
        except (TiffError, tarfile.TarError, OSError, EOFError, zlib.error) as exc:
            print(f"check-tar FAILED: {exc}", file=sys.stderr)
            sys.exit(1)
    else:
        cmd_build(a.data_dir, a.recipe_dir)


if __name__ == "__main__":
    main()
