#!/usr/bin/env python3
"""Decode the local HMI SHARP conf_disambig FITS files into uint8 samples.

For every pinned record in sources.tsv (T_REC, HARPNUM, dims) and each
segment, the local file downloads/<id>/fits/<YYYYMMDD>_harpNNNNN_<seg>.fits is
decoded (sharp_fits.decode_segment: header regime, DATASUM, HDU CHECKSUM,
RICE_1 BYTEPIX=1). Physical code = stored byte + BZERO (-128), emitted as one
uint8 per pixel, row-major in FITS storage order (axis 1 = x fastest, first
FITS row first), one sample file per (record, segment), never merged.

Missing-value policy (mirrored in verify.py):
  * segment file absent (offline / skipped by download.sh) -> sample skipped, logged;
  * any BLANK pixel (stored 0, physical -128) -> whole segment file skipped, logged;
  * native code 0 (bitmap: off-disk; conf_disambig: not disambiguated) is kept verbatim;
  * any other code outside {0,1,2,33,34} (bitmap) / {0,50,60,90} (conf_disambig) -> fatal.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharp_fits  # noqa: E402

DATASET_ID = "jsoc_hmi_sharp_patch_masks_u8"
SERIES = {"conf_disambig": "conf_disambig_u8"}  # bitmap dropped: undocumented codes 17/18/32


def date_tag(t_rec: str) -> str:
    return t_rec[:10].replace(".", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    fits_dir = root / "downloads" / DATASET_ID / "fits"
    sample_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    if not fits_dir.is_dir():
        raise SystemExit(f"missing {fits_dir}; run download.sh first")
    if sample_root.exists():
        shutil.rmtree(sample_root)
    for sid in SERIES.values():
        (sample_root / sid).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    to_u8 = bytes(((v + sharp_fits.BZERO) & 0xFF) for v in range(256))
    rows = []
    report = {sid: {"samples": 0, "bytes": 0, "skipped": [], "hist": {}} for sid in SERIES.values()}
    for n, src in enumerate(sources, 1):
        nx, ny, harp, t_rec = int(src["nx"]), int(src["ny"]), int(src["harpnum"]), src["t_rec"]
        for seg, sid in SERIES.items():
            name = f"{date_tag(t_rec)}_harp{harp:05d}_{seg}.fits"
            path = fits_dir / name
            rep = report[sid]
            if not path.is_file():
                rep["skipped"].append([name, "not_downloaded"])
                print(f"skip {name} not_downloaded")
                continue
            blob = path.read_bytes()
            if len(blob) != int(src[f"{seg}_bytes"]):
                raise SystemExit(f"{name}: size {len(blob)} != pinned {src[seg + '_bytes']}")
            stored, dx, dy, _ = sharp_fits.decode_segment(blob)
            if (dx, dy) != (nx, ny):
                raise SystemExit(f"{name}: dims {dx}x{dy} != pinned {nx}x{ny}")
            blanks = stored.count(sharp_fits.BLANK_STORED)
            if blanks:
                rep["skipped"].append([name, f"blank_pixels={blanks}"])
                print(f"skip {name} blank_pixels={blanks}")
                continue
            values = stored.translate(to_u8)
            hist = {v: values.count(v) for v in sorted(set(values))}
            bad = set(hist) - set(sharp_fits.SEGMENT_CODES[seg])
            if bad:
                raise SystemExit(f"{name}: codes outside the documented set {sorted(bad)}")
            rel = f"samples/{DATASET_ID}/{sid}/{date_tag(t_rec)}_harp{harp:05d}.u8"
            (root / rel).write_bytes(values)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(values), "value_count": len(values),
                "width": nx, "height": ny, "shape": [ny, nx], "axes": ["fits_row", "fits_col"],
                "harpnum": harp, "t_rec": t_rec, "segment": seg, "source_file": f"downloads/{DATASET_ID}/fits/{name}",
                "min": min(hist), "max": max(hist), "value_histogram": {str(k): v for k, v in hist.items()},
                "sha256": hashlib.sha256(values).hexdigest(),
            })
            rep["samples"] += 1
            rep["bytes"] += len(values)
            for k, v in hist.items():
                rep["hist"][k] = rep["hist"].get(k, 0) + v
        if n % 100 == 0:
            print(f"progress records={n}/{len(sources)}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=False) + "\n")
    for sid, rep in report.items():
        rep["value_shares"] = {str(k): round(v / rep["bytes"], 4) for k, v in sorted(rep["hist"].items())} if rep["bytes"] else {}
        rep["hist"] = {str(k): v for k, v in sorted(rep["hist"].items())}
        print(f"series={sid} samples={rep['samples']} bytes={rep['bytes']} skipped={len(rep['skipped'])} "
              f"value_shares={rep['value_shares']}")
    (index_dir / "build_report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"index rows={len(rows)} -> {index_dir / 'samples.jsonl'}")


if __name__ == "__main__":
    main()
