#!/usr/bin/env python3
"""Build step for mpc_modis_mod10a2_eight_day_snow_chronology_u8 (local files only).

For every item in the pinned plan (sources.tsv), decode the primary
2400x2400 uint8 Eight_Day_Snow_Cover grid of the downloaded COG. Apply the
pre-registered full-resolution rule (stage 2) to every item:

    zero fraction <= 0.60
    most common value fraction < 0.80
    distinct values >= 32

Each item that passes is written unchanged, row-major (y, x), as one raw
uint8 sample per tile-period. Items that fail are listed with the reason in
ingest_stats.json. There is no ranking and no capping. The sample index and
ingest stats are written last.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mod10a2_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod10a2_eight_day_snow_chronology_u8"
SERIES_ID = "modis_mod10a2_eight_day_snow_chronology_u8"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "Eight_Day_Snow_Cover"
NATURAL_RECORD_KIND = "MOD10A2 granule tile-period"
SAMPLE_FORMAT = "raw homogeneous uint8 MOD10A2 Eight_Day_Snow_Cover chronobyte grid (bit i = snow observed on day i+1), as stored"
SAMPLE_GEOMETRY = "2400x2400_modis_sinusoidal_tile"
EXPECTED_PLAN_ROWS = 148
VALUES = cog.WIDTH * cog.HEIGHT
MAX_ZERO_FRACTION = 0.60
MAX_TOP_FRACTION = 0.80  # exclusive
MIN_DISTINCT = 32
MIN_KEPT = 50
MAX_TOTAL_BYTES = 1_000_000_000


def value_stats(payload: bytes) -> dict[str, object]:
    if len(payload) != VALUES:
        raise SystemExit(f"decoded value count {len(payload)} != {VALUES}")
    counts = [payload.count(v) for v in range(256)]
    present = [v for v in range(256) if counts[v]]
    top = max(range(256), key=lambda v: (counts[v], -v))
    return {
        "zero_count": counts[0],
        "zero_fraction": round(counts[0] / VALUES, 6),
        "top_value": top,
        "top_fraction": round(counts[top] / VALUES, 6),
        "distinct_values": len(present),
        "min": present[0],
        "max": present[-1],
        "sum": sum(v * c for v, c in enumerate(counts)),
        # Cells with snow observed on day d (bit d-1 set); index metadata only.
        "day_snow_counts": [sum(c for v, c in enumerate(counts) if v >> bit & 1) for bit in range(8)],
    }


def stage2_reason(stats: dict[str, object]) -> str:
    """Empty string when the item passes the pre-registered full-resolution rule."""
    if stats["zero_count"] > MAX_ZERO_FRACTION * VALUES:
        return f"zero_fraction {stats['zero_fraction']} > {MAX_ZERO_FRACTION}"
    if float(stats["top_fraction"]) >= MAX_TOP_FRACTION:
        return f"top value {stats['top_value']} fraction {stats['top_fraction']} >= {MAX_TOP_FRACTION}"
    if int(stats["distinct_values"]) < MIN_DISTINCT:
        return f"distinct_values {stats['distinct_values']} < {MIN_DISTINCT}"
    return ""


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    download_dir = Path(os.environ["DOWNLOAD_DIR"])
    filter_dir = Path(os.environ["FILTER_DIR"])
    index_dir = Path(os.environ["INDEX_DIR"])
    samples_dir = Path(os.environ["SAMPLES_DIR"])
    raster_dir = download_dir / "rasters"
    out_dir = samples_dir / SERIES_ID

    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    if len(plan) != EXPECTED_PLAN_ROWS:
        raise SystemExit(f"plan rows={len(plan)} expected={EXPECTED_PLAN_ROWS}")
    receipts_path = download_dir / "download_receipts.tsv"
    if not receipts_path.is_file():
        raise SystemExit(f"missing download receipts; run download.sh first: {receipts_path}")
    with receipts_path.open(encoding="utf-8", newline="") as fh:
        receipts = {row["item_id"]: row for row in csv.DictReader(fh, delimiter="\t")}

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict[str, object]] = []
    dropped: list[dict[str, object]] = []
    seen_hashes: set[str] = set()
    for row in plan:
        item_id = row["item_id"]
        source = raster_dir / f"{item_id}_{cog.LAYER}.tif"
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
            payload = cog.decode_primary(data, item_id, row["tile"], row["period_start"], row["period_end"])
        except cog.CogError as exc:
            raise SystemExit(f"decode failed item={item_id}: {exc}")
        stats = value_stats(payload)
        reason = stage2_reason(stats)
        if reason:
            dropped.append({"item_id": item_id, "tile": row["tile"], "period_start": row["period_start"],
                            "ov_zero_fraction": float(row["ov_zero_fraction"]), "reason": reason,
                            "zero_fraction": stats["zero_fraction"], "top_fraction": stats["top_fraction"],
                            "distinct_values": stats["distinct_values"]})
            print(f"dropped item={item_id} reason={reason}")
            continue
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id}")
        seen_hashes.add(sample_sha256)

        year_doy = item_id.split(".")[1]  # e.g. A2024033
        output = out_dir / f"{row['tile']}_{year_doy}_2400x2400.u8.bin"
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
            "declared_fill_value": cog.FILL,
            "item_id": item_id,
            "modis_tile": row["tile"],
            "tile_center_lat": float(row["center_lat"]),
            "tile_center_lon": float(row["center_lon"]),
            "period_start": row["period_start"],
            "period_end": row["period_end"],
            "start_day_of_year": int(row["doy"]),
            "production_datetime": row["production_datetime"],
            "ov_zero_fraction": float(row["ov_zero_fraction"]),
            "hdr_snow_cover_percent": int(row["hdr_snow_cover_percent"]),
            "hdr_cloud_percent": int(row["hdr_cloud_percent"]),
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": len(data),
            "source_md5": row["content_md5_hex"],
            "source_sha256": source_sha256,
            "sample_sha256": sample_sha256,
            **stats,
        })
        print(f"built item={item_id} tile={row['tile']} period={row['period_start']} values={VALUES} "
              f"zero={stats['zero_fraction']:.4f} top={stats['top_value']}:{stats['top_fraction']:.4f} "
              f"distinct={stats['distinct_values']}")

    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    if len(index_rows) < MIN_KEPT:
        raise SystemExit(f"only {len(index_rows)} items passed the stage-2 rule (< {MIN_KEPT})")
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed {MAX_TOTAL_BYTES}")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "plan_items": len(plan),
        "samples": len(index_rows),
        "dropped": len(dropped),
        "tiles": sorted({str(r["modis_tile"]) for r in index_rows}),
        "periods": sorted({str(r["period_start"]) for r in index_rows}),
        "samples_per_period": {p: sum(1 for r in index_rows if r["period_start"] == p)
                               for p in sorted({str(r["period_start"]) for r in index_rows})},
        "primary_values": VALUES * len(index_rows),
        "primary_sample_bytes": total_bytes,
        "zero_fraction_range": [min(float(r["zero_fraction"]) for r in index_rows),
                                max(float(r["zero_fraction"]) for r in index_rows)],
        "top_fraction_max": max(float(r["top_fraction"]) for r in index_rows),
        "distinct_values_range": [min(int(r["distinct_values"]) for r in index_rows),
                                  max(int(r["distinct_values"]) for r in index_rows)],
        "dropped_detail": dropped,
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_tile", "period_start", "zero_fraction", "top_value",
                               "top_fraction", "distinct_values", "ov_zero_fraction",
                               "hdr_snow_cover_percent", "hdr_cloud_percent", "sample_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                                  encoding="utf-8")
    print(f"built dataset={DATASET_ID} plan={len(plan)} samples={len(index_rows)} dropped={len(dropped)} "
          f"tiles={len(summary['tiles'])} bytes={total_bytes}")


if __name__ == "__main__":
    main()
