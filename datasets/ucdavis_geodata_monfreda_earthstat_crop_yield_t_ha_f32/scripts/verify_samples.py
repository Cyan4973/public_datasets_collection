#!/usr/bin/env python3
"""Independent re-derivation of every sample, kept apart from monfreda.py.

Reads the zip with the stdlib zipfile module (CRC checked by zipfile), parses
the TIFF IFD with its own minimal reader, PackBits-decodes each tile with a
bytearray-based decoder, assembles the full 4320x2160 raster as array('f'),
keeps value > 0 and finite in row-major order, and byte-compares with the
emitted sample. Also checks index fields, stored-dtype min/max, degeneracy
bounds and manifest totals.

Usage: verify_samples.py selftest
       verify_samples.py RECIPE_DIR DOWNLOAD_DIR DATA_ROOT
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zipfile
from array import array
from collections import Counter

DATASET_ID = "ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32"
SERIES_ID = "yield_t_ha_f32"
ZIP_NAME = "Monfreda_YieldPerHectare.zip"
W, H, TW, TH = 4320, 2160, 432, 224
MIN_COMPRESSED_MEMBER = 100_000
MIN_VALUES = 1_000
MIN_DISTINCT = 16
MAX_MODAL_SHARE = 0.80
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def unpackbits(src: bytes, size: int) -> bytearray:
    out = bytearray()
    i = 0
    while len(out) < size:
        if i >= len(src):
            raise ValueError("PackBits input exhausted")
        n = src[i] - 256 if src[i] > 127 else src[i]
        i += 1
        if n >= 0:
            if i + n + 1 > len(src):
                raise ValueError("PackBits literal overrun")
            out += src[i:i + n + 1]
            i += n + 1
        elif n != -128:
            if i >= len(src):
                raise ValueError("PackBits repeat overrun")
            out += bytes((src[i],)) * (1 - n)
            i += 1
    if len(out) != size:
        raise ValueError(f"PackBits output {len(out)} != {size}")
    return out


def ifd_tags(buf: bytes) -> dict[int, list]:
    if buf[:4] != b"II*\x00":
        raise ValueError("not little-endian classic TIFF")
    ifd = int.from_bytes(buf[4:8], "little")
    n = int.from_bytes(buf[ifd:ifd + 2], "little")
    sizes = {3: 2, 4: 4}
    tags: dict[int, list] = {}
    for k in range(n):
        e = ifd + 2 + 12 * k
        tag = int.from_bytes(buf[e:e + 2], "little")
        typ = int.from_bytes(buf[e + 2:e + 4], "little")
        cnt = int.from_bytes(buf[e + 4:e + 8], "little")
        if typ not in sizes:
            continue
        sz = sizes[typ]
        at = e + 8 if sz * cnt <= 4 else int.from_bytes(buf[e + 8:e + 12], "little")
        tags[tag] = [int.from_bytes(buf[at + sz * j: at + sz * (j + 1)], "little") for j in range(cnt)]
    return tags


def rederive(tif: bytes, width=W, height=H, tw=TW, th=TH) -> bytes:
    t = ifd_tags(tif)
    expect = {256: width, 257: height, 258: 32, 259: 32773, 277: 1, 322: tw, 323: th, 339: 3}
    for tag, v in expect.items():
        if t.get(tag, [None])[0] != v or len(t[tag]) != 1:
            raise ValueError(f"TIFF tag {tag}={t.get(tag)} expected {v}")
    if t.get(284, [1])[0] != 1 or t.get(317, [1])[0] != 1:
        raise ValueError("unexpected planar configuration or predictor")
    across, down = -(-width // tw), -(-height // th)
    offs, cnts = t[324], t[325]
    if len(offs) != across * down or len(cnts) != across * down:
        raise ValueError("tile table length")
    grid = array("f", bytes(4 * width * height))
    for ti in range(across * down):
        tile = array("f")
        tile.frombytes(bytes(unpackbits(tif[offs[ti]:offs[ti] + cnts[ti]], 4 * tw * th)))
        if sys.byteorder != "little":
            tile.byteswap()
        r0, c0 = (ti // across) * th, (ti % across) * tw
        cw = min(tw, width - c0)
        for rr in range(min(th, height - r0)):   # padded rows/cols dropped
            base = (r0 + rr) * width + c0
            grid[base:base + cw] = tile[rr * tw: rr * tw + cw]
    kept = array("f", [v for v in grid if v > 0.0 and v != math.inf])
    if sys.byteorder != "little":
        kept.byteswap()
    return kept.tobytes()


def selftest() -> None:
    assert unpackbits(bytes([1, 4, 5, 0xFE, 6, 0x80, 0, 7]), 6) == bytearray([4, 5, 6, 6, 6, 7])
    # 5x3 raster, 4x2 tiles (last tile column and row clipped), literal-only
    # PackBits (chunks of <= 128 bytes) with a -128 no-op in front.
    width, height, tw, th = 5, 3, 4, 2
    vals = [0.0, 1.25, -0.0, float("nan"), 2.5, float("inf"), 8.9e-20, -3.0, 2.5, 2.5, 0.0, 7.0, 7.0, 7.0, 1e-3]
    tiles = []
    for tr in range(2):
        for tc in range(2):
            cells = [vals[(tr * th + rr) * width + tc * tw + cc]
                     if tr * th + rr < height and tc * tw + cc < width else 999.0
                     for rr in range(th) for cc in range(tw)]
            raw = struct.pack("<%df" % len(cells), *cells)
            enc = bytearray([0x80])
            for i in range(0, len(raw), 128):
                chunk = raw[i:i + 128]
                enc += bytes([len(chunk) - 1]) + chunk
            tiles.append(bytes(enc))
    entries = [(256, 3, [width]), (257, 3, [height]), (258, 3, [32]), (259, 3, [32773]), (277, 3, [1]),
               (322, 3, [tw]), (323, 3, [th]), (324, 4, None), (325, 4, None), (339, 3, [3])]
    ifd = 8
    arr_off = ifd + 2 + 12 * len(entries) + 4
    data_off = arr_off + 32
    offs = []
    p = data_off
    for tdata in tiles:
        offs.append(p)
        p += len(tdata)
    out = bytearray(b"II*\x00" + struct.pack("<IH", ifd, len(entries)))
    for tag, typ, v in entries:
        if tag == 324:
            out += struct.pack("<HHII", tag, 4, 4, arr_off)
        elif tag == 325:
            out += struct.pack("<HHII", tag, 4, 4, arr_off + 16)
        else:
            out += struct.pack("<HHIHH", tag, typ, 1, v[0], 0)
    out += struct.pack("<I", 0) + struct.pack("<4I", *offs) + struct.pack("<4I", *[len(x) for x in tiles])
    for tdata in tiles:
        out += tdata
    got = rederive(bytes(out), width, height, tw, th)
    want = struct.pack("<7f", 1.25, 2.5, 8.9e-20, 2.5, 2.5, 7.0, 7.0) + struct.pack("<2f", 7.0, 1e-3)
    assert got == want, (got, want)
    print("verify selftest ok")


def main(recipe_dir: str, download_dir: str, data_root: str) -> None:
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series yield_t_ha_f32")
    ser = series[0]
    res = {r["id"]: r for r in manifest["resources"]}["yield_zip"]
    zpath = os.path.join(download_dir, ZIP_NAME)
    if os.path.getsize(zpath) != res["size_bytes"]:
        fail("zip size differs from manifest")
    if res.get("sha256"):
        h = hashlib.sha256()
        with open(zpath, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != res["sha256"]:
            fail("zip sha256 differs from manifest")
    with open(os.path.join(recipe_dir, "crops.tsv"), encoding="utf-8") as fh:
        pinned = [ln.split("\t")[0] for ln in fh.read().splitlines()[1:] if ln.strip()]
    zf = zipfile.ZipFile(zpath)
    infos = zf.infolist()
    if len(infos) != 173:
        fail(f"zip has {len(infos)} members")
    rule = [i.filename[:-len("_YieldPerHectare.tif")] for i in infos
            if i.filename.endswith("_YieldPerHectare.tif") and i.compress_size >= MIN_COMPRESSED_MEMBER]
    if rule != pinned or len(rule) != 80:
        fail(f"crop rule gives {len(rule)} crops; differs from crops.tsv" if rule != pinned else "crop count != 80")

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        rows = [json.loads(ln) for ln in fh if ln.strip()]
    if [r.get("crop") for r in rows] != rule:
        fail("index crops/order differ from the crop rule")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sample_dir))
    if on_disk != sorted(f"{c}.bin" for c in rule):
        fail("sample directory holds unexpected files")
    total_bytes = total_values = 0
    digests = set()
    for row in rows:
        crop = row["crop"]
        for k in INDEX_KEYS:
            if k not in row:
                fail(f"{crop}: index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"{crop}: index type fields wrong")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{crop}.bin":
            fail(f"{crop}: sample_path wrong")
        with open(os.path.join(data_root, row["sample_path"]), "rb") as fh:
            got = fh.read()
        want = rederive(zf.read(f"{crop}_YieldPerHectare.tif"))
        if got != want:
            fail(f"{crop}: sample bytes differ from independent re-derivation")
        vals = array("f")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        n = len(vals)
        if row["value_count"] != n or row["sample_size_bytes"] != 4 * n:
            fail(f"{crop}: value_count/sample_size_bytes wrong")
        counts = Counter(vals)
        modal = counts.most_common(1)[0][1] / n
        lo, hi = min(vals), max(vals)
        if not (lo > 0.0 and math.isfinite(hi)):
            fail(f"{crop}: kept values outside (0, inf)")
        if row["min"] != lo or row["max"] != hi:
            fail(f"{crop}: index min/max differ from stored float32")
        if n < MIN_VALUES or len(counts) < MIN_DISTINCT or modal >= MAX_MODAL_SHARE:
            fail(f"{crop}: degenerate (n={n}, distinct={len(counts)}, modal_share={modal:.3f})")
        sha = hashlib.sha256(got).hexdigest()
        if row["sha256"] != sha:
            fail(f"{crop}: sha256 mismatch")
        if sha in digests:
            fail(f"{crop}: duplicate sample content")
        digests.add(sha)
        total_bytes += len(got)
        total_values += n
        print(f"ok crop={crop} values={n} distinct={len(counts)} modal_share={modal:.4f} min={lo:.6g} max={hi:.6g}",
              flush=True)
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals ({ser['sample_count']}, {ser['total_size_bytes']}) != realized ({len(rows)}, {total_bytes})")
    if total_values < 10_000:
        fail("below the 10,000-value floor")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
    elif len(sys.argv) == 4:
        main(*sys.argv[1:])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
