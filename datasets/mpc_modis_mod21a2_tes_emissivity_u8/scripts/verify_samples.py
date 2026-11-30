#!/usr/bin/env python3
"""Independent verifier for mpc_modis_mod21a2_tes_emissivity_u8.

Does not import the build decoder. For every indexed sample it:
  * re-checks identity, type, shape, series-band mapping and index bookkeeping;
  * recomputes value statistics from the stored uint8 bytes and applies the
    same missing-value policy as the build (DN 0 = fill, kept in place;
    fill fraction <= 0.50; >= 8 distinct valid DN; not constant);
  * re-decodes the primary IFD of the local source COG with a separate
    minimal TIFF reader and requires a byte-identical grid;
  * checks realized scope against manifest.toml and the pinned plan (every
    (tile, composite) has all three bands, per-series sample counts and
    byte totals), that no two grids are duplicates, and that the two
    composites of each tile and band differ in at least 1% of pixels.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import statistics
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "mpc_modis_mod21a2_tes_emissivity_u8"
BANDS = ("29", "31", "32")
SERIES = {f"modis_mod21a2_8day_emis{b}_u8": b for b in BANDS}
SIDE = 1200
VALUES = SIDE * SIDE
MAX_FILL_FRACTION = 0.50
MIN_VALID_DISTINCT = 8
MIN_PERIOD_CHANGE_FRACTION = 0.01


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


def redecode(blob: bytes) -> bytes:
    tags = ifd0_tags(blob, {256, 257, 258, 259, 317, 322, 323, 324, 325, 339})
    shape = tuple(tags.get(t, (1,) if t in (317, 339) else (None,))[0]
                  for t in (256, 257, 258, 259, 317, 322, 323, 339))
    if shape != (SIDE, SIDE, 8, 8, 1, 512, 512, 1):
        fail(f"unexpected source primary IFD {shape}")
    offsets, counts = tags[324], tags[325]
    per_row = -(-SIDE // 512)
    if len(offsets) != per_row * per_row or len(counts) != len(offsets):
        fail("unexpected tile table length")
    grid = bytearray(VALUES)
    for t, (off, n) in enumerate(zip(offsets, counts)):
        d = zlib.decompressobj()
        tile = d.decompress(blob[off:off + n]) + d.flush()
        if not d.eof or d.unused_data or len(tile) != 512 * 512:
            fail(f"bad Deflate tile {t}")
        y0, x0 = (t // per_row) * 512, (t % per_row) * 512
        w, h = min(512, SIDE - x0), min(512, SIDE - y0)
        for r in range(h):
            base = (y0 + r) * SIDE + x0
            grid[base:base + w] = tile[r * 512:r * 512 + w]
    return bytes(grid)


def changed_fraction(a: bytes, b: bytes) -> float:
    """Fraction of positions where two equal-length byte strings differ."""
    diff = (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")
    return (len(a) - diff.count(0)) / len(a)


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
    primaries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(primaries) != set(SERIES):
        fail(f"manifest primary series {sorted(primaries)} != {sorted(SERIES)}")
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {(r["item_id"], r["band"]): r for r in csv.DictReader(fh, delimiter="\t")}

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(plan) or len(rows) != sum(int(s["sample_count"]) for s in primaries.values()):
        fail(f"index rows={len(rows)} plan={len(plan)}")

    by_key: dict[tuple[str, str], dict[str, bytes]] = {}
    hashes: set[str] = set()
    per_series_rows: dict[str, list[int]] = {sid: [] for sid in SERIES}
    seen_plan: set[tuple[str, str]] = set()
    for row in rows:
        sid = row.get("series_id")
        if sid not in SERIES:
            fail(f"unknown series {sid}")
        band = SERIES[sid]
        series = primaries[sid]
        expect = {
            "dataset_id": DATASET_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1, "value_count": VALUES,
            "sample_size_bytes": VALUES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"], "modis_band": int(band),
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad or series["source_field"] != f"Emis_{band}":
            fail(f"index row identity mismatch {row.get('item_id')} band {band}: {bad}")
        item = row["item_id"]
        src = plan.get((item, band))
        if src is None or (item, band) in seen_plan:
            fail(f"index item not in pinned plan or repeated: {item} band {band}")
        seen_plan.add((item, band))
        if (row["modis_tile"], f"{row['day_of_year']:03d}") != (src["tile"], src["day_of_year"]):
            fail(f"tile/period mismatch for {item}")
        if not item.startswith(f"MOD21A2.A2023{src['day_of_year']}.{src['tile']}.061."):
            fail(f"item id is not a Terra MOD21A2.061 granule of the planned tile/period: {item}")

        sample = data_root / row["sample_path"]
        payload = sample.read_bytes()
        if len(payload) != VALUES:
            fail(f"sample size {len(payload)} for {sample}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            fail(f"sample hash mismatch or duplicate: {sample}")
        hashes.add(digest)

        counts = {v: payload.count(bytes([v])) for v in range(256)}
        counts = {v: c for v, c in counts.items() if c}
        if sum(counts.values()) != VALUES:
            fail(f"histogram does not cover sample {sample}")
        valid = {v: c for v, c in counts.items() if v != 0}
        if not valid:
            fail(f"all-fill sample {sample}")
        valid_count = sum(valid.values())
        fill = VALUES - valid_count
        lo, hi = min(valid), max(valid)
        if fill / VALUES > MAX_FILL_FRACTION:
            fail(f"fill fraction {fill / VALUES:.4f} in {sample}")
        if len(valid) < MIN_VALID_DISTINCT or lo == hi:
            fail(f"degenerate sample {sample} distinct={len(valid)}")
        recomputed = {
            "valid_count": valid_count, "fill_count": fill, "valid_min": lo, "valid_max": hi,
            "valid_distinct": len(valid), "valid_sum": sum(v * c for v, c in valid.items()),
            "valid_mode": max(valid, key=lambda v: (valid[v], -v)),
            "min": min(counts), "max": max(counts), "sum": sum(v * c for v, c in counts.items()),
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {item} band {band}: {diff}")

        blob = (raster_dir / f"{item}_Emis_{band}.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item} band {band}")
        if redecode(blob) != payload:
            fail(f"independent re-decode differs from sample: {item} band {band}")

        by_key.setdefault((row["modis_tile"], band), {})[row["day_of_year"]] = payload
        per_series_rows[sid].append(len(payload))
        print(f"verified item={item} band={band} fill={fill / VALUES:.4f} range=[{lo},{hi}] distinct={len(valid)}")

    pairs = {(r["tile"], r["day_of_year"]) for r in plan.values()}
    if seen_plan != set(plan) or len(plan) != 3 * len(pairs):
        fail("plan not fully covered, or not 3 bands per (tile, composite)")
    for (tile, band), periods in sorted(by_key.items()):
        doys = sorted(periods)
        for a, b in zip(doys, doys[1:]):
            changed = changed_fraction(periods[a], periods[b])
            if changed < MIN_PERIOD_CHANGE_FRACTION:
                fail(f"tile {tile} band {band}: only {changed:.4f} of pixels change between DOY {a} and {b}")
            print(f"period_change tile={tile} band={band} doy={a}->{b} changed_fraction={changed:.4f}")

    total = 0
    for sid, sizes in per_series_rows.items():
        s_total = sum(sizes)
        if len(sizes) != int(primaries[sid]["sample_count"]) or s_total != int(primaries[sid]["total_size_bytes"]):
            fail(f"series {sid}: samples={len(sizes)} bytes={s_total} disagree with manifest")
        if statistics.median(sizes) < 1000:
            fail(f"series {sid}: median floor violated")
        total += s_total
    if total > 1_000_000_000:
        fail("primary cap violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} tile_composites={len(pairs)} bytes={total}")


if __name__ == "__main__":
    main()
