#!/usr/bin/env python3
"""Emit one raw little-endian int16 sample per kept MPI frame (local files only).

For each phantom file the HDF5 metadata is parsed from the downloaded header
prefix + tail, checked against the pinned MDF facts, and the leading
FRAMES_PER_FILE frames of /measurement/data are copied out verbatim: each
sample is one frame = 3 receive channels x 53,856 time samples, channel-major
as stored (C order of the [frame, period, channel, sample] dataset).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import openmpi_meta as m  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("build expects a little-endian host")
    root = args.data_root
    downloads = os.path.join(root, "downloads", m.DATASET_ID)
    series_dir = os.path.join(root, "samples", m.DATASET_ID, m.SERIES_ID)
    index_dir = os.path.join(root, "index", m.DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", m.DATASET_ID)
    if os.path.isdir(os.path.join(root, "samples", m.DATASET_ID)):
        shutil.rmtree(os.path.join(root, "samples", m.DATASET_ID))
    os.makedirs(series_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)

    rows: list[dict] = []
    stats: dict = {"dataset_id": m.DATASET_ID, "frames_per_file": m.FRAMES_PER_FILE, "files": []}
    for phantom in m.SOURCES:
        facts = m.SOURCES[phantom]
        head = os.path.join(downloads, m.head_name(phantom))
        tail = os.path.join(downloads, m.tail_name(phantom))
        for path in (head, tail):
            if not os.path.isfile(path):
                raise SystemExit(f"missing local file {path}; run download.sh first")
        if os.path.getsize(head) != m.HEAD_BYTES or os.path.getsize(tail) != m.TAIL_BYTES:
            raise SystemExit(f"{phantom}: local range sizes differ from the pinned ranges")
        digest = hashlib.sha256()
        with open(head, "rb") as handle:
            meta_prefix = handle.read(m.META_HEAD_BYTES)
            digest.update(meta_prefix)
            while block := handle.read(8 << 20):
                digest.update(block)
        head_sha = digest.hexdigest()
        if hashlib.sha256(meta_prefix).hexdigest() != facts["meta_head_sha256"]:
            raise SystemExit(f"{phantom}: metadata prefix SHA-256 mismatch")
        if facts["head_sha256"] and head_sha != facts["head_sha256"]:
            raise SystemExit(f"{phantom}: head range SHA-256 mismatch {head_sha}")
        with open(tail, "rb") as handle:
            if hashlib.sha256(handle.read()).hexdigest() != facts["tail_sha256"]:
                raise SystemExit(f"{phantom}: tail SHA-256 mismatch")

        sparse, reader = m.open_reader(head, tail)
        try:
            info = m.check_metadata(reader, phantom)
        finally:
            sparse.close()
        address = info["data_address"]
        file_min = 32767
        file_max = -32768
        with open(head, "rb") as handle:
            for frame in range(m.FRAMES_PER_FILE):
                offset = address + frame * m.FRAME_BYTES
                handle.seek(offset)
                raw = handle.read(m.FRAME_BYTES)
                if len(raw) != m.FRAME_BYTES:
                    raise SystemExit(f"{phantom}: short read for frame {frame}")
                values = array("h")
                values.frombytes(raw)
                channel_ranges = []
                for ch in range(m.CHANNELS):
                    part = values[ch * m.SAMPLES : (ch + 1) * m.SAMPLES]
                    lo, hi = min(part), max(part)
                    if lo == hi:
                        raise SystemExit(f"{phantom}: frame {frame} channel {ch} is constant")
                    channel_ranges.append([lo, hi])
                lo = min(r[0] for r in channel_ranges)
                hi = max(r[1] for r in channel_ranges)
                file_min, file_max = min(file_min, lo), max(file_max, hi)
                name = f"{phantom}_3mdf_frame{frame:04d}.i16le.bin"
                out_path = os.path.join(series_dir, name)
                with open(out_path, "wb") as out:
                    out.write(raw)
                rows.append({
                    "dataset_id": m.DATASET_ID,
                    "series_id": m.SERIES_ID,
                    "sample_path": os.path.relpath(out_path, root),
                    "numeric_kind": "int",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(raw),
                    "value_count": m.FRAME_VALUES,
                    "shape": [m.CHANNELS, m.SAMPLES],
                    "axes": ["receive_channel", "time_sample"],
                    "phantom": phantom,
                    "experiment_name": facts["experiment_name"],
                    "source_url": facts["url"],
                    "frame_index": frame,
                    "is_background_frame": 0,
                    "source_byte_offset": offset,
                    "min": lo,
                    "max": hi,
                    "channel_ranges": channel_ranges,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                })
        info.update({"head_sha256": head_sha, "kept_value_min": file_min, "kept_value_max": file_max})
        stats["files"].append(info)
        print(f"{phantom}: frames={m.FRAMES_PER_FILE} address={address} range=[{file_min},{file_max}] head_sha256={head_sha}")

    index_path = os.path.join(index_dir, "samples.jsonl")
    with open(index_path + ".tmp", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as handle:
        json.dump(stats, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"samples={stats['sample_count']} bytes={stats['total_size_bytes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
