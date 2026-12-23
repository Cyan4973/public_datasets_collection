#!/usr/bin/env python3
"""Independent verifier for pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8.

Does not import the build module. For every pinned file it checks the source
TIFF's size and SHA-256 against files.tsv, re-reads it with its own minimal IFD
reader, re-checks the invariants
(1024x1024, 8 bit, uncompressed, palette with identity grey ColorMap,
RowsPerStrip 8, 128 x 8192-byte strips, GDAL_NODATA "0"), re-assembles the
raster from StripOffsets and requires a byte-exact match with the emitted
sample. It then re-checks index fields, value statistics (no constant image,
dominant value < 80 %, >= 16 distinct non-zero values, zero fraction of the
outside-range-circle mask), sha256, manifest sample_count/total_size_bytes, and
that no stray files exist.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8"
SERIES = "sigma_s6_radar_intensity_u8"
N = 1024 * 1024
FILE_BYTES = 1051674


def fail(msg):
    print("VERIFY FAIL:", msg, file=sys.stderr)
    sys.exit(1)


def ifd(buf):
    if buf[:4] != b"II*\x00":
        fail("not little-endian TIFF")
    off = struct.unpack_from("<I", buf, 4)[0]
    n = struct.unpack_from("<H", buf, off)[0]
    tags = {}
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8}
    for k in range(n):
        p = off + 2 + 12 * k
        tag, typ, cnt = struct.unpack_from("<HHI", buf, p)
        if typ not in sizes:
            continue
        sz = sizes[typ] * cnt
        start = p + 8 if sz <= 4 else struct.unpack_from("<I", buf, p + 8)[0]
        raw = buf[start:start + sz]
        if typ == 2:
            tags[tag] = raw.split(b"\x00")[0].decode("latin-1")
        elif typ == 12:
            tags[tag] = struct.unpack("<%dd" % cnt, raw)
        else:
            tags[tag] = struct.unpack("<%d%s" % (cnt, {1: "B", 3: "H", 4: "I"}[typ]), raw)
    if struct.unpack_from("<I", buf, off + 2 + 12 * n)[0] != 0:
        fail("multiple IFDs")
    return tags


def source_raster(path, sha256):
    with open(path, "rb") as fh:
        buf = fh.read()
    if len(buf) != FILE_BYTES:
        fail(f"{path}: size {len(buf)}")
    if len(sha256) != 64 or hashlib.sha256(buf).hexdigest() != sha256:
        fail(f"{path}: source sha256 does not match files.tsv")
    t = ifd(buf)
    for tag, v in ((256, 1024), (257, 1024), (258, 8), (259, 1), (262, 3), (278, 8)):
        if t.get(tag) != (v,):
            fail(f"{path}: tag {tag} = {t.get(tag)}")
    so, sc = t.get(273), t.get(279)
    if not so or not sc or len(so) != 128 or len(sc) != 128 or set(sc) != {8192}:
        fail(f"{path}: strip layout")
    cm = t.get(320)
    ramp = tuple(i * 257 for i in range(256))
    if cm is None or len(cm) != 768 or not (cm[:256] == cm[256:512] == cm[512:] == ramp
                                           or cm[:256] == cm[256:512] == cm[512:] == tuple(range(256))):
        fail(f"{path}: ColorMap not identity grey ramp")
    if t.get(42113, "").strip() != "0":
        fail(f"{path}: GDAL_NODATA {t.get(42113)!r}")
    return b"".join(buf[o:o + 8192] for o in so)


def main():
    ap = argparse.ArgumentParser()
    for a in ("--manifest", "--table", "--download-dir", "--samples-dir", "--index", "--data-root"):
        ap.add_argument(a, required=True)
    a = ap.parse_args()
    root = os.path.abspath(a.data_root)
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must have exactly one series")
    s = series[0]
    with open(a.table, encoding="utf-8") as fh:
        lines = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    hdr = lines[0]
    if hdr[-2:] != ["size_bytes", "sha256"]:
        fail(f"files.tsv header {hdr} lacks size_bytes/sha256")
    table = [dict(zip(hdr, r)) for r in lines[1:]]
    with open(a.index, encoding="utf-8") as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    if len(idx) != len(table):
        fail(f"index rows {len(idx)} != table rows {len(table)}")
    sdir = os.path.join(a.samples_dir, SERIES)
    expected_files = set()
    total = 0
    zero_fracs = []
    for row, rec in zip(table, idx):
        name = row["filename"]
        stem = name[:-4]
        sample = os.path.join(sdir, stem + ".u8")
        expected_files.add(stem + ".u8")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N,
            "sample_path": os.path.relpath(sample, root), "source_file": name,
        }
        for k, v in want.items():
            if rec.get(k) != v:
                fail(f"{name}: index field {k} = {rec.get(k)!r}, expected {v!r}")
        with open(sample, "rb") as fh:
            data = fh.read()
        if len(data) != N:
            fail(f"{name}: sample size {len(data)}")
        src = source_raster(os.path.join(a.download_dir, "files", name), row["sha256"])
        if src != data:
            fail(f"{name}: sample differs from source raster")
        if hashlib.sha256(data).hexdigest() != rec.get("sha256"):
            fail(f"{name}: sha256 mismatch")
        hist = [data.count(bytes([v])) for v in range(256)]
        if max(hist) == N:
            fail(f"{name}: constant")
        if max(hist) / N >= 0.8:
            fail(f"{name}: dominant value fill {max(hist) / N:.3f}")
        if sum(1 for v in range(1, 256) if hist[v]) < 16:
            fail(f"{name}: fewer than 16 distinct non-zero values")
        nz = [v for v in range(256) if hist[v]]
        if rec.get("min") != nz[0] or rec.get("max") != nz[-1]:
            fail(f"{name}: min/max mismatch")
        zf = hist[0] / N
        # Value 0 (GDAL_NODATA) covers only the corners outside the ~511.5 px range
        # circle (geometric 0.2162; with rim pixels ~0.2178), plus a few isolated
        # zero echoes inside the disc. The blind sector behind the ship's
        # superstructure is NOT zero: it is a heading-dependent wedge at the
        # receiver noise floor (values ~10-12) and is checked like any other pixel.
        if not 0.15 <= zf <= 0.5:
            fail(f"{name}: zero fraction {zf:.3f} outside the expected mask range")
        if abs(zf - rec.get("zero_fraction", -1)) > 1e-6:
            fail(f"{name}: zero_fraction mismatch")
        zero_fracs.append(zf)
        total += len(data)
    present = set(os.listdir(sdir))
    if present != expected_files:
        fail(f"stray/missing sample files: {sorted(present ^ expected_files)[:5]}")
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(idx)}/{total}")
    shas = {r["sha256"] for r in idx}
    if len(shas) != len(idx):
        fail("duplicate images")
    zero_fracs.sort()
    print(f"verify ok: {len(idx)} samples, {total} bytes; zero fraction min/median/max "
          f"{zero_fracs[0]:.4f}/{zero_fracs[len(zero_fracs) // 2]:.4f}/{zero_fracs[-1]:.4f}")


if __name__ == "__main__":
    main()
