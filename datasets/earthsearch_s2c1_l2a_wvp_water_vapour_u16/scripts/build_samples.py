#!/usr/bin/env python3
"""Decode the pinned WVP COGs into raw little-endian uint16 5490x5490 water-vapour grids.

    python3 -I build_samples.py SOURCES_TSV DATA_ROOT

Local files only. One sample per Sentinel-2 C1 L2A product (one MGRS tile
acquisition). Values are the stored uint16 counts (0.001 cm per count),
written exactly as decoded; nothing is rescaled or remapped.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import shutil
import statistics
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wvp_cog  # noqa: E402

DATASET_ID = "earthsearch_s2c1_l2a_wvp_water_vapour_u16"
SERIES_ID = "s2c1_l2a_wvp_20m_water_vapour_u16"
SOURCE_FORMAT = "cloud_optimized_geotiff"
SOURCE_FIELD = "WVP.band_1.water_vapour_0.001cm"
RECORD_KIND = "sentinel2_c1_l2a_mgrs_tile_wvp_20m_grid"
N_VALUES = wvp_cog.WIDTH * wvp_cog.HEIGHT
MAX_MODE_SHARE = 0.50
MAX_ZERO_SHARE = 0.001
MIN_DISTINCT = 200
MAX_PRIMARY_BYTES = 1_000_000_000


def grid_stats(grid: bytes) -> dict:
    vals = array("H", grid)
    if sys.byteorder != "little":
        vals.byteswap()
    hist = Counter(vals)
    n = len(vals)
    zeros = hist.get(0, 0)
    nz = n - zeros
    s1 = sum(k * v for k, v in hist.items())
    s2 = sum(k * k * v for k, v in hist.items())
    mean = s1 / nz
    var = s2 / nz - mean * mean
    nz_keys = [k for k in hist if k]
    mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": min(hist), "max": max(hist), "nonzero_min": min(nz_keys), "nonzero_max": max(nz_keys),
        "distinct_values": len(hist), "zero_fraction": round(zeros / n, 8),
        "mode_value": mode_value, "mode_share": round(mode_count / n, 6),
        "mode_minus_mean": round(mode_value - mean, 3),
        "nonzero_mean": mean, "nonzero_stddev": math.sqrt(max(var, 0.0)), "valid_percent": 100.0 * nz / n,
    }


def check_policy(name: str, st: dict, r: dict) -> None:
    if st["zero_fraction"] > MAX_ZERO_SHARE:
        raise SystemExit(f"{name}: nodata (0) share {st['zero_fraction']} > {MAX_ZERO_SHARE}")
    if st["distinct_values"] < MIN_DISTINCT or st["mode_share"] > MAX_MODE_SHARE:
        raise SystemExit(f"{name}: degenerate grid distinct={st['distinct_values']} mode_share={st['mode_share']}")
    # cross-check against the producer's own GDAL statistics (nodata=0), pinned in sources.tsv
    if st["nonzero_min"] != int(r["hdr_min"]) or st["nonzero_max"] != int(r["hdr_max"]):
        raise SystemExit(f"{name}: nonzero min/max {st['nonzero_min']}/{st['nonzero_max']} != header {r['hdr_min']}/{r['hdr_max']}")
    if abs(st["nonzero_mean"] - float(r["hdr_mean"])) > 1e-6:
        raise SystemExit(f"{name}: nonzero mean {st['nonzero_mean']:.10f} != header {r['hdr_mean']}")
    if abs(st["nonzero_stddev"] - float(r["hdr_stddev"])) > 1e-3:
        raise SystemExit(f"{name}: nonzero stddev {st['nonzero_stddev']:.6f} != header {r['hdr_stddev']}")


def main() -> None:
    sources, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    raster_dir = data_root / "downloads" / DATASET_ID / "wvp_20m"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(open(sources, encoding="utf-8", newline=""), delimiter="\t"))
    index_rows, records, digests = [], [], set()
    for r in rows:
        src = raster_dir / f"{r['item_id']}_WVP.tif"
        data = src.read_bytes()
        if len(data) != int(r["size_bytes"]) or hashlib.sha256(data).hexdigest() != r["sha256"]:
            raise SystemExit(f"{src.name}: size/SHA-256 mismatch against sources.tsv")
        grid = wvp_cog.decode(data)
        if len(grid) != 2 * N_VALUES:
            raise SystemExit(f"{src.name}: decoded {len(grid)} bytes")
        st = grid_stats(grid)
        check_policy(src.name, st, r)
        digest = hashlib.sha256(grid).hexdigest()
        if digest in digests:
            raise SystemExit(f"{src.name}: duplicate decoded grid")
        digests.add(digest)
        out = out_dir / f"{r['item_id']}.u16le"
        out.write_bytes(grid)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(grid), "value_count": N_VALUES,
            "shape": [wvp_cog.HEIGHT, wvp_cog.WIDTH], "axes": ["y", "x"],
            "source_format": SOURCE_FORMAT, "source_field": SOURCE_FIELD, "natural_record_kind": RECORD_KIND,
            "item_id": r["item_id"], "grid_code": r["grid_code"], "datetime": r["datetime"],
            "processing_baseline": r["processing_baseline"], "site": r["site"],
            "source_url": r["url"], "source_sha256": r["sha256"], "sample_sha256": digest,
            "scale": 0.001, "unit": "cm", "nodata": 0,
            "min": st["min"], "max": st["max"],
        }
        index_rows.append(row)
        rec = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in st.items()}
        rec.update(item_id=r["item_id"], site=r["site"], grid_code=r["grid_code"], datetime=r["datetime"],
                   cloud_cover=float(r["cloud_cover"]), water_percentage=float(r["water_percentage"]))
        records.append(rec)
        print(f"sample {r['item_id']} site={r['site']} min={st['nonzero_min']} max={st['nonzero_max']} "
              f"mean={st['nonzero_mean']:.1f} distinct={st['distinct_values']} mode={st['mode_value']}"
              f"({st['mode_share']:.3f}) zero={st['zero_fraction']}", flush=True)

    total = sum(x["sample_size_bytes"] for x in index_rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "primary_values": total // 2, "primary_sample_bytes": total,
        "median_value_count": statistics.median(x["value_count"] for x in index_rows),
        "mode_share_max": max(x["mode_share"] for x in records),
        "zero_fraction_max": max(x["zero_fraction"] for x in records),
        "records": records,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built samples={len(index_rows)} primary_bytes={total} mode_share_max={stats['mode_share_max']}")


if __name__ == "__main__":
    main()
