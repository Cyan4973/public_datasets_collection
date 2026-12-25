#!/usr/bin/env python3
"""Build step for mpc_modis_mod11a1_day_view_zenith_angle_u8 (local files only).

Decodes the primary 1200x1200 uint8 grid (IFD0 only; overviews ignored) of
each pinned Terra MOD11A1.061 Day_view_angl COG and writes it unchanged as
raw uint8 in row-major (y, x) order, one sample per (tile, day), into a
single series. Fill 255 stays in place. Writes the sample index and ingest
stats.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mod11a1_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod11a1_day_view_zenith_angle_u8"
SERIES_ID = "modis_mod11a1_terra_day_view_zenith_angle_u8"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "Day_view_angl"
NATURAL_RECORD_KIND = "complete_mod11a1_daily_day_view_angle_tile"
SAMPLE_FORMAT = "raw homogeneous uint8 view zenith angle grid (angle_deg = DN - 65; DN 0..130 valid; 255 = fill)"
SAMPLE_GEOMETRY = "1200x1200_modis_sinusoidal_tile"
VALUES = cog.WIDTH * cog.HEIGHT
MAX_FILL_FRACTION = 0.50
MIN_VALID_DISTINCT = 20


def angle_stats(payload: bytes) -> dict[str, object]:
    if len(payload) != VALUES:
        raise SystemExit(f"decoded value count {len(payload)} != {VALUES}")
    hist = [0] * 256
    for value, count in Counter(payload).items():
        hist[value] = count
    fill = hist[cog.NODATA]
    valid_count = VALUES - fill
    if valid_count == 0:
        raise SystemExit("sample has no valid view-angle values")
    if any(hist[v] for v in range(256) if v != cog.NODATA and not (cog.VALID_MIN <= v <= cog.VALID_MAX)):
        raise SystemExit("value outside 0..130 and not fill 255")
    valid_values = [v for v in range(cog.VALID_MIN, cog.VALID_MAX + 1) if hist[v]]
    present = [v for v in range(256) if hist[v]]
    mode = max(valid_values, key=lambda v: (hist[v], -v))
    return {
        "valid_count": valid_count,
        "valid_fraction": valid_count / VALUES,
        "fill_count": fill,
        "fill_fraction": fill / VALUES,
        "valid_min": valid_values[0],
        "valid_max": valid_values[-1],
        "valid_sum": sum(v * hist[v] for v in valid_values),
        "valid_distinct": len(valid_values),
        "valid_mode": mode,
        "max_value_fraction": max(hist) / VALUES,
        "min": present[0],
        "max": present[-1],
        "sum": sum(v * hist[v] for v in present),
    }


def main() -> None:
    repo_root = Path(os.environ["REPO_ROOT"])
    data_root = Path(os.environ["DATA_ROOT"])
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    download_dir = Path(os.environ["DOWNLOAD_DIR"])
    filter_dir = Path(os.environ["FILTER_DIR"])
    index_dir = Path(os.environ["INDEX_DIR"])
    samples_dir = Path(os.environ["SAMPLES_DIR"])
    raster_dir = download_dir / "rasters"
    del repo_root

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if [s["id"] for s in primaries] != [SERIES_ID]:
        raise SystemExit(f"manifest primary series {[s['id'] for s in primaries]} != [{SERIES_ID}]")
    expected_count = int(primaries[0]["sample_count"])

    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    if len(plan) != expected_count:
        raise SystemExit(f"plan rows {len(plan)} != manifest sample_count {expected_count}")
    receipts_path = download_dir / "download_receipts.tsv"
    if not receipts_path.is_file():
        raise SystemExit(f"missing download receipts; run download.sh first: {receipts_path}")
    with receipts_path.open(encoding="utf-8", newline="") as fh:
        receipts = {row["item_id"]: row for row in csv.DictReader(fh, delimiter="\t")}

    out_dir = samples_dir / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict[str, object]] = []
    seen_hashes: set[str] = set()
    for row in plan:
        item_id = row["item_id"]
        source = raster_dir / f"{item_id}_{cog.ASSET}.tif"
        if not source.is_file():
            raise SystemExit(f"missing source raster: {source}")
        data = source.read_bytes()
        if len(data) != int(row["size_bytes"]):
            raise SystemExit(f"source size mismatch item={item_id} bytes={len(data)} expected={row['size_bytes']}")
        if hashlib.md5(data).hexdigest() != row["content_md5_hex"]:
            raise SystemExit(f"source MD5 mismatch item={item_id}")
        source_sha256 = hashlib.sha256(data).hexdigest()
        receipt = receipts.get(item_id)
        if receipt is None or receipt["sha256"] != source_sha256:
            raise SystemExit(f"download receipt missing or SHA-256 mismatch item={item_id}")
        try:
            payload = cog.decode_primary(data, item_id, row["tile"], row["date"])
        except cog.CogError as exc:
            raise SystemExit(f"decode failed item={item_id}: {exc}")
        meta = cog.granule_metadata(data)
        provenance = {
            "qa_percent_cloud_cover": int(meta.get("QAPERCENTCLOUDCOVER.1", "-1")),
            "qa_percent_not_produced_cloud": int(meta.get("QAPERCENTNOTPRODUCEDCLOUD", "-1")),
            "qa_percent_good_quality": int(meta.get("QAPERCENTGOODQUALITY", "-1")),
            "local_input_granule_id": meta.get("LOCALINPUTGRANULEID", ""),
            "production_datetime": meta.get("PRODUCTIONDATETIME", ""),
            "pge_version": meta.get("PGEVERSION", ""),
        }
        stats = angle_stats(payload)
        if stats["fill_fraction"] > MAX_FILL_FRACTION:
            raise SystemExit(f"clear-fraction rule violated: fill {stats['fill_fraction']:.4f} > {MAX_FILL_FRACTION} item={item_id}")
        if abs(stats["fill_fraction"] - float(row["probe_fill_fraction"])) > 0.0001:
            raise SystemExit(f"fill fraction {stats['fill_fraction']:.4f} disagrees with probe screen {row['probe_fill_fraction']} item={item_id}")
        if stats["valid_distinct"] < MIN_VALID_DISTINCT or stats["valid_min"] == stats["valid_max"]:
            raise SystemExit(f"degenerate view-angle grid item={item_id} distinct={stats['valid_distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id}")
        seen_hashes.add(sample_sha256)

        name = f"{row['tile']}_A2023{row['day_of_year']}_{row['area']}_day_view_angl_1200x1200.u8.bin"
        output = out_dir / name
        output.write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": output.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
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
            "scale_factor": 1,
            "add_offset": -65,
            "units": "deg",
            "fill_value": cog.NODATA,
            "valid_range": [cog.VALID_MIN, cog.VALID_MAX],
            "item_id": item_id,
            "platform": "terra",
            "modis_tile": row["tile"],
            "region": row["region"],
            "area": row["area"],
            "date": row["date"],
            "day_of_year": int(row["day_of_year"]),
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": len(data),
            "source_md5": row["content_md5_hex"],
            "source_sha256": source_sha256,
            "sample_sha256": sample_sha256,
            **provenance,
            **stats,
        })
        print(
            f"built item={item_id} tile={row['tile']} date={row['date']} fill={stats['fill_fraction']:.4f} "
            f"range=[{stats['valid_min']},{stats['valid_max']}] mode={stats['valid_mode']} distinct={stats['valid_distinct']}"
        )

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "tiles": sorted({str(r["modis_tile"]) for r in index_rows}),
        "regions": dict(Counter(str(r["region"]) for r in index_rows)),
        "dates": dict(Counter(str(r["date"]) for r in index_rows)),
        "primary_values": VALUES * len(index_rows),
        "primary_sample_bytes": total_bytes,
        "fill_count": sum(int(r["fill_count"]) for r in index_rows),
        "fill_fraction_overall": sum(int(r["fill_count"]) for r in index_rows) / (VALUES * len(index_rows)),
        "max_fill_fraction": max(float(r["fill_fraction"]) for r in index_rows),
        "valid_min": min(int(r["valid_min"]) for r in index_rows),
        "valid_max": max(int(r["valid_max"]) for r in index_rows),
        "min_valid_distinct": min(int(r["valid_distinct"]) for r in index_rows),
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_tile", "date", "fill_fraction", "valid_min", "valid_max",
                               "valid_mode", "valid_distinct", "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"fill_overall={summary['fill_fraction_overall']:.4f} max_fill={summary['max_fill_fraction']:.4f}")


if __name__ == "__main__":
    main()
