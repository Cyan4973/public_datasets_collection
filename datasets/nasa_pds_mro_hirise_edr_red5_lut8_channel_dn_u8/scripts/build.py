#!/usr/bin/env python3
"""Emit one raw uint8 IMAGE-object sample per pinned HiRISE RED5 channel-0 EDR (local files only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hirise  # noqa: E402

NATURAL_RECORD_KIND = "hirise_edr_red5_channel0_image_object"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_dir = args.data_dir
    sources = hirise.read_sources(args.recipe_dir / "sources.tsv")
    raw_dir = data_dir / "downloads" / hirise.DATASET_ID / "raw"

    sample_root = data_dir / "samples" / hirise.DATASET_ID
    series_dir = sample_root / hirise.SERIES_ID
    index_dir = data_dir / "index" / hirise.DATASET_ID
    filtered_dir = data_dir / "filtered" / hirise.DATASET_ID
    for path in (sample_root, index_dir):
        if path.exists():
            shutil.rmtree(path)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    out_rows, excluded, records = [], [], []
    seen: dict[str, str] = {}
    histogram = [0] * 256
    aggregate = hashlib.sha256()
    for src in sources:
        product = src["product_id"]
        img = raw_dir / f"{product}.IMG"
        if not img.is_file():
            raise SystemExit(f"missing local download {img}; run download.sh first")
        raw = img.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise SystemExit(f"{product}: size differs from pin")
        if hashlib.sha256(raw[: hirise.LABEL_BYTES]).hexdigest() != src["label_sha256"]:
            raise SystemExit(f"{product}: label SHA-256 differs from pin")
        pixels, stats = hirise.decode(raw, product)
        hist = stats.pop("histogram")
        if stats["lines"] != int(src["lines"]) or stats["observation_id"] != src["observation_id"]:
            raise SystemExit(f"{product}: label LINES/OBSERVATION_ID disagree with sources.tsv")
        rec = {"product_id": product, "orb_dir": src["orb_dir"], **stats}
        reason = hirise.excluded_reason(stats)
        if reason:
            excluded.append({**rec, "reason": reason})
            print(f"excluded product={product} reason={reason}")
            continue
        digest = hashlib.sha256(pixels).hexdigest()
        if digest in seen:
            raise SystemExit(f"{product} duplicates {seen[digest]}")
        seen[digest] = product
        for v, c in enumerate(hist):
            histogram[v] += c
        path = series_dir / f"{product}.u8"
        tmp = path.with_suffix(".u8.part")
        tmp.write_bytes(pixels)
        tmp.rename(path)
        aggregate.update(digest.encode("ascii"))
        out_rows.append({
            "dataset_id": hirise.DATASET_ID,
            "series_id": hirise.SERIES_ID,
            "sample_path": str(path.relative_to(data_dir)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pixels),
            "value_count": len(pixels),
            "role": "primary",
            "sample_shape": [stats["lines"], hirise.LINE_SAMPLES],
            "sample_axes": ["image_line", "line_sample"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "missing_constant": hirise.MISSING,
            "source_url": src["url"],
            "product_id": product,
            "observation_id": stats["observation_id"],
            "orbit_number": stats["orbit_number"],
            "start_time": stats["start_time"],
            "tdi": stats["tdi"],
            "lut_number": stats["lut_number"],
            "rationale": stats["rationale"],
            "minimum": stats["minimum"],
            "maximum": stats["maximum"],
            "distinct_values": stats["distinct_values"],
            "mode_share": stats["mode_share"],
            "missing_fraction": stats["missing_fraction"],
            "sha256": digest,
        })
        records.append(rec)
        print(f"emitted product={product} lines={stats['lines']} tdi={stats['tdi']} lut={stats['lut_number']} "
              f"min={stats['minimum']} max={stats['maximum']} distinct={stats['distinct_values']} "
              f"mode_share={stats['mode_share']} missing_fraction={stats['missing_fraction']}")

    if not out_rows:
        raise SystemExit("no samples emitted")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in out_rows)
    summary = {
        "dataset_id": hirise.DATASET_ID,
        "series_id": hirise.SERIES_ID,
        "pinned_sources": len(sources),
        "sample_count": len(out_rows),
        "excluded_count": len(excluded),
        "total_size_bytes": total,
        "aggregate_sample_sha256": aggregate.hexdigest(),
        "start_time_range": [out_rows[0]["start_time"], out_rows[-1]["start_time"]],
        "dn_histogram": histogram,
        "excluded": excluded,
        "records": records,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"build summary samples={len(out_rows)} excluded={len(excluded)} bytes={total} "
          f"aggregate_sha256={aggregate.hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
