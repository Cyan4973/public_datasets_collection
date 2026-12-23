#!/usr/bin/env python3
"""Emit one raw little-endian float32 sample per selected Evofinder land-1 X3P.

The sample is bindata/data.bin copied verbatim (native X3P order, X index
fastest, SizeX values per row, SizeY rows); canonical NaN 0x7FC00000 marks
unmeasured pixels and is kept in place. Local files only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import x3p  # noqa: E402
from evo_tool import read_tsv  # noqa: E402

DATASET_ID = "nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32"
SERIES_ID = "evofinder_lea_land1_height_m_f32"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selection", required=True)
    ap.add_argument("--x3p-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats-out", required=True)
    a = ap.parse_args()

    data_root = Path(a.data_root).resolve()
    sdir = Path(a.samples_dir).resolve() / SERIES_ID
    sdir.mkdir(parents=True, exist_ok=True)
    rows = read_tsv(Path(a.selection))
    wanted = {f"{r['bullet']}_Evo1.bin" for r in rows}
    for old in sdir.glob("*.bin"):
        if old.name not in wanted:
            old.unlink()
    index_rows = []
    seen_md5 = {}
    for r in rows:
        name = f"{r['bullet']}_Evo1"
        blob = (Path(a.x3p_dir) / f"{name}.x3p").read_bytes()
        if len(blob) != int(r["uncompressed_size"]):
            raise SystemExit(f"FATAL: {name}.x3p size differs from the pinned selection")
        meta, data = x3p.read_x3p(blob, name)
        st = x3p.height_stats(data, name)
        if meta["md5_point_data"] in seen_md5:
            raise SystemExit(f"FATAL: {name} has the same point data as {seen_md5[meta['md5_point_data']]}")
        seen_md5[meta["md5_point_data"]] = name
        out = sdir / f"{name}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(data)
        tmp.replace(out)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": st["value_count"],
            "shape": [meta["size_y"], meta["size_x"]],
            "axis_order": "row-major [SizeY][SizeX], X fastest (native X3P data.bin order)",
            "size_x": meta["size_x"],
            "size_y": meta["size_y"],
            "lateral_increment_m": 3.57142857142857e-06,
            "unit": "m",
            "nan_bit_pattern": "0x7fc00000",
            "nan_count": st["nan_count"],
            "nan_fraction": st["nan_fraction"],
            "finite_min": st["finite_min"],
            "finite_max": st["finite_max"],
            "distinct_finite": st["distinct_finite"],
            "group": r["group"],
            "bullet": r["bullet"],
            "source_member": r["member"],
            "instrument_serial": meta["serial"],
            "scan_date": meta["date"],
            "md5_point_data": meta["md5_point_data"],
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        print(f"sample {name} {meta['size_x']}x{meta['size_y']} nan={st['nan_fraction']:.3f} "
              f"range=[{st['finite_min']:.6e},{st['finite_max']:.6e}] distinct={st['distinct_finite']}")
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    tot_vals = sum(r["value_count"] for r in index_rows)
    stats = {
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": tot_vals,
        "total_nan": sum(r["nan_count"] for r in index_rows),
        "nan_fraction_overall": round(sum(r["nan_count"] for r in index_rows) / tot_vals, 6),
        "median_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
        "instrument_serials": sorted({r["instrument_serial"] for r in index_rows}),
        "finite_min": min(r["finite_min"] for r in index_rows),
        "finite_max": max(r["finite_max"] for r in index_rows),
    }
    Path(a.stats_out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats_out).write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
