#!/usr/bin/env python3
"""Emit one float64 LE xyz-contour sample per pinned RTSTRUCT object."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rtstruct_dicom as R  # noqa: E402

DATASET_ID = "tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64"
SERIES_ID = "gammaplan_rtstruct_contour_xyz_f64"


def load_pins(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--zip-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    pins = load_pins(Path(args.pins))
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()

    rows = []
    total_values = total_contours = 0
    for pin in pins:
        ordinal, uid = pin["ordinal"], pin["series_instance_uid"]
        zpath = Path(args.zip_dir) / f"{ordinal}_{uid}.zip"
        data, lic = R.read_series_zip(zpath)
        if R.LICENSE_PHRASE not in lic:
            raise SystemExit(f"FATAL: {zpath.name}: embedded LICENSE lacks CC BY 4.0 statement")
        info, vals = R.validate_object(data, uid, int(pin["file_size"]), pin["software_versions"])
        if len(set(vals)) < 2:
            raise SystemExit(f"FATAL: {uid}: constant contour values")
        payload = struct.pack(f"<{len(vals)}d", *vals)
        # stored dtype is float64, so min/max of the source floats are exact
        out = samples_dir / f"rtstruct_{ordinal}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        zs = {round(v, 9) for v in vals[2::3]}
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "point_count": len(vals) // 3,
            "contour_count": len(info["contours"]),
            "roi_count": len(info["rois"]),
            "z_plane_count": len(zs),
            "min_value": min(vals),
            "max_value": max(vals),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_series_instance_uid": uid,
            "source_software_version": info["software"],
            "transfer_syntax": info["transfer_syntax"],
            "sample_axes": ["point", "xyz"],
            "sample_shape": [len(vals) // 3, 3],
        })
        total_values += len(vals)
        total_contours += len(info["contours"])

    tmp = index_path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": total_values * 8,
        "total_contours": total_contours,
        "min_sample_values": counts[0],
        "median_sample_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "max_sample_values": counts[-1],
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
