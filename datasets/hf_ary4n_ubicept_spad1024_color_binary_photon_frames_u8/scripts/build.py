#!/usr/bin/env python3
"""Build: emit one raw uint8 sample per fetched binary SPAD frame (local files only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from pathlib import Path

DATASET_ID = "hf_ary4n_ubicept_spad1024_color_binary_photon_frames_u8"
SERIES_ID = "spad_photon_detection_u8"
SCENES = ["christmasLights0003", "compositeScene0001", "dieDrop0001", "dieDrop0002", "helmet0001", "helmet0002"]
PER_SCENE = 50
FRAME = 1024 * 1024


def load_records(path: Path) -> list[dict]:
    recs: dict[int, dict] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            recs[r["target_index"]] = r  # last record for a target wins (resumed runs)
    if sorted(recs) != list(range(PER_SCENE)):
        raise SystemExit(f"{path}: expected target indices 0..{PER_SCENE - 1}, got {len(recs)}")
    return [recs[j] for j in range(PER_SCENE)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    frames = root / "downloads" / DATASET_ID / "frames"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    sdir.mkdir(parents=True, exist_ok=True)
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()

    rows, per_scene_stats = [], {}
    seen_sha = set()
    for sc in SCENES:
        recs = load_records(frames / sc / "frames.jsonl")
        p1s = []
        prev_pos = -1
        for r in recs:
            if r["scene"] != sc or r["type_id"] != "FramesChunkUInt8" or r["cfa_pattern"] != "BGGR":
                raise SystemExit(f"{sc}/{r['chunk']}: record metadata mismatch")
            m = r["names_in_group"]
            j = r["target_index"]
            if r["target_position"] != ((2 * j + 1) * m) // (2 * PER_SCENE):
                raise SystemExit(f"{sc}/{r['chunk']}: target position not the pinned even spacing")
            if r["position"] != r["target_position"] + len(r["skipped"]) or r["position"] <= prev_pos:
                raise SystemExit(f"{sc}/{r['chunk']}: inconsistent selection position")
            if any(s["reason"] not in ("frame_dropped", "all_zero", "not_in_btree") for s in r["skipped"]):
                raise SystemExit(f"{sc}/{r['chunk']}: unexpected skip reason")
            prev_pos = r["position"]
            data = (frames / sc / f"{r['chunk']}.u8").read_bytes()
            if len(data) != FRAME or hashlib.sha256(data).hexdigest() != r["sha256"]:
                raise SystemExit(f"{sc}/{r['chunk']}: size/sha256 mismatch with download record")
            if data.translate(None, b"\x00\x01"):
                raise SystemExit(f"{sc}/{r['chunk']}: value outside {{0,1}}")
            ones = data.count(1)
            if ones != r["ones"] or ones == 0 or ones == FRAME:
                raise SystemExit(f"{sc}/{r['chunk']}: degenerate or inconsistent frame (ones={ones})")
            if r["sha256"] in seen_sha:
                raise SystemExit(f"{sc}/{r['chunk']}: duplicate frame content")
            seen_sha.add(r["sha256"])
            # uint8 is byte-order neutral: the stored row-major HxW bytes are the samples
            name = f"{sc}__chunk{r['chunk']}.bin"
            (sdir / name).write_bytes(data)
            p1s.append(ones / FRAME)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": FRAME, "value_count": FRAME,
                "shape": [1024, 1024], "axes": ["row", "col"], "cfa_pattern": "BGGR",
                "scene": sc, "chunk_id": r["chunk"], "sorted_position": r["position"],
                "chunks_in_file": m, "camera_timestamp": r["timestamp"],
                "min": 0, "max": 1, "ones": ones, "p1": round(ones / FRAME, 6), "sha256": r["sha256"],
            })
        per_scene_stats[sc] = {
            "frames": len(p1s), "chunks_in_file": recs[0]["names_in_group"],
            "p1_mean": round(statistics.fmean(p1s), 4), "p1_min": round(min(p1s), 4),
            "p1_max": round(max(p1s), 4),
            "skipped": sum(len(r["skipped"]) for r in recs),
        }
    with idx_path.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
             "total_size_bytes": len(rows) * FRAME, "scenes": per_scene_stats}
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
