#!/usr/bin/env python3
"""Decode the pinned ga_ls_wo_fq_myear_3 frequency COGs into raw float32 grids.

    python3 -I build_samples.py SOURCES_TSV DATA_ROOT

Local files only. One sample per tile: the complete full-resolution IFD0
raster (3200 x 3200, 30 m, GDA94 / Australian Albers) of one 96 km DEA
Collection 3 summary tile, written row-major (y, x) as little-endian IEEE
float32 exactly as decoded. NaN (no clear observation, the product's nodata)
is kept in place.
"""
from __future__ import annotations

import array
import csv
import hashlib
import json
import shutil
import statistics
import struct
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wofs_cog  # noqa: E402

DATASET_ID = "dea_ls_wo_fq_myear_water_observation_frequency_f32"
SERIES_ID = "dea_wo_fq_myear_water_observation_frequency_f32"
SOURCE_FIELD = "ga_ls_wo_fq_myear_3.frequency.band_1.wet_over_clear_observation_fraction"
SOURCE_FORMAT = "geotiff_cog_deflate_float_predictor3"
RECORD_KIND = "dea_c3_summary_tile_96km_full_resolution_grid"
SIDE = 3200
ROWS_PER_BAND = 800
MAX_NAN_SHARE = 0.05
MAX_MODE_SHARE = 0.75
MAX_BAND_MODE_SHARE = 0.80
MIN_DISTINCT = 1000
RATIONAL_STRIDE = 997
RATIONAL_MAX_DEN = 4000
MIN_RATIONAL_SHARE = 0.98
MAX_PRIMARY_BYTES = 1_000_000_000


def is_nan_bits(u: int) -> bool:
    return (u & 0x7F800000) == 0x7F800000 and (u & 0x007FFFFF) != 0


def grid_stats(grid: bytes) -> dict:
    """Value policy statistics on the stored float32 bit patterns."""
    bits = array.array("I")
    bits.frombytes(grid)
    if sys.byteorder != "little":
        bits.byteswap()
    n = len(bits)
    band = SIDE * ROWS_PER_BAND
    total: Counter = Counter()
    band_mode = []
    for b in range(n // band):
        c = Counter(bits[b * band:(b + 1) * band])
        valid = [(k, v) for k, v in c.items() if not is_nan_bits(k)]
        band_mode.append(round(max(v for _, v in valid) / band, 6) if valid else 0.0)
        total.update(c)
    nan = sum(v for k, v in total.items() if is_nan_bits(k))
    valid = {k: v for k, v in total.items() if not is_nan_bits(k)}
    fvals = {k: struct.unpack("<f", struct.pack("<I", k))[0] for k in valid}
    mode_bits, mode_count = max(valid.items(), key=lambda kv: (kv[1], -kv[0]))
    vmin, vmax = min(fvals.values()), max(fvals.values())
    # rational-lattice check: frequency = count_wet / count_clear
    floats = array.array("f")
    floats.frombytes(grid)
    if sys.byteorder != "little":
        floats.byteswap()
    tested = hits = 0
    dens = []
    for i in range(0, n, RATIONAL_STRIDE):
        v = floats[i]
        if v != v or v in (0.0, 1.0):
            continue
        tested += 1
        fr = Fraction(v).limit_denominator(RATIONAL_MAX_DEN)
        if struct.unpack("<f", struct.pack("<f", fr.numerator / fr.denominator))[0] == v:
            hits += 1
            dens.append(fr.denominator)
    return {
        "nan_share": round(nan / n, 6), "nan_count": nan, "valid_count": n - nan,
        "valid_min": vmin, "valid_max": vmax, "distinct_valid_values": len(valid),
        "zero_share": round(valid.get(0, 0) / n, 6), "one_share": round(valid.get(0x3F800000, 0) / n, 6),
        "mode_value": fvals[mode_bits], "mode_share": round(mode_count / n, 6), "band_mode_shares": band_mode,
        "valid_mean": round(sum(fvals[k] * v for k, v in valid.items()) / (n - nan), 6),
        "rational_tested": tested, "rational_share": round(hits / tested, 6) if tested else 1.0,
        "rational_median_denominator": statistics.median(dens) if dens else None,
    }


def check_policy(name: str, st: dict) -> None:
    if st["nan_share"] > MAX_NAN_SHARE:
        raise SystemExit(f"{name}: NaN share {st['nan_share']} > {MAX_NAN_SHARE}")
    if st["valid_min"] < 0.0 or st["valid_max"] > 1.0:
        raise SystemExit(f"{name}: valid values outside [0, 1]: {st['valid_min']}..{st['valid_max']}")
    if st["mode_share"] > MAX_MODE_SHARE or max(st["band_mode_shares"]) > MAX_BAND_MODE_SHARE:
        raise SystemExit(f"{name}: dominant value {st['mode_value']} share {st['mode_share']} "
                         f"(bands {st['band_mode_shares']}) exceeds {MAX_MODE_SHARE}/{MAX_BAND_MODE_SHARE}")
    if st["distinct_valid_values"] < MIN_DISTINCT:
        raise SystemExit(f"{name}: only {st['distinct_valid_values']} distinct values")
    if st["rational_share"] < MIN_RATIONAL_SHARE:
        raise SystemExit(f"{name}: rational-lattice share {st['rational_share']} < {MIN_RATIONAL_SHARE}")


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
        width, height, grid = wofs_cog.decode(data)
        if (width, height) != (SIDE, SIDE):
            raise SystemExit(f"{src.name}: decoded {width}x{height}")
        st = grid_stats(grid)
        check_policy(src.name, st)
        digest = hashlib.sha256(grid).hexdigest()
        if digest in digests:
            raise SystemExit(f"{src.name}: duplicate decoded grid")
        digests.add(digest)
        out = out_dir / f"{tile}.f32"
        out.write_bytes(grid)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(grid), "value_count": len(grid) // 4,
            "shape": [height, width], "axes": ["y", "x"],
            "source_format": SOURCE_FORMAT, "source_field": SOURCE_FIELD, "natural_record_kind": RECORD_KIND,
            "missing_value": "NaN", "nan_count": st["nan_count"], "nan_share": st["nan_share"],
            "tile": tile, "period": "1986--P35Y", "source_url": r["url"], "source_sha1": r["sha1"],
            "sample_sha256": digest, "min": st["valid_min"], "max": st["valid_max"],
            "mode_value": st["mode_value"], "mode_share": st["mode_share"],
        })
        records.append(dict(st, tile=tile))
        print(f"sample {tile} nan={st['nan_share']:.4f} zero={st['zero_share']:.3f} one={st['one_share']:.3f} "
              f"mode={st['mode_value']:.6g}@{st['mode_share']:.3f} bands={st['band_mode_shares']} "
              f"distinct={st['distinct_valid_values']} mean={st['valid_mean']} "
              f"rational={st['rational_share']:.4f} med_den={st['rational_median_denominator']}", flush=True)

    total = sum(x["sample_size_bytes"] for x in index_rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "samples": len(index_rows), "primary_values": total // 4,
        "primary_sample_bytes": total, "per_series": {SERIES_ID: {"samples": len(index_rows), "bytes": total}},
        "nan_share_max": max(x["nan_share"] for x in index_rows),
        "mode_share_max": max(x["mode_share"] for x in index_rows),
        "records": records,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built samples={len(index_rows)} primary_bytes={total} nan_share_max={stats['nan_share_max']} "
          f"mode_share_max={stats['mode_share_max']}")


if __name__ == "__main__":
    main()
