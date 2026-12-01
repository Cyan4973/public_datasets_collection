"""Build per-pulse, per-channel float32 samples from the local CCL.npy.

Policy (mirrored independently by verify.py):
  * the download must match the pinned size, sha256 and NPY header;
  * a pulse whose complete 4500 x 14 block is byte-identical to an earlier
    pulse is dropped for every channel (whole-pulse duplicate);
  * a pulse whose MOD-V peak is below IDLE_MOD_V_PEAK did not fire (idle
    modulator, baseline noise on every channel) and is dropped for every
    channel;
  * a pulse-channel record containing NaN/Inf, whose 4500 values are all
    equal, or that has fewer than MIN_DISTINCT_VALUES distinct values (dead
    sensor trace) is excluded for that channel only and listed in
    build_stats.json;
  * more than MAX_EXCLUDED_FRACTION excluded records in any channel (out of
    the firing, non-duplicate pulses) is fatal.
Every kept record is written with its native little-endian float32 bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hvcm_npy as H  # noqa: E402

DATASET_ID = "mendeley_sns_hvcm_ccl_pulse_waveforms_f32"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    root = Path(args.data_root)
    npy = root / "downloads" / DATASET_ID / "CCL.npy"
    samples_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID

    if not npy.is_file() or npy.stat().st_size != H.EXPECTED_FILE_BYTES:
        raise SystemExit(f"missing or wrong-sized {npy}; run download.sh first")
    sha = H.file_sha256(npy)
    if sha != H.EXPECTED_SHA256:
        raise SystemExit(f"CCL.npy sha256 {sha} != pinned {H.EXPECTED_SHA256}")
    header = H.open_checked(npy)
    n_pulses, n_times, n_ch = header["shape"]
    print(f"input ok sha256={sha} data_offset={header['data_offset']} shape={header['shape']}")

    if samples_root.exists():
        shutil.rmtree(samples_root)
    for _, _, sid, _ in H.CHANNELS:
        (samples_root / sid).mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    seen_blocks: dict[str, int] = {}
    duplicate_pulses: list[list[int]] = []
    idle_pulses: list[dict] = []
    excluded: dict[str, list[dict]] = {sid: [] for _, _, sid, _ in H.CHANNELS}
    channel_dupes: dict[str, int] = {sid: 0 for _, _, sid, _ in H.CHANNELS}
    channel_seen: dict[str, set] = {sid: set() for _, _, sid, _ in H.CHANNELS}
    stats = {
        sid: {"samples": 0, "bytes": 0, "min": None, "max": None, "label": label}
        for _, label, sid, _ in H.CHANNELS
    }
    rows: list[dict] = []

    for pulse, block in H.iter_pulse_blocks(npy, header):
        block_hash = hashlib.sha256(block).hexdigest()
        if block_hash in seen_blocks:
            duplicate_pulses.append([pulse, seen_blocks[block_hash]])
            continue
        seen_blocks[block_hash] = pulse
        channels = H.deinterleave(block, n_ch)
        if H.pulse_is_idle(channels):
            idle_pulses.append({"pulse_index": pulse, "mod_v_peak": max(channels[H.MOD_V_CHANNEL])})
            continue
        for (c, label, sid, _), values in zip(H.CHANNELS, channels):
            assert len(values) == n_times
            status = H.record_status(values)
            if status != "ok":
                excluded[sid].append({"pulse_index": pulse, "reason": status})
                continue
            payload = H.to_le_bytes(values)
            digest = hashlib.sha256(payload).hexdigest()
            if digest in channel_seen[sid]:
                channel_dupes[sid] += 1
            channel_seen[sid].add(digest)
            rel = f"samples/{DATASET_ID}/{sid}/pulse_{pulse:04d}.bin"
            (root / rel).write_bytes(payload)
            lo = min(values)
            hi = max(values)
            st = stats[sid]
            st["samples"] += 1
            st["bytes"] += len(payload)
            st["min"] = lo if st["min"] is None else min(st["min"], lo)
            st["max"] = hi if st["max"] is None else max(st["max"], hi)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "source_file": "CCL.npy",
                    "source_channel_index": c,
                    "source_channel_label": label,
                    "pulse_index": pulse,
                    "sample_interval_ns": H.SAMPLE_INTERVAL_NS,
                    "min": lo,
                    "max": hi,
                    "sha256": digest,
                }
            )
        if (pulse + 1) % 250 == 0:
            print(f"progress pulses={pulse + 1}/{n_pulses} rows={len(rows)}")

    kept_pulses = n_pulses - len(duplicate_pulses) - len(idle_pulses)
    for sid, items in excluded.items():
        if len(items) > H.MAX_EXCLUDED_FRACTION * kept_pulses:
            raise SystemExit(f"series {sid}: {len(items)} excluded records exceed {H.MAX_EXCLUDED_FRACTION:.0%} of {kept_pulses}")

    rows.sort(key=lambda r: ([s for _, _, s, _ in H.CHANNELS].index(r["series_id"]), r["pulse_index"]))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "source_sha256": sha,
        "data_offset": header["data_offset"],
        "shape": list(header["shape"]),
        "pulses_total": n_pulses,
        "whole_pulse_duplicates_dropped": duplicate_pulses,
        "idle_pulses_dropped": idle_pulses,
        "idle_mod_v_peak_threshold": H.IDLE_MOD_V_PEAK,
        "min_distinct_values": H.MIN_DISTINCT_VALUES,
        "excluded_records": excluded,
        "within_channel_byte_duplicate_records_kept": channel_dupes,
        "series": stats,
        "total_samples": len(rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for sid, st in stats.items():
        print(
            f"series {sid} label={st['label']} samples={st['samples']} bytes={st['bytes']} "
            f"min={st['min']} max={st['max']} excluded={len(excluded[sid])} byte_dupes={channel_dupes[sid]}"
        )
    print(
        f"build ok pulses={n_pulses} whole_pulse_duplicates={len(duplicate_pulses)} idle_pulses={len(idle_pulses)} "
        f"samples={summary['total_samples']} bytes={summary['total_bytes']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
