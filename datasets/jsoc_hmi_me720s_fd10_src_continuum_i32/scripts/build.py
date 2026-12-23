#!/usr/bin/env python3
"""Decode the local hmi.ME_720s_fd10 src_continuum FITS files into native int32 code samples.

For every pinned record in sources.tsv, the local file
downloads/<id>/fits/<YYYYMMDD>_src_continuum.fits is decoded (hmi_fits.decode_codes:
header regime incl. BSCALE 0.1 / BZERO 0 / BLANK INT_MIN, DATASUM and HDU CHECKSUM,
RICE_1 BYTEPIX=4). Each decoded int32 code is written as a little-endian int32,
bit-for-bit (BSCALE is NOT applied; physical S0 [DN/s] = 0.1 * code), row-major in
FITS storage order (axis 1 = CCD x fastest, first FITS row first), one 4096x4096
sample file per record, in the single series src_continuum_code_i32.

Missing-value policy (mirrored in verify.py):
  * file absent or size / DATASUM / CHECKSUM different from the pin -> fatal
    (download.sh requires all 14 files);
  * FITS BLANK INT_MIN (-2147483648) is the off-limb fill of the full-disk
    inversion and is kept verbatim in place (not remapped, not dropped); it must
    occupy exactly the off-limb pixels of the pinned disk geometry (centre
    CRPIX1/2 - 1, radius R = RSUN_OBS/CDELT1 px): no non-BLANK pixel beyond
    R + 1 px, at most 0.1% BLANK inside R - 2 px, valid count within 0.2% of
    pi R^2 and within 0.1% of the record's INVNPRCS, BLANK corners (fatal otherwise);
  * non-BLANK codes <= 0 at most 0.1% of the valid pixels (fatal otherwise; kept verbatim);
  * < 10,000 distinct on-disk codes, BLANK share >= 0.80, or < 25% of on-disk codes
    above 65535 -> fatal (degenerate / hollow).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits  # noqa: E402

DATASET_ID = "jsoc_hmi_me720s_fd10_src_continuum_i32"
SERIES_ID = "src_continuum_code_i32"
EXPECTED = 14


def date_tag(t_rec: str) -> str:
    return t_rec[:10].replace(".", "")


def process(job) -> dict:
    root, src = job
    root = Path(root)
    t_rec = src["t_rec"]
    name = f"{date_tag(t_rec)}_src_continuum.fits"
    path = root / "downloads" / DATASET_ID / "fits" / name
    if not path.is_file():
        raise SystemExit(f"{name}: not downloaded; run download.sh (all {EXPECTED} files are required)")
    blob = path.read_bytes()
    if len(blob) != int(src["src_continuum_bytes"]):
        raise SystemExit(f"{name}: size {len(blob)} != pinned {src['src_continuum_bytes']}")
    codes, table = hmi_fits.decode_codes(blob)
    if str(table["DATASUM"]).strip() != src["datasum"] or str(table["CHECKSUM"]).strip() != src["checksum"]:
        raise SystemExit(f"{name}: DATASUM/CHECKSUM differ from the pin")
    st = hmi_fits.code_stats(codes, float(src["crpix1"]), float(src["crpix2"]), float(src["cdelt1"]),
                             float(src["rsun_obs"]))
    probs = hmi_fits.code_problems(st, int(src["invnprcs"]))
    if probs:
        raise SystemExit(f"{name}: " + "; ".join(probs))
    data = hmi_fits.to_le_bytes(codes)
    rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date_tag(t_rec)}.i32"
    (root / rel).write_bytes(data)
    n = len(codes)
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
        "numeric_kind": "int", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
        "width": hmi_fits.NX, "height": hmi_fits.NY, "shape": [hmi_fits.NY, hmi_fits.NX],
        "axes": ["fits_row", "fits_col"],
        "t_rec": t_rec, "target_month": src["target_month"], "segment": "src_continuum",
        "units": "DN/s", "bscale": 0.1, "bzero": 0.0, "blank": hmi_fits.BLANK,
        "quality": src["quality"], "date_processed": src["date_processed"],
        "invcodev": src["invcodev"], "codever4": src["codever4"], "calver64": src["calver64"],
        "invnprcs": int(src["invnprcs"]),
        "fits_datasum": src["datasum"], "fits_checksum": src["checksum"],
        "source_file": f"downloads/{DATASET_ID}/fits/{name}",
        "source_sha256": hashlib.sha256(blob).hexdigest(),
        "disk_radius_px": round(st["disk_radius_px"], 4),
        "blank_pixels": st["blank"],
        "valid_pixels": st["valid"],
        "blank_share": round(st["blank_share"], 6),
        "valid_over_disk_area": round(st["area_ratio"], 6),
        "nonblank_beyond_limb": st["nonblank_outside"],
        "blank_inside_limb": st["blank_inside"],
        "min_valid_code": st["min"], "max_valid_code": st["max"],
        "min": hmi_fits.BLANK if st["blank"] else st["min"], "max": st["max"],
        "mean_valid_code": round(st["mean"], 3),
        "distinct_valid_codes": st["distinct"],
        "valid_codes_above_65535": st["above_u16"],
        "nonpositive_valid_codes": st["nonpositive"],
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--jobs", type=int, default=min(7, os.cpu_count() or 1))
    a = ap.parse_args()
    root = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    fits_dir = root / "downloads" / DATASET_ID / "fits"
    sample_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    if len(sources) != EXPECTED:
        raise SystemExit(f"sources.tsv lists {len(sources)} records, expected {EXPECTED}")
    if not fits_dir.is_dir():
        raise SystemExit(f"missing {fits_dir}; run download.sh first")
    if sample_root.exists():
        shutil.rmtree(sample_root)
    (sample_root / SERIES_ID).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    with cf.ProcessPoolExecutor(max_workers=a.jobs) as ex:
        rows = list(ex.map(process, [(str(root), s) for s in sources]))
    for r in rows:
        print(f"sample {r['sample_path']} valid={r['valid_pixels']} (INVNPRCS {r['invnprcs']}) "
              f"blank_share={r['blank_share']:.4f} valid/area={r['valid_over_disk_area']} "
              f"codes={r['min_valid_code']}..{r['max_valid_code']} mean={r['mean_valid_code']} "
              f"distinct={r['distinct_valid_codes']} above65535={r['valid_codes_above_65535'] / r['valid_pixels']:.3f} "
              f"nonpos={r['nonpositive_valid_codes']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    report = {
        "series": SERIES_ID, "samples": len(rows), "bytes": sum(r["sample_size_bytes"] for r in rows),
        "blank_share_range": [min(r["blank_share"] for r in rows), max(r["blank_share"] for r in rows)],
        "valid_code_range": [min(r["min_valid_code"] for r in rows), max(r["max_valid_code"] for r in rows)],
        "mean_valid_code_by_epoch": {r["t_rec"]: r["mean_valid_code"] for r in rows},
    }
    (index_dir / "build_report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"series={SERIES_ID} samples={report['samples']} bytes={report['bytes']} "
          f"valid_code_range={report['valid_code_range']} blank_share_range={report['blank_share_range']}")
    print(f"index rows={len(rows)} -> {index_dir / 'samples.jsonl'}")


if __name__ == "__main__":
    main()
