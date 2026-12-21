"""Independently re-derive and check the right-glove tactile samples.

Re-decodes every pinned episode from the downloaded summary + chunk records
with its own inline CDR parsing (fixed RevoHuman layout: 4-byte CDR_LE
encapsulation, int32 sec, uint32 nanosec, frame_id "revohuman_pair" padded to
32 bytes, uint32 count 241, 964 bytes float32), and compares the result
byte-for-byte with the emitted samples. Also checks the index fields, the
manifest totals, the missing-value policy (no NaN/Inf/negative; zeros kept),
and rejects constant or contact-free samples.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import revohuman_mcap as m  # noqa: E402  (container + chunk layer only)

DATASET_ID = "brainco_revohuman_tactile_glove_right_force_f32"
SERIES_ID = "tactile_right_force_f32"
FRAME_ID = b"revohuman_pair\x00"
PREFIX_LEN = 4 + 8 + 4 + 16 + 4  # encapsulation, stamp, frame_id (len + 15 padded to 16), count
MSG_LEN = PREFIX_LEN + 241 * 4


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(ep_dir: str, channel_id: int) -> tuple[bytes, int]:
    s = m.parse_summary(open(os.path.join(ep_dir, "summary.bin"), "rb").read())
    if s["channels"][channel_id]["topic"] != "/revohuman/pair/tactile_right":
        fail(f"{ep_dir}: channel {channel_id} is not tactile_right")
    frames = []
    for ci in sorted(s["chunk_indexes"], key=lambda c: c["chunk_start_offset"]):
        if channel_id not in ci["message_index_offsets"]:
            continue
        off = ci["chunk_start_offset"]
        data = m.decode_chunk_record(
            open(os.path.join(ep_dir, "chunks", f"{off:012d}.chunk"), "rb").read(), ci["chunk_length"])
        p, pos = 0, 0
        while p < len(data):
            op = data[p]
            (ln,) = struct.unpack_from("<Q", data, p + 1)
            c0 = p + 9
            p = c0 + ln
            if op != 0x05 or struct.unpack_from("<H", data, c0)[0] != channel_id:
                continue
            log_time = struct.unpack_from("<Q", data, c0 + 6)[0]
            msg = data[c0 + 22:p]
            if len(msg) != MSG_LEN or msg[:2] != b"\x00\x01":
                fail(f"{ep_dir}: unexpected tactile message layout len={len(msg)}")
            sec, nsec, slen = struct.unpack_from("<iII", msg, 4)
            if slen != len(FRAME_ID) or msg[16:16 + slen] != FRAME_ID:
                fail(f"{ep_dir}: unexpected frame_id")
            if struct.unpack_from("<I", msg, 32)[0] != 241:
                fail(f"{ep_dir}: tactile count != 241")
            if sec * 1_000_000_000 + nsec != log_time:
                fail(f"{ep_dir}: stamp/log_time mismatch")
            frames.append((log_time, off, pos, msg[PREFIX_LEN:]))
            pos += 1
    want = s["statistics"]["channel_message_counts"][channel_id]
    if len(frames) != want:
        fail(f"{ep_dir}: re-derived {len(frames)} frames, Statistics {want}")
    frames.sort(key=lambda f: (f[0], f[1], f[2]))
    return b"".join(f[3] for f in frames), len(frames)


def main() -> None:
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    lines = [l.rstrip("\n").split("\t") for l in open(os.path.join(recipe_dir, "episodes.tsv"))]
    episodes = [dict(zip(lines[0], r)) for r in lines[1:]]
    rows = [json.loads(l) for l in open(os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl"))]
    if len(rows) != ser["sample_count"]:
        fail(f"index rows {len(rows)} vs manifest {ser['sample_count']}")
    if len({r["task"] for r in rows}) != len(rows):
        fail("more than one sample per task")
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir) if not n.startswith("."))
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} files on disk vs {len(rows)} index rows")

    # Every pinned episode without an index row must independently re-derive
    # to an all-zero right-glove stream (the only exclusion rule).
    by_task = {r["task"]: r for r in rows}
    if set(by_task) - {e["task"] for e in episodes}:
        fail("index has a task not in episodes.tsv")
    excluded = []
    for ep in episodes:
        if ep["task"] in by_task:
            continue
        ref, nframes = rederive(os.path.join(data_dir, "downloads", DATASET_ID, "episodes", ep["task"]),
                                int(ep["tactile_right_channel_id"]))
        if nframes != int(ep["tactile_right_messages"]) or ref.count(0) != len(ref):
            fail(f"{ep['task']}: excluded episode is not an all-zero right-glove stream")
        excluded.append(ep["task"])
        print(f"excluded-ok task={ep['task']} frames={nframes} (all-zero right glove)", flush=True)
    episodes = [e for e in episodes if e["task"] in by_task]

    total_bytes = total_vals = total_zero = 0
    zfs, sizes = [], []
    for ep, r in zip(episodes, rows):
        if (r["task"], r["episode"]) != (ep["task"], ep["episode"]):
            fail(f"index order/identity mismatch at {ep['task']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 32), ("float_format", "ieee754"), ("endianness", "little"),
                     ("element_size_bytes", 4)):
            if r.get(k) != v:
                fail(f"{ep['task']}: index {k}={r.get(k)!r}")
        path = os.path.join(data_dir, r["sample_path"])
        blob = open(path, "rb").read()
        if len(blob) != r["sample_size_bytes"] or len(blob) != 4 * r["value_count"]:
            fail(f"{ep['task']}: sample size mismatch")
        ref, nframes = rederive(os.path.join(data_dir, "downloads", DATASET_ID, "episodes", ep["task"]),
                                int(ep["tactile_right_channel_id"]))
        if nframes != int(ep["tactile_right_messages"]) or r["value_count"] != 241 * nframes:
            fail(f"{ep['task']}: frame count mismatch")
        if blob != ref:
            fail(f"{ep['task']}: emitted bytes differ from independent re-derivation")
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            fail(f"{ep['task']}: sha256 mismatch")
        vals = array.array("f")
        vals.frombytes(blob)
        if sys.byteorder != "little":
            vals.byteswap()
        if not all(0.0 <= v < math.inf for v in vals):
            fail(f"{ep['task']}: NaN/Inf/negative force present")
        zeros = vals.count(0.0)
        vmax, vmin = max(vals), min(vals)
        if vmax <= 0.0 or vmax == vmin:
            fail(f"{ep['task']}: constant or contact-free sample")
        if len(set(vals)) < 10:
            fail(f"{ep['task']}: degenerate sample with <10 distinct values")
        if vmax != r["max"] or vmin != r["min"]:
            fail(f"{ep['task']}: index min/max mismatch")
        zf = zeros / len(vals)
        if abs(zf - r["zero_fraction"]) > 1e-6:
            fail(f"{ep['task']}: zero_fraction mismatch")
        total_bytes += len(blob)
        total_vals += len(vals)
        total_zero += zeros
        zfs.append(zf)
        sizes.append(len(vals))
        print(f"ok task={ep['task']} frames={nframes} zero_fraction={zf:.4f} max={vmax:.3f}", flush=True)

    if total_bytes != ser["total_size_bytes"]:
        fail(f"total bytes {total_bytes} != manifest {ser['total_size_bytes']}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    sizes.sort()
    zfs.sort()
    median = sizes[len(sizes) // 2]
    if total_vals < 10_000 or median < 1_000:
        fail("below acceptance floor")
    print(json.dumps({
        "verify": "ok", "samples": len(rows), "excluded_all_zero_episodes": excluded, "total_values": total_vals, "total_bytes": total_bytes,
        "median_sample_values": median, "overall_zero_fraction": round(total_zero / total_vals, 6),
        "per_sample_zero_fraction_min": round(zfs[0], 6),
        "per_sample_zero_fraction_median": round(zfs[len(zfs) // 2], 6),
        "per_sample_zero_fraction_max": round(zfs[-1], 6),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
