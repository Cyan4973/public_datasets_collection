#!/usr/bin/env python3
"""Decode the downloaded ULMShare raw_data chunks into raw int16 frame samples.

Usage: build_samples.py <recipe_dir> <data_root>

Each planned chunk is one complete HDF5 chunk of tracks/track_0/data/raw_data,
i.e. one frame of shape (11 transmits, n_ax, 128 elements, [I, Q]) int16. It is
blosc-decoded (zstd + bit-unshuffle) and written unchanged as little-endian
int16 in the stored C order (transmit, axial sample, element, I/Q).

Content rules, shared with verify_samples.py (common.py):
  * excluded (logged, not fatal): a frame in which at least one receive element
    is zero in both I and Q for every transmit and axial sample (missing
    channel, the dataset's known start-up defect);
  * fatal: fewer than MIN_DISTINCT distinct values, a modal value above
    MAX_MODE_SHARE of the frame, a duplicate decoded payload, a decode size
    mismatch.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import zea_h5 as z  # noqa: E402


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
        frame_bytes = (data_root / c.chunk_rel(item)).read_bytes()
        if len(frame_bytes) != item["chunk_size"]:
            raise SystemExit(f"FATAL {item['name']}: chunk file {len(frame_bytes)} bytes != planned {item['chunk_size']}")
        decoded = z.blosc_decode(frame_bytes, item["chunk_nbytes"])
        stats = c.frame_stats(decoded, item["n_ax"])
        if stats["dead_elements"]:
            excluded.append({"name": item["name"], "dead_elements": stats["dead_elements"]})
            print(f"exclude {item['name']}: all-zero receive elements {stats['dead_elements']}")
            continue
        c.check_degenerate(item["name"], stats)
        digest = hashlib.sha256(decoded).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL {item['name']}: duplicate payload of {seen[digest]}")
        seen[digest] = item["name"]
        out = sample_dir / f"{item['name']}.bin"
        out.write_bytes(decoded)
        rows.append(c.index_row(item, stats, digest, len(decoded)))
        print(f"sample {item['name']} values={stats['value_count']} min={stats['min']} max={stats['max']} "
              f"distinct={stats['distinct']} zeros={stats['zeros']} sat14={stats['saturated_14bit']} "
              f"beyond14={stats['beyond_14bit']}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": c.DATASET_ID, "planned_frames": len(plan), "samples": len(rows), "excluded": excluded,
        "acquisitions": len({r["acquisition"] for r in rows}),
        "total_values": total_values, "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "saturated_14bit_values": sum(r["saturated_14bit"] for r in rows),
        "beyond_14bit_values": sum(r["beyond_14bit"] for r in rows),
        "zero_values": sum(r["zeros"] for r in rows),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    if not rows:
        raise SystemExit("FATAL: no samples")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
