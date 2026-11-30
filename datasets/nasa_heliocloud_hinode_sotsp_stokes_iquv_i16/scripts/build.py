#!/usr/bin/env python3
"""Build little-endian int16 Stokes IQUV cubes from the pinned local Hinode SOT/SP slit files.

One sample per HAO level-1 slit FITS file: the whole primary data cube, FITS order
[Stokes 4][slit pixel 384][wavelength 112] (wavelength fastest), unscaled int16.
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import hashlib
import json
import multiprocessing as mp
import os
import sys
from array import array
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sp_fits  # noqa: E402

DATASET_ID = "nasa_heliocloud_hinode_sotsp_stokes_iquv_i16"
SERIES_ID = "sotsp_l1_stokes_iquv_i16"
EXPECTED_FILES = 1496
EXPECTED_MAPS = 10
PLANE = sp_fits.NX * sp_fits.NY
# Degeneracy / sanity policy (verify.py applies the same thresholds independently).
MIN_DISTINCT_PER_PLANE = 64
MIN_I_MEDIAN = 1000
MAX_ABS_QUV_MEDIAN = 20
# nominal fast-map step cadence is 3.79 s; realized max 5.28 s. Larger = interrupted map.
MAX_STEP_GAP_S = 6.0


def plane_stats(vals) -> dict:
    s = sorted(vals)
    n = len(s)
    return {"min": s[0], "median": s[n // 2], "max": s[-1], "distinct": len(set(s)),
            "mean": round(sum(s) / n, 3)}


def process(task: tuple) -> dict:
    pin, fits_path, out_path, data_root = task
    blob = Path(fits_path).read_bytes()
    name = pin["filename"]
    if len(blob) != int(pin["size_bytes"]):
        raise SystemExit(f"{name}: size mismatch")
    if hashlib.md5(blob).hexdigest() != pin["md5_etag"]:
        raise SystemExit(f"{name}: MD5 mismatch")
    if base64.b64encode(hashlib.sha1(blob).digest()).decode() != pin["sha1_b64"]:
        raise SystemExit(f"{name}: SHA-1 mismatch")
    prim, data_start, _ = sp_fits.walk(blob)
    probs = sp_fits.regime_problems(prim)
    if probs:
        raise SystemExit(f"{name}: regime: {probs}")
    for k, col in (("SLITINDX", "slitindx"), ("NSLITPOS", "nslitpos")):
        if str(prim[k]) != pin[col]:
            raise SystemExit(f"{name}: {k} {prim[k]} != pin {pin[col]}")
    if prim["DATE_OBS"] != pin["date_obs"]:
        raise SystemExit(f"{name}: DATE_OBS mismatch")
    cube = sp_fits.decode_cube(blob, data_start)
    stats = {s: plane_stats(cube[i * PLANE:(i + 1) * PLANE]) for i, s in enumerate("IQUV")}
    if stats["I"]["min"] <= 0 or stats["I"]["median"] < MIN_I_MEDIAN:
        raise SystemExit(f"{name}: Stokes I not positive / too faint: {stats['I']}")
    for s in "QUV":
        if abs(stats[s]["median"]) > MAX_ABS_QUV_MEDIAN:
            raise SystemExit(f"{name}: Stokes {s} median {stats[s]['median']} not near 0")
    for s in "IQUV":
        if stats[s]["distinct"] < MIN_DISTINCT_PER_PLANE:
            raise SystemExit(f"{name}: Stokes {s} degenerate ({stats[s]['distinct']} distinct)")
    arr = array("h", cube)
    if sys.byteorder != "little":
        arr.byteswap()
    payload = arr.tobytes()
    assert len(payload) == sp_fits.DATA_BYTES
    out = Path(out_path)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, out)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": str(out.relative_to(data_root)),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": len(payload),
        "value_count": sp_fits.NVAL,
        "sample_shape": [sp_fits.NS, sp_fits.NY, sp_fits.NX],
        "sample_axes": ["stokes_iquv", "slit_pixel_y", "wavelength"],
        "map": pin["map"],
        "source_filename": name,
        "source_key": pin["key"],
        "slitindx": int(prim["SLITINDX"]),
        "nslitpos": int(prim["NSLITPOS"]),
        "date_obs": prim["DATE_OBS"],
        "xcen": prim.get("XCEN"),
        "ycen": prim.get("YCEN"),
        "t_spccd": prim.get("T_SPCCD"),
        "min_value": min(stats[s]["min"] for s in "IQUV"),
        "max_value": max(stats[s]["max"] for s in "IQUV"),
        "stokes_stats": stats,
        "source_sha256": hashlib.sha256(blob).hexdigest(),
        "sample_sha256": hashlib.sha256(payload).hexdigest(),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    fits_dir = data_root / "downloads" / DATASET_ID / "fits"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    pins = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    if len(pins) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(pins)} rows, expected {EXPECTED_FILES}")
    by_map = defaultdict(list)
    for p in pins:
        by_map[p["map"]].append(p)
    if len(by_map) != EXPECTED_MAPS:
        raise SystemExit(f"{len(by_map)} maps, expected {EXPECTED_MAPS}")
    for m, rows in by_map.items():
        idx = [int(r["slitindx"]) for r in rows]
        ns = {int(r["nslitpos"]) for r in rows}
        if len(ns) != 1 or idx != list(range(len(rows))) or len(rows) != next(iter(ns)) // 2:
            raise SystemExit(f"map {m} is not a whole map (n={len(rows)}, NSLITPOS={ns})")
        times = [dt.datetime.fromisoformat(r["date_obs"]) for r in rows]
        gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
        if min(gaps) <= 0 or max(gaps) > MAX_STEP_GAP_S:
            raise SystemExit(f"map {m}: slit-step gaps {min(gaps):.2f}..{max(gaps):.2f} s (data gap)")

    tasks = []
    for p in pins:
        src = fits_dir / p["filename"]
        if not src.is_file():
            raise SystemExit(f"missing local file {src}; run download.sh")
        stem = p["filename"].removesuffix(".fits")
        tasks.append((p, str(src), str(out_dir / f"{p['map']}__{stem}.i16"), str(data_root)))
    with mp.Pool(min(8, os.cpu_count() or 1)) as pool:
        rows = pool.map(process, tasks, chunksize=8)

    keep = {Path(r["sample_path"]).name for r in rows}
    for f in out_dir.iterdir():
        if f.name not in keep:
            print(f"removing stale sample {f.name}")
            f.unlink()

    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")

    total = sum(r["sample_size_bytes"] for r in rows)
    per_map = {m: len(v) for m, v in sorted(by_map.items())}
    i_med = sorted(r["stokes_stats"]["I"]["median"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
        "total_size_bytes": total, "value_count": sum(r["value_count"] for r in rows),
        "maps": per_map,
        "global_min": min(r["min_value"] for r in rows), "global_max": max(r["max_value"] for r in rows),
        "stokes_I_median_range": [i_med[0], i_med[-1]],
        "stokes_I_min_min": min(r["stokes_stats"]["I"]["min"] for r in rows),
        "stokes_I_max_max": max(r["stokes_stats"]["I"]["max"] for r in rows),
        **{f"stokes_{s}_range": [min(r["stokes_stats"][s]["min"] for r in rows),
                                 max(r["stokes_stats"][s]["max"] for r in rows)] for s in "QUV"},
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
