#!/usr/bin/env python3
"""Independent verifier for dandi_000718_miniscope_v4_onephoton_raw_frames_u8.

Does not import miniscope.py. From the pins (sessions.tsv, chunks.tsv) and the
fetched compressed chunk files it re-derives every sample with plain
zlib.decompress and an explicit frame-by-frame copy, byte-compares it with the
built sample, and checks: compressed chunk sizes and (when pinned) SHA-256,
the exact block rule (chunks START..START+BLOCK-1, contiguous, whole), every
index field, the degeneracy rule (>= 32 distinct values, no constant frame),
unique sample hashes, no stray files, both animals present, and the manifest
sample_count / total_size_bytes of the primary series.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "dandi_000718_miniscope_v4_onephoton_raw_frames_u8"
SERIES_ID = "miniscope_v4_onephoton_raw_frames_u8"
EXPECTED_SUBJECTS = {"Ca-EEG2-1", "Ca-EEG3-4"}


def fail(message: str) -> None:
    raise SystemExit(f"verify FAILED: {message}")


def tsv(path: Path) -> list[dict[str, str]]:
    lines = [line for line in path.read_text().split("\n") if line.strip()]
    header = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) != len(header):
            fail(f"{path.name}: bad column count in {line[:60]!r}")
        out.append(dict(zip(header, cells)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--side", type=int, default=608)
    ap.add_argument("--chunk-frames", type=int, default=27)
    ap.add_argument("--start-chunk", type=int, default=100)
    ap.add_argument("--block-chunks", type=int, default=6)
    ap.add_argument("--min-distinct", type=int, default=32)
    ap.add_argument("--min-samples", type=int, default=11)
    ap.add_argument("--no-manifest", action="store_true", help="self-test only")
    ap.add_argument("--no-subject-check", action="store_true", help="self-test only")
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    side, cf = args.side, args.chunk_frames
    frame_bytes = side * side
    chunk_bytes = cf * frame_bytes
    sample_frames = cf * args.block_chunks
    sample_bytes = sample_frames * frame_bytes
    frame_start = args.start_chunk * cf

    sessions = tsv(recipe / "sessions.tsv")
    chunk_pins: dict[str, list[dict[str, str]]] = {}
    for row in tsv(recipe / "chunks.tsv"):
        chunk_pins.setdefault(row["asset_id"], []).append(row)
    downloads = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_asset = {}
    for r in rows:
        if r.get("asset_id") in by_asset:
            fail(f"duplicate index row for {r.get('asset_id')}")
        by_asset[r.get("asset_id")] = r
    if set(by_asset) != {s["asset_id"] for s in sessions}:
        fail("index assets differ from sessions.tsv")
    if len(rows) < args.min_samples:
        fail(f"only {len(rows)} samples")

    hashes = set()
    expected_files = set()
    total = 0
    unpinned = 0
    for s in sessions:
        aid = s["asset_id"]
        pins = sorted(chunk_pins.get(aid, []), key=lambda p: int(p["t0"]))
        want_t0 = [frame_start + k * cf for k in range(args.block_chunks)]
        if [int(p["t0"]) for p in pins] != want_t0:
            fail(f"{aid}: pinned block {[p['t0'] for p in pins]} != rule {want_t0}")
        if int(s["frames"]) < frame_start + sample_frames:
            fail(f"{aid}: session shorter than the block")
        rebuilt = bytearray(sample_bytes)
        for k, p in enumerate(pins):
            if int(p["chunk_index"]) != args.start_chunk + k:
                fail(f"{aid}: chunk index {p['chunk_index']} breaks contiguity")
            path = downloads / "sessions" / aid / "chunks" / f"chunk_t{int(p['t0']):06d}.zlib"
            payload = path.read_bytes()
            if len(payload) != int(p["stored_bytes"]):
                fail(f"{path.name} of {aid}: {len(payload)} bytes != pinned {p['stored_bytes']}")
            if p["sha256"] != "-":
                if hashlib.sha256(payload).hexdigest() != p["sha256"]:
                    fail(f"{path.name} of {aid}: sha256 differs from chunks.tsv")
            else:
                unpinned += 1
            raw = zlib.decompress(payload)
            if len(raw) != chunk_bytes:
                fail(f"{path.name} of {aid}: inflated {len(raw)} bytes != {chunk_bytes}")
            for f in range(cf):  # frame f of chunk k is frame k*cf+f of the sample
                dst = (k * cf + f) * frame_bytes
                rebuilt[dst : dst + frame_bytes] = raw[f * frame_bytes : (f + 1) * frame_bytes]
        r = by_asset[aid]
        name = f"sub-{s['subject_id']}_ses-{s['session_id']}_{aid[:8]}.u8"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        expected_files.add(name)
        sample = (root / rel).read_bytes()
        if sample != rebuilt:
            fail(f"{name}: bytes differ from the independent re-derivation")
        counts = [0] * 256
        for v in range(256):
            counts[v] = sample.count(v)
        present = [v for v in range(256) if counts[v]]
        if len(present) < args.min_distinct:
            fail(f"{name}: only {len(present)} distinct values")
        for f in range(sample_frames):
            fr = sample[f * frame_bytes : (f + 1) * frame_bytes]
            if fr.count(fr[0]) == frame_bytes:
                fail(f"{name}: frame {f} is constant")
        digest = hashlib.sha256(sample).hexdigest()
        if digest in hashes:
            fail(f"{name}: duplicate sample content")
        hashes.add(digest)
        mean = round(sum(v * c for v, c in enumerate(counts)) / len(sample), 4)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": sample_bytes, "value_count": sample_bytes,
            "shape": [sample_frames, side, side], "subject_id": s["subject_id"], "session_id": s["session_id"],
            "nwb_identifier": s["nwb_identifier"], "led0": int(s["led0"]), "session_frames": int(s["frames"]),
            "frame_start": frame_start, "frame_stop": frame_start + sample_frames,
            "chunk_indices": [args.start_chunk + k for k in range(args.block_chunks)],
            "distinct_values": len(present), "zero_count": counts[0], "saturated_count": counts[255],
            "min": present[0], "max": present[-1], "mean": mean, "sha256": digest,
        }
        for key, value in want.items():
            if r.get(key) != value:
                fail(f"{name}: index field {key}={r.get(key)!r}, expected {value!r}")
        total += len(sample)
    on_disk = {p.name for p in sample_dir.iterdir()}
    if on_disk != expected_files:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_files)[:5]}")
    subjects = {r["subject_id"] for r in rows}
    if not args.no_subject_check and subjects != EXPECTED_SUBJECTS:
        fail(f"subjects {sorted(subjects)} != {sorted(EXPECTED_SUBJECTS)}")
    if not args.no_manifest:
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        primary = [x for x in manifest["series"] if x.get("role") == "primary"]
        if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
            fail("manifest must declare exactly the one primary series")
        if primary[0]["sample_count"] != len(rows) or primary[0]["total_size_bytes"] != total:
            fail(f"manifest totals {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total}")
    if unpinned:
        fail(f"{unpinned} block chunks still lack a pinned sha256 in chunks.tsv")
    print(f"verify ok samples={len(rows)} bytes={total} subjects={sorted(subjects)} unpinned_chunk_sha256={unpinned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
