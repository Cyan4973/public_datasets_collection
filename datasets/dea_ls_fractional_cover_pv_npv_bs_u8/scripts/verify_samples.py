#!/usr/bin/env python3
"""Independent check of the built samples.

    python3 -I verify_samples.py RECIPE_DIR DATA_ROOT

Re-decodes every source GeoTIFF with its own TIFF/Deflate/predictor code (it
does not import fc_cog), compares the result byte-for-byte with the sample,
and re-applies the same value policy as build: 255 is the nodata sentinel and
stays in place, nodata share <= 0.50 per sample (reported for every sample),
valid values <= 200, at least 20 distinct valid values, valid mode share <=
0.50, no duplicate grids, index fields and manifest totals match.
"""
from __future__ import annotations

import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from itertools import accumulate
from pathlib import Path

DATASET_ID = "dea_ls_fractional_cover_pv_npv_bs_u8"
BANDS = {"pv": "dea_ls_fc_pv_green_vegetation_percent_u8",
         "npv": "dea_ls_fc_npv_non_green_vegetation_percent_u8",
         "bs": "dea_ls_fc_bs_bare_soil_percent_u8"}
T = 512


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def redecode(data: bytes) -> tuple[int, int, bytes]:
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

    for tag, want in ((258, 8), (259, 8), (277, 1), (317, 2), (322, T), (323, T)):
        if ints(tag)[0] != want:
            fail(f"tag {tag} != {want}")
    ft, cnt, val, pos = tags[42113]
    nd = (data[pos:pos + cnt] if cnt <= 4 else data[val:val + cnt]).rstrip(b"\x00")
    if nd != b"255":
        fail(f"GDAL_NODATA {nd!r} != b'255'")
    w, h = ints(256)[0], ints(257)[0]
    offs, cnts = ints(324), ints(325)
    per_row = -(-w // T)
    if len(offs) != per_row * -(-h // T):
        fail("tile count mismatch")
    grid = bytearray(w * h)
    for k, (o, c) in enumerate(zip(offs, cnts)):
        tile = zlib.decompressobj().decompress(data[o:o + c])
        if len(tile) != T * T:
            fail(f"tile {k} size {len(tile)}")
        y0, x0 = (k // per_row) * T, (k % per_row) * T
        tw = min(T, w - x0)
        for r in range(min(T, h - y0)):
            line = bytes(accumulate(tile[r * T:r * T + tw], lambda a, b: (a + b) & 0xFF))
            grid[(y0 + r) * w + x0:(y0 + r) * w + x0 + tw] = line
    return w, h, bytes(grid)


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    sources = {r["title"]: r for r in csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t")}
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index.read_text(encoding="utf-8").splitlines() if x.strip()]
    expected = sorted((t, b) for t in sources for b in BANDS)
    if sorted((r["scene"], r["band"]) for r in rows) != expected:
        fail("index (scene, band) pairs do not match sources.tsv x {pv,npv,bs} one-to-one")
    seen, totals, counts = set(), Counter(), Counter()
    for row in rows:
        title, band = row["scene"], row["band"]
        series_id = BANDS[band]
        ms = mseries[series_id]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", series_id), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                          ("role", "primary"), ("source_format", ms["source_format"]),
                          ("source_field", ms["source_field"]), ("natural_record_kind", ms["natural_record_kind"])):
            if row.get(key) != want:
                fail(f"{title}/{band}: {key}={row.get(key)!r} != {want!r}")
        src_row = sources[title]
        src = (data_root / "downloads" / DATASET_ID / title / f"{title}_{band}.tif").read_bytes()
        if len(src) != int(src_row[f"{band}_size"]) or hashlib.sha1(src).hexdigest() != src_row[f"{band}_sha1"]:
            fail(f"{title}/{band}: source size/SHA-1 mismatch")
        sidecar = (data_root / "downloads" / DATASET_ID / title / f"{title}.sha1").read_text(encoding="utf-8")
        if f"{src_row[f'{band}_sha1']}\t{title}_{band}.tif" not in sidecar.splitlines():
            fail(f"{title}/{band}: producer .sha1 sidecar does not list this file's digest")
        w, h, grid = redecode(src)
        sample = (data_root / row["sample_path"]).read_bytes()
        n = w * h
        if (w, h) != (int(src_row["width"]), int(src_row["height"])) or row["shape"] != [h, w]:
            fail(f"{title}/{band}: shape mismatch")
        if len(sample) != n or row["value_count"] != n or row["sample_size_bytes"] != n:
            fail(f"{title}/{band}: size mismatch")
        if grid != sample:
            fail(f"{title}/{band}: sample differs from independent re-decode")
        hist = Counter(sample)
        nodata = hist.pop(255, 0)
        share = nodata / n
        if share > 0.50:
            fail(f"{title}/{band}: nodata share {share:.4f} > 0.50")
        if max(hist) > 200:
            fail(f"{title}/{band}: valid value {max(hist)} > 200")
        if len(hist) < 20:
            fail(f"{title}/{band}: only {len(hist)} distinct valid values")
        mode = max(hist.values()) / (n - nodata)
        if mode > 0.50:
            fail(f"{title}/{band}: valid mode share {mode:.3f} > 0.50")
        if abs(row["nodata_share"] - share) > 1e-6:
            fail(f"{title}/{band}: index nodata_share mismatch")
        smin, smax = min(sample), max(sample)
        if row["min"] != smin or row["max"] != smax or row["valid_min"] != min(hist) or row["valid_max"] != max(hist):
            fail(f"{title}/{band}: index min/max mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sample_sha256"] or digest in seen:
            fail(f"{title}/{band}: digest mismatch or duplicate grid")
        seen.add(digest)
        totals[series_id] += n
        counts[series_id] += 1
        print(f"ok {title} {band} {w}x{h} nodata_share={share:.4f} distinct_valid={len(hist)} "
              f"valid_mode_share={mode:.3f} valid_max={max(hist)}", flush=True)
    for series_id in BANDS.values():
        ms = mseries[series_id]
        if ms["sample_count"] != counts[series_id] or ms["total_size_bytes"] != totals[series_id]:
            fail(f"{series_id}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                 f"!= {counts[series_id]}/{totals[series_id]}")
    total = sum(totals.values())
    if total > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["samples"] != len(rows) or stats["primary_sample_bytes"] != total:
        fail("ingest_stats disagree with index")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
