#!/usr/bin/env python3
"""Emit one little-endian uint32 DQ flag-word image (2048 x 2048) per pinned NIRCam SW rate file."""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_payload as cp  # noqa: E402
import jwst_dq as jd  # noqa: E402

NATURAL_RECORD_KIND = "jwst_nircam_sw_full_frame_exposure_rate_dq_image"
SAMPLE_AXES = ["dms_row_y", "dms_column_x"]
EXPECTED_SOURCES = 48
MIN_DISTINCT = 8


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    data = args.data_dir
    sources = jd.read_sources(args.recipe_dir / "sources.tsv")
    if len(sources) != EXPECTED_SOURCES:
        raise SystemExit(f"expected {EXPECTED_SOURCES} sources, found {len(sources)}")
    download_dir = data / "downloads" / jd.DATASET_ID
    plan_path = download_dir / "download_plan.tsv"
    if not plan_path.is_file():
        raise SystemExit(f"missing {plan_path}; run download.sh first")
    with plan_path.open(encoding="utf-8", newline="") as h:
        plan = {r["filename"]: r for r in csv.DictReader(h, delimiter="\t")}
    sample_root = data / "samples" / jd.DATASET_ID
    series_dir = sample_root / jd.SERIES_ID
    index_dir = data / "index" / jd.DATASET_ID
    filtered_dir = data / "filtered" / jd.DATASET_ID
    for path in (sample_root, index_dir):
        if path.exists():
            shutil.rmtree(path)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows, seen = [], {}
    aggregate = hashlib.sha256()
    for src in sources:
        name = src["filename"]
        piece_dir = download_dir / "pieces" / name[:-len(".fits")]
        if not (piece_dir / "dq.bin").is_file():
            raise SystemExit(f"missing local pieces for {name}; run download.sh first")
        try:
            pieces, dq = cp.load_pieces(piece_dir, src)
            layout = cp.check_layout(pieces, src)
        except jd.DQError as exc:
            raise SystemExit(f"{name}: {exc}") from exc
        digest = hashlib.sha256(dq).hexdigest()
        if name not in plan or plan[name]["dq_piece_sha256"] != digest:
            raise SystemExit(f"{name}: DQ piece SHA-256 {digest} differs from download_plan.tsv")
        if src.get("dq_sha256") and src["dq_sha256"] != digest:
            raise SystemExit(f"{name}: DQ piece SHA-256 {digest} != frozen pin {src['dq_sha256']}")
        hlen = layout["dq"]["header_len"]
        sample = jd.decode_dq_le(dq[hlen:hlen + jd.DQ_BYTES])
        words = array("I")
        words.frombytes(sample)
        if sys.byteorder == "big":
            words.byteswap()
        try:
            sem = cp.dq_semantics(words)
        except jd.DQError as exc:
            raise SystemExit(f"{name}: {exc}") from exc
        counts = collections.Counter(words)
        if len(counts) < MIN_DISTINCT:
            raise SystemExit(f"{name}: only {len(counts)} distinct DQ words")
        bits = [sum(c for w, c in counts.items() if w >> k & 1) for k in range(32)]
        sha = hashlib.sha256(sample).hexdigest()
        if sha in seen:
            raise SystemExit(f"{name}: identical to {seen[sha]}")
        seen[sha] = name
        stem = name[:-len("_rate.fits")]
        out = series_dir / f"{stem}.u32"
        tmp = out.with_suffix(".u32.part")
        tmp.write_bytes(sample)
        tmp.rename(out)
        aggregate.update(sha.encode("ascii"))
        primary = layout["primary"]
        rows.append({
            "dataset_id": jd.DATASET_ID,
            "series_id": jd.SERIES_ID,
            "sample_path": str(out.relative_to(data)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 4,
            "role": "primary",
            "sample_shape": [jd.NPIX, jd.NPIX],
            "sample_axes": SAMPLE_AXES,
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_file": name,
            "source_url": src["url"],
            "program": primary["PROGRAM"],
            "observation": primary["OBSERVTN"],
            "visit": primary["VISIT"],
            "detector": primary["DETECTOR"],
            "filter": primary["FILTER"],
            "pupil": primary["PUPIL"],
            "readpatt": primary.get("READPATT", ""),
            "ngroups": int(primary.get("NGROUPS", "0")),
            "nints": int(primary.get("NINTS", "0")),
            "effexptm": float(primary.get("EFFEXPTM", "0")),
            "date_obs": primary.get("DATE-OBS", ""),
            "cal_ver": primary.get("CAL_VER", ""),
            "crds_ctx": primary.get("CRDS_CTX", ""),
            "minimum": sem["minimum"],
            "maximum": sem["maximum"],
            "distinct_values": len(counts),
            "zero_count": counts.get(0, 0),
            "zero_fraction": round(sem["zero_fraction"], 6),
            "bit_counts": bits,
            "sha256": sha,
        })
        print(f"emitted {stem} det={primary['DETECTOR']} filt={primary['FILTER']} eff={primary.get('EFFEXPTM')} "
              f"zero={sem['zero_fraction']:.4f} jump={bits[2] / len(words):.4f} distinct={len(counts)} "
              f"max={sem['maximum']}")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as h:
        for row in rows:
            h.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    zf = sorted(r["zero_fraction"] for r in rows)
    summary = {
        "dataset_id": jd.DATASET_ID, "series_id": jd.SERIES_ID, "sample_count": len(rows),
        "total_size_bytes": total, "aggregate_sample_sha256": aggregate.hexdigest(),
        "zero_fraction": {"min": zf[0], "median": zf[len(zf) // 2], "max": zf[-1]},
        "detectors": dict(collections.Counter(r["detector"] for r in rows)),
        "filters": dict(collections.Counter(r["filter"] for r in rows)),
        "programs": len({r["program"] for r in rows}),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"build summary {json.dumps(summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
