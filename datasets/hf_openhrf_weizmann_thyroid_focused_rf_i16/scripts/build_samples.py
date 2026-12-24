#!/usr/bin/env python3
"""Decode the downloaded weizmann-sampl raw_data chunks into one int16 sample per chunk.

Usage: build_samples.py <recipe_dir> <data_root>

Each planned chunk is one complete HDF5 chunk of tracks/track_0/data/raw_data,
raw_data[frame, 60:75, :, :, 0] (15 focused transmit events x 2176 axial
samples x 128 receive elements, int16, C order, element fastest). It is
blosc-decoded (zstd CLI + bit-unshuffle) to exactly 8,355,840 bytes and
written verbatim as little-endian int16 (no reordering, values unchanged).

Content rules are shared with the download screen and verify_samples.py
(common.py); here every violation is fatal.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import weizmann_plan as wp  # noqa: E402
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

    rows, seen = [], {}
    for item in plan:
        frame = (data_root / c.chunk_rel(item)).read_bytes()
        if len(frame) != item["chunk_size"]:
            raise SystemExit(f"FATAL {item['chunk_name']}: chunk file {len(frame)} bytes != planned {item['chunk_size']}")
        sample = z.blosc_decode(frame, wp.CHUNK_NBYTES)
        if len(sample) != wp.CHUNK_NBYTES:
            raise SystemExit(f"FATAL {item['chunk_name']}: decoded {len(sample)} bytes, expected {wp.CHUNK_NBYTES}")
        st = c.chunk_stats(sample)
        c.check_chunk(item["chunk_name"], st)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL {item['chunk_name']}: duplicate payload of {seen[digest]}")
        seen[digest] = item["chunk_name"]
        (sample_dir / c.sample_name(item)).write_bytes(sample)
        rows.append(c.index_row(item, st, digest, len(sample)))
        print(f"{item['chunk_name']}: min={st['min']} max={st['max']} stdev={st['stdev']} distinct={st['distinct']} "
              f"zeros={st['zeros'] / st['value_count']:.4f} p50={st['abs_p50']} p99={st['abs_p99']} "
              f"el_sd={st['element_stdev_min']}..{st['element_stdev_max']} "
              f"tx_sd={st['transmit_stdev_min']}..{st['transmit_stdev_max']}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    dropped = [l.split("\t") for l in (data_root / c.DOWNLOAD_REL / "dropped.tsv").read_text().splitlines()
               if l and not l.startswith("#")]
    summary = {
        "dataset_id": c.DATASET_ID, "samples": len(rows),
        "files": len({r["source_file"] for r in rows}),
        "fallback_frames": sum(r["frame"] != r["base_frame"] for r in rows),
        "dropped_frames": [{"file": d[0], "frame": int(d[1]), "reason": d[2]} for d in dropped],
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "chunk_bytes": sum(r["chunk_size"] for r in rows),
        "zero_values": sum(r["zeros"] for r in rows),
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "stdev_range": [min(r["stdev"] for r in rows), max(r["stdev"] for r in rows)],
        "distinct_range": [min(r["distinct"] for r in rows), max(r["distinct"] for r in rows)],
        "abs_p50_range": [min(r["abs_p50"] for r in rows), max(r["abs_p50"] for r in rows)],
        "abs_p99_range": [min(r["abs_p99"] for r in rows), max(r["abs_p99"] for r in rows)],
        "element_stdev_min": min(r["element_stdev_min"] for r in rows),
        "transmit_stdev_min": min(r["transmit_stdev_min"] for r in rows),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
