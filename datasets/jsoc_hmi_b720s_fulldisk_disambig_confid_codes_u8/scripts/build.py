#!/usr/bin/env python3
"""Decode the local hmi.B_720s confid_map FITS files into uint8 samples.

For every pinned record in sources.tsv, the local file
downloads/<id>/fits/<YYYYMMDD>_<seg>.fits is decoded (hmi_fits.decode_segment:
header regime, DATASUM, HDU CHECKSUM, RICE_1 BYTEPIX=1). Physical code =
stored byte + BZERO (-128), emitted as one uint8 per pixel, row-major in FITS
storage order (axis 1 = CCD x fastest, first FITS row first), one 4096x4096
sample file per record, in the single series confid_map_u8. (The disambig
segment was dropped at judge review: a packed word of three boolean flip
flags, one of them pseudo-random by design; hmi_fits.py keeps generic
segment support only.)

Missing-value policy (mirrored in verify.py):
  * segment file absent -> fatal (download.sh requires all 21 files);
  * any BLANK pixel (stored 0, physical -128) -> whole segment file skipped and
    logged (verify.py then fails the scope check, since all 21 epochs are claimed);
  * off-disk pixels carry the native documented code 6 (missing input Stokes)
    and are kept verbatim; the four image corners must be 6 (fatal otherwise);
  * any code outside 0..6 -> fatal.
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
import hmi_fits  # noqa: E402

DATASET_ID = "jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8"
SERIES = {"confid_map": "confid_map_u8"}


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

    rows = []
    report = {sid: {"samples": 0, "bytes": 0, "skipped": [], "hist": {}} for sid in SERIES.values()}
    for src in sources:
        t_rec = src["t_rec"]
        for seg, sid in SERIES.items():
            name = f"{date_tag(t_rec)}_{seg}.fits"
            path = fits_dir / name
            rep = report[sid]
            if not path.is_file():
                raise SystemExit(f"{name}: not downloaded; run download.sh (all 21 files are required)")
            blob = path.read_bytes()
            if len(blob) != int(src[f"{seg}_bytes"]):
                raise SystemExit(f"{name}: size {len(blob)} != pinned {src[seg + '_bytes']}")
            stored, nx, ny, _ = hmi_fits.decode_segment(blob)
            if (nx, ny) != (hmi_fits.NX, hmi_fits.NY):
                raise SystemExit(f"{name}: dims {nx}x{ny} != 4096x4096")
            blanks = stored.count(hmi_fits.BLANK_STORED)
            if blanks:
                rep["skipped"].append([name, f"blank_pixels={blanks}"])
                print(f"skip {name} blank_pixels={blanks}")
                continue
            values = hmi_fits.to_physical_u8(stored)
            hist = {v: values.count(v) for v in sorted(set(values))}
            bad = set(hist) - set(hmi_fits.SEGMENT_CODES[seg])
            if bad:
                raise SystemExit(f"{name}: undocumented codes {sorted(bad)}")
            corners = hmi_fits.corner_values(values, nx, ny)
            if corners != {hmi_fits.OFF_DISK_CODE[seg]}:
                raise SystemExit(f"{name}: corner (off-disk) codes {sorted(corners)}")
            rel = f"samples/{DATASET_ID}/{sid}/{date_tag(t_rec)}.u8"
            (root / rel).write_bytes(values)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(values), "value_count": len(values),
                "width": nx, "height": ny, "shape": [ny, nx], "axes": ["fits_row", "fits_col"],
                "t_rec": t_rec, "target_month": src["target_month"], "segment": seg,
                "quality": src["quality"], "date_processed": src["date_processed"],
                "invcodev": src["invcodev"], "ambcodev": src["ambcodev"], "codever5": src["codever5"],
                "ambgmtry": int(src["ambgmtry"]), "ambnerod": int(src["ambnerod"]),
                "source_file": f"downloads/{DATASET_ID}/fits/{name}",
                "min": min(hist), "max": max(hist), "value_histogram": {str(k): v for k, v in hist.items()},
                "sha256": hashlib.sha256(values).hexdigest(),
            })
            rep["samples"] += 1
            rep["bytes"] += len(values)
            for k, v in hist.items():
                rep["hist"][k] = rep["hist"].get(k, 0) + v
            print(f"sample {rel} hist={hist}")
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
