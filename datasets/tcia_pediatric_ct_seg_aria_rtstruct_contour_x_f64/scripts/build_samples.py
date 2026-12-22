#!/usr/bin/env python3
"""Emit one float64 LE contour-vertex-x sample per pinned ARIA RTSTRUCT object."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rtstruct_dicom as R  # noqa: E402

DATASET_ID = "tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64"
SERIES_ID = "aria_rtstruct_contour_x_f64"


def load_pins(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--zip-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("FATAL: build assumes a little-endian host for array('d').tobytes()")
    data_root = Path(args.data_root)
    pins = load_pins(Path(args.pins))
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin*"):
        old.unlink()

    rows = []
    total_values = total_contours = 0
    decimals_total: dict[int, int] = {}
    for pin in pins:
        ordinal, uid = pin["ordinal"], pin["series_instance_uid"]
        zpath = Path(args.zip_dir) / f"{ordinal}_{uid}.zip"
        data, lic = R.read_series_zip(zpath)
        if R.LICENSE_PHRASE not in lic:
            raise SystemExit(f"FATAL: {zpath.name}: embedded LICENSE lacks CC BY 4.0 statement")
        info = R.validate_object(data, uid, int(pin["file_size"]), pin.get("dicom_sha256") or "")
        xs: array = info["xs"]
        payload = xs.tobytes()
        if len(payload) != 8 * len(xs):
            raise SystemExit("FATAL: unexpected array itemsize")
        out = samples_dir / f"rtstruct_{ordinal}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        for k, v in info["x_decimals"].items():
            decimals_total[k] = decimals_total.get(k, 0) + v
        # stored dtype is float64 = the parsed value, so min/max are exact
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
            "value_count": len(xs),
            "contour_count": len(info["contours"]),
            "roi_count": len(info["rois"]),
            "distinct_values": len(set(xs)),
            "min_value": min(xs),
            "max_value": max(xs),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_series_instance_uid": uid,
            "source_dicom_sha256": hashlib.sha256(data).hexdigest(),
            "source_dicom_bytes": len(data),
            "transfer_syntax": info["transfer_syntax"],
            "x_decimals": {str(k): v for k, v in sorted(info["x_decimals"].items())},
            "sample_axes": ["vertex"],
            "sample_shape": [len(xs)],
        })
        total_values += len(xs)
        total_contours += len(info["contours"])
        print(f"built ordinal={ordinal} values={len(xs)} contours={len(info['contours'])} rois={len(info['rois'])}",
              flush=True)
        del data, info, xs, payload

    tmp = index_path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    counts = sorted(r["value_count"] for r in rows)
    n = len(counts)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": n,
        "total_values": total_values,
        "total_size_bytes": total_values * 8,
        "total_contours": total_contours,
        "min_sample_values": counts[0],
        "median_sample_values": counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2,
        "max_sample_values": counts[-1],
        "x_decimals": {str(k): v for k, v in sorted(decimals_total.items())},
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
