#!/usr/bin/env python3
"""Build: one little-endian float32 sample per pinned GBM trigger n0 CSPEC rsp2 file.

For each sources.tsv row (sorted by trigger id): re-check size and MD5 (and
SHA-256 when pinned), decode the whole file with gbm_rsp2.decode_file (all
SPECRESP MATRIX HDUs in RSP_NUM order, every row's MATRIX heap elements in row
order), byte-swap the big-endian IEEE float32 elements to little-endian
unchanged (bit-exact; zeros kept), and write
samples/<id>/<series>/<trigger>_vNN.f32. Index statistics are computed from the
stored float32 values. Non-finite values are fatal (none expected).
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gbm_rsp2 import DATASET_ID, SERIES_ID, Invalid, decode_file, load_sources  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    rows = sorted(load_sources(args.sources), key=lambda r: r["trigger"])
    args.samples_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    for stale in args.samples_dir.glob("*.f32"):
        stale.unlink()
    index_rows = []
    totals = {"values": 0, "bytes": 0, "zeros": 0, "matrices": 0}
    creators: dict[str, int] = {}
    for row in rows:
        name = Path(row["key"]).name
        path = args.download_dir / name
        buf = path.read_bytes()
        if len(buf) != int(row["bytes"]) or hashlib.md5(buf).hexdigest() != row["s3_etag"]:
            raise SystemExit(f"{name}: local file does not match pinned size/ETag; rerun download.sh")
        if row.get("sha256") and hashlib.sha256(buf).hexdigest() != row["sha256"]:
            raise SystemExit(f"{name}: SHA-256 mismatch")
        try:
            be, meta = decode_file(buf, name)
        except Invalid as exc:
            raise SystemExit(f"{name}: {exc}") from None
        if int(meta["drm_num"]) != int(row["drm_num"]):
            raise SystemExit(f"{name}: DRM_NUM changed")
        arr = array.array("f")
        arr.frombytes(be)
        if sys.byteorder == "little":
            arr.byteswap()
        if any(not math.isfinite(v) for v in arr):
            raise SystemExit(f"{name}: non-finite MATRIX element")
        out = arr.tobytes() if sys.byteorder == "little" else struct.pack(f"<{len(arr)}f", *arr)
        version = name.rsplit("_", 1)[1].split(".")[0]
        sample = args.samples_dir / f"{row['trigger']}_{version}.f32"
        sample.write_bytes(out)
        zeros = sum(1 for v in arr if v == 0.0)
        negatives = sum(1 for v in arr if v < 0.0)
        distinct = len(set(arr))
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(args.data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 4,
            "sample_size_bytes": len(out),
            "value_count": len(arr),
            "source_key": row["key"],
            "source_md5": row["s3_etag"],
            "trigger": row["trigger"],
            "drm_num": meta["drm_num"],
            "matrix_value_counts": meta["matrix_values"],
            "max_channel_groups": meta["max_groups"],
            "creator": meta["creator"],
            "object": meta["object"],
            "date_obs": meta["date_obs"],
            "min": min(arr),
            "max": max(arr),
            "zero_count": zeros,
            "negative_count": negatives,
            "distinct_values": distinct,
            "sha256": hashlib.sha256(out).hexdigest(),
        }
        index_rows.append(rec)
        totals["values"] += len(arr)
        totals["bytes"] += len(out)
        totals["zeros"] += zeros
        totals["matrices"] += int(meta["drm_num"])
        creators[str(meta["creator"])] = creators.get(str(meta["creator"]), 0) + 1
    with args.index.open("w", encoding="utf-8") as handle:
        for rec in index_rows:
            handle.write(json.dumps(rec, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
             "total_values": totals["values"], "total_bytes": totals["bytes"],
             "total_matrices": totals["matrices"], "zero_fraction": totals["zeros"] / max(1, totals["values"]),
             "min_values": counts[0], "median_values": counts[len(counts) // 2], "max_values": counts[-1],
             "creators": creators}
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
