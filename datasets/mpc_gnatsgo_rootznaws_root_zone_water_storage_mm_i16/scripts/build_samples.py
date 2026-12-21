#!/usr/bin/env python3
"""Decode IFD 3 of every pinned rootznaws COG from local files into samples.

Usage: build_samples.py PLAN DOWNLOAD_DIR DATA_ROOT
Writes samples/<id>/rootznaws_mm_i16/<item_id>.bin (2048x2048 int16 LE,
row-major, north row first), index/<id>/samples.jsonl and
filtered/<id>/build_stats.json. Local files only.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gnatsgo_cog as cog  # noqa: E402

DATASET_ID = "mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16"
SERIES_ID = "rootznaws_mm_i16"


def main() -> None:
    plan_path, dl_dir, data_root = sys.argv[1:4]
    plan = cog.read_plan(plan_path)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):  # rebuild from scratch, never mix runs
        os.remove(os.path.join(out_dir, name))
    rows, stats_all = [], []
    for r in plan:
        iid = r["item_id"]
        blobs = []
        for ext in ("hdr", "ifd3", "ifd0t"):
            with open(os.path.join(dl_dir, "tiles", f"{iid}.{ext}"), "rb") as fh:
                blobs.append(fh.read())
        try:
            info, raster, st, dec = cog.check_item(r, *blobs)
        except ValueError as e:
            raise SystemExit(f"FATAL: {iid}: {e}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{iid}.bin"
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raster)
        os.replace(tmp, os.path.join(data_root, rel))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "signed": True,
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raster),
            "value_count": st["value_count"],
            "unit": "mm",
            "sample_shape": [info["height"], info["width"]],
            "sample_axes": ["row_north_to_south", "column_west_to_east"],
            "item_id": iid,
            "source_href": r["href"],
            "source_file_size": r["file_size"],
            "source_ifd": cog.LEVEL,
            "source_ifd_note": "file's own published reduced-resolution overview IFD 3 (1/8 of the 16384x16384 10 m level); "
                               "checked equal to IFD0[8i][8j] on one native 512x512 tile, not a local resample",
            "ground_sample_distance_m": 80,
            "proj_bbox_xmin_ymin_xmax_ymax": r["proj_bbox"],
            "crs": "USA_Contiguous_Albers_Equal_Area_Conic_USGS_version (NAD83 CONUS Albers, EPSG:5070 parameters)",
            "header_sha256": r["header_sha256"],
            "ifd3_span": [r["ifd3_span_start"], r["ifd3_span_end"]],
            "ifd0_check_tile_index": r["ifd0_check_tile_index"],
            "decimation_check_matched": dec["matched"],
            "decimation_check_compared": dec["compared"],
            "nodata_value": cog.NODATA,
            "nodata_count": st["nodata_count"],
            "fill_fraction": round(st["fill_fraction"], 6),
            "distinct_valid_values": st["distinct_valid"],
            "min_valid": st["min"],
            "max_valid": st["max"],
            "gt255_share_of_valid": round(st["gt255_share_of_valid"], 6),
            "top_value": st["top_value"],
            "top_value_fraction": round(st["top_value_fraction"], 6),
            "mean_row_run_length": round(st["mean_row_run_length"], 4),
            "vertical_equal_fraction": round(st["vertical_equal_fraction"], 6),
            "sha256": hashlib.sha256(raster).hexdigest(),
        }
        rows.append(row)
        stats_all.append({"item_id": iid, **st, **{f"decimation_{k}": v for k, v in dec.items()}})
        print(f"sample {iid} {info['height']}x{info['width']} fill={st['fill_fraction']:.4f} "
              f"distinct={st['distinct_valid']} range={st['min']}..{st['max']} gt255={st['gt255_share_of_valid']:.3f} "
              f"top={st['top_value_fraction']:.3f} run={st['mean_row_run_length']:.2f} "
              f"veq={st['vertical_equal_fraction']:.3f} decim={dec['matched']}/{dec['compared']}", flush=True)
    if len({x["sha256"] for x in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample content across tiles")
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    valid = sum(s["valid_count"] for s in stats_all)
    gt = sum(s["gt255_share_of_valid"] * s["valid_count"] for s in stats_all)
    values = sum(s["value_count"] for s in stats_all)
    nod = sum(s["nodata_count"] for s in stats_all)
    summary = {
        "samples": len(rows),
        "bytes": sum(x["sample_size_bytes"] for x in rows),
        "values": values,
        "pooled_fill_fraction": nod / values,
        "pooled_gt255_share_of_valid": gt / valid,
        "min_valid": min(s["min"] for s in stats_all),
        "max_valid": max(s["max"] for s in stats_all),
        "mean_row_run_length_mean": sum(s["mean_row_run_length"] for s in stats_all) / len(stats_all),
        "distinct_valid_per_sample_min": min(s["distinct_valid"] for s in stats_all),
        "distinct_valid_per_sample_max": max(s["distinct_valid"] for s in stats_all),
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"bounds": cog.BOUNDS, "summary": summary, "samples": stats_all}, fh, indent=1)
    print("build_ok " + " ".join(f"{k}={round(v, 4) if isinstance(v, float) else v}" for k, v in summary.items()))


if __name__ == "__main__":
    main()
