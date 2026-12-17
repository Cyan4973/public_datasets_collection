#!/usr/bin/env python3
"""Independent verifier for the DANDI:001461 ROI event-trace samples.

Deliberately avoids texture_events.py's decode path:
  * re-locates every pinned plane by direct HDF5 path resolution
    (/processing/<plane>/event_timeseries/data) instead of the group walk;
  * re-derives each ROI column from the raw range bytes as 32-bit words via a
    strided memoryview (no float decode), classifies finiteness and zeros
    from the IEEE-754 bit patterns, and re-applies the shared drop rule
    (all finite and nonzero * 1000 >= frames);
  * byte-compares every sample, checks every index field, min/max from the
    stored float32, duplicates, constant samples, stray files, the build
    stats and the manifest sample_count / total_size_bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001461_openscope_texture_l0_events_f32"
SERIES_ID = "aind_roi_event_trace_f32"
PLANE_RE = re.compile(r"^VIS[a-z]+_[0-9]$")
EXP_MASK = 0x7F800000
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def tsv(path: Path) -> list[dict[str, str]]:
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:]]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--recipe-dir", required=True)
    parser.add_argument("--block-size", type=int, default=H.BLOCK_SIZE)
    parser.add_argument("--no-manifest", action="store_true", help="self-test only")
    args = parser.parse_args()
    if sys.byteorder != "little":
        fail("this verifier reads raw little-endian words and must run on a little-endian host")
    data_root, recipe = Path(args.data_root), Path(args.recipe_dir)
    downloads = data_root / "downloads" / DATASET_ID
    sessions = tsv(recipe / "sessions.tsv")
    planes = tsv(recipe / "planes.tsv")
    inventory = {(r["asset_id"], r["plane"]): r for r in tsv(downloads / "inventory.tsv")}

    # 1. Independent HDF5 location of every pinned plane.
    by_asset: dict[str, list[dict[str, str]]] = {}
    for p in planes:
        by_asset.setdefault(p["asset_id"], []).append(p)
    for s in sessions:
        aid, size = s["asset_id"], int(s["size_bytes"])
        f = H.H5File(H.BlockStore(downloads / "sessions" / aid / "meta", size, args.block_size), size)
        if f.scalar_string(f.resolve("/identifier")) != s["nwb_identifier"]:
            fail(f"{aid}: NWB identifier changed")
        names = {n for n in f.group_links(f.resolve("/processing")) if PLANE_RE.match(n)}
        if names != {p["plane"] for p in by_asset[aid]}:
            fail(f"{aid}: plane set {sorted(names)} differs from planes.tsv")
        for p in by_asset[aid]:
            info = f.dataset(f.resolve(f"/processing/{p['plane']}/event_timeseries/data"))
            dtype = bytes(info["datatype"])
            if (tuple(info["shape"]) != (int(p["frames"]), int(p["rois"])) or info["layout_class"] != 1
                    or info["filters"] or dtype[:20] != H.H5T_IEEE_F32LE or any(dtype[20:])
                    or int(info["contiguous_address"]) != int(p["data_address"])
                    or int(info["contiguous_size"]) != int(p["data_bytes"])):
                fail(f"{aid} {p['plane']}: HDF5 layout differs from planes.tsv")

    # 2. Expected samples from the raw plane bytes.
    subject = {s["asset_id"]: s["subject_id"] for s in sessions}
    expected: dict[str, dict[str, object]] = {}
    drops: dict[str, int] = {}
    for p in planes:
        aid, plane = p["asset_id"], p["plane"]
        frames, rois = int(p["frames"]), int(p["rois"])
        raw = (downloads / "sessions" / aid / "data" / f"{plane}.f32le").read_bytes()
        if len(raw) != frames * rois * 4 or len(raw) != int(p["data_bytes"]):
            fail(f"{aid} {plane}: range file size {len(raw)}")
        if hashlib.sha256(raw).hexdigest() != inventory[(aid, plane)]["sha256"]:
            fail(f"{aid} {plane}: range file SHA-256 differs from inventory.tsv")
        words = memoryview(raw).cast("I")
        for j in range(rois):
            column = words[j::rois]
            values = column.tolist()
            nonfinite = sum(1 for w in values if (w & EXP_MASK) == EXP_MASK)
            zeros = values.count(0) + values.count(0x80000000)
            nonzero = frames - zeros
            if nonfinite or nonzero * 1000 < frames:
                reason = "non_finite" if nonfinite else ("all_zero" if nonzero == 0 else "under_0.1pct_nonzero")
                drops[reason] = drops.get(reason, 0) + 1
                continue
            payload = column.tobytes()
            floats = struct.unpack(f"<{frames}f", payload)
            name = f"samples/{DATASET_ID}/{SERIES_ID}/sub-{subject[aid]}_{plane}_roi{j:03d}.f32"
            expected[name] = {"payload_sha": hashlib.sha256(payload).hexdigest(), "frames": frames,
                              "zeros": zeros, "nonzero": nonzero, "min": min(floats), "max": max(floats),
                              "negative": sum(1 for v in floats if v < 0.0), "asset": aid, "plane": plane, "j": j}

    # 3. Index rows and sample files.
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    seen_paths, seen_sha = set(), set()
    total_bytes = total_values = total_zeros = 0
    for row in rows:
        for key in REQUIRED:
            if key not in row:
                fail(f"index row lacks {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index row constants wrong: {row['sample_path']}")
        name = row["sample_path"]
        if name in seen_paths:
            fail(f"duplicate index path {name}")
        seen_paths.add(name)
        want = expected.get(name)
        if want is None:
            fail(f"indexed sample {name} should not exist (dropped or unknown)")
        data = (data_root / name).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != want["payload_sha"] or row["sha256"] != sha:
            fail(f"{name}: bytes differ from the independently re-derived ROI column")
        if sha in seen_sha:
            fail(f"{name}: duplicate sample content")
        seen_sha.add(sha)
        if (row["value_count"] != want["frames"] or row["sample_size_bytes"] != 4 * want["frames"]
                or len(data) != 4 * want["frames"] or row["zero_count"] != want["zeros"]
                or row["nonzero_count"] != want["nonzero"] or row["negative_count"] != want["negative"]
                or row["min"] != want["min"] or row["max"] != want["max"]
                or row["asset_id"] != want["asset"] or row["plane"] != want["plane"] or row["roi_column"] != want["j"]):
            fail(f"{name}: index fields differ from re-derived values")
        if want["min"] == want["max"]:
            fail(f"{name}: constant sample")
        total_bytes += len(data)
        total_values += want["frames"]
        total_zeros += want["zeros"]
    missing = set(expected) - seen_paths
    if missing:
        fail(f"{len(missing)} expected samples missing from the index, e.g. {sorted(missing)[:2]}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != seen_paths:
        fail(f"sample directory has {len(on_disk - seen_paths)} stray / {len(seen_paths - on_disk)} missing files")
    if not rows:
        fail("no samples")

    # 4. Build stats and manifest.
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    if stats["samples"] != len(rows) or stats["total_bytes"] != total_bytes or stats["dropped"] != drops:
        fail(f"build_stats.json disagrees (samples={stats['samples']} dropped={stats['dropped']} vs {drops})")
    values_sorted = sorted(r["value_count"] for r in rows)
    median = values_sorted[len(values_sorted) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    if not args.no_manifest:
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest series missing")
        if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_values} median_values={median} "
          f"zero_fraction={total_zeros / total_values:.4f} dropped={drops} sessions={len(sessions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
