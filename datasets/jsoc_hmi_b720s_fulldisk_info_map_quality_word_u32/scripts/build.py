#!/usr/bin/env python3
"""Decode the local hmi.B_720s info_map FITS files into native uint32 word samples.

For every pinned record in sources.tsv, the local file
downloads/<id>/fits/<YYYYMMDD>_info_map.fits is decoded (hmi_fits.decode_words:
header regime, DATASUM and HDU CHECKSUM, RICE_1 BYTEPIX=4). Each decoded int32
word is kept bit-for-bit and written as a little-endian uint32 (two's-complement
reinterpretation, no remapping), row-major in FITS storage order (axis 1 = CCD x
fastest, first FITS row first), one 4096x4096 sample file per record, in the
single series info_map_word_u32.

Missing-value policy (mirrored in verify.py):
  * file absent or size / DATASUM / CHECKSUM different from the pin -> fatal
    (download.sh requires all 14 files);
  * FITS BLANK INT_MIN is the documented 'missing data' word 0x80000000 and is
    kept verbatim; it must occupy exactly the off-limb pixels of the pinned disk
    geometry (centre CRPIX1/2 - 1, radius RSUN_OBS/CDELT1 px): no non-missing
    pixel beyond R + 1 px, at most 0.1% missing inside R - 2 px, valid pixel
    count within 0.2% of pi R^2, missing corners (fatal otherwise);
  * bit 31 combined with other bits only as a limb-tagged missing word
    0x80000000 | class (class in {1,3,7}; the disambiguation step tagged a pixel
    the inversion left missing), kept verbatim, located R - 4 .. R + 1 px from
    the centre, at most 1000 per image; no bit outside the documented mask
    0xFF000007; disambiguation class (bits 0-2) of non-0x80000000 words in
    {0,1,3,7} (fatal otherwise);
  * modal word share >= 0.80 or < 8 distinct words -> fatal (degenerate).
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

DATASET_ID = "jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32"
SERIES_ID = "info_map_word_u32"
EXPECTED = 14


def date_tag(t_rec: str) -> str:
    return t_rec[:10].replace(".", "")


def process(job) -> dict:
    root, src = job
    root = Path(root)
    t_rec = src["t_rec"]
    name = f"{date_tag(t_rec)}_info_map.fits"
    path = root / "downloads" / DATASET_ID / "fits" / name
    if not path.is_file():
        raise SystemExit(f"{name}: not downloaded; run download.sh (all {EXPECTED} files are required)")
    blob = path.read_bytes()
    if len(blob) != int(src["info_map_bytes"]):
        raise SystemExit(f"{name}: size {len(blob)} != pinned {src['info_map_bytes']}")
    words, table = hmi_fits.decode_words(blob)
    if str(table["DATASUM"]).strip() != src["datasum"] or str(table["CHECKSUM"]).strip() != src["checksum"]:
        raise SystemExit(f"{name}: DATASUM/CHECKSUM differ from the pin")
    st = hmi_fits.word_stats(words, float(src["crpix1"]), float(src["crpix2"]), float(src["cdelt1"]),
                             float(src["rsun_obs"]))
    probs = hmi_fits.word_problems(st)
    if probs:
        raise SystemExit(f"{name}: " + "; ".join(probs))
    data = hmi_fits.to_le_bytes(words)
    rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date_tag(t_rec)}.u32"
    (root / rel).write_bytes(data)
    n = len(words)
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
        "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
        "width": hmi_fits.NX, "height": hmi_fits.NY, "shape": [hmi_fits.NY, hmi_fits.NX],
        "axes": ["fits_row", "fits_col"],
        "t_rec": t_rec, "target_month": src["target_month"], "segment": "info_map",
        "quality": src["quality"], "date_processed": src["date_processed"],
        "invcodev": src["invcodev"], "codever5": src["codever5"], "ambcodev": src["ambcodev"],
        "ambgmtry": int(src["ambgmtry"]), "ambnerod": int(src["ambnerod"]),
        "fits_datasum": src["datasum"], "fits_checksum": src["checksum"],
        "source_file": f"downloads/{DATASET_ID}/fits/{name}",
        "source_sha256": hashlib.sha256(blob).hexdigest(),
        "disk_radius_px": round(st["disk_radius_px"], 4),
        "missing_word_pixels": st["missing"],
        "valid_over_disk_area": round(st["area_ratio"], 6),
        "nonmissing_beyond_limb": st["nonmissing_outside"],
        "missing_inside_limb": st["missing_inside"],
        "limb_tagged_missing_words": st["limb_tagged"],
        "limb_tagged_dr_px": [round(d, 4) for d in st["limb_tagged_dr"]] if st["limb_tagged_dr"] else None,
        "min": st["min"], "max": st["max"],
        "distinct_words": st["distinct"],
        "modal_word": f"0x{st['modal_word']:08x}", "modal_share": round(st["modal_share"], 6),
        "bit_counts": {str(k): c for k, c in enumerate(st["bits"]) if c},
        "disambig_class_ondisk": {str(k): v for k, v in sorted(st["low3_ondisk"].items())},
        "top_nibble_ondisk": {f"0x{k:x}": v for k, v in sorted(st["top_nibble_ondisk"].items())},
        "conv_index_ondisk": {str(k): v for k, v in sorted(st["conv_index_ondisk"].items())},
        "word_histogram": {f"0x{k:08x}": v for k, v in sorted(st["hist"].items())},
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
    total_bits = [0] * 32
    total_hist: dict[str, int] = {}
    for r in rows:
        for k, c in r["bit_counts"].items():
            total_bits[int(k)] += c
        for k, c in r["word_histogram"].items():
            total_hist[k] = total_hist.get(k, 0) + c
        print(f"sample {r['sample_path']} distinct={r['distinct_words']} modal={r['modal_word']}:{r['modal_share']:.3f} "
              f"missing={r['missing_word_pixels']} valid/area={r['valid_over_disk_area']} "
              f"disambig={r['disambig_class_ondisk']} conv={r['conv_index_ondisk']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    npix = sum(r["value_count"] for r in rows)
    report = {
        "series": SERIES_ID, "samples": len(rows), "bytes": sum(r["sample_size_bytes"] for r in rows),
        "bit_shares": {str(k): round(c / npix, 6) for k, c in enumerate(total_bits) if c},
        "word_shares": {k: round(v / npix, 6) for k, v in sorted(total_hist.items(), key=lambda kv: -kv[1])},
    }
    (index_dir / "build_report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"series={SERIES_ID} samples={report['samples']} bytes={report['bytes']} bit_shares={report['bit_shares']}")
    print(f"index rows={len(rows)} -> {index_dir / 'samples.jsonl'}")


if __name__ == "__main__":
    main()
