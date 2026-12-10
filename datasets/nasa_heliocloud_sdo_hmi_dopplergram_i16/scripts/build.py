#!/usr/bin/env python3
"""Build the SDO/HMI Dopplergram int16 samples from the local pinned FITS files.

For every row of sources.tsv: re-check size, S3 ETag and the SHA-256 recorded by
download.sh, decode the RICE_1 tile-compressed 4096 x 4096 image (hmi_fits),
enforce the missing-value policy (BLANK -32768 kept as stored; the non-blank
count must equal header DATAVALS and MISSVALS must equal TOTVALS - DATAVALS),
sanity-check the decoded codes against the header statistics, and write the
frame whole as little-endian int16 codes (BSCALE 0.5 NOT applied).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import os
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits as H  # noqa: E402

DATASET_ID = "nasa_heliocloud_sdo_hmi_dopplergram_i16"
SERIES_ID = "hmi_v_dopplergram_code_i16"
EXPECTED_FILES = 25
MEDIAN_TOL_MS = 25.0   # median of all valid pixels vs DATAMEDN (pixels within 0.99 R_sun)
STAT_TOL_MS = 0.25     # half a code: DATAMIN/DATAMAX are pre-quantization floats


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
    raw, table, _ = H.decode_frame(blob)
    del blob
    if table["FILENAME"].strip() != fname or table["QUALITY"] != 0:
        raise SystemExit(f"{fname}: FILENAME/QUALITY mismatch")
    if int(table["DATAVALS"]) != int(src["datavals"]) or table["T_REC"] != src["t_rec"]:
        raise SystemExit(f"{fname}: header differs from pin")
    a = array("h")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    hist = Counter(a)
    blank = hist.pop(H.BLANK, 0)
    valid = H.NPIX - blank
    datavals, missvals, totvals = int(table["DATAVALS"]), int(table["MISSVALS"]), int(table["TOTVALS"])
    if valid != datavals:
        raise SystemExit(f"{fname}: non-blank pixels {valid} != DATAVALS {datavals}")
    if totvals - datavals != missvals:
        raise SystemExit(f"{fname}: MISSVALS {missvals} != TOTVALS - DATAVALS")
    keys = sorted(hist)
    lo, hi = keys[0], keys[-1]
    acc = 0
    median = None
    for k in keys:
        acc += hist[k]
        if 2 * acc >= valid:
            median = k
            break
    if lo * 0.5 > float(table["DATAMIN"]) + STAT_TOL_MS or hi * 0.5 < float(table["DATAMAX"]) - STAT_TOL_MS:
        raise SystemExit(f"{fname}: decoded range {lo}..{hi} codes does not cover DATAMIN/DATAMAX")
    if abs(median * 0.5 - float(table["DATAMEDN"])) > MEDIAN_TOL_MS:
        raise SystemExit(f"{fname}: decoded median {median * 0.5} m/s vs DATAMEDN {table['DATAMEDN']}")
    dominant = hist.most_common(1)[0][1]
    if len(hist) < 1000 or dominant > 0.01 * valid:
        raise SystemExit(f"{fname}: degenerate disk values (distinct={len(hist)}, dominant={dominant})")
    tmp = Path(out_path + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, out_path)
    return {
        "date": src["date"], "filename": fname, "t_rec": table["T_REC"], "instrume": table["INSTRUME"].strip(),
        "slot_rule": src["slot_rule"], "source_sha256": src_sha,
        "sample_sha256": hashlib.sha256(raw).hexdigest(),
        "blank_count": blank, "valid_count": valid, "missvals": missvals,
        "min_valid_code": lo, "max_valid_code": hi, "median_valid_code": median,
        "distinct_valid_codes": len(hist), "rsun_obs_arcsec": float(table["RSUN_OBS"]),
        "obs_vr_ms": float(table["OBS_VR"]), "datamedn_ms": float(table["DATAMEDN"]),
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
        jobs.append((s, str(download_dir / "fits" / s["filename"]), plan[s["filename"]], str(out_dir / f"{stem}.i16")))
    workers = max(1, min(4, os.cpu_count() or 1))
    results = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(process, jobs):
            print(f"built {res['filename']} blank={res['blank_count']} valid={res['valid_count']} "
                  f"codes={res['min_valid_code']}..{res['max_valid_code']} median={res['median_valid_code']} "
                  f"distinct={res['distinct_valid_codes']}", flush=True)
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
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.i16",
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": 2 * H.NPIX, "value_count": H.NPIX,
                "sample_shape": [H.NY, H.NX], "blank_value": H.BLANK, "bscale_ms_per_code": 0.5,
            }
            row.update(r)
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    cols = ["date", "filename", "instrume", "slot_rule", "blank_count", "valid_count", "missvals",
            "min_valid_code", "max_valid_code", "median_valid_code", "distinct_valid_codes",
            "rsun_obs_arcsec", "obs_vr_ms", "datamedn_ms"]
    with open(filt_dir / "frame_stats.tsv", "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in results:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    total = len(results) * 2 * H.NPIX
    blank_share = sum(r["blank_count"] for r in results) / (len(results) * H.NPIX)
    print(f"samples={len(results)} bytes={total} blank_share={blank_share:.4f}")


if __name__ == "__main__":
    main()
