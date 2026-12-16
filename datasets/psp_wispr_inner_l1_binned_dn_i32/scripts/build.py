#!/usr/bin/env python3
"""Build WISPR-Inner L1 int32 samples from the pinned local FITS files (no network).

For every row of sources.tsv: re-check size, SHA-256 against download_plan.tsv, MD5 against
the pinned ETag, and the full header/payload checks of check_payload.check_blob; measure the
decoded frame; keep it unless it is degenerate (see DATA CHECKS); write the 960 x 1024 image
unchanged (big-endian -> little-endian int32, FITS row order, x fastest) to
samples/<id>/<series>/<stem>.i32 and one index row to index/<id>/samples.jsonl.

DATA CHECKS (a failing frame is dropped and listed in filtered/<id>/pool_metrics.tsv):
  dominant value share <= MAX_DOMINANT_SHARE, distinct values >= MIN_DISTINCT,
  no constant row or column, longest run of identical consecutive pixels < MAX_RUN,
  pixels at DSATVAL <= MAX_SATURATED_SHARE.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wispr_fits as W  # noqa: E402
from check_payload import check_blob  # noqa: E402

SERIES_ID = "wispr_inner_l1_binned_dn_i32"
MAX_DOMINANT_SHARE = 0.005
MIN_DISTINCT = 10000
MAX_RUN = 64
MAX_SATURATED_SHARE = 0.01
MIN_KEPT = 120
MIN_KEPT_PER_ENCOUNTER = 10


def longest_run(px) -> int:
    best = run = 1
    prev = px[0]
    for v in px[1:]:
        if v == prev:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
            prev = v
    return best


def metrics(px) -> dict:
    n = len(px)
    counts = collections.Counter(px)
    dom_val, dom_n = counts.most_common(1)[0]
    const_rows = sum(1 for y in range(W.NY) if len(set(px[y * W.NX:(y + 1) * W.NX])) == 1)
    const_cols = sum(1 for x in range(W.NX) if len(set(px[x::W.NX])) == 1)
    gt16 = sum(c for v, c in counts.items() if v > 65535)
    gt15 = sum(c for v, c in counts.items() if v > 32767)
    return {
        "min": min(px), "max": max(px), "distinct_values": len(counts),
        "dominant_value": dom_val, "dominant_share": round(dom_n / n, 6),
        "constant_rows": const_rows, "constant_cols": const_cols,
        "longest_run": longest_run(px), "saturated_share": round(counts.get(W.DSATVAL, 0) / n, 6),
        "frac_gt_65535": round(gt16 / n, 6), "frac_gt_32767": round(gt15 / n, 6),
        "count_gt_65535": gt16,
    }


def problems_of(m: dict) -> list[str]:
    p = []
    if m["dominant_share"] > MAX_DOMINANT_SHARE:
        p.append(f"dominant value {m['dominant_value']} share {m['dominant_share']}")
    if m["distinct_values"] < MIN_DISTINCT:
        p.append(f"distinct {m['distinct_values']}")
    if m["constant_rows"] or m["constant_cols"]:
        p.append(f"constant rows/cols {m['constant_rows']}/{m['constant_cols']}")
    if m["longest_run"] >= MAX_RUN:
        p.append(f"run {m['longest_run']}")
    if m["saturated_share"] > MAX_SATURATED_SHARE:
        p.append(f"saturated {m['saturated_share']}")
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sources", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = root / "downloads" / W.DATASET_ID
    out_dir = root / "samples" / W.DATASET_ID / SERIES_ID
    idx_dir = root / "index" / W.DATASET_ID
    filt = root / "filtered" / W.DATASET_ID
    for d in (out_dir, idx_dir, filt):
        d.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(a.sources, newline=""), delimiter="\t"))
    plan = {r["filename"]: r for r in csv.DictReader(open(dl / "download_plan.tsv", newline=""), delimiter="\t")}
    if set(plan) != {r["filename"] for r in rows}:
        raise SystemExit("download_plan.tsv does not match sources.tsv; re-run download.sh")

    index, pool = [], []
    for r in rows:
        blob = (dl / "fits" / r["filename"]).read_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha != plan[r["filename"]]["sha256"]:
            raise SystemExit(f"{r['filename']}: SHA-256 differs from download_plan.tsv")
        if hashlib.md5(blob).hexdigest() != r["md5_etag"]:
            raise SystemExit(f"{r['filename']}: MD5 differs from pinned ETag")
        try:
            h, px = check_blob(blob, r)
        except ValueError as e:
            raise SystemExit(f"{r['filename']}: {e}")
        m = metrics(px)
        probs = problems_of(m)
        pool.append({"filename": r["filename"], "encounter": r["encounter"], **m,
                     "problems": "; ".join(probs)})
        stem = r["filename"][:-len(".fits")]
        target = out_dir / f"{stem}.i32"
        if probs:
            target.unlink(missing_ok=True)
            print(f"drop {r['filename']}: {'; '.join(probs)}", flush=True)
            continue
        if sys.byteorder != "little":
            px.byteswap()
        payload = px.tobytes()
        tmp = target.with_suffix(".i32.part")
        tmp.write_bytes(payload)
        os.replace(tmp, target)
        index.append({
            "dataset_id": W.DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(target.relative_to(root)),
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": W.NPIX,
            "sample_shape": [W.NY, W.NX], "sample_axes": ["image_row_y", "image_column_x"],
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
            "source_key": r["key"], "source_sha256": sha, "source_md5": r["md5_etag"],
            "encounter": r["encounter"], "date_obs": h["DATE-OBS"], "xposure": h["XPOSURE"],
            "hours_from_perihelion": float(r["hours_from_perihelion"]), "dsun_obs_m": h["DSUN_OBS"],
            "target": h.get("TARGET"), "study_id": h.get("STUDY_ID"),
            **{k: m[k] for k in ("min", "max", "distinct_values", "dominant_share", "longest_run",
                                 "frac_gt_65535", "frac_gt_32767")},
        })
        print(f"kept {r['filename']} enc={r['encounter']} max={m['max']} "
              f"frac>65535={m['frac_gt_65535']:.4f} distinct={m['distinct_values']}", flush=True)

    keep = {Path(e["sample_path"]).name for e in index}
    for p in out_dir.iterdir():
        if p.name not in keep:
            p.unlink()
    with open(filt / "pool_metrics.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, list(pool[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(pool)
    per_enc = collections.Counter(e["encounter"] for e in index)
    if len(index) < MIN_KEPT or any(per_enc.get(r["encounter"], 0) < MIN_KEPT_PER_ENCOUNTER for r in rows):
        raise SystemExit(f"too few kept frames: {len(index)} {dict(per_enc)}")
    total_vals = sum(e["value_count"] for e in index)
    stats = {
        "pinned_frames": len(rows), "kept_frames": len(index), "dropped_frames": len(rows) - len(index),
        "kept_per_encounter": dict(sorted(per_enc.items())),
        "total_values": total_vals, "total_bytes": sum(e["sample_size_bytes"] for e in index),
        "overall_frac_gt_65535": round(sum(p["count_gt_65535"] for p in pool if not p["problems"]) / total_vals, 6),
        "min_sample_frac_gt_65535": min(e["frac_gt_65535"] for e in index),
        "max_sample_frac_gt_65535": max(e["frac_gt_65535"] for e in index),
        "global_min": min(e["min"] for e in index), "global_max": max(e["max"] for e in index),
    }
    tmp = idx_dir / "samples.jsonl.part"
    with open(tmp, "w") as fh:
        for e in index:
            fh.write(json.dumps(e, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
