#!/usr/bin/env python3
"""Verify: independently re-derive every sample from the downloaded frames and
check index, manifest totals, value domain and non-degeneracy."""
from __future__ import annotations

import argparse
import hashlib
import json
import tomllib
from pathlib import Path

DATASET_ID = "hf_ary4n_ubicept_spad1024_color_binary_photon_frames_u8"
FRAME = 1024 * 1024
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    man = tomllib.loads(Path(a.manifest).read_text())
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    ser = series[0]
    sid = ser["id"]
    per_scene = 50
    scenes = ["christmasLights0003", "compositeScene0001", "dieDrop0001", "dieDrop0002", "helmet0001", "helmet0002"]

    # expected selection, re-derived from the download records
    frames = root / "downloads" / DATASET_ID / "frames"
    expected = {}
    for sc in scenes:
        recs = {}
        for line in (frames / sc / "frames.jsonl").read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                recs[r["target_index"]] = r
        if sorted(recs) != list(range(per_scene)):
            fail(f"{sc}: incomplete download records")
        chunks = set()
        for j, r in recs.items():
            m = r["names_in_group"]
            if r["target_position"] != ((2 * j + 1) * m) // (2 * per_scene):
                fail(f"{sc}: target {j} not evenly spaced")
            if r["chunk"] in chunks:
                fail(f"{sc}: chunk {r['chunk']} selected twice")
            chunks.add(r["chunk"])
            expected[f"samples/{DATASET_ID}/{sid}/{sc}__chunk{r['chunk']}.bin"] = (sc, r)

    rows = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if x.strip()]
    if len(rows) != len(expected) or {r["sample_path"] for r in rows} != set(expected):
        fail("index sample set differs from the re-derived selection")
    on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in (root / "samples" / DATASET_ID / sid).iterdir()}
    if on_disk != set(expected):
        fail("sample directory contains missing or extra files")

    total = 0
    shas = set()
    per_scene_p1: dict[str, list[float]] = {sc: [] for sc in scenes}
    for row in rows:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["sample_size_bytes"], row["value_count"]) != (
                DATASET_ID, sid, "uint", 8, "little", 1, FRAME, FRAME):
            fail(f"index row fields wrong for {row['sample_path']}")
        sc, rec = expected[row["sample_path"]]
        src = (frames / sc / f"{rec['chunk']}.u8").read_bytes()
        out = (root / row["sample_path"]).read_bytes()
        if out != src:
            fail(f"{row['sample_path']}: sample bytes differ from the downloaded frame")
        digest = hashlib.sha256(out).hexdigest()
        if len(out) != FRAME or digest != rec["sha256"] or row.get("sha256") != digest:
            fail(f"{row['sample_path']}: size/sha mismatch")
        if out.translate(None, b"\x00\x01"):
            fail(f"{row['sample_path']}: value outside {{0,1}}")
        ones = out.count(1)
        if ones == 0 or ones == FRAME:
            fail(f"{row['sample_path']}: constant frame")
        if ones != row["ones"] or (row["min"], row["max"]) != (0, 1):
            fail(f"{row['sample_path']}: index ones/min/max mismatch")
        # structural non-degeneracy: rows of the frame must not all be identical
        if out[:1024] * 1024 == out:
            fail(f"{row['sample_path']}: frame is one repeated row")
        if digest in shas:
            fail(f"{row['sample_path']}: duplicate frame")
        shas.add(digest)
        per_scene_p1[sc].append(ones / FRAME)
        total += len(out)

    for sc, p in per_scene_p1.items():
        if len(p) != per_scene:
            fail(f"{sc}: {len(p)} samples")
        mean = sum(p) / len(p)
        if not 0.005 < mean < 0.95:
            fail(f"{sc}: implausible detection probability {mean:.4f}")
        print(f"{sc}: {len(p)} frames, p(1) mean {mean:.4f} min {min(p):.4f} max {max(p):.4f}")

    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']}"
             f" != realized {len(rows)}/{total}")
    print(f"VERIFY OK: {len(rows)} samples, {total} bytes, series {sid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
