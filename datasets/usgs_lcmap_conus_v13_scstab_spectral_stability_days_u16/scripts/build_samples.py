#!/usr/bin/env python3
"""Build step for usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16 (local files only).

Decodes each pinned LCMAP CONUS v1.3 SCSTAB (product year 2021) COG's primary
5000x5000 uint16 grid and writes it unchanged as raw little-endian uint16 in
row-major order, one sample per ARD tile. Writes the sample index and ingest
stats.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lcmap_cog as cog  # noqa: E402

DATASET_ID = "usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16"
SERIES_ID = "lcmap_conus_v13_scstab_2021_days_u16"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "scstab"
NATURAL_RECORD_KIND = "complete_lcmap_ard_tile_scstab_2021_raster"
SAMPLE_FORMAT = "raw homogeneous little-endian uint16 per-pixel spectral stability period in days (as of 2021-07-01)"
SAMPLE_GEOMETRY = "5000x5000_conus_ard_albers_30m_tile"
EXPECTED_SAMPLES = 18
VALUES = cog.WIDTH * cog.HEIGHT
# 1982-01-01 (start of the CCDC input record) -> 2021-07-01 = 14,426 days;
# no stability period can be longer.
MAX_VALID = 14426
MAX_ZERO_SHARE = 0.01
MAX_MODE_SHARE = 0.80
MIN_DISTINCT = 500
SHORT_DAYS = 3650


def grid_stats(payload: bytes) -> dict[str, object]:
    if len(payload) != VALUES * 2:
        raise SystemExit(f"decoded byte count {len(payload)} != {VALUES * 2}")
    vals = array("H")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    hist = Counter(vals)
    present = sorted(hist)
    if present[-1] > MAX_VALID:
        raise SystemExit(f"value {present[-1]} exceeds the physical maximum {MAX_VALID} days")
    mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    total = sum(v * c for v, c in hist.items())
    zero = hist.get(0, 0)
    return {
        "min": present[0],
        "max": present[-1],
        "sum": total,
        "mean": total / VALUES,
        "distinct": len(present),
        "zero_count": zero,
        "zero_share": zero / VALUES,
        "mode_value": mode_value,
        "mode_count": mode_count,
        "mode_share": mode_count / VALUES,
        "short_count": sum(c for v, c in hist.items() if 0 < v < SHORT_DAYS),
        "nonzero_min": min((v for v in present if v), default=0),
    }


def main() -> None:
    repo_root = Path(os.environ["REPO_ROOT"])
    data_dir = Path(os.environ["DATA_DIR"])
    data_root = data_dir if data_dir.is_absolute() else repo_root / data_dir
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    download_dir = Path(os.environ["DOWNLOAD_DIR"])
    filter_dir = Path(os.environ["FILTER_DIR"])
    index_dir = Path(os.environ["INDEX_DIR"])
    samples_dir = Path(os.environ["SAMPLES_DIR"])
    raster_dir = download_dir / "rasters"
    out_dir = samples_dir / SERIES_ID

    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    receipts_path = download_dir / "download_receipts.tsv"
    if not receipts_path.is_file():
        raise SystemExit(f"missing download receipts; run download.sh first: {receipts_path}")
    with receipts_path.open(encoding="utf-8", newline="") as fh:
        receipts = {row["tile"]: row for row in csv.DictReader(fh, delimiter="\t")}
    if len(plan) != EXPECTED_SAMPLES or len({r["tile"] for r in plan}) != EXPECTED_SAMPLES:
        raise SystemExit(f"plan rows={len(plan)} expected={EXPECTED_SAMPLES} unique tiles")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict[str, object]] = []
    seen_hashes: set[str] = set()
    for row in plan:
        tile = row["tile"]
        source = raster_dir / os.path.basename(row["url"])
        if not source.is_file():
            raise SystemExit(f"missing source raster: {source}")
        data = source.read_bytes()
        if len(data) != int(row["size_bytes"]):
            raise SystemExit(f"source size mismatch tile={tile} bytes={len(data)} expected={row['size_bytes']}")
        if hashlib.md5(data).hexdigest() != row["content_md5_hex"]:
            raise SystemExit(f"source MD5 mismatch tile={tile}")
        source_sha256 = hashlib.sha256(data).hexdigest()
        receipt = receipts.get(tile)
        if receipt is None or receipt["sha256"] != source_sha256:
            raise SystemExit(f"download receipt missing or SHA-256 mismatch tile={tile}")
        try:
            primary = cog.check_file(data)
            origin = cog.tie_point_origin(primary)
            payload = bytes(cog.decode_primary(data))
        except cog.CogError as exc:
            raise SystemExit(f"decode failed tile={tile}: {exc}")
        if origin != cog.expected_origin(tile):
            raise SystemExit(f"GeoTIFF origin {origin} does not match ARD tile {tile}")
        del data
        stats = grid_stats(payload)
        if stats["zero_share"] > MAX_ZERO_SHARE:
            raise SystemExit(f"zero share {stats['zero_share']:.5f} > {MAX_ZERO_SHARE} tile={tile}")
        if stats["mode_share"] > MAX_MODE_SHARE:
            raise SystemExit(f"mode share {stats['mode_share']:.4f} (value {stats['mode_value']}) > {MAX_MODE_SHARE} tile={tile}")
        if stats["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"degenerate grid tile={tile} distinct={stats['distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid tile={tile}")
        seen_hashes.add(sample_sha256)

        output = out_dir / f"lcmap_cu_{tile}_2021_scstab_5000x5000.u16le.bin"
        output.write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": output.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": VALUES,
            "sample_format": SAMPLE_FORMAT,
            "sample_geometry": SAMPLE_GEOMETRY,
            "sample_rank": 2,
            "sample_shape": [cog.HEIGHT, cog.WIDTH],
            "sample_axes": ["y", "x"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_format": SOURCE_FORMAT,
            "source_field": SOURCE_FIELD,
            "units": "days",
            "product_year": 2021,
            "reference_date": "2021-07-01",
            "tile": tile,
            "item_id": row["item_id"],
            "region": row["region"],
            "center_lonlat": [float(row["lon_c"]), float(row["lat_c"])],
            "origin_xy_m": list(origin),
            "pixel_size_m": 30,
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": int(row["size_bytes"]),
            "source_md5": row["content_md5_hex"],
            "source_sha256": source_sha256,
            "sample_sha256": sample_sha256,
            **stats,
        })
        print(
            f"built tile={tile} region={row['region']} values={VALUES} range=[{stats['min']},{stats['max']}] "
            f"distinct={stats['distinct']} zero={stats['zero_share']:.5f} mode={stats['mode_value']}:{stats['mode_share']:.4f} "
            f"short<{SHORT_DAYS}d={stats['short_count'] / VALUES:.4f} mean={stats['mean']:.1f}", flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    total_values = VALUES * len(index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "regions": dict(Counter(str(r["region"]) for r in index_rows)),
        "primary_values": total_values,
        "primary_sample_bytes": total_bytes,
        "zero_share_overall": sum(int(r["zero_count"]) for r in index_rows) / total_values,
        "short_share_overall": sum(int(r["short_count"]) for r in index_rows) / total_values,
        "max_zero_share": max(float(r["zero_share"]) for r in index_rows),
        "max_mode_share": max(float(r["mode_share"]) for r in index_rows),
        "min_distinct": min(int(r["distinct"]) for r in index_rows),
        "max_value": max(int(r["max"]) for r in index_rows),
        "samples_detail": [
            {k: r[k] for k in ("tile", "region", "min", "max", "distinct", "zero_share", "mode_value", "mode_share",
                               "short_count", "mean", "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"zero_share_overall={summary['zero_share_overall']:.6f} max_mode_share={summary['max_mode_share']:.4f} "
          f"min_distinct={summary['min_distinct']} max_value={summary['max_value']}")


if __name__ == "__main__":
    main()
