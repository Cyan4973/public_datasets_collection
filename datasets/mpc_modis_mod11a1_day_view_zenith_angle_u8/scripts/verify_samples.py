#!/usr/bin/env python3
"""Independent verifier for mpc_modis_mod11a1_day_view_zenith_angle_u8.

Does not import the build decoder. For every indexed sample it:
  * re-checks identity, type, shape and index bookkeeping;
  * recomputes value statistics from the stored uint8 bytes and applies the
    same missing-value policy as the build (255 = fill, kept in place;
    every other value in 0..130; fill fraction <= 0.50 = the clear-fraction
    rule; >= 20 distinct valid values; not constant);
  * re-decodes IFD0 of the local source COG with a separate minimal TIFF
    reader (overview IFDs ignored) and requires a byte-identical grid;
  * checks realized scope against manifest.toml and the pinned plan, that no
    two grids are duplicates, and that consecutive dates of each tile differ
    in at least 5% of pixels.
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

DATASET_ID = "mpc_modis_mod11a1_day_view_zenith_angle_u8"
SERIES_ID = "modis_mod11a1_terra_day_view_zenith_angle_u8"
SIDE = 1200
VALUES = SIDE * SIDE
FILL = 255
VALID_MAX = 130
MAX_FILL_FRACTION = 0.50
MIN_VALID_DISTINCT = 20
MIN_DATE_CHANGE_FRACTION = 0.05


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
    tags = ifd0_tags(blob, {254, 256, 257, 258, 259, 277, 317, 322, 323, 324, 325, 339})
    if tags.get(254, (0,))[0] != 0:
        fail("IFD0 is a reduced-resolution image")
    shape = tuple(tags.get(t, (1,) if t in (277, 317, 339) else (None,))[0]
                  for t in (256, 257, 258, 277, 317, 322, 323, 339))
    if shape != (SIDE, SIDE, 8, 1, 1, 512, 512, 1) or tags.get(259, (None,))[0] not in (8, 32946):
        fail(f"unexpected source primary IFD {shape} compression={tags.get(259)}")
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
    diff = (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")
    return (len(a) - diff.count(0)) / len(a)


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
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
        fail(f"manifest primary series {[s['id'] for s in primaries]} != [{SERIES_ID}]")
    series = primaries[0]
    if series["source_field"] != "Day_view_angl":
        fail("manifest source_field must be Day_view_angl")
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["item_id"]: r for r in csv.DictReader(fh, delimiter="\t")}

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(plan) or len(rows) != int(series["sample_count"]):
        fail(f"index rows={len(rows)} plan={len(plan)} manifest={series['sample_count']}")

    by_tile: dict[str, dict[str, bytes]] = {}
    hashes: set[str] = set()
    sizes: list[int] = []
    seen: set[str] = set()
    for row in rows:
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1, "value_count": VALUES,
            "sample_size_bytes": VALUES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"], "platform": "terra",
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad:
            fail(f"index row identity mismatch {row.get('item_id')}: {bad}")
        item = row["item_id"]
        src = plan.get(item)
        if src is None or item in seen:
            fail(f"index item not in pinned plan or repeated: {item}")
        seen.add(item)
        if (row["modis_tile"], row["date"], f"{row['day_of_year']:03d}") != (src["tile"], src["date"], src["day_of_year"]):
            fail(f"tile/date mismatch for {item}")
        if not item.startswith(f"MOD11A1.A2023{src['day_of_year']}.{src['tile']}.061."):
            fail(f"item id is not a Terra MOD11A1.061 granule of the planned tile/day: {item}")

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
        illegal = sorted(v for v in counts if v != FILL and v > VALID_MAX)
        if illegal:
            fail(f"values outside 0..{VALID_MAX} and not fill in {sample}: {illegal[:8]}")
        valid = {v: c for v, c in counts.items() if v != FILL}
        if not valid:
            fail(f"all-fill sample {sample}")
        valid_count = sum(valid.values())
        fill = VALUES - valid_count
        lo, hi = min(valid), max(valid)
        if fill / VALUES > MAX_FILL_FRACTION:
            fail(f"clear-fraction rule violated: fill {fill / VALUES:.4f} in {sample}")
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
            fail(f"index statistics mismatch {item}: {diff}")

        blob = (raster_dir / f"{item}_Day_view_angl.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item}")
        if redecode(blob) != payload:
            fail(f"independent re-decode differs from sample: {item}")

        by_tile.setdefault(row["modis_tile"], {})[row["date"]] = payload
        sizes.append(len(payload))
        print(f"verified item={item} fill={fill / VALUES:.4f} range=[{lo},{hi}] distinct={len(valid)}")

    if seen != set(plan):
        fail("plan not fully covered by the index")
    for tile, dates in sorted(by_tile.items()):
        ds = sorted(dates)
        for a, b in zip(ds, ds[1:]):
            changed = changed_fraction(dates[a], dates[b])
            if changed < MIN_DATE_CHANGE_FRACTION:
                fail(f"tile {tile}: only {changed:.4f} of pixels change between {a} and {b}")
            print(f"date_change tile={tile} {a}->{b} changed_fraction={changed:.4f}")

    total = sum(sizes)
    if len(sizes) != int(series["sample_count"]) or total != int(series["total_size_bytes"]):
        fail(f"samples={len(sizes)} bytes={total} disagree with manifest")
    if statistics.median(sizes) < 1000 or total > 1_000_000_000:
        fail("median floor or primary cap violated")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} samples={len(rows)} tiles={len(by_tile)} bytes={total}")


if __name__ == "__main__":
    main()
