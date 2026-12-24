#!/usr/bin/env python3
"""Emit one raw uint8 486 x 720 frame per pinned LCROSS NIR1 RAW product (local files only)."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lcross  # noqa: E402

NATURAL_RECORD_KIND = "lcross_nir1_video_frame"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_dir = args.data_dir
    download_dir = data_dir / "downloads" / lcross.DATASET_ID
    idx = download_dir / "index"
    sources = lcross.read_sources(args.recipe_dir / "sources.tsv")

    derived = lcross.select(lcross.parse_index(idx / lcross.INDEX_TAB["name"], idx / lcross.INDEX_LBL["name"]))
    if [d["product_id"] for d in derived] != [s["product_id"] for s in sources]:
        raise SystemExit("selection re-derived from the local index differs from sources.tsv")

    sample_root = data_dir / "samples" / lcross.DATASET_ID
    series_dir = sample_root / lcross.SERIES_ID
    index_dir = data_dir / "index" / lcross.DATASET_ID
    filtered_dir = data_dir / "filtered" / lcross.DATASET_ID
    for path in (sample_root, index_dir):
        if path.exists():
            shutil.rmtree(path)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows, excluded = [], []
    seen: dict[str, str] = {}
    agg = [0] * 256
    for s in sources:
        stem = s["product_id"]
        img = download_dir / "frames" / f"{stem}.IMG"
        lbl = download_dir / "frames" / f"{stem}.LBL"
        data = img.read_bytes()
        if len(data) != lcross.FRAME_BYTES:
            raise SystemExit(f"{img.name}: {len(data)} bytes; re-run download.sh")
        if s["img_sha256"] and hashlib.sha256(data).hexdigest() != s["img_sha256"]:
            raise SystemExit(f"{img.name}: SHA-256 differs from pin; re-run download.sh")
        lab_bytes = lbl.read_bytes()
        if s["lbl_sha256"] and hashlib.sha256(lab_bytes).hexdigest() != s["lbl_sha256"]:
            raise SystemExit(f"{lbl.name}: SHA-256 differs from pin; re-run download.sh")
        labmeta = lcross.check_frame_label(lcross.parse_frame_label(lab_bytes.decode("ascii")), s)
        stats = lcross.frame_stats(data)
        digest = hashlib.sha256(data).hexdigest()
        reason = lcross.excluded_reason(stats)
        if not reason and digest in seen:
            reason = f"duplicate_of_{seen[digest]}"
        if reason:
            excluded.append({"product_id": stem, "mission_phase": s["mission_phase"], "reason": reason,
                             "dominant_fraction": round(stats["dominant_fraction"], 6),
                             "distinct_values": stats["distinct_values"]})
            continue
        seen[digest] = stem
        for v in range(256):
            agg[v] += stats["histogram"][v]
        # MSB_UNSIGNED_INTEGER with 8-bit samples: byte order is irrelevant; the
        # 486 lines x 720 samples raster is written exactly as stored.
        out = series_dir / f"{stem}.u8"
        out.write_bytes(data)
        rows.append({
            "dataset_id": lcross.DATASET_ID,
            "series_id": lcross.SERIES_ID,
            "sample_path": str(out.relative_to(data_dir)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "sample_shape": [lcross.LINES, lcross.LINE_SAMPLES],
            "sample_axes": ["line", "sample"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_product": stem,
            "start_time": s["start_time"],
            "mission_phase": s["mission_phase"],
            "target_name": s["target_name"],
            **labmeta,
            "min": stats["min"],
            "max": stats["max"],
            "distinct_values": stats["distinct_values"],
            "dominant_value": stats["dominant_value"],
            "dominant_fraction": round(stats["dominant_fraction"], 6),
            "sha256": digest,
        })

    with open(index_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "dataset_id": lcross.DATASET_ID,
        "pinned_products": len(sources),
        "emitted": len(rows),
        "excluded_count": len(excluded),
        "excluded": excluded,
        "total_bytes": total,
        "value_count_per_sample": lcross.FRAME_BYTES,
        "emitted_by_phase": dict(collections.Counter(r["mission_phase"] for r in rows)),
        "excluded_by_phase": dict(collections.Counter(e["mission_phase"] for e in excluded)),
        "aggregate_histogram": agg,
        "frames_with_dominant_fraction_over_50pct": sum(1 for r in rows if r["dominant_fraction"] > 0.5),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"emitted={len(rows)} excluded={len(excluded)} total_bytes={total} "
          f"by_phase={summary['emitted_by_phase']}")
    for e in excluded:
        print(f"excluded {e['product_id']} {e['mission_phase']} {e['reason']}")
    if not rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
