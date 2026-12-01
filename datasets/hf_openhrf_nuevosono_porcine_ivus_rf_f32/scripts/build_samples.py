#!/usr/bin/env python3
"""Decode the downloaded NuevoSono IVUS raw_data chunks into raw float32 frame samples.

Usage: build_samples.py <recipe_dir> <data_root>

One planned frame is tracks/track_0/data/raw_data[frame] of shape
(n_tx A-lines, 8192 fast-time samples, 1, 1) float32, stored as 2 (n_tx 360)
or 3 (n_tx 540) HDF5 chunks of (1, 256, 8192, 1, 1). Each chunk is
blosc-decoded (zstd CLI + pure-Python bit-unshuffle, typesize 4); the chunks
are concatenated in C order (A-line row order) and the HDF5 chunk padding past
row n_tx of the last chunk is dropped (only the blosc blocks covering the
valid rows are decoded). The result is written unchanged as little-endian
float32, shape (n_tx, 8192).

Content rules, shared with verify_samples.py (common.py):
  * excluded (logged, not fatal): a frame holding a constant A-line;
  * fatal: NaN/Inf, fewer than MIN_DISTINCT distinct values, a modal bit
    pattern above MAX_MODE_SHARE, zeros above MAX_ZERO_SHARE, more than
    MAX_EXTREME_SHARE of the values at the frame min or max (clipping), a
    duplicate payload, a decode size mismatch.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import zea_h5 as z  # noqa: E402
import zea_plan as zp  # noqa: E402


def decode_frame(data_root: Path, item: dict) -> bytes:
    parts = []
    for ch in item["chunks"]:
        blob = (data_root / ch["rel"]).read_bytes()
        if len(blob) != ch["size"]:
            raise SystemExit(f"FATAL {item['name']}: chunk {ch['rel']} is {len(blob)} bytes, planned {ch['size']}")
        prefix = ch["valid_rows"] * zp.ROW_BYTES
        parts.append(z.blosc_decode(blob, zp.CHUNK_NBYTES, zp.TYPESIZE, prefix=prefix))
    frame = b"".join(parts)
    if len(frame) != item["n_tx"] * zp.ROW_BYTES:
        raise SystemExit(f"FATAL {item['name']}: decoded {len(frame)} bytes, expected {item['n_tx'] * zp.ROW_BYTES}")
    return frame


def main(recipe_dir: Path, data_root: Path) -> int:
    plan = c.load_plan(recipe_dir, data_root)
    sample_dir = data_root / c.SAMPLE_REL
    sample_dir.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    index_dir = data_root / "index" / c.DATASET_ID
    filtered_dir = data_root / "filtered" / c.DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows, excluded, seen = [], [], {}
    for item in plan:
        frame = decode_frame(data_root, item)
        stats = c.frame_stats(frame, item["n_tx"])
        if not stats["nonfinite"] and stats["dead_lines"]:
            excluded.append({"name": item["name"], "dead_lines": stats["dead_lines"]})
            print(f"exclude {item['name']}: constant A-lines {stats['dead_lines'][:10]}")
            continue
        c.check_degenerate(item["name"], stats)
        digest = hashlib.sha256(frame).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL {item['name']}: duplicate payload of {seen[digest]}")
        seen[digest] = item["name"]
        (sample_dir / f"{item['name']}.bin").write_bytes(frame)
        rows.append(c.index_row(item, stats, digest, len(frame)))
        print(f"sample {item['name']} n_tx={item['n_tx']} values={stats['value_count']} min={stats['min']:.6g} "
              f"max={stats['max']:.6g} distinct={stats['distinct']} zeros={stats['zeros']} "
              f"mode_share={stats['mode_share']}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": c.DATASET_ID, "planned_frames": len(plan), "samples": len(rows), "excluded": excluded,
        "acquisitions": len({r["acquisition"] for r in rows}),
        "samples_n_tx_360": sum(1 for r in rows if r["n_tx"] == 360),
        "samples_n_tx_540": sum(1 for r in rows if r["n_tx"] == 540),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "zero_values": sum(r["zeros"] for r in rows),
        "min": min(r["min"] for r in rows) if rows else None,
        "max": max(r["max"] for r in rows) if rows else None,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    if not rows:
        raise SystemExit("FATAL: no samples")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
