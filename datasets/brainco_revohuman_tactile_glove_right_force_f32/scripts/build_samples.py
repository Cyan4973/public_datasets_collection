"""Build right-glove tactile force samples from locally downloaded MCAP pieces.

One sample per episode: every /revohuman/pair/tactile_right frame of the
episode in log_time order, each frame's 241 float32 forces (N) copied
bit-for-bit from the CDR payload, frame-major, little-endian.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import revohuman_mcap as m  # noqa: E402

DATASET_ID = "brainco_revohuman_tactile_glove_right_force_f32"
SERIES_ID = "tactile_right_force_f32"
TOPIC = "/revohuman/pair/tactile_right"


def read_episodes(path: str) -> list[dict]:
    lines = [l.rstrip("\n").split("\t") for l in open(path, encoding="utf-8")]
    head = lines[0]
    return [dict(zip(head, r)) for r in lines[1:]]


def episode_frames(ep_dir: str, ep: dict):
    """Return (sorted frames [(log_time, raw)], statistics count, duplicate stamps)."""
    s = m.parse_summary(open(os.path.join(ep_dir, "summary.bin"), "rb").read())
    cid = m.find_channel(s, TOPIC)
    if cid != int(ep["tactile_right_channel_id"]):
        raise m.McapError("channel id drift")
    expected = s["statistics"]["channel_message_counts"][cid]
    frames = []
    for c in m.chunks_for_channel(s, cid):
        off, ln = c["chunk_start_offset"], c["chunk_length"]
        rec = open(os.path.join(ep_dir, "chunks", f"{off:012d}.chunk"), "rb").read()
        data = m.decode_chunk_record(rec, ln)
        for pos, (log_time, _seq, msg) in enumerate(m.iter_channel_messages(data, cid)):
            sec, nsec, frame_id, raw = m.decode_tactile_cdr(msg)
            if frame_id != "revohuman_pair":
                raise m.McapError(f"unexpected frame_id {frame_id!r}")
            if sec * 1_000_000_000 + nsec != log_time:
                raise m.McapError("header.stamp != log_time")
            frames.append((log_time, off, pos, raw))
    if len(frames) != expected:
        raise m.McapError(f"decoded {len(frames)} frames, Statistics says {expected}")
    frames.sort(key=lambda f: (f[0], f[1], f[2]))
    dups = sum(1 for a, b in zip(frames, frames[1:]) if a[0] == b[0])
    return [(f[0], f[3]) for f in frames], expected, dups


def main() -> None:
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_dir, "downloads", DATASET_ID, "episodes")
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".f32") or name.endswith(".tmp"):
            os.remove(os.path.join(out_dir, name))

    episodes = read_episodes(os.path.join(recipe_dir, "episodes.tsv"))
    rows, stats, excluded = [], [], []
    tot_vals = tot_zero = 0
    for ep in episodes:
        task, episode = ep["task"], ep["episode"]
        ep_dir = os.path.join(dl, task)
        frames, expected, dups = episode_frames(ep_dir, ep)
        if int(ep["tactile_right_messages"]) != expected:
            raise SystemExit(f"{task}: frame count drift vs episodes.tsv")
        zeros = 0
        vmin, vmax = float("inf"), 0.0
        h = hashlib.sha256()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{task}__{episode}.f32"
        path = os.path.join(data_dir, rel)
        with open(path + ".tmp", "wb") as f:
            for _t, raw in frames:
                zeros += m.check_forces(raw)  # rejects NaN/Inf/negative
                vals = struct.unpack("<241f", raw)
                lo, hi = min(vals), max(vals)
                vmin = min(vmin, lo)
                vmax = max(vmax, hi)
                f.write(raw)
                h.update(raw)
        n = len(frames) * m.TACTILE_POINTS
        if vmax <= 0.0:
            # Exclusion rule: an episode whose right glove never registers a
            # single nonzero force is a constant all-zero stream (no
            # information); it is recorded and not emitted.
            os.remove(path + ".tmp")
            excluded.append({"task": task, "episode": episode, "frames": len(frames),
                             "reason": "right glove all-zero for the whole episode"})
            print(f"EXCLUDED task={task} episode={episode} frames={len(frames)} "
                  f"reason=all-zero right-glove stream", flush=True)
            continue
        os.replace(path + ".tmp", path)
        tot_vals += n
        tot_zero += zeros
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": 4 * n,
            "value_count": n,
            "shape": [len(frames), m.TACTILE_POINTS],
            "axes": ["frame_log_time_order", "tactile_point"],
            "task": task,
            "episode": episode,
            "source_mcap": ep["mcap_path"],
            "source_mcap_lfs_sha256": ep["mcap_lfs_sha256"],
            "frames": len(frames),
            "first_log_time_ns": frames[0][0],
            "last_log_time_ns": frames[-1][0],
            "duplicate_log_times": dups,
            "zero_fraction": round(zeros / n, 6),
            "min": vmin,
            "max": vmax,
            "sha256": h.hexdigest(),
        })
        stats.append((task, len(frames), zeros / n, vmax))
        print(f"sample task={task} episode={episode} frames={len(frames)} "
              f"zero_fraction={zeros / n:.4f} max={vmax:.3f} dup_stamps={dups}", flush=True)

    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    zf = sorted(s[2] for s in stats)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_frames": sum(s[1] for s in stats),
        "total_values": tot_vals,
        "total_size_bytes": 4 * tot_vals,
        "overall_zero_fraction": tot_zero / tot_vals,
        "per_sample_zero_fraction_min": zf[0],
        "per_sample_zero_fraction_median": zf[len(zf) // 2],
        "per_sample_zero_fraction_max": zf[-1],
        "excluded_episodes": excluded,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
