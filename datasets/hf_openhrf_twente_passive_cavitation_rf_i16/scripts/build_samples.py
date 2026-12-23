#!/usr/bin/env python3
"""Decode the downloaded twente-cavitation raw_data chunks into one element-major int16 sample per frame.

Usage: build_samples.py <recipe_dir> <data_root>

Each planned chunk is one complete HDF5 chunk of tracks/track_0/data/raw_data,
raw_data[frame, 0, :, :, 0] (16384 axial samples x 128 elements, int16, C
order, element fastest). It is blosc-decoded (zstd CLI + bit-unshuffle) to
exactly 4,194,304 bytes, transposed to element-major order (128 contiguous
16,384-sample element traces) and written as little-endian int16. Values are
unchanged.

Content rules are shared with verify_samples.py (common.py).
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import twente_plan as tp  # noqa: E402
import zea_h5 as z  # noqa: E402


def pressure_summary(rows: list[dict]) -> list[dict]:
    groups: dict[int, list[dict]] = collections.defaultdict(list)
    for r in rows:
        groups[r["pressure_kpa"]].append(r)
    out = []
    for p in sorted(groups):
        g = groups[p]
        out.append({"pressure_kpa": p, "files": len({r["source_file"] for r in g}), "samples": len(g),
                    "stdev_range": [min(r["stdev"] for r in g), max(r["stdev"] for r in g)],
                    "min": min(r["min"] for r in g), "max": max(r["max"] for r in g),
                    "distinct_range": [min(r["distinct"] for r in g), max(r["distinct"] for r in g)],
                    "abs_p50_range": [min(r["abs_p50"] for r in g), max(r["abs_p50"] for r in g)],
                    "abs_p99_range": [min(r["abs_p99"] for r in g), max(r["abs_p99"] for r in g)],
                    "element_stdev_min": min(r["element_stdev_min"] for r in g)})
    return out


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

    rows, seen = [], {}
    for item in plan:
        frame = (data_root / c.chunk_rel(item)).read_bytes()
        if len(frame) != item["chunk_size"]:
            raise SystemExit(f"FATAL {item['chunk_name']}: chunk file {len(frame)} bytes != planned {item['chunk_size']}")
        decoded = z.blosc_decode(frame, tp.CHUNK_NBYTES)
        if len(decoded) != tp.CHUNK_NBYTES:
            raise SystemExit(f"FATAL {item['chunk_name']}: decoded {len(decoded)} bytes, expected {tp.CHUNK_NBYTES}")
        sample = c.to_element_major(decoded)
        st = c.frame_stats(sample)
        c.check_frame(item["chunk_name"], st)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL {item['chunk_name']}: duplicate payload of {seen[digest]}")
        seen[digest] = item["chunk_name"]
        (sample_dir / c.sample_name(item)).write_bytes(sample)
        rows.append(c.index_row(item, st, digest, len(sample)))
        print(f"{item['chunk_name']}: P={item['pressure_kpa']}kPa Q={item['flow_ml_per_min']} min={st['min']} "
              f"max={st['max']} stdev={st['stdev']} distinct={st['distinct']} p50={st['abs_p50']} "
              f"p99={st['abs_p99']} el_sd={st['element_stdev_min']}..{st['element_stdev_max']}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": c.DATASET_ID, "planned_frames": len(plan), "samples": len(rows),
        "files": len({r["source_file"] for r in rows}), "frames_per_file": list(tp.FRAMES),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "chunk_bytes": sum(r["chunk_size"] for r in rows),
        "zero_values": sum(r["zeros"] for r in rows),
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "per_pressure": pressure_summary(rows),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
