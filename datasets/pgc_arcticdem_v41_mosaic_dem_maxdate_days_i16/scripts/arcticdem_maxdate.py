#!/usr/bin/env python3
"""ArcticDEM v4.1 32 m mosaic *_maxdate.tif COGs -> raw int16 LE rasters.

Pure standard library. The BigTIFF parser, the GDAL block leader/trailer
reader and both TIFF-LZW decoders are imported (not copied) from the accepted
sibling recipe datasets/pgc_arcticdem_v41_mosaic_dem_count_u8/scripts/
arcticdem_count.py; this file only re-pins the layout to the int16 maxdate
layer and handles 2-byte samples.

Each pinned source is a GDAL Cloud-Optimized GeoTIFF written by PGC:
little-endian BigTIFF (magic 43), IFD 0 = full-resolution band, 3131 x 3131,
int16 (BitsPerSample 16, SampleFormat 2), Compression 5 (LZW), Predictor 1
(none), 512 x 512 tiles, GDAL_NODATA "0", GDAL block leader (uint32 size) and
trailer (last 4 bytes repeated); IFD 1..n are reduced-resolution overviews
(NewSubfileType 1) that are never decoded.

Value meaning: per-pixel acquisition date of the most recent contributing
SETSM strip DEM, in integer days since 2000-01-01 (0 = nodata). The epoch is
checked on every tile: the maximum valid value must equal the tile's STAC
end_datetime (pinned in sources.tsv) converted with that epoch.

Subcommands:
  selftest                    synthetic int16 BigTIFF COG round trips + sibling selftest
  check-file PATH [--md5 X]   md5 + layout check of one downloaded file (download.sh)
  select LISTING DENSDIR STACDIR TILEDIR   apply the pinned selection rule (discover.sh)
  build / verify --data-dir D --recipe-dir R
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime
import hashlib
import importlib.util
import json
import multiprocessing
import os
import random
import struct
import sys
import time
from pathlib import Path

DATASET_ID = "pgc_arcticdem_v41_mosaic_dem_maxdate_days_i16"
SERIES_ID = "arcticdem_32m_dem_maxdate_days_i16"
COUNT_RECIPE = "pgc_arcticdem_v41_mosaic_dem_count_u8"
LAYER_SUFFIX = "_32m_v4.1_maxdate.tif"
NODATA = 0
SIDE = 3131
EPOCH = datetime.date(2000, 1, 1)
# plausible band for valid values: WorldView-1 launched 2007-09-18; the v4.1
# mosaic tiles were created in July 2023
DAY_MIN = (datetime.date(2007, 1, 1) - EPOCH).days   # 2557
DAY_MAX = (datetime.date(2023, 7, 31) - EPOCH).days  # 8612
# selection rule (documented in manifest/README; applied by `select`)
STRIDE = 44
STRIDE_OFFSET = 0
MIN_DENSITY = 0.65
# semantic checks on the decoded raster
MAX_ZERO_FRACTION = 0.35
MAX_DOMINANT_FRACTION = 0.80
MIN_DISTINCT = 6
DENSITY_TOLERANCE = 0.03
# epoch check against the STAC end_datetime (= newest strip in the tile's
# pgc:pairname_ids / meta.txt): that day must occur in the raster, and at most
# this fraction of pixels may carry a later date (44 of the 46 selected tiles
# have none; 32_36 has 9 pixels dated 2021-07-22 and 71_49 has 377 pixels dated
# 2021-08-01, from a strip absent from their meta.txt lists)
MAX_AFTER_END_FRACTION = 0.001
XCHECK_TILES_PER_IMAGE = 12

if sys.byteorder != "little" or array.array("h").itemsize != 2:
    raise SystemExit("this script needs a little-endian host with 2-byte array('h')")


def _load_count_module():
    here = Path(__file__).resolve().parent
    for root in (here, *here.parents):
        cand = root / "datasets" / COUNT_RECIPE / "scripts" / "arcticdem_count.py"
        if cand.is_file():
            break
    else:
        raise SystemExit(f"cannot find datasets/{COUNT_RECIPE}/scripts/arcticdem_count.py "
                         "above this script (the accepted sibling recipe is required)")
    sys.dont_write_bytecode = True  # never write __pycache__ into the accepted recipe
    spec = importlib.util.spec_from_file_location("arcticdem_count", cand)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["arcticdem_count"] = mod  # lets worker exceptions unpickle
    spec.loader.exec_module(mod)
    return mod, cand


AC, AC_PATH = _load_count_module()
CogError = AC.CogError
TILE = AC.TILE
parse_bigtiff = AC.parse_bigtiff
lzw_decode = AC.lzw_decode
lzw_decode_ref = AC.lzw_decode_ref
lzw_encode = AC.lzw_encode
tile_payload = AC.tile_payload
_one = AC._one
if TILE != 512:
    raise SystemExit("sibling module TILE changed")


def days_to_date(d: int) -> str:
    return (EPOCH + datetime.timedelta(days=d)).isoformat()


def date_to_days(s: str) -> int:
    return (datetime.date.fromisoformat(s[:10]) - EPOCH).days


# --------------------------------------------------------------------------
# Layout and decode (int16)
# --------------------------------------------------------------------------
def check_layout(data: bytes, side: int | None = SIDE) -> dict:
    """Validate the pinned int16 maxdate COG layout and return IFD 0 geometry."""
    ifds = parse_bigtiff(data)
    t = ifds[0]
    w, h = _one(t, 256), _one(t, 257)
    want = {258: 16, 259: 5, 262: 1, 277: 1, 284: 1, 322: TILE, 323: TILE}
    for tag, val in want.items():
        got = _one(t, tag)
        if got != val:
            raise CogError(f"IFD0 tag {tag} = {got}, expected {val}")
    if _one(t, 317, 1) != 1:
        raise CogError(f"Predictor is {_one(t, 317, 1)}, expected 1 (none)")
    if _one(t, 339, 1) != 2:
        raise CogError(f"SampleFormat is {_one(t, 339, 1)}, expected 2 (signed integer)")
    if _one(t, 254, 0) != 0:
        raise CogError("IFD0 is not the full-resolution image")
    if side is not None and (w, h) != (side, side):
        raise CogError(f"size {w}x{h} differs from pinned {side}x{side}")
    nodata = t.get(42113)
    if not isinstance(nodata, str) or nodata.strip() != str(NODATA):
        raise CogError(f"GDAL_NODATA is {nodata!r}, expected '{NODATA}'")
    across = (w + TILE - 1) // TILE
    down = (h + TILE - 1) // TILE
    offsets, counts = t.get(324), t.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list):
        raise CogError("missing TileOffsets / TileByteCounts")
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError(f"{len(offsets)} tiles, expected {across * down}")
    for k, sub in enumerate(ifds[1:], start=1):
        if _one(sub, 254, 0) & 1 != 1:
            raise CogError(f"IFD {k} is not a reduced-resolution overview")
    return {"width": w, "height": h, "across": across, "down": down,
            "offsets": offsets, "counts": counts, "n_ifds": len(ifds)}


TILE_BYTES = TILE * TILE * 2


def decode_image(data: bytes, info: dict) -> bytearray:
    """Decode every tile of IFD 0 (row-major), crop edge padding; int16 LE bytes."""
    w, h, across, down = info["width"], info["height"], info["across"], info["down"]
    out = bytearray(w * h * 2)
    row_b = TILE * 2
    for ty in range(down):
        rows = min(TILE, h - ty * TILE)
        for tx in range(across):
            idx = ty * across + tx
            payload = tile_payload(data, info, idx)
            if not payload:
                raise CogError(f"tile {idx}: sparse (empty) tile not expected")
            tile = lzw_decode(payload, TILE_BYTES)
            cb = min(TILE, w - tx * TILE) * 2
            x0 = tx * TILE * 2
            for r in range(rows):
                dst = (ty * TILE + r) * w * 2 + x0
                out[dst:dst + cb] = tile[r * row_b:r * row_b + cb]
    return out


def decode_tile_ref(data: bytes, info: dict, idx: int) -> bytes:
    return lzw_decode_ref(tile_payload(data, info, idx), TILE_BYTES)


# --------------------------------------------------------------------------
# Statistics and semantic checks
# --------------------------------------------------------------------------
def raster_stats(raster: bytes) -> dict:
    a = array.array("h")
    a.frombytes(bytes(raster))
    hist = collections.Counter(a)
    n = len(a)
    zeros = hist.get(NODATA, 0)
    valid = n - zeros
    vhist = {v: c for v, c in hist.items() if v != NODATA}
    s = sum(v * c for v, c in vhist.items())
    top_v, top_c = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    top_valid = max(vhist.items(), key=lambda kv: (kv[1], -kv[0])) if vhist else (None, 0)
    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "valid_min": min(vhist) if vhist else None,
        "valid_max": max(vhist) if vhist else None,
        "distinct": len(hist),
        "distinct_valid": len(vhist),
        "zero_count": zeros,
        "zero_fraction": zeros / n,
        "negative_count": sum(c for v, c in hist.items() if v < 0),
        "valid_mean": (s / valid) if valid else 0.0,
        "dominant_value": top_v,
        "dominant_fraction": top_c / n,
        "dominant_valid_value": top_valid[0],
        "dominant_valid_fraction": top_valid[1] / n,
        "out_of_band": sum(c for v, c in vhist.items() if not DAY_MIN <= v <= DAY_MAX),
        "hist": dict(sorted(hist.items())),
    }


def semantic_problems(st: dict, density: float | None = None,
                      end_days: int | None = None) -> list[str]:
    p = []
    if st["negative_count"]:
        p.append(f"{st['negative_count']} negative values")
    if st["out_of_band"]:
        p.append(f"{st['out_of_band']} valid values outside {DAY_MIN}..{DAY_MAX} days")
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        p.append(f"zero (nodata) fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}")
    if st["dominant_fraction"] >= MAX_DOMINANT_FRACTION:
        p.append(f"value {st['dominant_value']} fills {st['dominant_fraction']:.3f} of the tile")
    if st["distinct"] < MIN_DISTINCT:
        p.append(f"only {st['distinct']} distinct values")
    if density is not None and abs((1.0 - st["zero_fraction"]) - density) > DENSITY_TOLERANCE:
        p.append(f"valid fraction {1.0 - st['zero_fraction']:.4f} disagrees with "
                 f"pinned PGC density {density:.4f}")
    if end_days is not None:
        hist = st["hist"]
        after = sum(c for v, c in hist.items() if v > end_days)
        if not hist.get(end_days):
            p.append(f"pinned STAC end_datetime {end_days} ({days_to_date(end_days)}) does not "
                     "occur in the raster: epoch check failed")
        if after > MAX_AFTER_END_FRACTION * st["value_count"]:
            p.append(f"{after} pixels dated after the STAC end_datetime {days_to_date(end_days)}: "
                     "epoch check failed")
    return p


def check_semantics(st: dict, name: str, density=None, end_days=None) -> None:
    p = semantic_problems(st, density, end_days)
    if p:
        raise CogError(f"{name}: " + "; ".join(p))


# --------------------------------------------------------------------------
# Paths, sources, manifest
# --------------------------------------------------------------------------
SOURCE_COLUMNS = ["tile_id", "sorted_index", "key", "size_bytes", "etag", "last_modified",
                  "density", "stac_end_datetime", "end_days", "url"]


def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    if head != SOURCE_COLUMNS:
        raise CogError(f"sources.tsv header {head} != {SOURCE_COLUMNS}")
    rows = []
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(head, line.split("\t")))
            row["size_bytes"] = int(row["size_bytes"])
            row["sorted_index"] = int(row["sorted_index"])
            row["density"] = float(row["density"])
            row["end_days"] = int(row["end_days"])
            if date_to_days(row["stac_end_datetime"]) != row["end_days"]:
                raise CogError(f"sources.tsv {row['tile_id']}: end_days inconsistent")
            row["filename"] = row["key"].rsplit("/", 1)[-1]
            if row["filename"] != row["tile_id"] + LAYER_SUFFIX:
                raise CogError(f"sources.tsv {row['tile_id']}: bad key {row['key']}")
            rows.append(row)
    names = [r["tile_id"] for r in rows]
    if len(set(names)) != len(names):
        raise CogError("duplicate tile_id in sources.tsv")
    return rows


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_series(recipe_dir: Path) -> dict:
    import tomllib
    man = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise CogError("series missing from manifest")


def load_plan(download_dir: Path) -> dict:
    plan = download_dir / "download_plan.tsv"
    if not plan.is_file():
        raise CogError(f"{plan} missing: run download.sh first")
    lines = plan.read_text().splitlines()
    head = lines[0].split("\t")
    return {r["tile_id"]: r for r in (dict(zip(head, l.split("\t"))) for l in lines[1:] if l)}


def load_source(row: dict, download_dir: Path, plan: dict) -> bytes:
    path = download_dir / "tiles" / row["filename"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise CogError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    want = plan.get(row["tile_id"], {}).get("sha256")
    if hashlib.sha256(data).hexdigest() != want:
        raise CogError(f"{row['filename']}: sha256 differs from download_plan.tsv")
    if hashlib.md5(data).hexdigest() != row["etag"]:
        raise CogError(f"{row['filename']}: md5 differs from pinned S3 ETag")
    return data


# --------------------------------------------------------------------------
# Workers
# --------------------------------------------------------------------------
def _build_one(args: tuple) -> dict:
    row, download_dir, out_dir = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data)
    raster = decode_image(data, info)
    st = raster_stats(raster)
    check_semantics(st, row["filename"], row["density"], row["end_days"])
    dst = Path(out_dir) / f"{row['tile_id']}.bin"
    tmp = dst.with_suffix(".bin.tmp")
    with open(tmp, "wb") as f:
        f.write(raster)
    os.replace(tmp, dst)
    return {"row": row, "stats": st, "sha256": hashlib.sha256(raster).hexdigest(),
            "tiles": len(info["offsets"]), "seconds": round(time.time() - t0, 1)}


def _independent_counts(sample: bytes) -> tuple[int, int, int, int]:
    """zeros, negatives, min, max via struct.iter_unpack (independent of array/Counter)."""
    zeros = neg = 0
    lo, hi = 32767, -32768
    for (v,) in struct.iter_unpack("<h", sample):
        if v == 0:
            zeros += 1
        elif v < 0:
            neg += 1
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    return zeros, neg, lo, hi


def _verify_one(args: tuple) -> dict:
    row, download_dir, sample_path = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data)
    sample = Path(sample_path).read_bytes()
    w, h = info["width"], info["height"]
    if len(sample) != w * h * 2:
        raise CogError(f"{sample_path}: {len(sample)} bytes, expected {w * h * 2}")
    raster = decode_image(data, info)
    if raster != sample:
        raise CogError(f"{sample_path}: re-derived raster differs from sample")
    # independent cross-check of a fixed pseudo-random set of tiles (always the
    # four corners, i.e. the cropped edge tiles) with the bit-serial reference
    # LZW decoder of the sibling module
    n = info["across"] * info["down"]
    rnd = random.Random(row["tile_id"])
    picks = {0, info["across"] - 1, n - info["across"], n - 1}
    while len(picks) < min(n, XCHECK_TILES_PER_IMAGE):
        picks.add(rnd.randrange(n))
    for idx in sorted(picks):
        ty, tx = divmod(idx, info["across"])
        tile = decode_tile_ref(data, info, idx)
        rows = min(TILE, h - ty * TILE)
        cb = min(TILE, w - tx * TILE) * 2
        for r in range(rows):
            src = ((ty * TILE + r) * w + tx * TILE) * 2
            if sample[src:src + cb] != tile[r * TILE * 2:r * TILE * 2 + cb]:
                raise CogError(f"{sample_path}: reference decoder mismatch in tile {idx} row {r}")
    st = raster_stats(sample)
    zeros, neg, lo, hi = _independent_counts(sample)
    if (zeros, neg, lo, hi) != (st["zero_count"], st["negative_count"], st["min"], st["max"]):
        raise CogError(f"{sample_path}: independent zero/negative/min/max recount mismatch")
    if zeros > MAX_ZERO_FRACTION * (w * h):
        raise CogError(f"{sample_path}: zero fraction {zeros / (w * h):.4f} too high")
    check_semantics(st, row["filename"], row["density"], row["end_days"])
    return {"tile_id": row["tile_id"], "stats": st, "sha256": hashlib.sha256(sample).hexdigest(),
            "xcheck_tiles": len(picks), "seconds": round(time.time() - t0, 1)}


def _paths(args):
    data_root = Path(args.data_dir)
    return (data_root / "downloads" / DATASET_ID, data_root / "samples" / DATASET_ID / SERIES_ID,
            data_root / "index" / DATASET_ID, data_root / "filtered" / DATASET_ID, data_root)


def _workers(n: int) -> int:
    return max(1, min(n, os.cpu_count() or 1, int(os.environ.get("ARCTICDEM_WORKERS", "8"))))


def _index_checks(row: dict) -> dict:
    return {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile_id']}.bin",
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "value_count": SIDE * SIDE,
            "sample_size_bytes": SIDE * SIDE * 2}


def cmd_build(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, filtered_dir, _root = _paths(args)
    print(f"sibling decoder module: {AC_PATH} sha256={hashlib.sha256(AC_PATH.read_bytes()).hexdigest()}")
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    load_plan(download_dir)
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    expected = {f"{r['tile_id']}.bin" for r in rows}
    for p in out_dir.iterdir():
        if p.name not in expected:
            print(f"removing stale output {p.name}")
            p.unlink()
    jobs = [(r, str(download_dir), str(out_dir)) for r in rows]
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_build_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    index_rows = []
    total = 0
    for res in results:
        row, st = res["row"], res["stats"]
        ir = _index_checks(row)
        ir.update({
            "shape": [SIDE, SIDE], "tile_id": row["tile_id"], "source_key": row["key"],
            "source_url": row["url"], "source_etag": row["etag"], "min": st["min"],
            "max": st["max"], "valid_min": st["valid_min"], "nodata_value": NODATA,
            "units": "days since 2000-01-01", "valid_min_date": days_to_date(st["valid_min"]),
            "valid_max_date": days_to_date(st["valid_max"]), "zero_count": st["zero_count"],
            "zero_fraction": round(st["zero_fraction"], 6), "distinct_values": st["distinct"],
            "dominant_valid_fraction": round(st["dominant_valid_fraction"], 6),
            "stac_end_days": row["end_days"],
            "pixels_after_stac_end": sum(c for v, c in st["hist"].items() if v > row["end_days"]),
            "sha256": res["sha256"],
        })
        index_rows.append(ir)
        total += st["value_count"] * 2
        print(f"built {row['tile_id']}: tiles={res['tiles']} zero={st['zero_fraction']:.3f} "
              f"(density {row['density']:.3f}) valid={st['valid_min']}..{st['valid_max']} "
              f"({days_to_date(st['valid_min'])}..{days_to_date(st['valid_max'])}) "
              f"distinct={st['distinct']} top_valid={st['dominant_valid_value']}"
              f"@{st['dominant_valid_fraction']:.3f} t={res['seconds']}s")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {r["row"]["tile_id"]: r["stats"] for r in results}, indent=2, sort_keys=True))
    print(f"samples={len(index_rows)} total_bytes={total} "
          f"manifest sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if len(index_rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError("realized output does not match manifest sample_count/total_size_bytes")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    return 0


def cmd_verify(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, _filtered, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    for key, want in (("numeric_kind", "int"), ("bit_width", 16), ("endianness", "little"),
                      ("role", "primary"), ("representation_class", "native_numeric")):
        if series.get(key) != want:
            raise CogError(f"manifest series {key} = {series.get(key)!r}, expected {want!r}")
    idx_rows = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l]
    if len(idx_rows) != len(rows):
        raise CogError(f"index has {len(idx_rows)} rows, expected {len(rows)}")
    by_tile = {r["tile_id"]: r for r in idx_rows}
    jobs = []
    for row in rows:
        ir = by_tile.get(row["tile_id"])
        if ir is None:
            raise CogError(f"index lacks {row['tile_id']}")
        for k, v in _index_checks(row).items():
            if ir.get(k) != v:
                raise CogError(f"index {row['tile_id']}: {k}={ir.get(k)!r}, expected {v!r}")
        p = data_root / ir["sample_path"]
        if not p.is_file() or p.stat().st_size != ir["sample_size_bytes"]:
            raise CogError(f"{p}: missing or wrong size")
        jobs.append((row, str(download_dir), str(p)))
    extra = {p.name for p in out_dir.iterdir()} - {Path(j[2]).name for j in jobs}
    if extra:
        raise CogError(f"unexpected files in sample dir: {sorted(extra)}")
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_verify_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    total = 0
    for res in results:
        ir, st = by_tile[res["tile_id"]], res["stats"]
        if ir["sha256"] != res["sha256"]:
            raise CogError(f"{res['tile_id']}: index sha256 mismatch")
        if (ir["min"], ir["max"], ir["zero_count"], ir["distinct_values"]) != \
                (st["min"], st["max"], st["zero_count"], st["distinct"]):
            raise CogError(f"{res['tile_id']}: index statistics mismatch")
        total += st["value_count"] * 2
        print(f"verified {res['tile_id']}: zero={st['zero_fraction']:.3f} distinct={st['distinct']} "
              f"valid={st['valid_min']}..{st['valid_max']} xcheck_tiles={res['xcheck_tiles']} "
              f"t={res['seconds']}s")
    if len(results) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError(f"realized {len(results)} samples / {total} bytes != manifest "
                       f"{series['sample_count']} / {series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    print(f"verify ok samples={len(results)} total_bytes={total}")
    return 0


def cmd_check_file(args) -> int:
    path = Path(args.path)
    if args.md5 and file_md5(path) != args.md5:
        raise CogError(f"{path.name}: md5 differs from pinned ETag {args.md5}")
    data = path.read_bytes()
    info = check_layout(data)
    # spot-check the first and last tile: leader/trailer, full decode, and the
    # value band (no negatives, valid values inside DAY_MIN..DAY_MAX)
    for idx in (0, len(info["offsets"]) - 1):
        tile = array.array("h")
        tile.frombytes(lzw_decode(tile_payload(data, info, idx), TILE_BYTES))
        bad = [v for v in tile if v < 0 or (v != NODATA and not DAY_MIN <= v <= DAY_MAX)]
        if bad:
            raise CogError(f"{path.name}: tile {idx} has {len(bad)} out-of-band values, e.g. {bad[0]}")
    print(json.dumps({"width": info["width"], "height": info["height"],
                      "tiles": len(info["offsets"]), "ifds": info["n_ifds"]}))
    return 0


def cmd_select(args) -> int:
    """Apply the pinned selection rule.

    LISTING: TSV key<TAB>size<TAB>etag<TAB>last_modified of every
    arcticdem/mosaics/v4.1/32m/*/*_32m_v4.1_maxdate.tif key.
    DENSDIR: <tile> files holding PGC density.txt content (missing = skip).
    STACDIR: <tile>.json STAC items (end_datetime).
    TILEDIR: the candidate maxdate COGs (decoded for the content checks).
    Rule: byte-sorted keys, indices i % STRIDE == STRIDE_OFFSET, density >=
    MIN_DENSITY, and the decoded tile passes semantic_problems() (no tile was
    excluded by this last step on 2026-12-21).
    """
    rows = []
    for line in Path(args.listing).read_text().splitlines():
        if not line.strip():
            continue
        key, size, etag, lm = line.split("\t")
        if not key.endswith(LAYER_SUFFIX) or not key.startswith("arcticdem/mosaics/v4.1/32m/"):
            raise CogError(f"unexpected key {key}")
        rows.append((key, int(size), etag, lm))
    rows.sort(key=lambda r: r[0].encode())
    print("\t".join(SOURCE_COLUMNS))
    kept = cand = 0
    for i, (key, size, etag, lm) in enumerate(rows):
        if i % STRIDE != STRIDE_OFFSET:
            continue
        cand += 1
        tile_id = key.rsplit("/", 1)[-1][:-len(LAYER_SUFFIX)]
        dpath = Path(args.densdir) / tile_id
        if not dpath.is_file():
            print(f"skip {tile_id}: no density.txt", file=sys.stderr)
            continue
        density = float(dpath.read_text().strip())
        if density < MIN_DENSITY:
            print(f"skip {tile_id}: density {density:.4f} < {MIN_DENSITY}", file=sys.stderr)
            continue
        end_dt = json.loads((Path(args.stacdir) / f"{tile_id}.json").read_text())["properties"]["end_datetime"]
        end_days = date_to_days(end_dt)
        tpath = Path(args.tiledir) / (tile_id + LAYER_SUFFIX)
        data = tpath.read_bytes()
        if len(data) != size or hashlib.md5(data).hexdigest() != etag:
            raise CogError(f"{tpath.name}: size/md5 differs from listing")
        st = raster_stats(decode_image(data, check_layout(data)))
        probs = semantic_problems(st, density, end_days)
        print(f"{tile_id}: zero={st['zero_fraction']:.3f} valid={st['valid_min']}..{st['valid_max']} "
              f"end={end_days} distinct={st['distinct']} top_valid={st['dominant_valid_value']}"
              f"@{st['dominant_valid_fraction']:.3f} {'SKIP ' + '; '.join(probs) if probs else 'ok'}",
              file=sys.stderr)
        if probs:
            continue
        url = f"https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/{key}"
        print("\t".join([tile_id, str(i), key, str(size), etag, lm, f"{density:.6f}",
                         end_dt, str(end_days), url]))
        kept += 1
    print(f"listing={len(rows)} candidates={cand} kept={kept}", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------
# Self-test: synthetic int16 BigTIFF COGs (independent writer)
# --------------------------------------------------------------------------
def synthetic_cog16(width: int, height: int, seed: int, sample_format: int = 2,
                    bits: int = 16, nodata: bytes = b"0\x00") -> tuple[bytes, bytes]:
    rnd = random.Random(seed)
    img = array.array("h", bytes(width * height * 2))
    dates = [rnd.randrange(3000, 8500) for _ in range(9)] + [-7, 300]  # incl. negative / >255
    for y in range(height):
        for x in range(width):
            v = dates[(x // 41 + 3 * (y // 29)) % len(dates)]
            if (x - width // 3) ** 2 + (y - height // 4) ** 2 < (min(width, height) // 5) ** 2:
                v = 0
            img[y * width + x] = v
    across, down = (width + TILE - 1) // TILE, (height + TILE - 1) // TILE
    blobs = []
    for ty in range(down):
        for tx in range(across):
            tile = array.array("h", bytes(TILE_BYTES))
            for r in range(min(TILE, height - ty * TILE)):
                y = ty * TILE + r
                cols = min(TILE, width - tx * TILE)
                tile[r * TILE:r * TILE + cols] = img[y * width + tx * TILE:y * width + tx * TILE + cols]
            blobs.append(lzw_encode(tile.tobytes(), clear_every=rnd.choice([None, 1201])))
    fmt = {3: "H", 4: "I", 16: "Q"}

    def ifd(entries, base, nxt):
        entries = sorted(entries)
        body, extra = b"", bytearray()
        extra_base = base + 8 + 20 * len(entries) + 8
        for tag, typ, vals in entries:
            raw = vals if isinstance(vals, bytes) else struct.pack("<%d%s" % (len(vals), fmt[typ]), *vals)
            cnt = len(raw) if isinstance(vals, bytes) else len(vals)
            if len(raw) <= 8:
                body += struct.pack("<HHQ", tag, typ, cnt) + raw.ljust(8, b"\x00")
            else:
                body += struct.pack("<HHQ", tag, typ, cnt) + struct.pack("<Q", extra_base + len(extra))
                extra += raw + (b"\x00" if len(raw) % 2 else b"")
        return struct.pack("<Q", len(entries)) + body + struct.pack("<Q", nxt) + bytes(extra)

    def header(offsets, counts):
        e0 = [(256, 3, [width]), (257, 3, [height]), (258, 3, [bits]), (259, 3, [5]),
              (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [1]), (322, 3, [TILE]),
              (323, 3, [TILE]), (324, 16, offsets), (325, 4, counts), (339, 3, [sample_format]),
              (42113, 2, nodata)]
        probe = ifd(e0, 16, 0)
        ifd1_at = 16 + len(probe)
        i0 = ifd(e0, 16, ifd1_at)
        e1 = [(254, 4, [1]), (256, 3, [max(1, width // 2)]), (257, 3, [max(1, height // 2)]),
              (258, 3, [bits]), (259, 3, [5]), (322, 3, [TILE]), (323, 3, [TILE]),
              (324, 16, [offsets[0]]), (325, 4, [counts[0]])]
        return b"II+\x00" + struct.pack("<HHQ", 8, 0, 16) + i0 + ifd(e1, ifd1_at, 0)

    n = len(blobs)
    pos = len(header([0] * n, [0] * n))
    offsets, counts, data = [], [], bytearray()
    for b in blobs:
        data += struct.pack("<I", len(b))
        offsets.append(pos + len(data))
        counts.append(len(b))
        data += b + b[-4:]
    hdr = header(offsets, counts)
    if len(hdr) != pos:
        raise CogError("selftest: header size changed")
    return hdr + bytes(data), img.tobytes()


def cmd_selftest(_args) -> int:
    # the imported sibling's own self-test (LZW fast + reference decoders,
    # 8-bit synthetic COGs, rejections) must still pass
    AC.cmd_selftest(None)
    for (w, h, seed) in ((700, 530, 1), (512, 512, 2), (1031, 1100, 3)):
        cog, img = synthetic_cog16(w, h, seed)
        info = check_layout(cog, None)
        out = decode_image(cog, info)
        if bytes(out) != img:
            raise SystemExit(f"selftest FAIL synthetic int16 COG {w}x{h}")
        for idx in (0, info["across"] - 1, len(info["offsets"]) - 1):
            ty, tx = divmod(idx, info["across"])
            tile = decode_tile_ref(cog, info, idx)
            cb = min(TILE, w - tx * TILE) * 2
            for r in range(min(TILE, h - ty * TILE)):
                src = ((ty * TILE + r) * w + tx * TILE) * 2
                if img[src:src + cb] != tile[r * TILE * 2:r * TILE * 2 + cb]:
                    raise SystemExit("selftest FAIL reference tile decode")
        st = raster_stats(out)
        a = array.array("h")
        a.frombytes(img)
        if st["value_count"] != w * h or st["zero_count"] != a.count(0) or st["min"] != -7 \
                or st["negative_count"] != sum(1 for v in a if v < 0) or st["max"] != max(a):
            raise SystemExit("selftest FAIL stats / signed decode")
        if _independent_counts(bytes(out)) != (st["zero_count"], st["negative_count"], st["min"], st["max"]):
            raise SystemExit("selftest FAIL independent counts")
        if not any("negative" in p for p in semantic_problems(st)) or \
                not any("outside" in p for p in semantic_problems(st)):
            raise SystemExit("selftest FAIL negative / out-of-band values not flagged")
        top = max(st["hist"])
        if any("epoch" in p for p in semantic_problems(st, end_days=top)) or \
                not any("epoch" in p for p in semantic_problems(st, end_days=top - 1)) or \
                not any("epoch" in p for p in semantic_problems(st, end_days=top + 1)):
            raise SystemExit("selftest FAIL STAC end_datetime epoch check")
    for kwargs, label in (({"sample_format": 1}, "unsigned"), ({"bits": 8}, "8-bit"),
                          ({"nodata": b"-9999\x00"}, "nodata -9999")):
        cog, _ = synthetic_cog16(600, 520, 8, **kwargs)
        try:
            check_layout(cog, None)
            raise SystemExit(f"selftest FAIL {label} layout accepted")
        except CogError:
            pass
    cog, _ = synthetic_cog16(600, 520, 9)
    try:
        check_layout(cog, SIDE)
        raise SystemExit("selftest FAIL size mismatch accepted")
    except CogError:
        pass
    if days_to_date(7622) != "2020-11-13" or date_to_days("2011-10-06T00:00:00Z") != 4296:
        raise SystemExit("selftest FAIL epoch arithmetic")
    print("selftest ok: sibling selftest, synthetic int16 BigTIFF COGs (edge tiles, signed values, "
          "reference decoder), layout rejections, epoch arithmetic")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("--md5", default="")
    p = sub.add_parser("select")
    for a in ("listing", "densdir", "stacdir", "tiledir"):
        p.add_argument(a)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    try:
        return {"selftest": cmd_selftest, "check-file": cmd_check_file, "select": cmd_select,
                "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except CogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
