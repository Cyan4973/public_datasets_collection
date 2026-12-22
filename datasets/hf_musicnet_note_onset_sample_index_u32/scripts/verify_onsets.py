#!/usr/bin/env python3
"""Independent verifier for hf_musicnet_note_onset_sample_index_u32.

Does not import musicnet_labels.py. Re-reads every pinned label CSV with a
separate byte-level line splitter, re-derives the expected uint32 payload with
array('I'), and checks it byte-for-byte against each emitted sample, the index
row, the sample directory listing, the acceptance floors and the manifest
totals. Same missing-value policy as build: any malformed row is fatal, nothing
is dropped or imputed.

Usage: verify_onsets.py <data_root> <sources.tsv> <manifest.toml>
"""
from __future__ import annotations

import array
import hashlib
import json
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_musicnet_note_onset_sample_index_u32"
SERIES_ID = "note_onset_sample_index_u32"
HEADER = b"start_time,end_time,instrument,note,start_beat,end_beat,note_value"
EXPECTED_FILES = 330
EXPECTED_TRAIN = 320
EXPECTED_TEST = 10
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()


def onsets_of(data: bytes, where: str) -> list[int]:
    if b"\r" in data:
        fail(f"{where}: CR line endings")
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if not lines or lines[0] != HEADER:
        fail(f"{where}: header mismatch")
    out = []
    for n, line in enumerate(lines[1:], start=2):
        fields = line.split(b",")
        if len(fields) != 7:
            fail(f"{where}:{n}: {len(fields)} fields")
        s, e = fields[0], fields[1]
        if not (s.isdigit() and e.isdigit()):
            fail(f"{where}:{n}: non-integer start/end {s!r},{e!r}")
        s_i, e_i = int(s), int(e)
        if s_i >= 1 << 32 or e_i < s_i:
            fail(f"{where}:{n}: start {s_i} end {e_i} out of range")
        out.append(s_i)
    if not out:
        fail(f"{where}: no notes")
    return out


def main() -> None:
    data_root, sources_path, manifest_path = (Path(a) for a in sys.argv[1:4])
    src_lines = sources_path.read_text().splitlines()
    cols = src_lines[0].split("\t")
    sources = [dict(zip(cols, ln.split("\t"))) for ln in src_lines[1:]]
    splits = [s["split"] for s in sources]
    if len(sources) != EXPECTED_FILES or splits.count("train") != EXPECTED_TRAIN or splits.count("test") != EXPECTED_TEST:
        fail(f"sources.tsv does not list 320 train + 10 test files")
    if len({s["musicnet_id"] for s in sources}) != EXPECTED_FILES:
        fail("duplicate MusicNet ids in sources.tsv")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index) or len(index) != EXPECTED_FILES:
        fail(f"index has {len(index)} rows ({len(by_path)} unique), expected {EXPECTED_FILES}")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(f"{s['split']}_{s['musicnet_id']}.u32" for s in sources)
    if on_disk != expected_names:
        fail("sample directory listing differs from sources.tsv")

    counts, total_bytes, total_inv, files_inv = [], 0, 0, []
    global_max, wav_margin_min = 0, None
    residues: dict[int, int] = {}
    for s in sources:
        raw_src = (data_root / "downloads" / DATASET_ID / s["path"]).read_bytes()
        if len(raw_src) != int(s["size_bytes"]) or blob_id(raw_src) != s["git_blob_sha1"]:
            fail(f"{s['path']}: local label file differs from pin")
        vals = onsets_of(raw_src, s["path"])
        arr = array.array("I", vals)
        if arr.itemsize != 4:
            fail("array('I') is not 4 bytes on this platform")
        if sys.byteorder == "big":
            arr.byteswap()
        expected = arr.tobytes()
        name = f"{s['split']}_{s['musicnet_id']}.u32"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        got = (data_root / rel).read_bytes()
        if got != expected:
            fail(f"{rel}: payload differs from re-derived start_time column")
        row = by_path.get(rel)
        if row is None:
            fail(f"{rel}: missing index row")
        inv = sum(1 for a, b in zip(vals, vals[1:]) if b < a)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(expected), "value_count": len(vals),
            "musicnet_id": int(s["musicnet_id"]), "split": s["split"], "source_path": s["path"],
            "source_git_blob_sha1": s["git_blob_sha1"], "min": min(vals), "max": max(vals),
            "distinct_values": len(set(vals)), "row_order_inversions": inv,
            "sha256": hashlib.sha256(expected).hexdigest(),
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
        if len(set(vals)) < 2:
            fail(f"{rel}: constant onset series")
        # Recording-length bound: MusicNet wavs carry 4 bytes per audio frame,
        # so an onset index must stay below wav_bytes / 4.
        wav_bytes = int(s["wav_size_bytes"])
        if max(vals) * 4 >= wav_bytes:
            fail(f"{rel}: max onset {max(vals)} beyond recording ({wav_bytes} wav bytes)")
        margin = wav_bytes // 4 - max(vals)
        wav_margin_min = margin if wav_margin_min is None else min(wav_margin_min, margin)
        for v in vals:
            residues[v % 512] = residues.get(v % 512, 0) + 1
        counts.append(len(vals))
        total_bytes += len(expected)
        total_inv += inv
        if inv:
            files_inv.append((name, inv))
        global_max = max(global_max, max(vals))

    total_values = sum(counts)
    median = statistics.median(counts)
    if total_values < MIN_TOTAL_VALUES:
        fail(f"total values {total_values} below floor")
    if median < MIN_MEDIAN_VALUES:
        fail(f"median sample {median} values below floor")
    if global_max < 1 << 24:
        fail(f"global max onset {global_max} never uses the upper uint32 bytes")

    manifest = tomllib.loads(manifest_path.read_text())
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series note_onset_sample_index_u32")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")

    if total_inv == 0:
        print("row_order: start_time is non-decreasing in every one of the 330 files")
    else:
        print(f"row_order: {total_inv} inversions in {len(files_inv)} files (kept in stored order, not re-sorted): "
              + ", ".join(f"{n}={c}" for n, c in files_inv[:20]))
    top = sorted(residues.items(), key=lambda kv: -kv[1])[:6]
    print(f"residues_mod_512_top={top} distinct_residues={len(residues)}")
    print(f"verify_ok samples={len(index)} values={total_values} bytes={total_bytes} median={median} "
          f"min_values={min(counts)} max_values={max(counts)} global_max={global_max} "
          f"min_wav_margin_frames={wav_margin_min}")


if __name__ == "__main__":
    main()
