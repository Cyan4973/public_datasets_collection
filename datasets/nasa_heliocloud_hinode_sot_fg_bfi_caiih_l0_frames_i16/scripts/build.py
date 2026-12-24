#!/usr/bin/env python3
"""Build Hinode SOT/FG BFI Ca II H level-0 int16 frame samples from the local pinned FITS pool.

For every pinned file: re-check size, MD5 (= S3 ETag), SHA-256 (download_plan.tsv), layout,
header regime and pins (fatal on failure); decode the 2048 x 1024 big-endian int16 image;
apply the data regime (degeneracy, zero fill, dark/occulted frames); write each kept frame
whole as little-endian int16. Local files only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hinode_fg as F  # noqa: E402

DATASET_ID = "nasa_heliocloud_hinode_sot_fg_bfi_caiih_l0_frames_i16"
SERIES_ID = "hinode_sot_bfi_caiih_l0_frame_dn_i16"
MIN_KEPT = 100

METRIC_FIELDS = ["filename", "date_obs", "min", "max", "distinct", "median", "dominant_value",
                 "dominant_fraction", "zero_fraction", "negative_count", "const_rows", "kept", "reasons"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_dir
    fits_dir = root / "downloads" / DATASET_ID / "fits"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    pins = list(csv.DictReader(open(a.recipe_dir / "sources.tsv", newline=""), delimiter="\t"))
    plan_path = root / "downloads" / DATASET_ID / "download_plan.tsv"
    plan = {r["filename"]: r for r in csv.DictReader(open(plan_path, newline=""), delimiter="\t")}
    if set(plan) != {p["filename"] for p in pins}:
        raise SystemExit("download_plan.tsv does not match sources.tsv; re-run download.sh")

    metrics_rows, index_rows, kept_names = [], [], set()
    for i, pin in enumerate(pins, 1):
        name = pin["filename"]
        blob = (fits_dir / name).read_bytes()
        if len(blob) != int(pin["size_bytes"]):
            raise SystemExit(f"{name}: size mismatch")
        if hashlib.md5(blob).hexdigest() != pin["md5_etag"]:
            raise SystemExit(f"{name}: MD5 != pinned ETag")
        src_sha = hashlib.sha256(blob).hexdigest()
        if src_sha != plan[name]["sha256"]:
            raise SystemExit(f"{name}: SHA-256 != download_plan.tsv")
        h = F.check_layout(blob)
        problems = F.regime_problems(h)
        if not F.key_matches_header(pin["key"], h):
            problems.append("key timestamp != DATE_OBS")
        for field, key in (("date_obs", "DATE_OBS"), ("exptime", "EXPTIME"), ("bytecnti", "BYTECNTI")):
            if str(h.get(key, "")) != pin[field]:
                problems.append(f"{key} != pin")
        if problems:
            raise SystemExit(f"{name}: header regime problems {problems}")
        px = F.decode_pixels(blob)
        m = F.frame_metrics(px)
        reasons = F.data_problems(m)
        keep = not reasons
        metrics_rows.append({
            "filename": name, "date_obs": pin["date_obs"],
            **{k: m[k] for k in ("min", "max", "distinct", "median", "dominant_value", "negative_count", "const_rows")},
            "dominant_fraction": f"{m['dominant_fraction']:.6f}", "zero_fraction": f"{m['zero_fraction']:.6f}",
            "kept": int(keep), "reasons": " ".join(reasons),
        })
        if not keep:
            print(f"[{i}/{len(pins)}] drop {name}: {reasons}", flush=True)
            continue
        stem = name[:-len(".fits")]
        out = out_dir / f"{stem}.i16"
        data = F.to_le_bytes(px)
        tmp = out.with_suffix(".i16.tmp")
        tmp.write_bytes(data)
        tmp.replace(out)
        kept_names.add(out.name)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": F.NPIX,
            "shape": [F.NY, F.NX], "min": m["min"], "max": m["max"], "distinct": m["distinct"],
            "median": m["median"], "dominant_fraction": round(m["dominant_fraction"], 6),
            "date_obs": pin["date_obs"], "exptime_s": float(pin["exptime"]),
            "xcen": float(pin["xcen"]), "ycen": float(pin["ycen"]), "bitsppi": float(pin["bitsppi"]),
            "source_key": pin["key"], "source_sha256": src_sha,
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        print(f"[{i}/{len(pins)}] keep {name} min={m['min']} max={m['max']} distinct={m['distinct']}", flush=True)

    for stale in out_dir.glob("*"):
        if stale.name not in kept_names:
            stale.unlink()
    with open(filt_dir / "pool_metrics.tsv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=METRIC_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(metrics_rows)
    index_rows.sort(key=lambda r: r["sample_path"])
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"pinned": len(pins), "kept": len(index_rows),
             "dropped": {r["filename"]: r["reasons"] for r in metrics_rows if not r["kept"]},
             "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows)}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items()}))
    if len(index_rows) < MIN_KEPT:
        raise SystemExit(f"only {len(index_rows)} frames kept (< {MIN_KEPT})")


if __name__ == "__main__":
    main()
