#!/usr/bin/env python3
"""1X World Model v2.0 Cosmos DV8x8x8 video tokens -> little-endian uint16 chunks.

Subcommands:
  selftest                       synthetic round-trip of the chunk decoder
  check-meta   --dl DIR          check README/licence line and per-shard metadata
  check-shard  --dl DIR --shard K  full range/shape check of one downloaded shard
  build        --dl DIR --data-root DIR --index PATH --stats PATH

Pure standard library. Build decodes with array('i') (byte-swapped on
big-endian hosts); the independent verifier uses struct '<i'.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import operator
import shutil
import sys
from pathlib import Path

DATASET_ID = "hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16"
SERIES_ID = "cosmos_dv8x8x8_video_tokens_u16"
REVISION = "42e3e12fff6848b511583ba6e8afa7f82ef9014e"
FRAMES_PER_CHUNK = 17           # Cosmos causal tokenizer window (1 + 2*8 frames)
LATENT_T, LATENT_H, LATENT_W = 3, 32, 32
VALUES_PER_CHUNK = LATENT_T * LATENT_H * LATENT_W   # 3072
CHUNK_BYTES_I32 = VALUES_PER_CHUNK * 4              # 12288
VOCAB = 8 * 8 * 8 * 5 * 5 * 5                       # 64000 FSQ codes
MIN_DISTINCT = 16                                   # degenerate-chunk rule
# shard -> (video bytes, LFS sha256, shard_num_frames)
SHARDS = {
    0: (81358848, "c8be763868398ec848abc115e1dd3860ff83266390b4f622e13e7e719d6066e2", 112542),
    33: (81358848, "218ff6972d217bf58e4caa3269606771ca122663d0c9e5f52d6f90996a33c657", 112542),
    66: (81358848, "f2becdbceab8d5e6496e7896a89143bf974e33bbdeb77fca25199bf9742280d6", 112542),
    99: (81321984, "c8a0dd6bc0d8b9f332c5bb26d3031cc4a2ff50cfd48fb8de29845197745d8f8a", 112503),
}
TOTAL_FRAMES = 11254161
NUM_SHARDS = 100


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def decode_chunk_i32(raw: bytes) -> array.array:
    """Decode one 12,288-byte little-endian int32 chunk."""
    if len(raw) != CHUNK_BYTES_I32:
        raise ValueError(f"chunk is {len(raw)} bytes, expected {CHUNK_BYTES_I32}")
    arr = array.array("i")
    if arr.itemsize != 4:
        raise RuntimeError("array('i') is not 4 bytes on this platform")
    arr.frombytes(raw)
    if sys.byteorder == "big":
        arr.byteswap()
    return arr


def check_range(arr: array.array, where: str) -> None:
    lo, hi = min(arr), max(arr)
    if lo < 0 or hi >= VOCAB:
        raise ValueError(f"{where}: value range {lo}..{hi} outside 0..{VOCAB - 1}")


def to_u16_le(arr: array.array) -> bytes:
    out = array.array("H", arr)   # raises OverflowError if any value is outside 0..65535
    if out.itemsize != 2:
        raise RuntimeError("array('H') is not 2 bytes on this platform")
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def chunk_count(frames: int) -> int:
    return math.ceil(frames / FRAMES_PER_CHUNK)


def real_frames(frames: int, i: int) -> int:
    return min(FRAMES_PER_CHUNK, frames - FRAMES_PER_CHUNK * i)


def lag_rate(arr: array.array, lag: int) -> float:
    return sum(map(operator.eq, arr[lag:], arr[:-lag])) / (len(arr) - lag)


def read_frames(dl: Path, shard: int) -> int:
    meta = json.loads((dl / f"metadata_{shard}.json").read_text())
    if meta.get("shard_ind") != shard:
        die(f"metadata_{shard}.json has shard_ind {meta.get('shard_ind')}")
    frames = int(meta["shard_num_frames"])
    if frames != SHARDS[shard][2]:
        die(f"metadata_{shard}.json frames {frames} != pinned {SHARDS[shard][2]}")
    return frames


# ---------------------------------------------------------------- selftest
def cmd_selftest(_args) -> None:
    import struct
    frames = 40  # 3 chunks, last one has 6 real frames
    n = chunk_count(frames)
    assert n == 3 and real_frames(frames, 2) == 6
    vals = [(i * 7919 + 13) % VOCAB for i in range(n * VALUES_PER_CHUNK)]
    vals[5] = 0
    vals[6] = VOCAB - 1
    blob = struct.pack(f"<{len(vals)}i", *vals)
    for i in range(n):
        arr = decode_chunk_i32(blob[i * CHUNK_BYTES_I32:(i + 1) * CHUNK_BYTES_I32])
        check_range(arr, "selftest")
        got = to_u16_le(arr)
        want = struct.pack(f"<{VALUES_PER_CHUNK}H", *vals[i * VALUES_PER_CHUNK:(i + 1) * VALUES_PER_CHUNK])
        assert got == want, "u16 round trip mismatch"
    for bad in (VOCAB, -1, 70000):
        b = bytearray(blob[:CHUNK_BYTES_I32])
        b[100:104] = struct.pack("<i", bad)
        try:
            check_range(decode_chunk_i32(bytes(b)), "bad")
        except ValueError:
            continue
        raise AssertionError(f"value {bad} was not rejected")
    try:
        decode_chunk_i32(blob[:CHUNK_BYTES_I32 - 4])
    except ValueError:
        pass
    else:
        raise AssertionError("short chunk not rejected")
    a = array.array("i", [1, 2, 3, 1, 2, 9])
    assert abs(lag_rate(a, 3) - 2 / 3) < 1e-12
    print("selftest_ok")


# ---------------------------------------------------------------- download checks
def cmd_check_meta(args) -> None:
    dl = Path(args.dl)
    readme = (dl / "README.md").read_text(encoding="utf-8")
    if "\nlicense: apache-2.0\n" not in "\n" + readme:
        die("README.md front matter lacks 'license: apache-2.0'")
    if "DV8" not in readme or "Cosmos" not in readme:
        die("README.md does not describe Cosmos DV8x8x8 tokens")
    top = json.loads((dl / "metadata.json").read_text())
    if top.get("num_shards") != NUM_SHARDS or top.get("hz") != 30 or top.get("num_images") != TOTAL_FRAMES:
        die(f"metadata.json unexpected: {top}")
    dec = (dl / "cosmos_video_decoder.py").read_text(encoding="utf-8")
    if "dtype=np.int32" not in dec or "math.ceil(total_frames / 17), 3, 32, 32" not in dec:
        die("cosmos_video_decoder.py no longer documents the int32 (ceil(frames/17),3,32,32) layout")
    for k, (size, _sha, _frames) in SHARDS.items():
        frames = read_frames(dl, k)
        if chunk_count(frames) * CHUNK_BYTES_I32 != size:
            die(f"shard {k}: ceil({frames}/17)*12288 != pinned size {size}")
    print("meta_ok license=apache-2.0 shards=" + ",".join(map(str, SHARDS)))


def cmd_check_shard(args) -> None:
    dl = Path(args.dl)
    k = int(args.shard)
    size, _sha, _ = SHARDS[k]
    path = dl / f"video_{k}.bin"
    if path.stat().st_size != size:
        die(f"{path.name} size {path.stat().st_size} != {size}")
    frames = read_frames(dl, k)
    data = path.read_bytes()
    arr = array.array("i")
    arr.frombytes(data)
    if sys.byteorder == "big":
        arr.byteswap()
    if len(arr) != chunk_count(frames) * VALUES_PER_CHUNK:
        die(f"{path.name}: {len(arr)} values, expected {chunk_count(frames) * VALUES_PER_CHUNK}")
    try:
        check_range(arr, path.name)
    except ValueError as exc:
        die(str(exc))
    distinct = len(set(arr))
    if distinct < 10000:
        die(f"{path.name}: only {distinct} distinct codes; not a Cosmos token stream")
    print(f"shard_ok {path.name} chunks={chunk_count(frames)} range={min(arr)}..{max(arr)} distinct={distinct}")


# ---------------------------------------------------------------- build
def cmd_build(args) -> None:
    dl = Path(args.dl)
    data_root = Path(args.data_root)
    out_root = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_root.exists():
        shutil.rmtree(out_root)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    seen: dict[str, str] = {}
    excluded: list[dict] = []
    lag1024: list[float] = []
    lag1: list[float] = []
    distinct_counts: list[int] = []
    global_codes: set[int] = set()
    per_shard = {}
    total_bytes = 0
    rows = []
    for k in sorted(SHARDS):
        size, _sha, _ = SHARDS[k]
        frames = read_frames(dl, k)
        n = chunk_count(frames)
        path = dl / f"video_{k}.bin"
        if path.stat().st_size != size or n * CHUNK_BYTES_I32 != size:
            die(f"{path.name}: size/metadata mismatch")
        kept = 0
        shard_dir = out_root / f"shard_{k:03d}"
        shard_dir.mkdir(parents=True, exist_ok=True)
        with open(path, "rb") as fh:
            for i in range(n):
                raw = fh.read(CHUNK_BYTES_I32)
                arr = decode_chunk_i32(raw)
                try:
                    check_range(arr, f"{path.name} chunk {i}")
                except ValueError as exc:
                    die(str(exc))
                rf = real_frames(frames, i)
                if rf < FRAMES_PER_CHUNK:
                    excluded.append({"shard": k, "chunk": i, "reason": "partial_final_window", "real_frames": rf})
                    continue
                distinct = len(set(arr))
                if distinct < MIN_DISTINCT:
                    excluded.append({"shard": k, "chunk": i, "reason": "degenerate", "distinct": distinct})
                    continue
                out = to_u16_le(arr)
                digest = hashlib.sha256(out).hexdigest()
                if digest in seen:
                    excluded.append({"shard": k, "chunk": i, "reason": "duplicate", "of": seen[digest]})
                    continue
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/shard_{k:03d}/chunk_{i:06d}.bin"
                seen[digest] = rel
                with open(data_root / rel, "wb") as fo:
                    fo.write(out)
                l1024 = lag_rate(arr, 1024)
                lag1024.append(l1024)
                lag1.append(lag_rate(arr, 1))
                distinct_counts.append(distinct)
                global_codes.update(arr)
                total_bytes += len(out)
                kept += 1
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(out),
                    "value_count": VALUES_PER_CHUNK,
                    "shape": [LATENT_T, LATENT_H, LATENT_W],
                    "source_resource": f"video_{k}",
                    "shard": k,
                    "chunk_index": i,
                    "frame_start": FRAMES_PER_CHUNK * i,
                    "frame_end_exclusive": FRAMES_PER_CHUNK * (i + 1),
                    "min": min(arr),
                    "max": max(arr),
                    "distinct": distinct,
                    "lag1024_repeat_rate": round(l1024, 6),
                    "sha256": digest,
                })
        per_shard[str(k)] = {"frames": frames, "chunks": n, "kept": kept}
        print(f"shard {k}: frames={frames} chunks={n} kept={kept}", flush=True)

    with open(index_path, "w") as fi:
        for r in rows:
            fi.write(json.dumps(r, sort_keys=True) + "\n")

    def q(xs, p):
        s = sorted(xs)
        return s[min(len(s) - 1, int(p * len(s)))]

    stats = {
        "dataset_id": DATASET_ID,
        "revision": REVISION,
        "shards": per_shard,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "excluded": excluded,
        "excluded_by_reason": {r: sum(1 for e in excluded if e["reason"] == r) for r in sorted({e["reason"] for e in excluded})},
        "global_distinct_codes": len(global_codes),
        "global_min": min(global_codes),
        "global_max": max(global_codes),
        "distinct_per_chunk_q": {p: q(distinct_counts, p) for p in (0.0, 0.25, 0.5, 0.75, 1.0)},
        "lag1024_repeat_rate_q": {p: round(q(lag1024, p), 4) for p in (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)},
        "lag1024_repeat_rate_mean": round(sum(lag1024) / len(lag1024), 4),
        "lag1_repeat_rate_mean": round(sum(lag1) / len(lag1), 5),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: stats[k] for k in stats if k != "excluded"}, sort_keys=True))
    print(f"build_ok samples={len(rows)} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta")
    p.add_argument("--dl", required=True)
    p = sub.add_parser("check-shard")
    p.add_argument("--dl", required=True)
    p.add_argument("--shard", required=True)
    p = sub.add_parser("build")
    p.add_argument("--dl", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-meta": cmd_check_meta, "check-shard": cmd_check_shard, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
