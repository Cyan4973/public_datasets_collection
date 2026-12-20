#!/usr/bin/env python3
"""Decode the downloaded us4us raw_data chunks into one raw int16 sample per transmit event.

Usage: build_samples.py <recipe_dir> <data_root>

Each planned chunk is one complete HDF5 chunk of tracks/track_0/data/raw_data,
raw_data[slice, tx0:tx0+17, :, :, :] of shape (17, 470, 512, 1) int16. It is
blosc-decoded (zstd CLI + bit-unshuffle) to 8,181,760 bytes and split at its
17 transmit-event boundaries; each event raw_data[slice, tx, :, :, 0] (470
time samples x 512 receive-aperture elements, C order) is written unchanged
as little-endian int16.

Content rules are shared with verify_samples.py (common.py).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import us4us_plan as up  # noqa: E402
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
    damaged_cols, damaged_peak, min_median_col_max = 0, 0, 1 << 20
    for item in plan:
        frame = (data_root / c.chunk_rel(item)).read_bytes()
        if len(frame) != item["chunk_size"]:
            raise SystemExit(f"FATAL {item['chunk_name']}: chunk file {len(frame)} bytes != planned {item['chunk_size']}")
        decoded = z.blosc_decode(frame, up.CHUNK_NBYTES)
        if len(decoded) != up.CHUNK_NBYTES:
            raise SystemExit(f"FATAL {item['chunk_name']}: decoded {len(decoded)} bytes")
        for k in range(up.TX_PER_CHUNK):
            name = c.event_name(item, k)
            event = decoded[k * up.EVENT_NBYTES:(k + 1) * up.EVENT_NBYTES]
            stats = c.event_stats(event)
            if c.is_no_transmit(stats):
                excluded.append({"name": name, "max_abs": stats["max_abs"]})
                print(f"exclude {name}: no transmitted pulse (max |x| {stats['max_abs']})")
                continue
            c.check_event(name, stats)
            col = c.check_columns(name, event, item["tx_start"] + k)
            damaged_cols += col["damaged_columns"]
            if col["damaged_column_peak"] is not None:
                damaged_peak = max(damaged_peak, col["damaged_column_peak"])
            min_median_col_max = min(min_median_col_max, col["median_column_max"])
            digest = hashlib.sha256(event).hexdigest()
            if digest in seen:
                raise SystemExit(f"FATAL {name}: duplicate payload of {seen[digest]}")
            seen[digest] = name
            (sample_dir / f"{name}.bin").write_bytes(event)
            rows.append(c.index_row(item, k, stats, digest, len(event)))
        last = rows[-1] if rows else {}
        print(f"chunk {item['chunk_name']} done; last sample min={last.get('min')} max={last.get('max')} "
              f"distinct={last.get('distinct')} p50={last.get('abs_p50')} p99={last.get('abs_p99')}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": c.DATASET_ID, "planned_chunks": len(plan),
        "planned_events": len(plan) * up.TX_PER_CHUNK, "samples": len(rows), "excluded": excluded,
        "files": len({r["source_file"] for r in rows}),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "zero_values": sum(r["zeros"] for r in rows),
        "min": min(r["min"] for r in rows) if rows else None,
        "max": max(r["max"] for r in rows) if rows else None,
        "damaged_receiver_columns": damaged_cols, "damaged_receiver_column_peak": damaged_peak,
        "min_median_column_max": min_median_col_max,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    if not rows:
        raise SystemExit("FATAL: no samples")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
