#!/usr/bin/env python3
"""Build the FS3D VoF fraction samples from local DaRUS-3102 funsNNNN.hdf files.

Local files only.  For every row of files.tsv (timesteps 0..85 in order):
check size and md5 against the pin, walk the HDF5 structure with fs3d_h5
(fail closed), cross-check the root attribute t with the fs3d.xmf time, copy
the contiguous little-endian float64 /funs payload (1 x 1024 x 1024) byte for
byte to one sample file, and record per-sample statistics computed from the
stored values.  Writes samples/<id>/<series>/, index/<id>/samples.jsonl and
filtered/<id>/build_summary.json.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fs3d_h5  # noqa: E402

DATASET_ID = "darus_fs3d_droplet_film_impact_vof_fraction_f64"
SERIES_ID = "fs3d_symmetry_plane_vof_fraction_f64"
VALUES = 1024 * 1024
BITS_POS_ZERO = 0x0000000000000000
BITS_NEG_ZERO = 0x8000000000000000
BITS_ONE = 0x3FF0000000000000
# VoF fractions are physically in [0, 1]; tiny solver over/undershoots are
# kept unchanged and counted, anything beyond this tolerance is fatal.
RANGE_TOL = 1e-6
MIN_FRACTIONAL = 100
MIN_DISTINCT = 100


def load_rows(files_tsv: Path) -> list[dict]:
    rows = list(csv.DictReader(open(files_tsv, encoding="utf-8"), delimiter="\t"))
    if [int(r["timestep"]) for r in rows] != list(range(86)):
        raise SystemExit("FATAL: files.tsv must list timesteps 0..85 in order")
    for r in rows:
        if r["filename"] != f"funs{int(r['timestep']):04d}.hdf":
            raise SystemExit(f"FATAL: files.tsv row {r} has unexpected filename")
    return rows


def parse_xdmf(path: Path) -> list[tuple[int, float, str]]:
    text = path.read_text(encoding="ascii")
    grids = re.findall(
        r'<Grid Name="T\s+(\d+) " GridType="Uniform">\s*<Time TimeType="Single" Value="\s*([0-9.E+-]+)\s*"/>'
        r'.*?<Attribute Name="vof-function\[-\]" AttributeType="Scalar" Center="Cell">\s*'
        r'<DataItem Dimensions="\s*1 1024 1024\s*" NumberType="Float" Precision="8" Format="HDF">\s*'
        r'(funs\d{4}\.hdf):/funs', text, re.S)
    return [(int(i), float(t), f) for i, t, f in grids]


def check_xdmf(xdmf: Path, rows: list[dict]) -> None:
    grids = parse_xdmf(xdmf)
    uniform = xdmf.read_text(encoding="ascii").count('GridType="Uniform"')
    if uniform != len(grids):
        raise SystemExit(f"FATAL: fs3d.xmf has {uniform} uniform grids but {len(grids)} parse as vof-function grids")
    if len(grids) != len(rows):
        raise SystemExit(f"FATAL: fs3d.xmf lists {len(grids)} timesteps, files.tsv {len(rows)}")
    for (i, t, f), r in zip(grids, rows):
        if i != int(r["timestep"]) or f != r["filename"] or t != float(r["xdmf_time_s"]):
            raise SystemExit(f"FATAL: fs3d.xmf grid {(i, t, f)} disagrees with files.tsv row {r}")
    times = [t for _, t, _ in grids]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise SystemExit("FATAL: fs3d.xmf times are not strictly increasing")


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def value_stats(raw: bytes) -> dict:
    """Statistics of the stored float64 values (bit patterns for 0 and 1)."""
    if len(raw) != VALUES * 8:
        raise SystemExit(f"FATAL: payload has {len(raw)} bytes")
    q = array.array("Q")
    q.frombytes(raw)
    d = array.array("d")
    d.frombytes(raw)
    if sys.byteorder != "little":
        q.byteswap()
        d.byteswap()
    pos0, neg0, one = q.count(BITS_POS_ZERO), q.count(BITS_NEG_ZERO), q.count(BITS_ONE)
    frac: list[float] = []
    out_low = out_high = nonfinite = 0
    for x in d:
        if x == 0.0 or x == 1.0:
            continue
        if not math.isfinite(x):
            nonfinite += 1
        elif x < 0.0:
            out_low += 1
            frac.append(x)
        elif x > 1.0:
            out_high += 1
            frac.append(x)
        else:
            frac.append(x)
    distinct_bits = len(set(frac)) + (pos0 > 0) + (neg0 > 0) + (one > 0)
    extremes = list(frac) + ([0.0] if pos0 or neg0 else []) + ([1.0] if one else [])
    vmin = min(extremes) if extremes else None
    vmax = max(extremes) if extremes else None
    f32_exact = sum(1 for x in frac if float(array.array("f", [x])[0]) == x)
    return {
        "pos_zero_count": pos0, "neg_zero_count": neg0, "one_count": one,
        "fractional_count": len(frac), "below_zero_count": out_low, "above_one_count": out_high,
        "nonfinite_count": nonfinite, "distinct_values": distinct_bits,
        "fractional_f32_exact_count": f32_exact,
        "min": vmin, "max": vmax,
        "fractional_min": min(frac) if frac else None, "fractional_max": max(frac) if frac else None,
    }


def check_stats(name: str, st: dict) -> None:
    if st["nonfinite_count"]:
        raise SystemExit(f"FATAL: {name}: {st['nonfinite_count']} non-finite values")
    if st["min"] < -RANGE_TOL or st["max"] > 1.0 + RANGE_TOL:
        raise SystemExit(f"FATAL: {name}: values outside [0,1] beyond tolerance: min={st['min']!r} max={st['max']!r}")
    if st["pos_zero_count"] + st["neg_zero_count"] == 0 or st["one_count"] == 0:
        raise SystemExit(f"FATAL: {name}: field lacks a gas (0) or liquid (1) phase")
    if st["fractional_count"] < MIN_FRACTIONAL or st["distinct_values"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL: {name}: degenerate interface ({st['fractional_count']} fractional, {st['distinct_values']} distinct)")


def build(recipe: Path, data_root: Path) -> None:
    rows = load_rows(recipe / "files.tsv")
    dl = data_root / "downloads" / DATASET_ID
    check_xdmf(dl / "fs3d.xmf", rows)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for p in (out_dir, idx_dir, flt_dir):
        p.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()

    index_rows = []
    seen_sha: dict[str, str] = {}
    agg = {"values": 0, "pos_zero": 0, "neg_zero": 0, "one": 0, "fractional": 0, "below_zero": 0, "above_one": 0}
    for r in rows:
        src = dl / "funs" / r["filename"]
        if not src.is_file() or src.stat().st_size != int(r["size_bytes"]):
            raise SystemExit(f"FATAL: missing or wrong-size source {src}")
        md5 = md5_file(src)
        if md5 != r["md5"]:
            raise SystemExit(f"FATAL: {src.name}: md5 {md5} != pinned {r['md5']}")
        try:
            info, raw = fs3d_h5.payload(src)
        except fs3d_h5.H5Error as exc:
            raise SystemExit(f"FATAL: {src.name}: {exc}")
        t_attr = info["root_attrs"]["t"]
        if not fs3d_h5.times_agree(t_attr, float(r["xdmf_time_s"])):
            raise SystemExit(f"FATAL: {src.name}: t={t_attr!r} vs fs3d.xmf {r['xdmf_time_s']}")
        st = value_stats(raw)
        check_stats(src.name, st)
        sha = hashlib.sha256(raw).hexdigest()
        if sha in seen_sha:
            raise SystemExit(f"FATAL: {src.name} duplicates {seen_sha[sha]}")
        seen_sha[sha] = src.name
        name = f"funs{int(r['timestep']):04d}.f64le.bin"
        tmp = out_dir / (name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, out_dir / name)
        zeros = st["pos_zero_count"] + st["neg_zero_count"]
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(raw), "value_count": VALUES,
            "shape": [1, 1024, 1024], "axes": ["z_slice", "y_wall_normal", "x_radial_from_symmetry_plane"],
            "timestep": int(r["timestep"]), "time_s": t_attr, "xdmf_time_s": r["xdmf_time_s"],
            "nr_cycle": info["root_attrs"]["nr_cycle"],
            "source_file": r["filename"], "source_file_id": int(r["file_id"]), "source_md5": r["md5"],
            "source_hdf5_dataset": "/funs", "source_data_offset": info["data_address"],
            "sha256": sha, "min": st["min"], "max": st["max"],
            "zero_count": zeros, "neg_zero_count": st["neg_zero_count"], "one_count": st["one_count"],
            "fractional_count": st["fractional_count"], "below_zero_count": st["below_zero_count"],
            "above_one_count": st["above_one_count"], "distinct_values": st["distinct_values"],
            "fractional_f32_exact_count": st["fractional_f32_exact_count"],
            "zero_share": round(zeros / VALUES, 6), "one_share": round(st["one_count"] / VALUES, 6),
        }
        index_rows.append(row)
        agg["values"] += VALUES
        agg["pos_zero"] += st["pos_zero_count"]
        agg["neg_zero"] += st["neg_zero_count"]
        agg["one"] += st["one_count"]
        agg["fractional"] += st["fractional_count"]
        agg["below_zero"] += st["below_zero_count"]
        agg["above_one"] += st["above_one_count"]
        print(f"[{int(r['timestep']) + 1}/{len(rows)}] {name} t={t_attr:.6e} cycle={row['nr_cycle']} "
              f"zero={row['zero_share']:.4f} one={row['one_share']:.4f} frac={st['fractional_count']} "
              f"distinct={st['distinct_values']} min={st['min']!r} max={st['max']!r}", flush=True)

    tmp = idx_dir / "samples.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    zeros = agg["pos_zero"] + agg["neg_zero"]
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
        "total_values": agg["values"], "total_size_bytes": agg["values"] * 8,
        "zero_count": zeros, "neg_zero_count": agg["neg_zero"], "one_count": agg["one"],
        "fractional_count": agg["fractional"], "below_zero_count": agg["below_zero"], "above_one_count": agg["above_one"],
        "zero_share": zeros / agg["values"], "one_share": agg["one"] / agg["values"],
        "fractional_share": agg["fractional"] / agg["values"],
        "per_sample_zero_share_range": [min(r["zero_share"] for r in index_rows), max(r["zero_share"] for r in index_rows)],
        "per_sample_one_share_range": [min(r["one_share"] for r in index_rows), max(r["one_share"] for r in index_rows)],
        "per_sample_fractional_range": [min(r["fractional_count"] for r in index_rows), max(r["fractional_count"] for r in index_rows)],
        "global_min": min(r["min"] for r in index_rows), "global_max": max(r["max"] for r in index_rows),
    }
    (flt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(summary))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    build(a.recipe, a.data_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
