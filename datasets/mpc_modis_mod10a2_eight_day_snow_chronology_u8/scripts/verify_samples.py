#!/usr/bin/env python3
"""Independent verifier for mpc_modis_mod10a2_eight_day_snow_chronology_u8.

Does not import the build decoder or the build rule. It:
  * re-derives the pinned plan from the committed probe table with the
    documented stage-1 rule (scripts/select_plan.py) and requires
    sources.tsv to match it;
  * re-decodes the primary IFD of every pinned local COG with a separate
    minimal TIFF reader, recomputes its histogram, and re-applies the
    stage-2 rule (zero fraction <= 0.60, most common value < 80%,
    >= 32 distinct values). The set of kept items must equal the index,
    and the dropped set must equal ingest_stats.json;
  * requires each sample to be byte-identical to the independent re-decode,
    and re-checks identity, type, shape, statistics and uniqueness;
  * checks realized scope against manifest.toml, and checks that
    consecutive periods of the same tile differ materially.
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import select_plan  # noqa: E402  (stage-1 plan rule only; not the decoder)

DATASET_ID = "mpc_modis_mod10a2_eight_day_snow_chronology_u8"
SERIES_ID = "modis_mod10a2_eight_day_snow_chronology_u8"
PROBE_TABLE = "probe_candidates_20261216.tsv"
LAYER = "Eight_Day_Snow_Cover"
SIDE = 2400
VALUES = SIDE * SIDE
MAX_ZERO = 0.60
MAX_TOP = 0.80
MIN_DISTINCT = 32
MIN_PAIR_CHANGE_FRACTION = 0.05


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
    shape = tuple(tags.get(t, (default,))[0] for t, default in
                  ((256, None), (257, None), (258, None), (259, 1), (317, 1), (322, None), (323, None), (339, 1)))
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


def histogram(payload: bytes) -> dict[int, int]:
    return {v: c for v in range(256) if (c := payload.count(v))}


def passes(hist: dict[int, int]) -> bool:
    zero = hist.get(0, 0) / VALUES
    top = max(hist.values()) / VALUES
    return zero <= MAX_ZERO and top < MAX_TOP and len(hist) >= MIN_DISTINCT


def changed_fraction(a: bytes, b: bytes) -> float:
    x = int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
    return (VALUES - x.to_bytes(VALUES, "little").count(0)) / VALUES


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
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary" or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]

    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan_rows = list(csv.DictReader(fh, delimiter="\t"))
    derived = select_plan.select(select_plan.read_tsv(str(recipe_dir / "scripts" / PROBE_TABLE)))
    if derived != plan_rows:
        fail("sources.tsv is not the output of the documented stage-1 rule on the probe table")

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_item = {}
    for row in rows:
        if row.get("item_id") in by_item:
            fail(f"repeated index item {row.get('item_id')}")
        by_item[row["item_id"]] = row
    if len(rows) != int(series["sample_count"]):
        fail(f"index rows={len(rows)} manifest sample_count={series['sample_count']}")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))

    kept: list[str] = []
    dropped: list[str] = []
    by_tile: dict[str, list[tuple[str, bytes]]] = {}
    hashes: set[str] = set()
    sizes: list[int] = []
    for src in plan_rows:
        item = src["item_id"]
        blob = (raster_dir / f"{item}_{LAYER}.tif").read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["content_md5_hex"]:
            fail(f"local source does not match pinned size/MD5: {item}")
        grid = redecode(blob)
        hist = histogram(grid)
        if not passes(hist):
            dropped.append(item)
            if item in by_item:
                fail(f"item fails the stage-2 rule but is in the index: {item}")
            continue
        kept.append(item)
        row = by_item.get(item)
        if row is None:
            fail(f"item passes the stage-2 rule but is missing from the index: {item}")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1, "value_count": VALUES,
            "sample_size_bytes": VALUES, "sample_shape": [SIDE, SIDE], "sample_rank": 2,
            "source_format": series["source_format"], "source_field": series["source_field"],
            "natural_record_kind": series["natural_record_kind"],
            "modis_tile": src["tile"], "period_start": src["period_start"], "period_end": src["period_end"],
        }
        bad = {k: row.get(k) for k, v in expect.items() if row.get(k) != v}
        if bad:
            fail(f"index row identity mismatch {item}: {bad}")
        sample = data_root / row["sample_path"]
        payload = sample.read_bytes()
        if payload != grid:
            fail(f"sample differs from the independent re-decode: {sample}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            fail(f"sample hash mismatch or duplicate: {sample}")
        hashes.add(digest)
        top_value = max(hist, key=lambda v: (hist[v], -v))
        recomputed = {
            "zero_count": hist.get(0, 0), "distinct_values": len(hist), "min": min(hist), "max": max(hist),
            "sum": sum(v * c for v, c in hist.items()), "top_value": top_value,
            "day_snow_counts": [sum(c for v, c in hist.items() if v >> b & 1) for b in range(8)],
        }
        diff = {k: (row.get(k), v) for k, v in recomputed.items() if row.get(k) != v}
        if diff:
            fail(f"index statistics mismatch {item}: {diff}")
        if min(recomputed["day_snow_counts"]) == 0:
            fail(f"a day of the period has no snow cells at all in {item}")
        by_tile.setdefault(src["tile"], []).append((src["period_start"], payload))
        sizes.append(len(payload))
        print(f"verified item={item} zero={hist.get(0, 0) / VALUES:.4f} "
              f"top={top_value}:{hist[top_value] / VALUES:.4f} distinct={len(hist)}")

    if set(kept) != set(by_item):
        fail("index item set differs from the independently re-applied stage-2 rule")
    if sorted(d["item_id"] for d in stats.get("dropped_detail", [])) != sorted(dropped):
        fail("ingest_stats dropped list differs from the independently re-applied stage-2 rule")
    for tile, obs in sorted(by_tile.items()):
        obs.sort()
        for (p1, a), (p2, b) in zip(obs, obs[1:]):
            frac = changed_fraction(a, b)
            if frac < MIN_PAIR_CHANGE_FRACTION:
                fail(f"tile {tile}: only {frac:.4f} of pixels change between {p1} and {p2}")
            print(f"pair_change tile={tile} {p1}->{p2} changed_fraction={frac:.4f}")

    total = sum(sizes)
    if total != int(series["total_size_bytes"]):
        fail(f"total bytes {total} != manifest {series['total_size_bytes']}")
    if total > 1_000_000_000 or statistics.median(sizes) < 1000 or len(sizes) < 50:
        fail("primary cap, median floor, or minimum sample count violated")
    if int(stats["samples"]) != len(rows) or int(stats["primary_sample_bytes"]) != total:
        fail("ingest_stats totals mismatch")
    print(f"verified dataset={DATASET_ID} plan={len(plan_rows)} samples={len(rows)} dropped={len(dropped)} "
          f"tiles={len(by_tile)} periods={len({r['period_start'] for r in rows})} bytes={total}")


if __name__ == "__main__":
    main()
