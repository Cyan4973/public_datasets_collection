#!/usr/bin/env python3
"""Independent verifier for usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16.

Does not import the build decoder (scripts/lcmap_cog.py). For every indexed
sample it:
  * re-checks identity, type, shape and index bookkeeping;
  * recomputes value statistics from the stored little-endian uint16 bytes
    and applies the same missing-value policy as the build (0 kept in place,
    share <= 0.01; every value <= 14,426 days; largest single-value share
    <= 0.80; >= 500 distinct values);
  * re-decodes IFD0 of the local source COG with a separate minimal TIFF
    reader (including the GeoTIFF tie point vs. the ARD tile id) and requires
    a byte-identical grid;
  * checks realized scope against manifest.toml and the pinned plan (18 tiles,
    per-region counts) and that no two grids are duplicates.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
import zlib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16"
SERIES_ID = "lcmap_conus_v13_scstab_2021_days_u16"
SIDE = 5000
TILE = 512
VALUES = SIDE * SIDE
NBYTES = VALUES * 2
MAX_VALID = 14426
MAX_ZERO_SHARE = 0.01
MAX_MODE_SHARE = 0.80
MIN_DISTINCT = 500
SHORT_DAYS = 3650
EXPECTED_REGIONS = {
    "corn_belt": 2, "plains": 2, "southern_plains": 2, "western_range": 2, "rocky_forest": 1,
    "pacific_nw": 2, "southwest": 1, "eastern_forest": 2, "southeast": 2, "delta": 1, "central_valley": 1,
}


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def ifd0(blob: bytes) -> dict[int, tuple]:
    """Read numeric tags of the first IFD only (little-endian classic TIFF)."""
    if blob[:4] != b"II*\x00":
        fail("source is not a little-endian classic TIFF")
    (ifd,) = struct.unpack("<I", blob[4:8])
    (count,) = struct.unpack("<H", blob[ifd:ifd + 2])
    sizes = {3: (2, "H"), 4: (4, "I"), 12: (8, "d"), 16: (8, "Q")}
    found: dict[int, tuple] = {}
    for k in range(count):
        tag, kind, n, field = struct.unpack("<HHI4s", blob[ifd + 2 + 12 * k: ifd + 14 + 12 * k])
        if kind not in sizes:
            continue
        width, code = sizes[kind]
        raw = field[:width * n] if width * n <= 4 else blob[struct.unpack("<I", field)[0]:][:width * n]
        found[tag] = struct.unpack("<" + code * n, raw)
    return found


def redecode(blob: bytes) -> tuple[bytes, tuple[int, int]]:
    tags = ifd0(blob)
    shape = tuple(tags.get(t, (d,))[0] for t, d in
                  ((256, None), (257, None), (258, None), (259, 1), (277, 1), (317, 1), (322, None), (323, None), (339, 1)))
    if shape != (SIDE, SIDE, 16, 8, 1, 1, TILE, TILE, 1):
        fail(f"unexpected source primary IFD {shape}")
    tie = tags.get(33922)
    scale = tags.get(33550)
    if not tie or not scale or scale[:2] != (30.0, 30.0):
        fail("missing/unexpected GeoTIFF tie point or pixel scale")
    offsets, counts = tags[324], tags[325]
    per_row = -(-SIDE // TILE)
    if len(offsets) != per_row * per_row or len(counts) != len(offsets):
        fail("unexpected tile table length")
    grid = bytearray(NBYTES)
    row_bytes = TILE * 2
    for t, (off, n) in enumerate(zip(offsets, counts)):
        d = zlib.decompressobj()
        try:
            tile = d.decompress(blob[off:off + n]) + d.flush()
        except zlib.error as exc:
            fail(f"corrupt Deflate tile {t}: {exc}")
        if not d.eof or d.unused_data or len(tile) != TILE * row_bytes:
            fail(f"bad Deflate tile {t}")
        y0, x0 = (t // per_row) * TILE, (t % per_row) * TILE
        w, h = min(TILE, SIDE - x0), min(TILE, SIDE - y0)
        for r in range(h):
            base = ((y0 + r) * SIDE + x0) * 2
            grid[base:base + 2 * w] = tile[r * row_bytes:r * row_bytes + 2 * w]
    return bytes(grid), (int(round(tie[3])), int(round(tie[4])))


def ard_origin(tile: str) -> tuple[int, int]:
    # CONUS ARD grid: tile h000v000 upper-left = (-2565585, 3314805) m, 150 km tiles
    return -2565585 + int(tile[:3]) * 150000, 3314805 - int(tile[3:]) * 150000


def main() -> None:
    root = Path(os.environ["REPO_ROOT"])
    data_dir = Path(os.environ["DATA_DIR"])
    data_root = data_dir if data_dir.is_absolute() else root / data_dir
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    index_path = Path(os.environ["INDEX_DIR"]) / "samples.jsonl"
    stats_path = Path(os.environ["FILTER_DIR"]) / "ingest_stats.json"
    raster_dir = Path(os.environ["DOWNLOAD_DIR"]) / "rasters"
    for p in (index_path, stats_path):
        if not p.is_file():
            fail(f"missing {p}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = primaries[0]
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["tile"]: r for r in csv.DictReader(fh, delimiter="\t")}

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(plan) or len(rows) != int(series["sample_count"]):
        fail(f"index rows={len(rows)} plan={len(plan)} manifest={series['sample_count']}")

    regions: Counter = Counter()
    hashes: set[str] = set()
    sizes: list[int] = []
    total_zero = total_short = 0
    for row in rows:
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "value_count": VALUES,
            "sample_size_bytes": NBYTES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"],
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad:
            fail(f"index row identity mismatch {row.get('tile')}: {bad}")
        tile = row["tile"]
        src = plan.get(tile)
        if src is None:
            fail(f"index tile not in pinned plan: {tile}")
        if row["region"] != src["region"]:
            fail(f"region mismatch for {tile}")
        if not row["sample_path"].startswith(series["output_path"]):
            fail(f"sample path outside manifest output_path: {row['sample_path']}")

        payload = (data_root / row["sample_path"]).read_bytes()
        if len(payload) != NBYTES:
            fail(f"sample size {len(payload)} for {tile}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            fail(f"sample hash mismatch or duplicate: {tile}")
        hashes.add(digest)

        vals = array("H")
        vals.frombytes(payload)
        if sys.byteorder != "little":
            vals.byteswap()
        counts = Counter(vals)
        if sum(counts.values()) != VALUES:
            fail(f"histogram does not cover sample {tile}")
        if max(counts) > MAX_VALID:
            fail(f"value {max(counts)} > {MAX_VALID} days in {tile}")
        zero = counts.get(0, 0)
        if zero / VALUES > MAX_ZERO_SHARE:
            fail(f"zero share {zero / VALUES:.5f} in {tile}")
        mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
        if mode_count / VALUES > MAX_MODE_SHARE:
            fail(f"mode share {mode_count / VALUES:.4f} (value {mode_value}) in {tile}")
        if len(counts) < MIN_DISTINCT:
            fail(f"degenerate sample {tile} distinct={len(counts)}")
        short = sum(c for v, c in counts.items() if 0 < v < SHORT_DAYS)
        recomputed = {
            "min": min(counts), "max": max(counts), "sum": sum(v * c for v, c in counts.items()),
            "distinct": len(counts), "zero_count": zero, "mode_value": mode_value, "mode_count": mode_count,
            "short_count": short, "nonzero_min": min((v for v in counts if v), default=0),
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {tile}: {diff}")
        if abs(float(row["mean"]) - recomputed["sum"] / VALUES) > 1e-9:
            fail(f"mean mismatch {tile}")

        blob = (raster_dir / os.path.basename(src["url"])).read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {tile}")
        grid, origin = redecode(blob)
        del blob
        if grid != payload:
            fail(f"independent re-decode differs from sample: {tile}")
        if origin != ard_origin(tile) or list(origin) != row["origin_xy_m"]:
            fail(f"GeoTIFF origin {origin} does not match tile {tile}")

        regions[row["region"]] += 1
        sizes.append(len(payload))
        total_zero += zero
        total_short += short
        print(f"verified tile={tile} region={row['region']} zero={zero / VALUES:.5f} "
              f"mode={mode_value}:{mode_count / VALUES:.4f} distinct={len(counts)} short={short / VALUES:.4f}", flush=True)

    if dict(regions) != EXPECTED_REGIONS:
        fail(f"region scope mismatch: {dict(regions)}")
    total = sum(sizes)
    if total != int(series["total_size_bytes"]):
        fail(f"total bytes {total} != manifest {series['total_size_bytes']}")
    if total > 1_000_000_000 or statistics.median(sizes) < 2000:
        fail("primary cap or median floor violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    n = VALUES * len(rows)
    print(f"verified dataset={DATASET_ID} samples={len(rows)} bytes={total} "
          f"zero_share_overall={total_zero / n:.6f} short_share_overall={total_short / n:.4f}")


if __name__ == "__main__":
    main()
