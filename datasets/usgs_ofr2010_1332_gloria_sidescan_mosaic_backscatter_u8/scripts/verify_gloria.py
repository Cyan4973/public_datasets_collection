#!/usr/bin/env python3
"""Independent verification of the GLORIA samples (does not import gloria_tiff).

Re-reads every pinned zip with its own minimal TIFF reader, re-applies the
same fill rule (sheet kept iff share of value 255 <= 0.30), and checks the
sample bytes, the index rows, the manifest totals, and non-degeneracy.
Usage: python3 -I verify_gloria.py RECIPE_DIR DATA_DIR
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8"
SERIES_ID = "gloria_backscatter_dn_u8"
MAX_FILL_SHARE = 0.30
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def tiff_pixels(blob: bytes) -> tuple[int, int, bytes]:
    if blob[:4] != b"II*\x00":
        fail("not a classic little-endian TIFF")
    ifd = struct.unpack_from("<I", blob, 4)[0]
    n = struct.unpack_from("<H", blob, ifd)[0]
    tags = {}
    for k in range(n):
        tag, typ, count, val = struct.unpack_from("<HHII", blob, ifd + 2 + 12 * k)
        if typ == 3:
            if count == 1:
                vals = [val & 0xFFFF]
            elif count == 2:
                vals = [val & 0xFFFF, val >> 16]
            else:
                vals = list(struct.unpack_from(f"<{count}H", blob, val))
        elif typ == 4:
            vals = [val] if count == 1 else list(struct.unpack_from(f"<{count}I", blob, val))
        else:
            vals = None
        tags[tag] = vals
    if any(t in tags for t in (322, 323, 324, 325)):
        fail("tiled TIFF")
    w, h = tags[256][0], tags[257][0]
    layout = (tags[258][0], tags.get(277, [1])[0], tags.get(259, [1])[0], tags[262][0], tags.get(284, [1])[0],
              tags.get(339, [1])[0])
    if layout != (8, 1, 1, 1, 1, 1):
        fail(f"unexpected pixel layout {layout}")
    rps = min(tags.get(278, [h])[0], h)
    offs, cnts = tags[273], tags[279]
    parts = []
    remaining = h
    for off, cnt in zip(offs, cnts):
        rows = min(rps, remaining)
        if rows <= 0:
            break
        if cnt < rows * w:
            fail("short strip")
        parts.append(blob[off:off + rows * w])
        remaining -= rows
    if remaining != 0:
        fail("strips do not cover the raster")
    pixels = b"".join(parts)
    if len(pixels) != w * h:
        fail("pixel count mismatch")
    return w, h, pixels


def main() -> int:
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    manifest = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    with open(os.path.join(recipe_dir, "sheets.tsv"), newline="", encoding="utf-8") as fh:
        sheets = list(csv.DictReader(fh, delimiter="\t"))
    index_path = os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    by_name = {}
    for row in rows:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail(f"index row missing {missing}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"bad index header fields in {row['sample_path']}")
        by_name[(row["region"], row["sheet"])] = row
    samples_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(samples_dir))
    expected_files = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if on_disk != expected_files:
        fail("sample directory and index disagree")
    total_hist = [0] * 256
    kept = dropped = total_bytes = 0
    hashes = set()
    for s in sheets:
        key = (s["region"], s["sheet"])
        zip_path = os.path.join(data_dir, "downloads", DATASET_ID, s["region"], s["sheet"] + ".zip")
        if os.path.getsize(zip_path) != int(s["size_bytes"]):
            fail(f"{zip_path}: size differs from sheets.tsv")
        with zipfile.ZipFile(zip_path) as archive:
            blob = archive.read(s["sheet"] + ".tif")
        w, h, pixels = tiff_pixels(blob)
        fill = pixels.count(255) / len(pixels)
        if fill > MAX_FILL_SHARE:
            if key in by_name:
                fail(f"{key} has fill {fill:.4f} but was kept")
            dropped += 1
            continue
        row = by_name.get(key)
        if row is None:
            fail(f"{key} passes the fill rule but is missing from the index")
        path = os.path.join(data_dir, row["sample_path"])
        data = open(path, "rb").read()
        if data != pixels:
            fail(f"{path}: bytes differ from independent decode")
        if row["value_count"] != w * h or row["sample_size_bytes"] != w * h or row.get("sample_shape") != [h, w]:
            fail(f"{path}: size/shape fields wrong")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row.get("sha256") or digest in hashes:
            fail(f"{path}: sha256 mismatch or duplicate sample")
        hashes.add(digest)
        hist = [data.count(v) for v in range(256)]
        if sum(1 for c in hist if c) < 16 or max(hist) / len(data) >= 0.8:
            fail(f"{path}: degenerate sample")
        if row.get("min") != min(v for v in range(256) if hist[v]) or row.get("max") != max(v for v in range(256) if hist[v]):
            fail(f"{path}: min/max fields wrong")
        for v in range(256):
            total_hist[v] += hist[v]
        kept += 1
        total_bytes += len(data)
    if kept != len(rows):
        fail("index has rows for sheets not in sheets.tsv")
    if series[0]["sample_count"] != kept or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {kept}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    if kept < 20:
        fail(f"only {kept} sheets kept")
    regions = {r["region"] for r in rows}
    share = max(total_hist) / total_bytes
    print(f"verify ok kept={kept} dropped={dropped} regions={len(regions)} bytes={total_bytes} "
          f"series_fill255={total_hist[255] / total_bytes:.4f} series_max_value_share={share:.4f} "
          f"distinct={sum(1 for c in total_hist if c)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
