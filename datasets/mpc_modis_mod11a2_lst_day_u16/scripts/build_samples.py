#!/usr/bin/env python3
"""Build step for mpc_modis_mod11a2_lst_day_u16 (local files only).

Decodes the primary 1200x1200 uint16 grid of each pinned MOD11A2.061
LST_Day_1km COG and writes it unchanged as raw little-endian uint16, in
row-major order, one sample per tile-composite. The fill value 0 stays in
place. Also writes the sample index and the ingest stats.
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
import lst_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod11a2_lst_day_u16"
SERIES_ID = "modis_mod11a2_lst_day_u16"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "LST_Day_1km"
NATURAL_RECORD_KIND = "complete_mod11a2_8day_lst_day_tile"
SAMPLE_FORMAT = "raw homogeneous uint16 8-day daytime LST grid (K = DN x 0.02, 0 = no retrieval)"
SAMPLE_GEOMETRY = "1200x1200_modis_sinusoidal_tile"
EXPECTED_SAMPLES = 139
VALUES = cog.WIDTH * cog.HEIGHT
MAX_FILL_FRACTION = 0.50
MIN_VALID_DISTINCT = 500


def lst_stats(payload: bytes) -> dict[str, object]:
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != VALUES:
        raise SystemExit(f"decoded value count {len(values)} != {VALUES}")
    hist = Counter(values)
    fill = hist.pop(cog.FILL, 0)
    if not hist:
        raise SystemExit("sample has no valid LST values")
    vmin, vmax = min(hist), max(hist)
    if vmin < cog.VALID_MIN or vmax > cog.VALID_MAX:
        bad = sorted(x for x in hist if x < cog.VALID_MIN or x > cog.VALID_MAX)
        raise SystemExit(f"values outside documented domain: {bad[:10]}")
    top_value, top_count = Counter(values).most_common(1)[0]
    return {
        "fill_count": fill,
        "fill_fraction": fill / VALUES,
        "valid_count": VALUES - fill,
        "valid_min": vmin,
        "valid_max": vmax,
        "valid_sum": sum(v * n for v, n in hist.items()),
        "valid_distinct": len(hist),
        "valid_min_kelvin": round(vmin * cog.SCALE, 2),
        "valid_max_kelvin": round(vmax * cog.SCALE, 2),
        "mode_value": top_value,
        "mode_fraction": top_count / VALUES,
        "min": min(values),
        "max": max(values),
    }


def main() -> None:
    repo_root = Path(os.environ["REPO_ROOT"])
    data_root = repo_root / os.environ["DATA_DIR"]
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
        receipts = {row["item_id"]: row for row in csv.DictReader(fh, delimiter="\t")}
    keys = {(row["tile"], row["doy"]) for row in plan}
    if len(plan) != EXPECTED_SAMPLES or len(keys) != EXPECTED_SAMPLES:
        raise SystemExit(f"plan rows={len(plan)} expected {EXPECTED_SAMPLES} distinct tile-composites")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict[str, object]] = []
    seen_hashes: set[str] = set()
    for row in plan:
        item_id = row["item_id"]
        source = raster_dir / cog.source_name(item_id)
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
            payload = cog.decode_primary(data, item_id, row["tile"], row["start_date"], row["end_date"])
        except cog.CogError as exc:
            raise SystemExit(f"decode failed item={item_id}: {exc}")
        if len(payload) != VALUES * 2:
            raise SystemExit(f"decoded bytes={len(payload)} item={item_id}")
        stats = lst_stats(payload)
        if stats["fill_fraction"] > MAX_FILL_FRACTION:
            raise SystemExit(f"fill fraction {stats['fill_fraction']:.4f} > {MAX_FILL_FRACTION} item={item_id}")
        if stats["valid_distinct"] < MIN_VALID_DISTINCT:
            raise SystemExit(f"degenerate LST grid item={item_id} distinct={stats['valid_distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id}")
        seen_hashes.add(sample_sha256)

        output = out_dir / f"{row['tile']}_A2023{row['doy']}_1200x1200.u16le.bin"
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
            "scale_factor": cog.SCALE,
            "units": "K",
            "fill_value": cog.FILL,
            "valid_range": [cog.VALID_MIN, cog.VALID_MAX],
            "item_id": item_id,
            "modis_tile": row["tile"],
            "composite_doy": int(row["doy"]),
            "composite_start_date": row["start_date"],
            "composite_end_date": row["end_date"],
            "plan_est_fill": float(row["est_fill"]),
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": len(data),
            "source_md5": row["content_md5_hex"],
            "source_sha256": source_sha256,
            "sample_sha256": sample_sha256,
            **stats,
        })
        print(
            f"built item={item_id} tile={row['tile']} doy={row['doy']} values={VALUES} "
            f"fill={stats['fill_fraction']:.4f} (est {float(row['est_fill']):.4f}) "
            f"valid=[{stats['valid_min']},{stats['valid_max']}] distinct={stats['valid_distinct']}"
        )

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    fill_total = sum(int(r["fill_count"]) for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "tiles": sorted({str(r["modis_tile"]) for r in index_rows}),
        "composite_doys": sorted({int(r["composite_doy"]) for r in index_rows}),
        "primary_values": VALUES * len(index_rows),
        "primary_sample_bytes": total_bytes,
        "fill_fraction_total": fill_total / (VALUES * len(index_rows)),
        "max_fill_fraction": max(float(r["fill_fraction"]) for r in index_rows),
        "max_mode_fraction": max(float(r["mode_fraction"]) for r in index_rows),
        "valid_min": min(int(r["valid_min"]) for r in index_rows),
        "valid_max": max(int(r["valid_max"]) for r in index_rows),
        "min_valid_distinct": min(int(r["valid_distinct"]) for r in index_rows),
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_tile", "composite_doy", "fill_fraction", "plan_est_fill",
                               "valid_min", "valid_max", "valid_distinct", "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"fill_total={summary['fill_fraction_total']:.4f} max_fill={summary['max_fill_fraction']:.4f} "
          f"valid=[{summary['valid_min']},{summary['valid_max']}] min_distinct={summary['min_valid_distinct']}")


if __name__ == "__main__":
    main()
