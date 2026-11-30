#!/usr/bin/env python3
"""Build EOT20 ocean-tide amplitude samples from the local inner zip.

One sample per tidal constituent: the ``amplitude`` variable (cm, float64) of
``ocean_tides/<C>_ocean_eot20.nc``, restricted to the rows with
|latitude| <= 66 degrees (the EOT20 solution window; poleward rows are
FES2014b fill), written row-major (latitude ascending -66.0 .. 66.0, then
longitude ascending 0.0 .. 360.0 inclusive, 2881 columns) as raw
little-endian IEEE-754 binary64.  Land cells keep the source _FillValue 0.0
in place so the grid geometry is preserved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
import zipfile
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eot20_nc  # noqa: E402
from eot20_archive import CONSTITUENTS, member_name  # noqa: E402

DATASET_ID = "seanoe_eot20_ocean_tide_constituent_grids_f64"
SERIES_ID = "eot20_ocean_tide_amplitude_f64"
LAT_LIMIT = 66.0
EXPECTED_ROWS = 1057
MAX_ZERO_SHARE = 0.5


def as_f64_array(data: bytes) -> array:
    values = array("d")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array("d", values)
        values.byteswap()
    return values.tobytes()


def profile(values: array, label: str) -> dict:
    zeros = 0
    nonzero_min = math.inf
    vmax = -math.inf
    for v in values:
        if not math.isfinite(v) or v < 0.0:
            raise SystemExit(f"{label}: non-finite or negative amplitude {v!r}")
        if v == 0.0:
            zeros += 1
        else:
            if v < nonzero_min:
                nonzero_min = v
            if v > vmax:
                vmax = v
    n = len(values)
    if zeros == n:
        raise SystemExit(f"{label}: every cell is fill")
    if zeros / n > MAX_ZERO_SHARE:
        raise SystemExit(f"{label}: fill share {zeros / n:.3f} exceeds {MAX_ZERO_SHARE}")
    return {"zero_count": zeros, "zero_share": round(zeros / n, 6), "nonzero_min": nonzero_min,
            "min": 0.0 if zeros else nonzero_min, "max": vmax}


def build(inner: Path, data_root: Path, stats_path: Path) -> None:
    samples_dir = data_root / "samples" / DATASET_ID
    series_dir = samples_dir / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    series_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    window = None
    with zipfile.ZipFile(inner) as zf:
        for constituent in CONSTITUENTS:
            name = member_name(constituent)
            info = zf.getinfo(name)
            raw = zf.read(name)  # zipfile checks the member CRC-32
            decoded = eot20_nc.decode_file(raw, constituent, ("amplitude",))
            del raw
            lo, hi = eot20_nc.lat_window_rows(decoded["lat"], LAT_LIMIT)
            if hi - lo != EXPECTED_ROWS or decoded["lat"][lo] != -LAT_LIMIT or decoded["lat"][hi - 1] != LAT_LIMIT:
                raise SystemExit(f"{constituent}: unexpected latitude window rows {lo}..{hi}")
            window = (lo, hi)
            row_bytes = eot20_nc.NLON * 8
            payload = decoded["amplitude"][lo * row_bytes:hi * row_bytes]
            values = as_f64_array(payload)
            stats = profile(values, constituent)
            wrap_mismatch = sum(1 for r in range(hi - lo)
                                if values[r * eot20_nc.NLON] != values[r * eot20_nc.NLON + eot20_nc.NLON - 1])
            out_bytes = to_le_bytes(values)
            path = series_dir / f"{constituent}.f64"
            path.write_bytes(out_bytes)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(out_bytes),
                "value_count": len(values),
                "shape": [hi - lo, eot20_nc.NLON],
                "axes": ["lat", "lon"],
                "lat_first": decoded["lat"][lo],
                "lat_last": decoded["lat"][hi - 1],
                "lon_first": decoded["lon"][0],
                "lon_last": decoded["lon"][-1],
                "constituent": constituent,
                "source_member": name,
                "source_member_crc32": f"{info.CRC:08x}",
                "source_long_name": decoded["amplitude_long_name"].strip(),
                "fill_value": 0.0,
                "min": stats["min"],
                "max": stats["max"],
                "nonzero_min": stats["nonzero_min"],
                "zero_count": stats["zero_count"],
                "zero_share": stats["zero_share"],
                "lon_wrap_column_mismatches": wrap_mismatch,
                "sha256": hashlib.sha256(out_bytes).hexdigest(),
            }
            rows_out.append(row)
            print(f"sample constituent={constituent} values={len(values)} zero_share={stats['zero_share']:.4f} "
                  f"max={stats['max']:.4f} nonzero_min={stats['nonzero_min']:.6g} wrap_mismatch={wrap_mismatch}",
                  flush=True)
    tmp = index_path.with_name(index_path.name + ".tmp")
    with tmp.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(index_path)
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows_out),
        "total_size_bytes": total_bytes,
        "total_values": sum(r["value_count"] for r in rows_out),
        "lat_window_rows": list(window),
        "overall_zero_share": round(sum(r["zero_count"] for r in rows_out) / sum(r["value_count"] for r in rows_out), 6),
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in rows_out).encode()).hexdigest(),
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print("build_summary " + json.dumps(summary, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inner", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    args = parser.parse_args()
    build(args.inner, args.data_root.resolve(), args.stats)


if __name__ == "__main__":
    main()
