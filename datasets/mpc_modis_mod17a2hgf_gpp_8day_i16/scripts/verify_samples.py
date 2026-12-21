#!/usr/bin/env python3
"""Independent verifier for mpc_modis_mod17a2hgf_gpp_8day_i16.

Does not import the build decoder. For every indexed sample it:
  * re-checks identity, type, shape, index bookkeeping and the fixed
    hemisphere/season rule (v <= 8 -> 2023 DOY 193, v >= 9 -> 2023 DOY 017);
  * recomputes value statistics from the stored int16 bytes and applies the
    same missing-value policy as the build (values in [0, 30000] or one of
    the documented codes 32761..32767; 32766+32767 share <= 0.40; total
    code share <= 0.50; >= 300 distinct valid values; no single value
    covering >= 80% of a sample);
  * re-decodes the primary IFD of the local source COG with a separate
    minimal TIFF reader and requires a byte-identical grid;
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

DATASET_ID = "mpc_modis_mod17a2hgf_gpp_8day_i16"
SERIES_ID = "modis_mod17a2hgf_8day_gpp_i16"
SIDE = 2400
VALUES = SIDE * SIDE
CODES = (32761, 32762, 32763, 32764, 32765, 32766, 32767)
LO, HI = 0, 30000
MAX_WATER_FILL_FRACTION = 0.40
MAX_CODE_FRACTION = 0.50
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_VALID_DISTINCT = 300


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def ifd0_tags(blob: bytes, wanted: set[int]) -> dict[int, tuple]:
    """Read selected tags of the first IFD only (little-endian classic TIFF)."""
    if blob[:4] != b"II*\x00":
        fail("source is not a little-endian classic TIFF")
    (ifd,) = struct.unpack("<I", blob[4:8])
    (count,) = struct.unpack("<H", blob[ifd:ifd + 2])
    sizes = {2: (1, "s"), 3: (2, "H"), 4: (4, "I"), 16: (8, "Q")}
    found: dict[int, tuple] = {}
    for k in range(count):
        tag, kind, n, field = struct.unpack("<HHI4s", blob[ifd + 2 + 12 * k: ifd + 14 + 12 * k])
        if tag not in wanted:
            continue
        if kind not in sizes:
            fail(f"tag {tag} has unexpected type {kind}")
        width, code = sizes[kind]
        raw = field[:width * n] if width * n <= 4 else blob[struct.unpack("<I", field)[0]:][:width * n]
        if kind == 2:
            found[tag] = (raw.split(b"\x00", 1)[0].decode("latin-1"),)
        else:
            found[tag] = struct.unpack("<" + code * n, raw)
    return found


def redecode(blob: bytes) -> bytes:
    tags = ifd0_tags(blob, {256, 257, 258, 259, 317, 322, 323, 324, 325, 339, 42113})
    shape = tuple(tags.get(t, (1,) if t in (317, 339) else (None,))[0]
                  for t in (256, 257, 258, 259, 317, 322, 323, 339))
    if shape != (SIDE, SIDE, 16, 8, 1, 512, 512, 2):
        fail(f"unexpected source primary IFD {shape}")
    if tags.get(42113, ("",))[0].strip() != "32767":
        fail(f"unexpected GDAL nodata {tags.get(42113)}")
    offsets, counts = tags[324], tags[325]
    per_row = -(-SIDE // 512)
    if len(offsets) != per_row * per_row or len(counts) != len(offsets):
        fail("unexpected tile table length")
    grid = array("h", bytes(2 * VALUES))
    for t, (off, n) in enumerate(zip(offsets, counts)):
        d = zlib.decompressobj()
        tile = array("h")
        try:
            tile.frombytes(d.decompress(blob[off:off + n]) + d.flush())
        except zlib.error as exc:
            fail(f"corrupt Deflate tile {t}: {exc}")
        if not d.eof or d.unused_data or len(tile) != 512 * 512:
            fail(f"bad Deflate tile {t}")
        y0, x0 = (t // per_row) * 512, (t % per_row) * 512
        w, h = min(512, SIDE - x0), min(512, SIDE - y0)
        for r in range(h):
            base = (y0 + r) * SIDE + x0
            grid[base:base + w] = tile[r * 512:r * 512 + w]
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
    tiles: set[str] = set()
    for row in rows:
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "int",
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
        tile = src["tile"]
        doy = "193" if int(tile[4:6]) <= 8 else "017"
        if (row["modis_tile"] != tile or src["day_of_year"] != doy
                or not item.startswith(f"MOD17A2HGF.A2023{doy}.{tile}.061.")):
            fail(f"tile/season/item mismatch for {item}")
        tiles.add(row["modis_tile"])

        sample = data_root / row["sample_path"]
        payload = sample.read_bytes()
        if len(payload) != 2 * VALUES:
            fail(f"sample size {len(payload)} for {sample}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            fail(f"sample hash mismatch or duplicate: {sample}")
        hashes.add(digest)

        vals = array("h")
        vals.frombytes(payload)
        if sys.byteorder != "little":
            vals.byteswap()
        hist = Counter(vals)
        top_value, top_count = hist.most_common(1)[0]
        if top_count / VALUES >= MAX_SINGLE_VALUE_FRACTION:
            fail(f"value {top_value} fills {top_count / VALUES:.4f} of {sample}")
        codes = {c: hist.pop(c, 0) for c in CODES}
        if not hist:
            fail(f"all-code sample {sample}")
        lo, hi = min(hist), max(hist)
        if lo < LO or hi > HI:
            fail(f"values outside [{LO},{HI}] U codes in {sample}: {lo}..{hi}")
        water_fill = (codes[32766] + codes[32767]) / VALUES
        code_frac = sum(codes.values()) / VALUES
        if water_fill > MAX_WATER_FILL_FRACTION or code_frac > MAX_CODE_FRACTION:
            fail(f"water/fill {water_fill:.4f} / code {code_frac:.4f} fraction over cap in {sample}")
        if len(hist) < MIN_VALID_DISTINCT or lo == hi:
            fail(f"degenerate sample {sample} distinct={len(hist)}")
        recomputed = {
            "code_counts": {str(c): n for c, n in codes.items()},
            "code_count": sum(codes.values()), "valid_min": lo, "valid_max": hi,
            "valid_distinct": len(hist), "valid_sum": sum(v * c for v, c in hist.items()),
            "min": min(vals), "max": max(vals), "top_value": top_value,
            "zero_count": hist.get(0, 0),
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {item}: {diff}")

        blob = (raster_dir / f"{item}_Gpp_500m.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item}")
        if redecode(blob) != payload:
            fail(f"independent re-decode differs from sample: {item}")
        sizes.append(len(payload))
        print(f"verified item={item} water_fill={water_fill:.4f} codes={code_frac:.4f} "
              f"top={top_value}:{top_count / VALUES:.4f} valid=[{lo},{hi}] distinct={len(hist)}")

    if len(tiles) != len(rows):
        fail("duplicate tiles in index")
    total = sum(sizes)
    if total != int(series["total_size_bytes"]):
        fail(f"total bytes {total} != manifest {series['total_size_bytes']}")
    if total > 1_000_000_000 or statistics.median(sizes) // 2 < 1000:
        fail("primary cap or median floor violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} tiles={len(tiles)} bytes={total}")


if __name__ == "__main__":
    main()
