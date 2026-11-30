#!/usr/bin/env python3
"""Build step for mpc_modis_mod21a2_tes_emissivity_u8 (local files only).

Decodes each pinned MOD21A2.061 Emis_29 / Emis_31 / Emis_32 COG's primary
1200x1200 uint8 grid and writes it unchanged as raw uint8 in row-major order,
one sample per (tile, 8-day composite, band), into one series per band.
Writes the sample index and ingest stats.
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
import mod21a2_cog as cog  # noqa: E402

DATASET_ID = "mpc_modis_mod21a2_tes_emissivity_u8"
SERIES = {band: f"modis_mod21a2_8day_emis{band}_u8" for band in cog.BANDS}
SOURCE_FORMAT = "cloud_optimized_geotiff"
NATURAL_RECORD_KIND = "complete_mod21a2_8_day_emissivity_band_tile"
SAMPLE_FORMAT = "raw homogeneous uint8 emissivity DN grid (emissivity = 0.49 + 0.002 * DN; 0 = fill)"
SAMPLE_GEOMETRY = "1200x1200_modis_sinusoidal_tile"
VALUES = cog.WIDTH * cog.HEIGHT
MAX_FILL_FRACTION = 0.50
MIN_VALID_DISTINCT = 8
FILL_MASK_TABLE = bytes([1] + [0] * 255)  # DN 0 -> 1, any valid DN -> 0


def emis_stats(payload: bytes) -> dict[str, object]:
    if len(payload) != VALUES:
        raise SystemExit(f"decoded value count {len(payload)} != {VALUES}")
    hist = [0] * 256
    for value, count in Counter(payload).items():
        hist[value] = count
    fill = hist[cog.NODATA]
    valid_count = VALUES - fill
    if valid_count == 0:
        raise SystemExit("sample has no valid emissivity values")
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
        "min": present[0],
        "max": present[-1],
        "sum": sum(v * hist[v] for v in present),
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

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    expected_counts = {s["id"]: int(s["sample_count"]) for s in manifest["series"] if s.get("role") == "primary"}
    if set(expected_counts) != set(SERIES.values()):
        raise SystemExit(f"manifest primary series {sorted(expected_counts)} != {sorted(SERIES.values())}")

    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    receipts_path = download_dir / "download_receipts.tsv"
    if not receipts_path.is_file():
        raise SystemExit(f"missing download receipts; run download.sh first: {receipts_path}")
    with receipts_path.open(encoding="utf-8", newline="") as fh:
        receipts = {(row["item_id"], row["band"]): row for row in csv.DictReader(fh, delimiter="\t")}
    triples = {(r["tile"], r["day_of_year"], r["band"]) for r in plan}
    pairs = {(r["tile"], r["day_of_year"]) for r in plan}
    if len(triples) != len(plan) or triples != {(t, d, b) for t, d in pairs for b in cog.BANDS}:
        raise SystemExit("plan is not a complete (tile, composite) x band 29/31/32 grid")
    for band, sid in SERIES.items():
        n = sum(1 for r in plan if r["band"] == band)
        if n != expected_counts[sid]:
            raise SystemExit(f"plan rows for band {band}={n} != manifest sample_count {expected_counts[sid]}")

    for sid in SERIES.values():
        out_dir = samples_dir / sid
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    index_rows: list[dict[str, object]] = []
    seen_hashes: set[str] = set()
    fill_masks: dict[tuple[str, str], dict[str, str]] = {}
    for row in plan:
        item_id, band = row["item_id"], row["band"]
        sid = SERIES[band]
        source = raster_dir / f"{item_id}_Emis_{band}.tif"
        if not source.is_file():
            raise SystemExit(f"missing source raster: {source}")
        data = source.read_bytes()
        if len(data) != int(row["size_bytes"]):
            raise SystemExit(f"source size mismatch item={item_id} band={band} bytes={len(data)} expected={row['size_bytes']}")
        if hashlib.md5(data).hexdigest() != row["content_md5_hex"]:
            raise SystemExit(f"source MD5 mismatch item={item_id} band={band}")
        source_sha256 = hashlib.sha256(data).hexdigest()
        receipt = receipts.get((item_id, band))
        if receipt is None or receipt["sha256"] != source_sha256:
            raise SystemExit(f"download receipt missing or SHA-256 mismatch item={item_id} band={band}")
        try:
            payload = cog.decode_primary(data, item_id, row["tile"], band, row["start_date"], row["end_date"])
        except cog.CogError as exc:
            raise SystemExit(f"decode failed item={item_id} band={band}: {exc}")
        meta = cog.granule_metadata(data)
        provenance = {
            "qa_percent_missing_data": int(meta.get("QAPERCENTMISSINGDATA.1", "-1")),
            "qa_percent_good_quality": int(meta.get("QAPERCENTGOODQUALITY", "-1")),
            "qa_percent_other_quality": int(meta.get("QAPERCENTOTHERQUALITY", "-1")),
            "production_datetime": meta.get("PRODUCTIONDATETIME", ""),
            "pge_version": meta.get("PGEVERSION", ""),
        }
        stats = emis_stats(payload)
        if stats["fill_fraction"] > MAX_FILL_FRACTION:
            raise SystemExit(f"fill fraction {stats['fill_fraction']:.4f} > {MAX_FILL_FRACTION} item={item_id} band={band}")
        if stats["valid_distinct"] < MIN_VALID_DISTINCT or stats["valid_min"] == stats["valid_max"]:
            raise SystemExit(f"degenerate emissivity grid item={item_id} band={band} distinct={stats['valid_distinct']}")
        sample_sha256 = hashlib.sha256(payload).hexdigest()
        if sample_sha256 in seen_hashes:
            raise SystemExit(f"duplicate decoded grid item={item_id} band={band}")
        seen_hashes.add(sample_sha256)
        fill_masks.setdefault((row["tile"], row["day_of_year"]), {})[band] = hashlib.sha256(
            payload.translate(FILL_MASK_TABLE)).hexdigest()

        name = f"{row['tile']}_A2023{row['day_of_year']}_{row['area']}_emis{band}_1200x1200.u8.bin"
        output = samples_dir / sid / name
        output.write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": sid,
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
            "source_field": f"Emis_{band}",
            "modis_band": int(band),
            "scale_factor": 0.002,
            "add_offset": 0.49,
            "fill_value": cog.NODATA,
            "valid_range": [cog.VALID_MIN, cog.VALID_MAX],
            "item_id": item_id,
            "modis_tile": row["tile"],
            "region": row["region"],
            "area": row["area"],
            "composite_start_date": row["start_date"],
            "composite_end_date": row["end_date"],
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
            f"built item={item_id} band={band} tile={row['tile']} doy={row['day_of_year']} "
            f"fill={stats['fill_fraction']:.4f} range=[{stats['valid_min']},{stats['valid_max']}] "
            f"mode={stats['valid_mode']} distinct={stats['valid_distinct']} qa_missing={provenance['qa_percent_missing_data']}"
        )

    mask_agreement = {}
    for key, masks in fill_masks.items():
        mask_agreement["/".join(key)] = len(set(masks.values())) == 1
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for index_row in index_rows:
            fh.write(json.dumps(index_row, sort_keys=True) + "\n")

    per_series = {}
    for band, sid in SERIES.items():
        rows = [r for r in index_rows if r["series_id"] == sid]
        per_series[sid] = {
            "samples": len(rows),
            "primary_sample_bytes": sum(int(r["sample_size_bytes"]) for r in rows),
            "fill_count": sum(int(r["fill_count"]) for r in rows),
            "max_fill_fraction": max(float(r["fill_fraction"]) for r in rows),
            "valid_min": min(int(r["valid_min"]) for r in rows),
            "valid_max": max(int(r["valid_max"]) for r in rows),
            "min_valid_distinct": min(int(r["valid_distinct"]) for r in rows),
            "max_valid_distinct": max(int(r["valid_distinct"]) for r in rows),
        }
    total_bytes = sum(int(r["sample_size_bytes"]) for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(index_rows),
        "tiles": sorted({str(r["modis_tile"]) for r in index_rows}),
        "regions": dict(Counter(str(r["region"]) for r in index_rows if r["modis_band"] == 29)),
        "primary_values": VALUES * len(index_rows),
        "primary_sample_bytes": total_bytes,
        "series": per_series,
        "fill_mask_identical_across_bands": sum(mask_agreement.values()),
        "fill_mask_differs_across_bands": sorted(k for k, v in mask_agreement.items() if not v),
        "samples_detail": [
            {k: r[k] for k in ("item_id", "modis_band", "modis_tile", "day_of_year", "qa_percent_missing_data",
                               "fill_fraction", "valid_min", "valid_max", "valid_mode", "valid_distinct",
                               "sample_sha256", "source_sha256")}
            for r in index_rows
        ],
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={DATASET_ID} samples={len(index_rows)} bytes={total_bytes} "
          f"fill_mask_identical={summary['fill_mask_identical_across_bands']}/{len(mask_agreement)}")
    for sid, s in per_series.items():
        print(f"series {sid}: {json.dumps(s, sort_keys=True)}")


if __name__ == "__main__":
    main()
