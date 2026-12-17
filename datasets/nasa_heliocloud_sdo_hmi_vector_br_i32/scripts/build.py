#!/usr/bin/env python3
"""Build the SDO/HMI Br int32 samples from the local pinned FITS files.

For every row of sources.tsv: re-check size, S3 ETag and the SHA-256 recorded by
download.sh, check the header regime and DATASUM, Rice-decode the RICE_1
tile-compressed 4096 x 4096 int32 image one row (tile) at a time while
streaming the rows to the output file (bounded memory), enforce the
missing-value policy (BLANK -2147483648 kept as stored; the valid area must be
the solar disk: 0.97..1.002 x pi (RSUN_OBS/0.5)^2 pixels; verify.py adds the
per-row geometry check), sanity-check the decoded codes against the header
statistics, and write the frame whole as little-endian int32 codes (BSCALE 0.01
NOT applied). Also records width-usage statistics (share of valid codes outside
the int16 range, max |code|).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import math
import os
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits as H  # noqa: E402

DATASET_ID = "nasa_heliocloud_sdo_hmi_vector_br_i32"
SERIES_ID = "hmi_br_radial_field_code_i32"
EXPECTED_FILES = 13
BSCALE = 0.01
STAT_TOL_G = 0.01      # one code: DATAMIN/DATAMAX are pre-quantization floats
MEDIAN_TOL_G = 5.0     # median of all valid pixels vs DATAMEDN
AREA_LO, AREA_HI = 0.97, 1.002


def load_sources(recipe_dir: Path) -> list[dict]:
    rows = list(csv.DictReader(open(recipe_dir / "sources.tsv", newline=""), delimiter="\t"))
    if len(rows) != EXPECTED_FILES or len({r["filename"] for r in rows}) != EXPECTED_FILES:
        raise SystemExit("sources.tsv: unexpected row count or duplicate filenames")
    return rows


def load_plan(download_dir: Path) -> dict[str, str]:
    plan = download_dir / "download_plan.tsv"
    if not plan.is_file():
        raise SystemExit(f"missing {plan}; run download.sh first")
    return {r["filename"]: r["sha256"] for r in csv.DictReader(open(plan, newline=""), delimiter="\t")}


def process(job) -> dict:
    src, fits_path, want_sha, out_path = job
    blob = Path(fits_path).read_bytes()
    fname = src["filename"]
    if len(blob) != int(src["size_bytes"]):
        raise SystemExit(f"{fname}: size mismatch")
    src_sha = hashlib.sha256(blob).hexdigest()
    if src_sha != want_sha:
        raise SystemExit(f"{fname}: SHA-256 {src_sha} != download_plan {want_sha}")
    if not H.etag_matches(blob, src["etag"]):
        raise SystemExit(f"{fname}: ETag mismatch")
    rows = H.iter_rows(blob)
    table, _ = next(rows)
    if table["FILENAME"].strip().lower() != fname.lower() or table["QUALITY"] != 0:
        raise SystemExit(f"{fname}: FILENAME/QUALITY mismatch")
    if table["T_REC"] != src["t_rec"] or str(table["DATASUM"]).strip() != src["datasum"]:
        raise SystemExit(f"{fname}: header differs from pin")
    hist: Counter = Counter()
    sha = hashlib.sha256()
    tmp = Path(out_path + ".tmp")
    nrows = 0
    with open(tmp, "wb") as fh:
        for _, raw in rows:
            fh.write(raw)
            sha.update(raw)
            a = array("i")
            a.frombytes(raw)
            if sys.byteorder != "little":
                a.byteswap()
            hist.update(a)
            nrows += 1
    del blob
    if nrows != H.NY or tmp.stat().st_size != 4 * H.NPIX:
        tmp.unlink()
        raise SystemExit(f"{fname}: decoded {nrows} rows")
    blank = hist.pop(H.BLANK, 0)
    valid = H.NPIX - blank
    rsun_px = float(table["RSUN_OBS"]) / float(table["CDELT1"])
    disk_area = math.pi * rsun_px * rsun_px
    area_ratio = valid / disk_area
    problems = []
    if not (AREA_LO <= area_ratio <= AREA_HI):
        problems.append(f"valid area {valid} is {area_ratio:.4f} x disk area {disk_area:.0f}")
    keys = sorted(hist)
    lo, hi = keys[0], keys[-1]
    acc = 0
    median = None
    for k in keys:
        acc += hist[k]
        if 2 * acc >= valid:
            median = k
            break
    if lo * BSCALE > float(table["DATAMIN"]) + STAT_TOL_G or hi * BSCALE < float(table["DATAMAX"]) - STAT_TOL_G:
        problems.append(f"decoded range {lo}..{hi} codes does not cover DATAMIN/DATAMAX "
                        f"{table['DATAMIN']}/{table['DATAMAX']}")
    if abs(median * BSCALE - float(table["DATAMEDN"])) > MEDIAN_TOL_G:
        problems.append(f"decoded median {median * BSCALE} G vs DATAMEDN {table['DATAMEDN']}")
    dominant = hist.most_common(1)[0][1]
    if len(hist) < 1000 or dominant > 0.01 * valid:
        problems.append(f"degenerate disk values (distinct={len(hist)}, dominant={dominant})")
    if problems:
        tmp.unlink()
        raise SystemExit(f"{fname}: " + "; ".join(problems))
    outside16 = sum(c for k, c in hist.items() if k < -32768 or k > 32767)
    outside18 = sum(c for k, c in hist.items() if k < -131072 or k > 131071)
    os.replace(tmp, out_path)
    return {
        "date": src["date"], "filename": fname, "t_rec": table["T_REC"], "instrume": table["INSTRUME"].strip(),
        "slot_rule": src["slot_rule"], "source_sha256": src_sha, "sample_sha256": sha.hexdigest(),
        "blank_count": blank, "valid_count": valid, "valid_over_disk_area": round(area_ratio, 6),
        "min_valid_code": lo, "max_valid_code": hi, "median_valid_code": median,
        "distinct_valid_codes": len(hist), "max_abs_code": max(-lo, hi),
        "valid_outside_int16": outside16, "valid_outside_int18": outside18,
        "rsun_obs_arcsec": float(table["RSUN_OBS"]), "datamin_g": float(table["DATAMIN"]),
        "datamax_g": float(table["DATAMAX"]), "datamedn_g": float(table["DATAMEDN"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root, recipe_dir = Path(args.data_dir), Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    sources = load_sources(recipe_dir)
    plan = load_plan(download_dir)
    jobs = []
    for s in sources:
        if s["filename"] not in plan:
            raise SystemExit(f"{s['filename']}: not in download_plan.tsv")
        stem = s["filename"].removesuffix(".fits")
        jobs.append((s, str(download_dir / "fits" / s["filename"]), plan[s["filename"]], str(out_dir / f"{stem}.i32")))
    workers = max(1, min(4, os.cpu_count() or 1))
    results = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(process, jobs):
            print(f"built {res['filename']} blank={res['blank_count']} valid={res['valid_count']} "
                  f"area_ratio={res['valid_over_disk_area']} codes={res['min_valid_code']}..{res['max_valid_code']} "
                  f"median={res['median_valid_code']} distinct={res['distinct_valid_codes']} "
                  f"outside_int16={res['valid_outside_int16'] / res['valid_count']:.4%} "
                  f"outside_int18={res['valid_outside_int18'] / res['valid_count']:.4%}", flush=True)
            results.append(res)
    results.sort(key=lambda r: r["date"])
    keep = {Path(j[3]).name for j in jobs}
    for p in out_dir.iterdir():
        if p.name not in keep:
            print(f"removing stale sample {p.name}")
            p.unlink()
    with open(index_dir / "samples.jsonl.tmp", "w") as fh:
        for r in results:
            stem = r["filename"].removesuffix(".fits")
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.i32",
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": 4 * H.NPIX, "value_count": H.NPIX,
                "sample_shape": [H.NY, H.NX], "blank_value": H.BLANK, "bscale_gauss_per_code": BSCALE,
            }
            row.update(r)
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    cols = ["date", "filename", "instrume", "slot_rule", "blank_count", "valid_count", "valid_over_disk_area",
            "min_valid_code", "max_valid_code", "median_valid_code", "distinct_valid_codes", "max_abs_code",
            "valid_outside_int16", "valid_outside_int18", "rsun_obs_arcsec", "datamin_g", "datamax_g", "datamedn_g"]
    with open(filt_dir / "frame_stats.tsv", "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in results:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    total = len(results) * 4 * H.NPIX
    nvalid = sum(r["valid_count"] for r in results)
    blank_share = 1 - nvalid / (len(results) * H.NPIX)
    out16 = sum(r["valid_outside_int16"] for r in results) / nvalid
    print(f"samples={len(results)} bytes={total} blank_share={blank_share:.4f} "
          f"valid_outside_int16={out16:.4%} max_abs_code={max(r['max_abs_code'] for r in results)}")


if __name__ == "__main__":
    main()
