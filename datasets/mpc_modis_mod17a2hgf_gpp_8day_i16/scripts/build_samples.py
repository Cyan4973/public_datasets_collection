#!/usr/bin/env python3
"""Build step for mpc_modis_mod17a2hgf_gpp_8day_i16 (local files only).

Decodes each pinned MOD17A2HGF.061 Gpp_500m COG's primary 2400x2400 int16
grid and writes it unchanged (non-terrestrial codes 32761..32767 kept in
place) as raw little-endian int16 in row-major order, one sample per tile
and 8-day composite. Writes the sample index and ingest stats.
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
import gpp_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod17a2hgf_gpp_8day_i16"
SERIES_ID = "modis_mod17a2hgf_8day_gpp_i16"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "Gpp_500m"
NATURAL_RECORD_KIND = "complete_mod17a2hgf_8_day_gpp_tile"
SAMPLE_FORMAT = "raw homogeneous int16 8-day GPP grid (scale 0.0001 kg C/m^2, codes 32761-32767 in place)"
SAMPLE_GEOMETRY = "2400x2400_modis_sinusoidal_tile"
EXPECTED_SAMPLES = 62
VALUES = cog.WIDTH * cog.HEIGHT
MAX_WATER_FILL_FRACTION = 0.40   # 32766 water + 32767 fill
MAX_CODE_FRACTION = 0.50         # all codes 32761..32767
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_VALID_DISTINCT = 300


def gpp_stats(payload: bytes) -> dict[str, object]:
    values = array("h")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != VALUES:
        raise SystemExit(f"decoded value count {len(values)} != {VALUES}")
    hist = Counter(values)
    top_value, top_count = hist.most_common(1)[0]
    codes = {c: hist.pop(c, 0) for c in sorted(cog.CODES)}
    if not hist:
        raise SystemExit("sample has no valid GPP values")
    vmin, vmax = min(hist), max(hist)
    if vmin < cog.VALID_MIN or vmax > cog.VALID_MAX:
        bad = sorted(x for x in hist if x < cog.VALID_MIN or x > cog.VALID_MAX)
        raise SystemExit(f"values outside documented domain: {bad[:10]}")
    code_count = sum(codes.values())
    water_fill = codes[32766] + codes[32767]
    return {
        "code_counts": {str(c): n for c, n in codes.items()},
        "code_count": code_count,
        "code_fraction": code_count / VALUES,
        "water_fill_fraction": water_fill / VALUES,
        "top_value": top_value,
        "top_value_fraction": top_count / VALUES,
        "zero_count": hist.get(0, 0),
        "valid_count": VALUES - code_count,
        "valid_min": vmin,
        "valid_max": vmax,
        "valid_sum": sum(v * n for v, n in hist.items()),
        "valid_distinct": len(hist),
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
    if len(plan) != EXPECTED_SAMPLES or len({row["tile"] for row in plan}) != EXPECTED_SAMPLES:
        raise SystemExit(f"plan rows={len(plan)} expected {EXPECTED_SAMPLES} distinct tiles")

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
        stats = gpp_stats(payload)
        if stats["water_fill_fraction"] > MAX_WATER_FILL_FRACTION:
            raise SystemExit(f"water/fill fraction {stats['water_fill_fraction']:.4f} > {MAX_WATER_FILL_FRACTION} item={item_id}")
        if stats["code_fraction"] > MAX_CODE_FRACTION:
            raise SystemExit(f"code fraction {stats['code_fraction']:.4f} > {MAX_CODE_FRACTION} item={item_id}")
        if stats["top_value_fraction"] >= MAX_SINGLE_VALUE_FRACTION:
            raise SystemExit(f"value {stats['top_value']} covers {stats['top_value_fraction']:.4f} item={item_id}")
        if stats["valid_distinct"] < MIN_VALID_DISTINCT:
            raise SystemExit(f"degenerate GPP grid item={item_id} distinct={stats['valid_distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id}")
        seen_hashes.add(sample_sha256)

        output = out_dir / f"{row['tile']}_A2023{row['day_of_year']}_2400x2400.i16le.bin"
        output.write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": output.relative_to(data_root).as_posix(),
            "numeric_kind": "int",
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
            "scale_factor": 0.0001,
            "units": "kg C/m^2 per 8-day period",
            "fill_value": cog.FILL,
            "land_cover_codes": {str(k): v for k, v in sorted(cog.CODES.items())},
            "valid_range": [cog.VALID_MIN, cog.VALID_MAX],
            "item_id": item_id,
            "modis_tile": row["tile"],
            "day_of_year": row["day_of_year"],
            "center_lon": float(row["center_lon"]),
            "center_lat": float(row["center_lat"]),
            "composite_start_date": row["start_date"],
            "composite_end_date": row["end_date"],
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": len(data),
            "source_md5": row["content_md5_hex"],
            "source_sha256": source_sha256,
            "sample_sha256": sample_sha256,
            **stats,
        })
        print(
            f"built item={item_id} tile={row['tile']} values={VALUES} "
            f"water_fill={stats['water_fill_fraction']:.4f} codes={stats['code_fraction']:.4f} "
            f"top={stats['top_value']}:{stats['top_value_fraction']:.4f} "
            f"valid=[{stats['valid_min']},{stats['valid_max']}] distinct={stats['valid_distinct']}"
        )

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    all_codes: Counter = Counter()
    for r in index_rows:
        all_codes.update({k: int(v) for k, v in r["code_counts"].items()})
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "tiles": [str(r["modis_tile"]) for r in index_rows],
        "primary_values": VALUES * len(index_rows),
        "primary_sample_bytes": total_bytes,
        "code_counts_total": dict(sorted(all_codes.items())),
        "code_fraction_total": sum(all_codes.values()) / (VALUES * len(index_rows)),
        "max_water_fill_fraction": max(float(r["water_fill_fraction"]) for r in index_rows),
        "max_code_fraction": max(float(r["code_fraction"]) for r in index_rows),
        "max_top_value_fraction": max(float(r["top_value_fraction"]) for r in index_rows),
        "valid_min": min(int(r["valid_min"]) for r in index_rows),
        "valid_max": max(int(r["valid_max"]) for r in index_rows),
        "min_valid_distinct": min(int(r["valid_distinct"]) for r in index_rows),
        "max_valid_distinct": max(int(r["valid_distinct"]) for r in index_rows),
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_tile", "water_fill_fraction", "code_fraction", "code_counts",
                               "top_value", "top_value_fraction", "valid_min", "valid_max", "valid_distinct",
                               "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"codes_total={summary['code_fraction_total']:.4f} max_water_fill={summary['max_water_fill_fraction']:.4f} "
          f"max_codes={summary['max_code_fraction']:.4f} max_top={summary['max_top_value_fraction']:.4f} "
          f"valid=[{summary['valid_min']},{summary['valid_max']}] "
          f"distinct=[{summary['min_valid_distinct']},{summary['max_valid_distinct']}]")


if __name__ == "__main__":
    main()
