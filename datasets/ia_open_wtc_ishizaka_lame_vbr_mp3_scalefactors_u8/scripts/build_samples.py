#!/usr/bin/env python3
"""Build one raw uint8 scalefactor sample per Open WTC track (build path).

usage: build_samples.py SOURCES_TSV FILES_DIR SAMPLES_DIR INDEX_JSONL STATS_JSON DATA_ROOT
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mp3sf  # noqa: E402

DATASET_ID = "ia_open_wtc_ishizaka_lame_vbr_mp3_scalefactors_u8"
SERIES_ID = "mp3_long_block_scalefactors_u8"
EXPECTED_LOWPASS = 18500
MIN_VALUES = 1000


def main() -> None:
    sources, files_dir, samples_dir, index_path, stats_path, data_root = (Path(a) for a in sys.argv[1:7])
    rows = [l.split("\t") for l in sources.read_text().splitlines()[1:]]
    if len(rows) != 48:
        sys.exit(f"FATAL: expected 48 pinned tracks, got {len(rows)}")
    out_dir = samples_dir / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    per_track = {}
    index_rows = []
    totals: dict[str, int] = {}
    for r in rows:
        track, size, title = r[0], int(r[2]), r[6]
        src = files_dir / f"{track}.mp3"
        data = src.read_bytes()
        if len(data) != size:
            sys.exit(f"FATAL: track {track} size {len(data)} != pinned {size}")
        try:
            vals, st = mp3sf.extract(data)
        except mp3sf.Mp3FormatError as exc:
            sys.exit(f"FATAL: track {track}: {exc}")
        problems = []
        if st["frames"] != st["xing_frames"]:
            problems.append(f"audio frames {st['frames']} != Xing frames {st['xing_frames']}")
        if st["stream_bytes"] != st["xing_bytes"]:
            problems.append(f"stream bytes {st['stream_bytes']} != Xing bytes {st['xing_bytes']}")
        if st["xing_lowpass_hz"] != EXPECTED_LOWPASS or st["xing_vbr_method"] != 4:
            problems.append(f"LAME profile lowpass={st['xing_lowpass_hz']} vbr_method={st['xing_vbr_method']}")
        if st["dropped_scalefac_scale"] > st["scalefac_scale_set"]:
            problems.append("scalefac_scale accounting inconsistent")
        if st["crc_frames"]:
            problems.append(f"{st['crc_frames']} CRC-protected frames")
        if len(vals) % 21 or len(vals) < MIN_VALUES:
            problems.append(f"bad value count {len(vals)}")
        for i in range(21):
            lim = 15 if i <= 10 else 7
            if max(vals[i::21]) > lim:
                problems.append(f"band {i} exceeds slen limit {lim}")
        if problems:
            sys.exit(f"FATAL: track {track}: " + "; ".join(problems))
        dest = out_dir / f"track_{track}.bin"
        dest.write_bytes(vals)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dest.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(vals),
            "value_count": len(vals),
            "min": min(vals),
            "max": max(vals),
            "track": int(track),
            "title": title,
            "audio_frames": st["frames"],
            "long_granule_channels": st["emitted_granule_channels"],
            "dropped_short_granule_channels": st["dropped_short"],
            "dropped_mixed_granule_channels": st["dropped_mixed"],
            "dropped_scalefac_scale_granule_channels": st["dropped_scalefac_scale"],
        })
        per_track[track] = st
        for k in ("frames", "frames_skipped_incomplete_reservoir", "granule_channels",
                  "emitted_granule_channels", "dropped_short", "dropped_mixed", "dropped_scalefac_scale",
                  "scfsi_groups_reused", "scalefac_scale_set", "preflag_set", "values"):
            totals[k] = totals.get(k, 0) + st[k]
        print(f"track={track} frames={st['frames']} values={len(vals)} dropped_short={st['dropped_short']} "
              f"dropped_mixed={st['dropped_mixed']} dropped_scalefac_scale={st['dropped_scalefac_scale']} skipped_frames={st['frames_skipped_incomplete_reservoir']}")
    with open(index_path, "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {"totals": totals, "samples": len(index_rows),
             "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
             "per_track": per_track}
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True))
    print("totals " + json.dumps(totals, sort_keys=True))
    print(f"samples={len(index_rows)} total_size_bytes={stats['total_size_bytes']}")


if __name__ == "__main__":
    main()
