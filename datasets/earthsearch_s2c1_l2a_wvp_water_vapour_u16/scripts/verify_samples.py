#!/usr/bin/env python3
"""Independent check of the built samples.

    python3 -I verify_samples.py RECIPE_DIR DATA_ROOT

Re-decodes every source COG with its own TIFF/Deflate/predictor code (it
does not import wvp_cog or build_samples), compares the result byte-for-byte
with the sample, and re-applies the same value policy as build: nodata (0)
share <= 0.001, at least 200 distinct values, mode share <= 0.50, nonzero
min/max/mean/stddev equal to the producer's GDAL statistics pinned in
sources.tsv, no duplicate grids, index and manifest totals match.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from collections import Counter
from itertools import accumulate
from pathlib import Path

DATASET_ID = "earthsearch_s2c1_l2a_wvp_water_vapour_u16"
SERIES_ID = "s2c1_l2a_wvp_20m_water_vapour_u16"
W = H = 5490
T = 512
ROW = struct.Struct("<%dH" % T)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def redecode(data: bytes) -> bytes:
    if data[:4] != b"II*\x00":
        fail("not little-endian TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    tags = {}
    for i in range(struct.unpack_from("<H", data, ifd)[0]):
        tag, ft, cnt, val = struct.unpack_from("<HHII", data, ifd + 2 + 12 * i)
        tags[tag] = (ft, cnt, val, ifd + 2 + 12 * i + 8)

    def ints(tag: int) -> list[int]:
        ft, cnt, val, pos = tags[tag]
        fmt = {3: "H", 4: "I"}[ft]
        size = struct.calcsize(fmt) * cnt
        src = data[pos:pos + size] if size <= 4 else data[val:val + size]
        return list(struct.unpack("<%d%s" % (cnt, fmt), src))

    for tag, want in ((256, W), (257, H), (258, 16), (259, 8), (277, 1), (317, 2), (322, T), (323, T), (339, 1)):
        if ints(tag)[0] != want:
            fail(f"tag {tag} != {want}")
    offs, cnts = ints(324), ints(325)
    grid = bytearray(2 * W * H)
    per_row = -(-W // T)
    for k, (o, c) in enumerate(zip(offs, cnts)):
        tile = zlib.decompressobj().decompress(data[o:o + c])
        if len(tile) != 2 * T * T:
            fail(f"tile {k} size {len(tile)}")
        y0, x0 = (k // per_row) * T, (k % per_row) * T
        w = min(T, W - x0)
        for r in range(min(T, H - y0)):
            vals = list(accumulate(ROW.unpack_from(tile, 2 * r * T), lambda a, b: (a + b) & 0xFFFF))
            dst = 2 * ((y0 + r) * W + x0)
            grid[dst:dst + 2 * w] = struct.pack("<%dH" % w, *vals[:w])
    return bytes(grid)


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    sources = {r["item_id"]: r for r in csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t")}
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index.read_text(encoding="utf-8").splitlines() if x.strip()]
    if sorted(r["item_id"] for r in rows) != sorted(sources):
        fail("index items do not match sources.tsv one-to-one")
    seen, total = set(), 0
    for row in rows:
        item = row["item_id"]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                          ("role", "primary"), ("source_format", series["source_format"]),
                          ("source_field", series["source_field"]), ("natural_record_kind", series["natural_record_kind"])):
            if row.get(key) != want:
                fail(f"{item}: {key}={row.get(key)!r} != {want!r}")
        sample = (data_root / row["sample_path"]).read_bytes()
        n = W * H
        if len(sample) != 2 * n or row["value_count"] != n or row["sample_size_bytes"] != 2 * n:
            fail(f"{item}: size mismatch")
        src_row = sources[item]
        if src_row["processing_baseline"] != "05.11":
            fail(f"{item}: processing baseline {src_row['processing_baseline']}")
        src = (data_root / "downloads" / DATASET_ID / "wvp_20m" / f"{item}_WVP.tif").read_bytes()
        if hashlib.sha256(src).hexdigest() != src_row["sha256"]:
            fail(f"{item}: source SHA-256 mismatch")
        if redecode(src) != sample:
            fail(f"{item}: sample differs from independent re-decode")
        hist = Counter(struct.unpack("<%dH" % n, sample))
        zeros = hist.get(0, 0)
        nz = n - zeros
        if zeros / n > 0.001:
            fail(f"{item}: nodata share {zeros / n:.5f} > 0.001")
        if len(hist) < 200:
            fail(f"{item}: only {len(hist)} distinct values")
        mode = max(hist.values()) / n
        if mode > 0.50:
            fail(f"{item}: mode share {mode:.3f} > 0.50")
        keys = [k for k in hist if k]
        if min(keys) != int(src_row["hdr_min"]) or max(keys) != int(src_row["hdr_max"]):
            fail(f"{item}: nonzero min/max disagree with GDAL statistics")
        mean = sum(k * v for k, v in hist.items()) / nz
        if abs(mean - float(src_row["hdr_mean"])) > 1e-6:
            fail(f"{item}: nonzero mean {mean} disagrees with GDAL statistics {src_row['hdr_mean']}")
        sd = math.sqrt(max(sum(k * k * v for k, v in hist.items()) / nz - mean * mean, 0.0))
        if abs(sd - float(src_row["hdr_stddev"])) > 1e-3:
            fail(f"{item}: nonzero stddev {sd} disagrees with GDAL statistics {src_row['hdr_stddev']}")
        if row["min"] != min(hist) or row["max"] != max(hist):
            fail(f"{item}: index min/max mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sample_sha256"] or digest in seen:
            fail(f"{item}: digest mismatch or duplicate grid")
        seen.add(digest)
        total += len(sample)
        print(f"ok {item} min={min(keys)} max={max(keys)} mean={mean:.1f} distinct={len(hist)} "
              f"mode={mode:.3f} zero={zeros / n:.6f}", flush=True)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["samples"] != len(rows) or stats["primary_sample_bytes"] != total:
        fail("ingest_stats disagree with index")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
