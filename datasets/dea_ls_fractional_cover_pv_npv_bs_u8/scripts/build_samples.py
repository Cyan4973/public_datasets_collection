#!/usr/bin/env python3
"""Decode the pinned ga_ls_fc_3 PV/NPV/BS GeoTIFFs into raw uint8 grids.

    python3 -I build_samples.py SOURCES_TSV DATA_ROOT

Local files only. One sample per (scene, cover component): the complete
full-resolution IFD0 raster of one Landsat-8 path/row acquisition, written
row-major (y, x) exactly as decoded. The nodata sentinel 255 is kept in
place; values above 100 (model overshoot) are kept unchanged.
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fc_cog  # noqa: E402

DATASET_ID = "dea_ls_fractional_cover_pv_npv_bs_u8"
SOURCE_FORMAT = "geotiff_cog_deflate_predictor2"
RECORD_KIND = "landsat8_path_row_scene_fractional_cover_band_grid"
SERIES = {
    "pv": ("dea_ls_fc_pv_green_vegetation_percent_u8", "ga_ls_fc_3.pv.band_1.green_vegetation_fraction_percent"),
    "npv": ("dea_ls_fc_npv_non_green_vegetation_percent_u8", "ga_ls_fc_3.npv.band_1.non_green_vegetation_fraction_percent"),
    "bs": ("dea_ls_fc_bs_bare_soil_percent_u8", "ga_ls_fc_3.bs.band_1.bare_soil_fraction_percent"),
}
NODATA = 255
MAX_NODATA_SHARE = 0.50
MAX_VALID_MODE_SHARE = 0.50
MIN_DISTINCT = 20
MAX_VALID_VALUE = 200
SUM_STRIDE = 97
SUM_MEDIAN_RANGE = (85, 115)
MAX_PRIMARY_BYTES = 1_000_000_000


def grid_stats(grid: bytes) -> dict:
    hist = Counter(grid)
    n = len(grid)
    nodata = hist.pop(NODATA, 0)
    valid = n - nodata
    mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "nodata_share": round(nodata / n, 6), "valid_count": valid,
        "valid_min": min(hist), "valid_max": max(hist), "distinct_valid_values": len(hist),
        "valid_mean": round(sum(k * v for k, v in hist.items()) / valid, 4),
        "valid_over_100_share": round(sum(v for k, v in hist.items() if k > 100) / valid, 6),
        "valid_mode_value": mode_value, "valid_mode_share": round(mode_count / valid, 6),
        "stored_min": min(grid), "stored_max": max(grid),
    }


def main() -> None:
    sources, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    for series_id, _ in SERIES.values():
        out_dir = data_root / "samples" / DATASET_ID / series_id
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(open(sources, encoding="utf-8", newline=""), delimiter="\t"))
    index_rows, records, digests = [], [], set()
    for r in rows:
        title = r["title"]
        grids = {}
        for band, (series_id, source_field) in SERIES.items():
            src = dl / title / f"{title}_{band}.tif"
            data = src.read_bytes()
            if len(data) != int(r[f"{band}_size"]) or hashlib.sha1(data).hexdigest() != r[f"{band}_sha1"]:
                raise SystemExit(f"{src.name}: size/SHA-1 mismatch against sources.tsv")
            width, height, grid = fc_cog.decode(data)
            if (width, height) != (int(r["width"]), int(r["height"])):
                raise SystemExit(f"{src.name}: decoded {width}x{height}, plan {r['width']}x{r['height']}")
            st = grid_stats(grid)
            if st["nodata_share"] > MAX_NODATA_SHARE:
                raise SystemExit(f"{src.name}: nodata share {st['nodata_share']} > {MAX_NODATA_SHARE}")
            if st["valid_max"] > MAX_VALID_VALUE:
                raise SystemExit(f"{src.name}: valid value {st['valid_max']} > {MAX_VALID_VALUE}")
            if st["distinct_valid_values"] < MIN_DISTINCT or st["valid_mode_share"] > MAX_VALID_MODE_SHARE:
                raise SystemExit(f"{src.name}: degenerate grid {st}")
            digest = hashlib.sha256(grid).hexdigest()
            if digest in digests:
                raise SystemExit(f"{src.name}: duplicate decoded grid")
            digests.add(digest)
            out = data_root / "samples" / DATASET_ID / series_id / f"{title}_{band}.u8"
            out.write_bytes(grid)
            grids[band] = grid
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": series_id, "role": "primary",
                "sample_path": out.relative_to(data_root).as_posix(),
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(grid), "value_count": len(grid),
                "shape": [height, width], "axes": ["y", "x"],
                "source_format": SOURCE_FORMAT, "source_field": source_field, "natural_record_kind": RECORD_KIND,
                "missing_value_sentinel": NODATA, "nodata_share": st["nodata_share"],
                "scene": title, "band": band, "region": r["region"], "wrs_path_row": r["region_code"],
                "datetime": r["datetime"], "source_url": f"{r['base_url']}_{band}.tif",
                "source_sha1": r[f"{band}_sha1"], "sample_sha256": digest,
                "min": st["stored_min"], "max": st["stored_max"],
                "valid_min": st["valid_min"], "valid_max": st["valid_max"],
            })
            records.append(dict(st, scene=title, band=band, region=r["region"]))
            print(f"sample {title} {band} {width}x{height} nodata={st['nodata_share']:.4f} "
                  f"valid_mean={st['valid_mean']} max={st['valid_max']} distinct={st['distinct_valid_values']} "
                  f"mode={st['valid_mode_value']}@{st['valid_mode_share']:.3f}", flush=True)
        # cross-band consistency: the three fractions come from one unmixing,
        # so on jointly valid pixels their sum should sit near 100 %.
        pv, npv, bs = grids["pv"][::SUM_STRIDE], grids["npv"][::SUM_STRIDE], grids["bs"][::SUM_STRIDE]
        mask_mismatch = sum(1 for a, b, c in zip(pv, npv, bs) if (a == NODATA) != (b == NODATA) or (a == NODATA) != (c == NODATA))
        sums = sorted(a + b + c for a, b, c in zip(pv, npv, bs) if a != NODATA and b != NODATA and c != NODATA)
        med = sums[len(sums) // 2]
        if not SUM_MEDIAN_RANGE[0] <= med <= SUM_MEDIAN_RANGE[1]:
            raise SystemExit(f"{title}: median PV+NPV+BS {med} outside {SUM_MEDIAN_RANGE}")
        records.append({"scene": title, "band": "pv+npv+bs", "median_sum_sampled": med,
                        "nodata_mask_mismatch_sampled": mask_mismatch, "sampled_pixels": len(pv)})
        print(f"scene {title} median_sum={med} nodata_mask_mismatch={mask_mismatch}/{len(pv)} (every {SUM_STRIDE}th pixel)")

    total = sum(x["sample_size_bytes"] for x in index_rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    per_series = {}
    for series_id, _ in SERIES.values():
        rs = [x for x in index_rows if x["series_id"] == series_id]
        per_series[series_id] = {"samples": len(rs), "bytes": sum(x["sample_size_bytes"] for x in rs)}
    stats = {
        "dataset_id": DATASET_ID, "samples": len(index_rows), "primary_values": total,
        "primary_sample_bytes": total, "per_series": per_series,
        "median_value_count": statistics.median(x["value_count"] for x in index_rows),
        "nodata_share_max": max(x["nodata_share"] for x in index_rows),
        "records": records,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built samples={len(index_rows)} primary_bytes={total} nodata_share_max={stats['nodata_share_max']}")


if __name__ == "__main__":
    main()
