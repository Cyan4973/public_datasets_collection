#!/usr/bin/env python3
"""Independent verification for capella_sm_vv_slc_cint16_real_component_i16.

Uses its own minimal TIFF reader (not scripts/capella_slc.py): reads the IFD
from the header pointer, decodes each 512x512 Deflate tile into an int16
array, takes the I words with a stride-2 slice of the whole tile, and places
the cropped tile rows into a full-image bytearray.  The re-derived I plane is
byte-compared (sha256) with the emitted sample.  Then the index, manifest
totals, missing-value policy (no values dropped, zero fraction bound) and
non-degeneracy are checked from the sample files themselves.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "capella_sm_vv_slc_cint16_real_component_i16"
SERIES_ID = "capella_sm_vv_slc_real_i16"
MAX_ZERO_FRACTION = 0.25
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL:", msg, file=sys.stderr)
    sys.exit(1)


def tiff_tags(fh):
    fh.seek(0)
    hdr = fh.read(8)
    if hdr[:4] != b"II*\x00":
        fail("not II* TIFF")
    off = struct.unpack_from("<I", hdr, 4)[0]
    fh.seek(off)
    n = struct.unpack("<H", fh.read(2))[0]
    ents = fh.read(12 * n)
    sizes = {3: 2, 4: 4, 16: 8}
    fmts = {3: "H", 4: "I", 16: "Q"}
    out = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHI", ents, 12 * i)
        if tag not in (256, 257, 258, 259, 277, 317, 322, 323, 324, 325, 339) or typ not in sizes:
            continue
        nbytes = sizes[typ] * cnt
        if nbytes <= 4:
            raw = ents[12 * i + 8:12 * i + 8 + nbytes]
        else:
            p = struct.unpack_from("<I", ents, 12 * i + 8)[0]
            here = fh.tell()
            fh.seek(p)
            raw = fh.read(nbytes)
            fh.seek(here)
        out[tag] = list(struct.unpack(f"<{cnt}{fmts[typ]}", raw))
    return out


def rederive_i_plane(path):
    with open(path, "rb") as fh:
        t = tiff_tags(fh)
        w, h = t[256][0], t[257][0]
        if (t[258][0], t[339][0], t[259][0], t.get(277, [1])[0], t.get(317, [1])[0]) != (32, 5, 8, 1, 1):
            fail(f"{path}: unexpected layout")
        tw, th = t[322][0], t[323][0]
        across = (w + tw - 1) // tw
        down = (h + th - 1) // th
        if len(t[324]) != across * down:
            fail(f"{path}: tile table size")
        plane = bytearray(w * h * 2)
        for k, (off, cnt) in enumerate(zip(t[324], t[325])):
            ty, tx = divmod(k, across)
            fh.seek(off)
            tile = array.array("h")
            tile.frombytes(zlib.decompress(fh.read(cnt)))
            if len(tile) != tw * th * 2:
                fail(f"{path}: tile {k} size")
            i_tile = tile[0::2].tobytes()  # tw*th int16, row-major within tile
            vw = min(tw, w - tx * tw)
            vh = min(th, h - ty * th)
            for r in range(vh):
                dst = ((ty * th + r) * w + tx * tw) * 2
                plane[dst:dst + vw * 2] = i_tile[r * tw * 2:(r * tw + vw) * 2]
    return w, h, bytes(plane)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--skip-rederive", action="store_true", help="debug only")
    args = ap.parse_args()

    manifest = tomllib.loads(open(os.path.join(args.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = prim[0]
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not ser.get(k):
            fail(f"manifest series lacks {k}")

    src_lines = [l.rstrip("\n").split("\t") for l in open(os.path.join(args.recipe_dir, "sources.tsv"), encoding="utf-8") if l.strip()]
    hdr = src_lines[0]
    sources = [dict(zip(hdr, l)) for l in src_lines[1:]]

    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    sample_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(src["name"] + ".i16" for src in sources):
        fail("sample directory contents do not match sources.tsv")

    total_bytes = total_vals = 0
    sizes = []
    seen_sha = set()
    for src, row in zip(sources, rows):
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"{src['name']}: index typing fields wrong")
        if row["collect"] != src["name"]:
            fail(f"{src['name']}: index order differs from sources.tsv")
        w, h = int(src["width"]), int(src["height"])
        n = w * h
        p = os.path.join(args.data_root, row["sample_path"])
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{src['name']}.i16":
            fail(f"{src['name']}: unexpected sample_path")
        if os.path.getsize(p) != 2 * n or row["sample_size_bytes"] != 2 * n or row["value_count"] != n or row["shape"] != [h, w]:
            fail(f"{src['name']}: size/shape mismatch")
        data = open(p, "rb").read()
        sha = hashlib.sha256(data).hexdigest()
        if sha != row["sha256"]:
            fail(f"{src['name']}: sha256 differs from index")
        if sha in seen_sha:
            fail(f"{src['name']}: duplicate sample")
        seen_sha.add(sha)
        a = array.array("h")
        a.frombytes(data)
        mn, mx, z = min(a), max(a), a.count(0)
        if (mn, mx) != (row["min"], row["max"]):
            fail(f"{src['name']}: min/max differ from index")
        if mn == mx:
            fail(f"{src['name']}: constant sample")
        if len(set(a[: min(len(a), 2_000_000)])) < 64:
            fail(f"{src['name']}: fewer than 64 distinct values in the first 2M values")
        if z / n > MAX_ZERO_FRACTION:
            fail(f"{src['name']}: zero fraction {z / n:.4f}")
        if abs(z / n - row["i_zero_fraction"]) > 1e-6:
            fail(f"{src['name']}: zero fraction differs from index")
        del a
        if not args.skip_rederive:
            tif = os.path.join(args.data_root, "downloads", DATASET_ID, src["name"] + ".tif")
            if os.path.getsize(tif) != int(src["size"]):
                fail(f"{src['name']}: download size")
            rw, rh, plane = rederive_i_plane(tif)
            if (rw, rh) != (w, h):
                fail(f"{src['name']}: re-derived size")
            if hashlib.sha256(plane).hexdigest() != sha:
                fail(f"{src['name']}: re-derived I plane differs from the sample")
        total_bytes += 2 * n
        total_vals += n
        sizes.append(n)
        print(f"ok {src['ordinal']} {src['name']} {h}x{w} I=[{mn},{mx}] zero={z / n:.4f}")

    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) != realized ({len(rows)}, {total_bytes})")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1e9 bytes")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_vals < 10_000 or median < 1000:
        fail("below acceptance floor")
    print(json.dumps({"verified_samples": len(rows), "values": total_vals, "bytes": total_bytes, "median_values": median}))


if __name__ == "__main__":
    main()
