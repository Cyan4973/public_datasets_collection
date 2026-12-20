#!/usr/bin/env python3
"""Decode IFD 3 of every pinned nccpi3all COG from local files into samples.

Usage: build_samples.py PLAN DOWNLOAD_DIR DATA_ROOT
Writes samples/<id>/nccpi3all_f32/<item_id>.bin (2048x2048 float32 LE,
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

DATASET_ID = "mpc_gnatsgo_nccpi3all_crop_productivity_f32"
SERIES_ID = "nccpi3all_f32"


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
        with open(os.path.join(dl_dir, "tiles", f"{iid}.hdr"), "rb") as fh:
            hdr = fh.read()
        with open(os.path.join(dl_dir, "tiles", f"{iid}.ifd3"), "rb") as fh:
            span = fh.read()
        try:
            info, raster = cog.decode_item(r, hdr, span)
        except ValueError as e:
            raise SystemExit(f"FATAL: {iid}: {e}")
        st = cog.raster_stats(raster, info["width"], info["height"])
        probs = cog.stats_problems(st)
        if probs:
            raise SystemExit(f"FATAL: {iid}: {'; '.join(probs)}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{iid}.bin"
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raster)
        os.replace(tmp, os.path.join(data_root, rel))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raster),
            "value_count": st["value_count"],
            "sample_shape": [info["height"], info["width"]],
            "sample_axes": ["row_north_to_south", "column_west_to_east"],
            "item_id": iid,
            "source_href": r["href"],
            "source_file_size": r["file_size"],
            "source_ifd": cog.LEVEL,
            "source_ifd_note": "file's own published reduced-resolution overview IFD 3 (1/8 of the 16384x16384 10 m level), not a local resample",
            "ground_sample_distance_m": 80,
            "proj_bbox_xmin_ymin_xmax_ymax": r["proj_bbox"],
            "crs": "USA_Contiguous_Albers_Equal_Area_Conic_USGS_version (NAD83 CONUS Albers, EPSG:5070 parameters)",
            "header_sha256": r["header_sha256"],
            "ifd3_span": [r["ifd3_span_start"], r["ifd3_span_end"]],
            "nodata_value": cog.NODATA,
            "nodata_count": st["nodata_count"],
            "fill_fraction": round(st["fill_fraction"], 6),
            "distinct_valid_values": st["distinct_valid"],
            "min_valid": st["min"],
            "max_valid": st["max"],
            "top_value": st["top_value"],
            "top_value_fraction": round(st["top_value_fraction"], 6),
            "vertical_equal_fraction": round(st["vertical_equal_fraction"], 6),
            "sha256": hashlib.sha256(raster).hexdigest(),
        }
        rows.append(row)
        stats_all.append({"item_id": iid, **{k: v for k, v in st.items()}})
        print(f"sample {iid} {info['height']}x{info['width']} fill={st['fill_fraction']:.4f} "
              f"distinct={st['distinct_valid']} range={st['min']:.3f}..{st['max']:.3f} "
              f"top={st['top_value_fraction']:.3f} veq={st['vertical_equal_fraction']:.3f}", flush=True)
    if len({x["sha256"] for x in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample content across tiles")
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"bounds": cog.BOUNDS, "samples": stats_all}, fh, indent=1)
    total = sum(x["sample_size_bytes"] for x in rows)
    fills = [x["fill_fraction"] for x in rows]
    print(f"build_ok samples={len(rows)} bytes={total} values={sum(x['value_count'] for x in rows)} "
          f"fill_min={min(fills):.4f} fill_max={max(fills):.4f} fill_mean={sum(fills) / len(fills):.4f}")


if __name__ == "__main__":
    main()
