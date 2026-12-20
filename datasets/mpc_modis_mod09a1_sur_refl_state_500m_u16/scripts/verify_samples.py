#!/usr/bin/env python3
"""Independent verifier for mpc_modis_mod09a1_sur_refl_state_500m_u16.

Does not import the build decoder. For every indexed sample it:
  * re-checks identity, type, shape and index bookkeeping;
  * recomputes value statistics from the stored uint16 bytes and applies the
    same policy as the build: fill (65535) share <= 0.10; non-fill words above
    the documented valid_range max 57343 <= 0.1%; no single value >= 80%;
    >= 50 distinct non-fill state words;
  * re-decodes the primary IFD of the local source COG with a separate
    minimal TIFF reader (Predictor 1 only, as pinned) and requires a
    byte-identical grid;
  * checks realized scope against manifest.toml and the pinned plan.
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

DATASET_ID = "mpc_modis_mod09a1_sur_refl_state_500m_u16"
SERIES_ID = "modis_mod09a1_sur_refl_state_500m_u16"
SIDE = 2400
BLOCK = 512
VALUES = SIDE * SIDE
FILL = 65535
VALID_MAX = 57343
MAX_FILL_FRACTION = 0.10
MAX_OUT_OF_RANGE_FRACTION = 0.001
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_DISTINCT = 50


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def ifd0_tags(blob: bytes, wanted: set[int]) -> dict[int, tuple[int, ...]]:
    """Read selected numeric tags of the first IFD only (little-endian classic TIFF)."""
    if blob[:4] != b"II*\x00":
        fail("source is not a little-endian classic TIFF")
    (ifd,) = struct.unpack("<I", blob[4:8])
    (count,) = struct.unpack("<H", blob[ifd:ifd + 2])
    sizes = {3: (2, "H"), 4: (4, "I"), 16: (8, "Q")}
    found: dict[int, tuple[int, ...]] = {}
    for k in range(count):
        tag, kind, n, field = struct.unpack("<HHI4s", blob[ifd + 2 + 12 * k: ifd + 14 + 12 * k])
        if tag not in wanted:
            continue
        if kind not in sizes:
            fail(f"tag {tag} has unexpected type {kind}")
        width, code = sizes[kind]
        raw = field[:width * n] if width * n <= 4 else blob[struct.unpack("<I", field)[0]:][:width * n]
        found[tag] = struct.unpack("<" + code * n, raw)
    return found


def redecode(blob: bytes, side: int = SIDE, block: int = BLOCK) -> bytes:
    tags = ifd0_tags(blob, {256, 257, 258, 259, 277, 317, 322, 323, 324, 325, 339})
    shape = tuple(tags.get(t, (1,) if t in (277, 317, 339) else (None,))[0]
                  for t in (256, 257, 258, 259, 277, 317, 322, 323, 339))
    if shape != (side, side, 16, 8, 1, 1, block, block, 1):
        fail(f"unexpected source primary IFD {shape}")
    offsets, counts = tags[324], tags[325]
    per_row = -(-side // block)
    if len(offsets) != per_row * per_row or len(counts) != len(offsets):
        fail("unexpected tile table length")
    grid = array("H", bytes(2 * side * side))
    for t, (off, n) in enumerate(zip(offsets, counts)):
        d = zlib.decompressobj()
        tile = array("H")
        try:
            tile.frombytes(d.decompress(blob[off:off + n]) + d.flush())
        except zlib.error as exc:
            fail(f"corrupt Deflate tile {t}: {exc}")
        if not d.eof or d.unused_data or len(tile) != block * block:
            fail(f"bad Deflate tile {t}")
        y0, x0 = (t // per_row) * block, (t % per_row) * block
        w, h = min(block, side - x0), min(block, side - y0)
        for r in range(h):
            base = (y0 + r) * side + x0
            grid[base:base + w] = tile[r * block:r * block + w]
    if sys.byteorder != "little":
        grid.byteswap()
    return grid.tobytes()


def main() -> None:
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
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest primary series missing")
    series = series[0]
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["item_id"]: r for r in csv.DictReader(fh, delimiter="\t")}

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(plan) or len(rows) != int(series["sample_count"]):
        fail(f"index rows={len(rows)} plan={len(plan)} manifest={series['sample_count']}")
    if {r["item_id"] for r in rows} != set(plan):
        fail("indexed items differ from the pinned plan")

    hashes: set[str] = set()
    sizes: list[int] = []
    keys: set[tuple[str, int]] = set()
    for row in rows:
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "value_count": VALUES,
            "sample_size_bytes": 2 * VALUES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"],
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad:
            fail(f"index row identity mismatch {row.get('item_id')}: {bad}")
        item = row["item_id"]
        src = plan[item]
        if row["modis_tile"] != src["tile"] or not item.startswith(f"MOD09A1.A2023{src['doy']}.{src['tile']}.061."):
            fail(f"tile/composite/item mismatch for {item}")
        keys.add((row["modis_tile"], int(row["composite_doy"])))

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
        if sys.byteorder != "little":
            vals.byteswap()
        hist = Counter(vals)
        top_value, top_count = hist.most_common(1)[0]
        if top_count / VALUES >= MAX_SINGLE_VALUE_FRACTION:
            fail(f"value {top_value} fills {top_count / VALUES:.4f} of {sample}")
        fill = hist.pop(FILL, 0)
        if not hist:
            fail(f"all-fill sample {sample}")
        fill_frac = fill / VALUES
        if fill_frac > MAX_FILL_FRACTION:
            fail(f"fill fraction {fill_frac:.4f} over cap in {sample}")
        oor = sum(c for v, c in hist.items() if v > VALID_MAX)
        if oor > MAX_OUT_OF_RANGE_FRACTION * VALUES:
            fail(f"{oor} non-fill words above {VALID_MAX} in {sample}")
        if len(hist) < MIN_DISTINCT:
            fail(f"degenerate sample {sample} distinct={len(hist)}")
        recomputed = {
            "fill_count": fill, "out_of_valid_range_count": oor, "valid_min": min(hist), "valid_max": max(hist),
            "nonfill_distinct": len(hist), "mode_value": top_value, "min": min(vals), "max": max(vals),
            "sum": sum(v * c for v, c in hist.items()) + FILL * fill,
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {item}: {diff}")

        blob = (raster_dir / f"{item}_sur_refl_state_500m.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item}")
        if redecode(blob) != payload:
            fail(f"independent re-decode differs from sample: {item}")
        sizes.append(len(payload))
        print(f"verified item={item} fill={fill_frac:.4f} mode={top_value}@{top_count / VALUES:.4f} "
              f"distinct={len(hist)} oor={oor}")

    if len(keys) != len(rows):
        fail("duplicate tile-composites in index")
    total = sum(sizes)
    if total != int(series["total_size_bytes"]):
        fail(f"total bytes {total} != manifest {series['total_size_bytes']}")
    if total > 1_000_000_000 or statistics.median(sizes) // 2 < 1000:
        fail("primary cap or median floor violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} tiles={len({k[0] for k in keys})} bytes={total}")


if __name__ == "__main__":
    main()
