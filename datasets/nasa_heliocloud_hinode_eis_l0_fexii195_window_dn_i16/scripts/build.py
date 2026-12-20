#!/usr/bin/env python3
"""Decode the Fe XII 195 window of every pinned EIS level-0 file into one LE int16 sample.

One sample per FITS file (one study/raster execution): the window column of every
BINTABLE row (exposure) in row order, each row in FITS order (wavelength fastest,
then slit pixel). Values are copied unchanged (big-endian -> little-endian only).

Value policy (verify.py applies the same rule independently):
  * any value < 0 or > 16383 (14-bit ADC)          -> fatal (structural error)
  * any value == 0 (telemetry dropout fill, e.g. a  -> the whole file is dropped and
    missing exposure row)                              logged in ingest_stats.json
  * kept samples must have median >= 400 DN (CCD pedestal present), >= 64 distinct
    values and max > median                          -> otherwise fatal
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eis_fits  # noqa: E402

DATASET_ID = "nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16"
SERIES_ID = "eis_l0_fexii195_window_dn_i16"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    pins = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    dl = data / "downloads" / DATASET_ID / "fits"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt_dir = data / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()

    index_rows = []
    dropped = []
    for n, pin in enumerate(pins, 1):
        src = dl / pin["filename"]
        if not src.is_file():
            raise SystemExit(f"missing download {src}; run download.sh")
        it = eis_fits.iter_window_rows(str(src))
        _p, _t, info = next(it)
        for k in ("ttype", "tdim", "stud_acr", "date_obs"):
            if info[k] != pin[k]:
                raise SystemExit(f"{pin['filename']}: {k} {info[k]!r} != pinned {pin[k]!r}")
        vals = array.array("h")
        for row in it:
            a = array.array("h", row)
            if sys.byteorder == "little":
                a.byteswap()
            vals.extend(a)
        expect = info["naxis2"] * info["width_px"] * info["height_px"]
        if len(vals) != expect:
            raise SystemExit(f"{pin['filename']}: {len(vals)} values != {expect}")
        lo, hi = min(vals), max(vals)
        if lo < 0 or hi > eis_fits.ADC_MAX:
            raise SystemExit(f"{pin['filename']}: value range {lo}..{hi} outside 0..16383")
        zeros = vals.count(0)
        if zeros:
            zero_rows = sum(1 for r in range(info["naxis2"])
                            if not any(vals[r * info["width_px"] * info["height_px"]:(r + 1) * info["width_px"] * info["height_px"]]))
            dropped.append({"filename": pin["filename"], "zero_values": zeros, "all_zero_rows": zero_rows,
                            "rows": info["naxis2"]})
            print(f"drop {pin['filename']} zero_values={zeros} all_zero_rows={zero_rows}/{info['naxis2']}", flush=True)
            continue
        srt = sorted(vals)
        med = srt[len(srt) // 2]
        distinct = len(set(vals))
        if med < 400 or distinct < 64 or hi <= med:
            raise SystemExit(f"{pin['filename']}: degenerate (median {med}, distinct {distinct}, max {hi})")
        if sys.byteorder != "little":
            vals.byteswap()
        payload = vals.tobytes()
        stem = pin["filename"][: -len(".fits.gz")]
        out = out_dir / f"{stem}.i16"
        out.write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data)),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(vals),
            "shape": [info["naxis2"], info["height_px"], info["width_px"]],
            "axes": ["exposure_row", "slit_pixel_y", "wavelength_pixel"],
            "min": lo, "max": hi, "median": med, "distinct_values": distinct,
            "saturated_16383": vals.count(eis_fits.ADC_MAX),
            "source_key": pin["key"], "source_ttype": info["ttype"], "stud_acr": info["stud_acr"],
            "date_obs": info["date_obs"], "fmir_ss": info["fmir_ss"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        if n % 10 == 0:
            print(f"progress {n}/{len(pins)} kept={len(index_rows)} dropped={len(dropped)}", flush=True)

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "pinned_files": len(pins), "samples": len(index_rows), "dropped": dropped,
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2] if index_rows else 0,
        "years": dict(sorted(collections.Counter(r["date_obs"][:4] for r in index_rows).items())),
        "studies": len({r["stud_acr"] for r in index_rows}),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped"}, indent=1))
    print(f"dropped_files={len(dropped)}")
    if not index_rows:
        raise SystemExit("no samples")
    return 0


if __name__ == "__main__":
    sys.exit(main())
