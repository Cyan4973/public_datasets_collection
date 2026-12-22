#!/usr/bin/env python3
"""Independent verifier for mpc_hls2_s30_view_azimuth_vaa_centideg_u16.

Does not import the build decoder (scripts/hls_cog.py). For every indexed
sample it:
  * re-checks identity, type, shape, and index bookkeeping;
  * recomputes value statistics from the stored uint16 bytes and applies the
    same missing-value policy as the build (non-fill values in [0, 36000],
    40000 counted as the product fill and kept in place; fill fraction
    <= 0.05; >= 1000 distinct non-fill values; no value covering >= 80%);
  * checks the sample against the local source COG in the opposite
    direction from the build: it inflates each primary tile with its own
    minimal TIFF reader, re-applies TIFF Predictor 2 forward to the stored
    sample (first value, then successive differences mod 2**16 per tile
    row) and requires those differences to equal the inflated tile bytes
    over the whole cropped grid;
  * checks realized scope against manifest.toml and the pinned plan.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import statistics
import struct
import sys
import tomllib
import zlib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "mpc_hls2_s30_view_azimuth_vaa_centideg_u16"
SERIES_ID = "hls_s30_vaa_view_azimuth_centideg_u16"
SIDE = 3660
BLOCK = 256
VALUES = SIDE * SIDE
FILL = 40000
LO, HI = 0, 36000
MAX_FILL_FRACTION = 0.05
MIN_VALID_DISTINCT = 1000
EXPECTED_CONTINENTS = {"north_america": 6, "south_america": 6, "europe": 6, "africa": 5, "asia": 6, "oceania": 3}


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def ifd0_tags(blob: bytes, wanted: set[int]) -> dict[int, tuple]:
    """Read selected tags of the first IFD only (little-endian classic TIFF)."""
    if blob[:4] != b"II*\x00":
        fail("source is not a little-endian classic TIFF")
    (ifd,) = struct.unpack("<I", blob[4:8])
    (count,) = struct.unpack("<H", blob[ifd:ifd + 2])
    sizes = {2: (1, "s"), 3: (2, "H"), 4: (4, "I")}
    found: dict[int, tuple] = {}
    for k in range(count):
        tag, kind, n, field = struct.unpack("<HHI4s", blob[ifd + 2 + 12 * k: ifd + 14 + 12 * k])
        if tag not in wanted:
            continue
        if kind not in sizes:
            fail(f"tag {tag} has unexpected type {kind}")
        width, code = sizes[kind]
        raw = field[:width * n] if width * n <= 4 else blob[struct.unpack("<I", field)[0]:][:width * n]
        found[tag] = (raw.split(b"\0")[0].decode("latin-1"),) if kind == 2 else struct.unpack("<" + code * n, raw)
    return found


def check_against_source(blob: bytes, payload: bytes) -> None:
    tags = ifd0_tags(blob, {256, 257, 258, 259, 317, 322, 323, 324, 325, 339, 42112, 42113})
    shape = tuple(tags.get(t, (None,))[0] for t in (256, 257, 258, 259, 317, 322, 323, 339))
    if shape != (SIDE, SIDE, 16, 8, 2, BLOCK, BLOCK, 1):
        fail(f"unexpected source primary IFD {shape}")
    if tags.get(42113, ("",))[0].strip() != str(FILL):
        fail("source nodata is not 40000")
    meta = tags.get(42112, ("",))[0]
    for needle in ('<Item name="scale_factor">0.01</Item>', '<Item name="_FillValue">40000</Item>'):
        if needle not in meta:
            fail(f"source GDAL metadata lacks {needle}")
    offsets, counts = tags[324], tags[325]
    per_row = -(-SIDE // BLOCK)
    if len(offsets) != per_row * per_row or len(counts) != len(offsets):
        fail("unexpected tile table length")
    grid = array("H")
    grid.frombytes(payload)
    for t, (off, n) in enumerate(zip(offsets, counts)):
        d = zlib.decompressobj()
        diffs = array("H")
        diffs.frombytes(d.decompress(blob[off:off + n]) + d.flush())
        if not d.eof or d.unused_data or len(diffs) != BLOCK * BLOCK:
            fail(f"bad Deflate tile {t}")
        y0, x0 = (t // per_row) * BLOCK, (t % per_row) * BLOCK
        w, h = min(BLOCK, SIDE - x0), min(BLOCK, SIDE - y0)
        for r in range(h):
            s = grid[(y0 + r) * SIDE + x0:(y0 + r) * SIDE + x0 + w]
            forward = array("H", [s[0]])
            forward.extend([(b - a) & 0xFFFF for a, b in zip(s, s[1:])])
            if forward != diffs[r * BLOCK:r * BLOCK + w]:
                fail(f"forward Predictor-2 mismatch in tile {t} row {r}")


def main() -> None:
    if sys.byteorder != "little":
        fail("verifier assumes a little-endian host")
    root = Path(os.environ["REPO_ROOT"])
    data_root = root / os.environ["DATA_DIR"]
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    index_path = Path(os.environ["INDEX_DIR"]) / "samples.jsonl"
    stats_path = Path(os.environ["FILTER_DIR"]) / "ingest_stats.json"
    raster_dir = Path(os.environ["DOWNLOAD_DIR"]) / "rasters"
    for p in (index_path, stats_path):
        if not p.is_file():
            fail(f"missing {p}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    if len(manifest["series"]) != 1:
        fail("recipe must declare exactly one series")
    series = manifest["series"][0]
    if series["id"] != SERIES_ID or series.get("role") != "primary":
        fail("manifest primary series missing")
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["item_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
    for item, r in plan.items():
        if not re.fullmatch(rf"HLS\.S30\.{r['mgrs_tile']}\.\d{{7}}T\d{{6}}\.v2\.0", item):
            fail(f"plan item is not an HLS S30 v2.0 granule of its tile: {item}")
    if len({r["mgrs_tile"] for r in plan.values()}) != len(plan):
        fail("plan repeats an MGRS tile")

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(plan) or len(rows) != int(series["sample_count"]):
        fail(f"index rows={len(rows)} plan={len(plan)} manifest={series['sample_count']}")

    continents: Counter = Counter()
    hashes: set[str] = set()
    sizes: list[int] = []
    for row in rows:
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "value_count": VALUES,
            "sample_size_bytes": 2 * VALUES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"], "fill_value": FILL,
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad:
            fail(f"index row identity mismatch {row.get('item_id')}: {bad}")
        item = row["item_id"]
        src = plan.get(item)
        if src is None:
            fail(f"index item not in pinned plan: {item}")
        if row["mgrs_tile"] != src["mgrs_tile"] or row["continent"] != src["continent"]:
            fail(f"tile/continent mismatch for {item}")

        sample = data_root / row["sample_path"]
        payload = sample.read_bytes()
        if len(payload) != 2 * VALUES:
            fail(f"sample size {len(payload)} for {sample}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            fail(f"sample hash mismatch or duplicate: {sample}")
        hashes.add(digest)

        vals = array("H")
        vals.frombytes(payload)
        hist = Counter(vals)
        fill = hist.pop(FILL, 0)
        if not hist:
            fail(f"all-fill sample {sample}")
        lo, hi = min(hist), max(hist)
        if lo < LO or hi > HI:
            fail(f"non-fill values outside [{LO},{HI}] in {sample}: {lo}..{hi}")
        if fill / VALUES > MAX_FILL_FRACTION:
            fail(f"fill fraction {fill / VALUES:.4f} in {sample}")
        if len(hist) < MIN_VALID_DISTINCT or lo == hi:
            fail(f"degenerate sample {sample} distinct={len(hist)}")
        if max(max(hist.values()), fill) / VALUES >= 0.8:
            fail(f"one value covers >= 80% of {sample}")
        recomputed = {
            "fill_count": fill, "valid_min": lo, "valid_max": hi, "valid_distinct": len(hist),
            "valid_sum": sum(v * c for v, c in hist.items()), "min": lo, "max": FILL if fill else hi,
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {item}: {diff}")

        blob = (raster_dir / f"{item}.VAA.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item}")
        check_against_source(blob, payload)
        del blob

        continents[row["continent"]] += 1
        sizes.append(len(payload))
        print(f"verified item={item} fill={fill / VALUES:.4f} valid=[{lo},{hi}] distinct={len(hist)}", flush=True)
        del vals, hist

    if dict(continents) != EXPECTED_CONTINENTS:
        fail(f"continent scope mismatch: {dict(continents)}")
    total = sum(sizes)
    if total != int(series["total_size_bytes"]):
        fail(f"total bytes {total} != manifest {series['total_size_bytes']}")
    if total > 1_000_000_000 or statistics.median(sizes) // 2 < 1000:
        fail("primary cap or median floor violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
