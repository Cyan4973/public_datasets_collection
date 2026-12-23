#!/usr/bin/env python3
"""Decode the pinned ga_ls_wo_fq_myear_3 v2.1.0 count_clear COGs into raw int16 grids.

    python3 -I build_samples.py SOURCES_TSV DATA_ROOT

Local files only. One sample per tile: the complete full-resolution IFD0
raster (3200 x 3200, 30 m, GDA94 / Australian Albers) of one 96 km DEA
Collection 3 summary tile, written row-major (y, x) as little-endian int16
exactly as decoded. The selection guarantees no -999 nodata; any -999 left is
fatal (the recipe never drops, fills or remaps pixels).
"""
from __future__ import annotations

import array
import csv
import hashlib
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wocount_cog  # noqa: E402

DATASET_ID = "dea_ls_wo_fq_myear_clear_observation_count_i16"
SERIES_ID = "dea_wo_fq_myear_clear_observation_count_i16"
SOURCE_FIELD = "ga_ls_wo_fq_myear_3.count_clear.band_1.clear_observation_count"
SOURCE_FORMAT = "geotiff_cog_deflate_int16_predictor2"
RECORD_KIND = "dea_c3_summary_tile_96km_full_resolution_grid"
PERIOD = "1987--P39Y"
SIDE = 3200
ROWS_PER_BAND = 800
MAX_COUNT = 5000
MIN_DISTINCT = 100
MAX_MODE_SHARE = 0.50
MAX_BAND_MODE_SHARE = 0.80
MIN_ABOVE_255_SHARE = 0.50
MAX_PRIMARY_BYTES = 1_000_000_000


def grid_stats(grid: bytes) -> dict:
    vals = array.array("h")
    vals.frombytes(grid)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    band = SIDE * ROWS_PER_BAND
    total: Counter = Counter()
    band_mode = []
    for b in range(n // band):
        c = Counter(vals[b * band:(b + 1) * band])
        band_mode.append(round(max(c.values()) / band, 6))
        total.update(c)
    mode_value, mode_count = max(total.items(), key=lambda kv: (kv[1], -kv[0]))
    srt = sorted(total)
    cum, median = 0, None
    for v in srt:
        cum += total[v]
        if cum * 2 >= n:
            median = v
            break
    return {
        "nodata_count": total.get(wocount_cog.NODATA, 0), "negative_count": sum(c for v, c in total.items() if v < 0),
        "min": srt[0], "max": srt[-1], "median": median, "distinct_values": len(total),
        "zero_share": round(total.get(0, 0) / n, 6), "above_255_share": round(sum(c for v, c in total.items() if v > 255) / n, 6),
        "mode_value": mode_value, "mode_share": round(mode_count / n, 6), "band_mode_shares": band_mode,
        "mean": round(sum(v * c for v, c in total.items()) / n, 4),
    }


def check_policy(name: str, st: dict) -> None:
    if st["nodata_count"] or st["negative_count"]:
        raise SystemExit(f"{name}: {st['nodata_count']} nodata (-999) / {st['negative_count']} negative pixels")
    if st["max"] > MAX_COUNT:
        raise SystemExit(f"{name}: implausible count {st['max']} > {MAX_COUNT}")
    if st["min"] == st["max"] or st["distinct_values"] < MIN_DISTINCT:
        raise SystemExit(f"{name}: degenerate grid ({st['distinct_values']} distinct values)")
    if st["mode_share"] > MAX_MODE_SHARE or max(st["band_mode_shares"]) > MAX_BAND_MODE_SHARE:
        raise SystemExit(f"{name}: dominant value {st['mode_value']} share {st['mode_share']} "
                         f"(bands {st['band_mode_shares']}) exceeds {MAX_MODE_SHARE}/{MAX_BAND_MODE_SHARE}")
    if st["above_255_share"] < MIN_ABOVE_255_SHARE:
        raise SystemExit(f"{name}: only {st['above_255_share']} of counts exceed 255")


def main() -> None:
    sources, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(open(sources, encoding="utf-8", newline=""), delimiter="\t"))
    index_rows, records, digests = [], [], set()
    for r in rows:
        tile = r["tile"]
        src = dl / tile / Path(r["url"]).name
        data = src.read_bytes()
        if len(data) != int(r["size"]) or hashlib.sha1(data).hexdigest() != r["sha1"]:
            raise SystemExit(f"{src.name}: size/SHA-1 mismatch against sources.tsv")
        width, height, grid = wocount_cog.decode(data)
        if (width, height) != (SIDE, SIDE) or len(grid) != SIDE * SIDE * 2:
            raise SystemExit(f"{src.name}: decoded {width}x{height}")
        st = grid_stats(grid)
        check_policy(src.name, st)
        digest = hashlib.sha256(grid).hexdigest()
        if digest in digests:
            raise SystemExit(f"{src.name}: duplicate decoded grid")
        digests.add(digest)
        out = out_dir / f"{tile}.i16"
        out.write_bytes(grid)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(grid), "value_count": len(grid) // 2,
            "shape": [height, width], "axes": ["y", "x"],
            "source_format": SOURCE_FORMAT, "source_field": SOURCE_FIELD, "natural_record_kind": RECORD_KIND,
            "missing_value": "none (source nodata -999 absent by selection; fatal if present)",
            "tile": tile, "period": PERIOD, "source_url": r["url"], "source_sha1": r["sha1"],
            "sample_sha256": digest, "min": st["min"], "max": st["max"], "median": st["median"],
            "mode_value": st["mode_value"], "mode_share": st["mode_share"],
            "above_255_share": st["above_255_share"], "zero_share": st["zero_share"],
        })
        records.append(dict(st, tile=tile))
        print(f"sample {tile} range={st['min']}..{st['max']} median={st['median']} mean={st['mean']} "
              f"distinct={st['distinct_values']} mode={st['mode_value']}@{st['mode_share']:.4f} "
              f"bands={st['band_mode_shares']} zero={st['zero_share']} gt255={st['above_255_share']}", flush=True)

    total = sum(x["sample_size_bytes"] for x in index_rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "samples": len(index_rows), "primary_values": total // 2,
        "primary_sample_bytes": total, "per_series": {SERIES_ID: {"samples": len(index_rows), "bytes": total}},
        "global_min": min(x["min"] for x in index_rows), "global_max": max(x["max"] for x in index_rows),
        "mode_share_max": max(x["mode_share"] for x in index_rows),
        "above_255_share_min": min(x["above_255_share"] for x in index_rows),
        "records": records,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built samples={len(index_rows)} primary_bytes={total} range={stats['global_min']}..{stats['global_max']} "
          f"mode_share_max={stats['mode_share_max']} above_255_share_min={stats['above_255_share_min']}")


if __name__ == "__main__":
    main()
