#!/usr/bin/env python3
"""Independent verifier for hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16.

Re-derives the selection from the local shards with struct '<i' (not the
build's array path), compares every sample byte and index field, and rejects
out-of-range, constant, duplicate, stray or miscounted output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16"
SERIES_ID = "cosmos_dv8x8x8_video_tokens_u16"
SHARD_IDS = (0, 33, 66, 99)
PINNED_FRAMES = {0: 112542, 33: 112542, 66: 112542, 99: 112503}
WIN = 17
N = 3 * 32 * 32
I32 = struct.Struct(f"<{N}i")
U16 = struct.Struct(f"<{N}H")
VOCAB = 64000
MIN_DISTINCT = 16


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dl", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--expect-count", type=int, required=True)
    ap.add_argument("--expect-bytes", type=int, required=True)
    a = ap.parse_args()
    dl, root = Path(a.dl), Path(a.data_root)

    rows = [json.loads(line) for line in open(a.index) if line.strip()]
    by_path = {}
    for r in rows:
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = []
    hashes = set()
    codes = set()
    n_excl = {"partial_final_window": 0, "degenerate": 0, "duplicate": 0}
    total_bytes = 0
    lag_hits = lag_total = 0
    for k in SHARD_IDS:
        meta = json.loads((dl / f"metadata_{k}.json").read_text())
        frames = meta["shard_num_frames"]
        if frames != PINNED_FRAMES[k] or meta["shard_ind"] != k:
            fail(f"metadata_{k}.json mismatch")
        nchunks = -(-frames // WIN)
        blob = (dl / f"video_{k}.bin").read_bytes()
        if len(blob) != nchunks * I32.size:
            fail(f"video_{k}.bin length {len(blob)} != {nchunks}*{I32.size}")
        for i in range(nchunks):
            vals = I32.unpack_from(blob, i * I32.size)
            lo, hi = min(vals), max(vals)
            if lo < 0 or hi >= VOCAB:
                fail(f"shard {k} chunk {i}: source range {lo}..{hi}")
            if frames - WIN * i < WIN:
                n_excl["partial_final_window"] += 1
                continue
            distinct = len(set(vals))
            if distinct < MIN_DISTINCT:
                n_excl["degenerate"] += 1
                continue
            want = U16.pack(*vals)
            h = hashlib.sha256(want).hexdigest()
            if h in hashes:
                n_excl["duplicate"] += 1
                continue
            hashes.add(h)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/shard_{k:03d}/chunk_{i:06d}.bin"
            expected_paths.append(rel)
            r = by_path.get(rel)
            if r is None:
                fail(f"missing index row for {rel}")
            got = (root / rel).read_bytes()
            if got != want:
                fail(f"{rel}: bytes differ from re-derived uint16 chunk")
            back = U16.unpack(got)
            if max(back) >= VOCAB:
                fail(f"{rel}: stored value >= {VOCAB}")
            if lo == hi:
                fail(f"{rel}: constant sample")
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": U16.size, "value_count": N, "shard": k, "chunk_index": i,
                "frame_start": WIN * i, "frame_end_exclusive": WIN * (i + 1),
                "min": min(back), "max": max(back), "distinct": distinct, "sha256": h,
            }
            for key, val in checks.items():
                if r.get(key) != val:
                    fail(f"{rel}: index {key}={r.get(key)!r}, expected {val!r}")
            lag_hits += sum(1 for j in range(1024, N) if back[j] == back[j - 1024])
            lag_total += N - 1024
            codes.update(back)
            total_bytes += len(got)
        del blob

    if sorted(by_path) != sorted(expected_paths):
        fail(f"index has {len(by_path)} rows, re-derived selection has {len(expected_paths)}")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(str(p.relative_to(root)) for p in sdir.rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail(f"sample directory has {len(on_disk)} files, expected {len(expected_paths)}")
    if len(expected_paths) != a.expect_count:
        fail(f"sample count {len(expected_paths)} != manifest {a.expect_count}")
    if total_bytes != a.expect_bytes:
        fail(f"total bytes {total_bytes} != manifest {a.expect_bytes}")
    if len(codes) < 30000:
        fail(f"only {len(codes)} distinct codes across the series; degenerate")
    if n_excl["partial_final_window"] != len(SHARD_IDS):
        fail(f"expected exactly one partial final window per shard, got {n_excl['partial_final_window']}")
    stats = json.loads(Path(a.stats).read_text())
    if stats.get("sample_count") != len(expected_paths) or stats.get("total_size_bytes") != total_bytes:
        fail("ingest_stats.json disagrees with re-derived output")
    for reason, cnt in n_excl.items():
        if stats["excluded_by_reason"].get(reason, 0) != cnt:
            fail(f"ingest_stats exclusion count for {reason} disagrees: {stats['excluded_by_reason'].get(reason, 0)} vs {cnt}")
    print(f"verify_ok samples={len(expected_paths)} bytes={total_bytes} distinct_codes={len(codes)} "
          f"excluded={n_excl} lag1024_repeat_rate={lag_hits / lag_total:.4f}")


if __name__ == "__main__":
    main()
