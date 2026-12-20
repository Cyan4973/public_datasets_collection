#!/usr/bin/env python3
"""Build one float32 polygon-vertex x sample per pinned Pan-Cancer-Nuclei-Seg slide."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ann_dicom  # noqa: E402

DATASET_ID = "idc_pancancer_nuclei_seg_ann_polygon_x_f32"
SERIES_ID = "pancancer_nuclei_polygon_vertex_x_f32"


def f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slides", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    downloads = root / "downloads" / DATASET_ID
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    if (root / "samples" / DATASET_ID).exists():
        shutil.rmtree(root / "samples" / DATASET_ID)
    series_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    with a.slides.open(newline="") as fh:
        slides = list(csv.DictReader(fh, delimiter="\t"))
    if len(slides) != 36 or len({s["slide_id"] for s in slides}) != 36:
        raise SystemExit("slides.tsv must list 36 distinct slides")

    rows = []
    per_collection: dict[str, int] = {}
    for s in slides:
        src = downloads / f"{s['slide_id']}.dcm"
        if not src.is_file() or src.stat().st_size != int(s["size_bytes"]):
            raise SystemExit(f"missing or wrong-sized local object {src}; run download.sh")
        buf = src.read_bytes()
        if hashlib.sha256(buf).hexdigest() != s["sha256"]:
            raise SystemExit(f"SHA-256 mismatch for {src}")
        try:
            xs, info = ann_dicom.decode_ann(
                buf,
                slide=s["slide_id"],
                sm_series=s["sm_series_uid"],
                columns=int(s["matrix_columns"]),
                rows=int(s["matrix_rows"]),
            )
        except ann_dicom.AnnError as exc:
            raise SystemExit(f"{s['slide_id']}: {exc}") from None
        payload = xs.tobytes()  # little-endian host asserted in ann_dicom
        out = series_dir / f"{s['slide_id']}.bin"
        out.write_bytes(payload)
        per_collection[s["collection"]] = per_collection.get(s["collection"], 0) + 1
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(root)),
                "numeric_kind": "float",
                "float_format": "ieee754",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(xs),
                "min": f32(info["x_min"]),
                "max": f32(info["x_max"]),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "collection": s["collection"],
                "slide_id": s["slide_id"],
                "crdc_series_uuid": s["crdc_series_uuid"],
                "polygon_count": info["polygon_count"],
                "matrix_columns": int(s["matrix_columns"]),
            }
        )
        print(f"{s['collection']} {s['slide_id']} polygons={info['polygon_count']} x_values={len(xs)}", flush=True)

    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_polygons": sum(r["polygon_count"] for r in rows),
        "per_collection": dict(sorted(per_collection.items())),
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
