#!/usr/bin/env python3
"""Build step for mpc_modis_mod09a1_sur_refl_state_500m_u16 (local files only).

Decodes the primary 2400x2400 uint16 grid of each pinned MOD09A1.061
sur_refl_state_500m COG. Each grid is written unchanged as raw little-endian
uint16, row-major, one sample per tile-composite. The packed 16-bit state word
is kept whole (no bit unpacking), and the fill value 65535 stays in place.
Also writes the sample index and the ingest stats.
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
import state_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod09a1_sur_refl_state_500m_u16"
SERIES_ID = "modis_mod09a1_sur_refl_state_500m_u16"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "sur_refl_state_500m"
NATURAL_RECORD_KIND = "complete_mod09a1_8day_sur_refl_state_500m_tile"
SAMPLE_FORMAT = "raw homogeneous uint16 packed MOD09A1 500 m surface-reflectance state QA word (65535 = fill)"
SAMPLE_GEOMETRY = "2400x2400_modis_sinusoidal_tile"
EXPECTED_SAMPLES = 48
YEAR = 2023
VALUES = cog.WIDTH * cog.HEIGHT
# Policy shared with verify_samples.py.
MAX_FILL_FRACTION = 0.10
MAX_OUT_OF_RANGE_FRACTION = 0.001
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_DISTINCT = 50


def state_stats(payload: bytes) -> dict[str, object]:
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != VALUES:
        raise SystemExit(f"decoded value count {len(values)} != {VALUES}")
    hist = Counter(values)
    top_value, top_count = hist.most_common(1)[0]
    fill = hist.pop(cog.FILL, 0)
    if not hist:
        raise SystemExit("sample has no non-fill state words")
    out_of_range = sum(n for v, n in hist.items() if v > cog.VALID_MAX)
    land = sum(n for v, n in hist.items() if (v >> 3) & 7 == 1)
    cloudy = sum(n for v, n in hist.items() if v & 3 in (1, 2))
    return {
        "fill_count": fill,
        "fill_fraction": fill / VALUES,
        "out_of_valid_range_count": out_of_range,
        "valid_min": min(hist),
        "valid_max": max(hist),
        "distinct": len(hist) + (1 if fill else 0),
        "nonfill_distinct": len(hist),
        "high_byte_fraction": sum(n for v, n in hist.items() if v > 255) / VALUES,
        "land_flag_fraction": land / VALUES,
        "cloud_state_cloudy_or_mixed_fraction": cloudy / VALUES,
        "mode_value": top_value,
        "mode_fraction": top_count / VALUES,
        "min": min(values),
        "max": max(values),
        "sum": sum(values),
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
        stats = state_stats(payload)
        if stats["fill_fraction"] > MAX_FILL_FRACTION:
            raise SystemExit(f"fill fraction {stats['fill_fraction']:.4f} > {MAX_FILL_FRACTION} item={item_id}")
        if stats["out_of_valid_range_count"] > MAX_OUT_OF_RANGE_FRACTION * VALUES:
            raise SystemExit(f"{stats['out_of_valid_range_count']} non-fill words above valid_range max "
                             f"{cog.VALID_MAX} item={item_id}")
        if stats["mode_fraction"] >= MAX_SINGLE_VALUE_FRACTION:
            raise SystemExit(f"value {stats['mode_value']} covers {stats['mode_fraction']:.4f} item={item_id}")
        if stats["nonfill_distinct"] < MIN_DISTINCT:
            raise SystemExit(f"degenerate state grid item={item_id} distinct={stats['nonfill_distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id}")
        seen_hashes.add(sample_sha256)

        output = out_dir / f"{row['tile']}_A{YEAR}{row['doy']}_2400x2400.u16le.bin"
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
            "units": "bit field",
            "fill_value": cog.FILL,
            "valid_range": [cog.VALID_MIN, cog.VALID_MAX],
            "item_id": item_id,
            "modis_tile": row["tile"],
            "composite_doy": int(row["doy"]),
            "composite_start_date": row["start_date"],
            "composite_end_date": row["end_date"],
            "plan_pct_land": int(row["pct_land"]),
            "plan_pct_cloudy": int(row["pct_cloudy"]),
            "plan_pt_mode_frac": float(row["pt_mode_frac"]),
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
            f"fill={stats['fill_fraction']:.4f} mode={stats['mode_value']}@{stats['mode_fraction']:.4f} "
            f"(plan est {float(row['pt_mode_frac']):.4f}) distinct={stats['distinct']} "
            f"high_byte={stats['high_byte_fraction']:.4f} oor={stats['out_of_valid_range_count']}"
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
        "min_mode_fraction": min(float(r["mode_fraction"]) for r in index_rows),
        "out_of_valid_range_total": sum(int(r["out_of_valid_range_count"]) for r in index_rows),
        "min_distinct": min(int(r["distinct"]) for r in index_rows),
        "max_distinct": max(int(r["distinct"]) for r in index_rows),
        "mean_high_byte_fraction": sum(float(r["high_byte_fraction"]) for r in index_rows) / len(index_rows),
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_tile", "composite_doy", "fill_fraction", "mode_value",
                               "mode_fraction", "plan_pt_mode_frac", "distinct", "high_byte_fraction",
                               "cloud_state_cloudy_or_mixed_fraction", "land_flag_fraction",
                               "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"fill_total={summary['fill_fraction_total']:.6f} max_mode={summary['max_mode_fraction']:.4f} "
          f"distinct=[{summary['min_distinct']},{summary['max_distinct']}] "
          f"oor_total={summary['out_of_valid_range_total']}")


if __name__ == "__main__":
    main()
