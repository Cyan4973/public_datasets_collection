#!/usr/bin/env python3
"""Independent verification of the DANDI:001851 wing/body kinematics build.

Re-derives every sample from the downloaded NWB files without using fly.py's
decode or policy code: it navigates the HDF5 tree with the shared low-level
reader (nwb_hdf5.H5File), but checks datatype/filter/chunk geometry itself,
inflates chunks with plain zlib.decompress, classifies values by their IEEE-754
bit patterns (not float comparisons), and re-applies the trial exclusion rule.
Then it byte-compares every emitted sample, recomputes index statistics, and
checks the index and manifest totals. Only the constants (channel order,
thresholds) are shared with fly.py, since they are the contract.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fly as C  # noqa: E402  (constants only: channel order, thresholds, paths)

H = C.H
EXP_MASK = 0x7FF0000000000000
MANT_MASK = 0x000FFFFFFFFFFFFF


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def dataset_values(f, address: int) -> bytes:
    info = f.dataset(address)
    shape = tuple(info["shape"])
    if len(shape) != 1 or shape[0] < 1:
        raise ValueError(f"rank/shape {shape}")
    if bytes(info["datatype"])[:20] != H.H5T_IEEE_F64LE:
        raise ValueError("datatype is not IEEE f64 LE")
    if info["layout_class"] != 2 or int(info["element_size"]) != 8:
        raise ValueError("not a chunked 8-byte dataset")
    filters = info["filters"]
    if [flt[0] for flt in filters] != [1]:
        raise ValueError(f"filters {filters}")
    n = shape[0]
    chunk = int(info["chunk_shape"][0])
    entries = sorted(f.chunks(int(info["chunk_btree"]), 1), key=lambda e: e["offsets"])
    if [e["offsets"] for e in entries] != [(k, 0) for k in range(0, n, chunk)]:
        raise ValueError("chunk grid")
    out = b""
    for entry in entries:
        if entry["filter_mask"]:
            raise ValueError("filter mask")
        block = zlib.decompress(f.read(entry["address"], entry["stored_bytes"]))
        if len(block) != 8 * chunk:
            raise ValueError("chunk length")
        out += block
    return out[: 8 * n]


def classify(data: bytes) -> dict:
    """Bit-pattern classification of float64 values."""
    nan = 0
    finite: list[float] = []
    for (bits,) in struct.iter_unpack("<Q", data):
        if bits & EXP_MASK == EXP_MASK:
            if bits & MANT_MASK:
                nan += 1
                continue
            raise ValueError("infinite value")
        value = struct.unpack("<d", struct.pack("<Q", bits))[0]
        if not -C.ANGLE_LIMIT <= value <= C.ANGLE_LIMIT:
            raise ValueError(f"angle {value} out of range")
        finite.append(value)
    return {"nan": nan, "finite": finite}


def rederive(raw: bytes) -> tuple[int, dict[str, list[bytes]], bytes]:
    f = H.H5File(raw, len(raw))
    out: dict[str, list[bytes]] = {}
    stamps = None
    frames = None
    for sid, group, channels in ((C.WING_SERIES, C.WING_GROUP, C.WING_CHANNELS),
                                 (C.BODY_SERIES, C.BODY_GROUP, C.BODY_CHANNELS)):
        g = f.resolve(group)
        if f.attributes(f.messages(g)).get("neurodata_type") != "CompassDirection":
            raise ValueError(f"{group} type")
        members = f.group_links(g)
        if set(members) != {name for name, _ in channels}:
            raise ValueError(f"{group} members {sorted(members)}")
        out[sid] = []
        for name, description in channels:
            s = members[name]
            attrs = f.attributes(f.messages(s))
            if (attrs.get("neurodata_type"), attrs.get("description")) != ("SpatialSeries", description):
                raise ValueError(f"{name} attributes")
            links = f.group_links(s)
            dinfo = f.dataset(links["data"])["attributes"]
            if (dinfo.get("unit"), dinfo.get("conversion"), dinfo.get("offset", 0.0)) != ("degrees", 1.0, 0.0):
                raise ValueError(f"{name} unit/conversion/offset")
            data = dataset_values(f, links["data"])
            ts = dataset_values(f, links["timestamps"])
            if len(ts) != len(data):
                raise ValueError(f"{name} timestamps length")
            if stamps is None:
                stamps, frames = ts, len(data) // 8
            elif ts != stamps:
                raise ValueError(f"{name} timestamps differ")
            out[sid].append(data)
    return frames, out, stamps


def check_timestamps(ts: bytes) -> float:
    values = [v for (v,) in struct.iter_unpack("<d", ts)]
    steps = [b - a for a, b in zip(values, values[1:])]
    if steps and (max(steps) - C.FRAME_STEP > C.STEP_TOLERANCE or C.FRAME_STEP - min(steps) > C.STEP_TOLERANCE):
        raise ValueError("timestamp steps")
    if not (C.T_MIN <= values[0] and values[-1] <= C.T_MAX):
        raise ValueError("timestamp window")
    return values[0]


def exclusion(frames: int, chans: dict[str, list[dict]]) -> str:
    if frames < C.MIN_FRAMES:
        return "short"
    for stats in chans.values():
        for c in stats:
            if c["nan"] * 2 > frames:  # MAX_NAN_FRACTION = 0.5
                return "nan"
            if len(set(c["finite"])) < C.MIN_DISTINCT:
                return "degenerate"
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    if C.MAX_NAN_FRACTION != 0.5:
        fail("verify hard-codes the 0.5 NaN-share rule; update both")
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    downloads = data_root / "downloads" / C.DATASET_ID
    index_path = data_root / "index" / C.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in rows:
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row

    lines = (recipe_dir / "assets.tsv").read_text(encoding="utf-8").splitlines()[1:]
    assets = [line.split("\t") for line in lines if line]
    if len(assets) != C.NWB_COUNT:
        fail("asset count")
    expected_paths = set()
    totals = {C.WING_SERIES: [0, 0], C.BODY_SERIES: [0, 0]}
    hashes = {C.WING_SERIES: set(), C.BODY_SERIES: set()}
    excluded = 0
    nan_total = 0
    seen_wing: dict[bytes, str] = {}
    seen_body: dict[bytes, str] = {}
    dup_paths: dict[str, list[str]] = {}
    for _, asset_id, _, size, sha, _, path in assets:
        raw = (downloads / "nwb" / f"{asset_id}.nwb").read_bytes()
        if len(raw) != int(size) or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"{asset_id}: size/sha256 mismatch")
        try:
            frames, chans, ts = rederive(raw)
            t0 = check_timestamps(ts)
            stats = {sid: [classify(c) for c in chans[sid]] for sid in chans}
        except ValueError as exc:
            fail(f"{path}: {exc}")
        if exclusion(frames, stats):
            excluded += 1
            continue
        pair = tuple(hashlib.sha256(b"".join(chans[sid])).digest() for sid in (C.WING_SERIES, C.BODY_SERIES))
        hits = {seen_wing.get(pair[0]), seen_body.get(pair[1])}
        if hits != {None}:
            kept = seen_wing.get(pair[0])
            if len(hits) != 1 or kept.split("/")[0] != path.split("/")[0]:
                fail(f"{path}: partial or cross-subject duplicate")
            dup_paths.setdefault(kept, []).append(path)
            continue
        seen_wing[pair[0]] = path
        seen_body[pair[1]] = path
        name = path.rsplit("/", 1)[-1].replace(C.NWB_SUFFIX, ".bin")
        for sid, channels in ((C.WING_SERIES, C.WING_CHANNELS), (C.BODY_SERIES, C.BODY_CHANNELS)):
            rel = f"samples/{C.DATASET_ID}/{sid}/{name}"
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"missing index row {rel}")
            payload = b"".join(chans[sid])
            sample = (data_root / rel).read_bytes()
            if sample != payload:
                fail(f"{rel}: bytes differ from re-derived source channels")
            digest = hashlib.sha256(sample).hexdigest()
            if digest in hashes[sid]:
                fail(f"{rel}: duplicate sample")
            hashes[sid].add(digest)
            finite = [v for c in stats[sid] for v in c["finite"]]
            nan = sum(c["nan"] for c in stats[sid])
            nan_total += nan
            want = {
                "dataset_id": C.DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(sample), "value_count": len(sample) // 8,
                "shape": [len(channels), frames], "frames": frames, "sha256": digest,
                "source_asset_id": asset_id, "source_sha256": sha, "source_path": path,
                "min": min(finite), "max": max(finite), "nan_count": nan, "t_first_s": t0,
                "channel_order": [n.replace("SpatialSeries", "") for n, _ in channels],
            }
            for key, value in want.items():
                if row.get(key) != value:
                    fail(f"{rel}: index {key}={row.get(key)!r}, re-derived {value!r}")
            if len(sample) != len(channels) * frames * 8:
                fail(f"{rel}: shape/size mismatch")
            totals[sid][0] += 1
            totals[sid][1] += len(sample)
    for row in rows:
        if row.get("duplicate_source_paths") != dup_paths.get(row["source_path"], []):
            fail(f"{row['sample_path']}: duplicate_source_paths mismatch")
    if set(by_path) != expected_paths:
        fail(f"index has {len(set(by_path) - expected_paths)} unexpected rows")
    for sid in totals:
        on_disk = {f"samples/{C.DATASET_ID}/{sid}/{p.name}"
                   for p in (data_root / "samples" / C.DATASET_ID / sid).iterdir()}
        if on_disk != {p for p in expected_paths if f"/{sid}/" in p}:
            fail(f"{sid}: sample directory holds unexpected files")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest["series"]}
    for sid, (count, size) in totals.items():
        if declared[sid]["sample_count"] != count or declared[sid]["total_size_bytes"] != size:
            fail(f"{sid}: manifest {declared[sid]['sample_count']}/{declared[sid]['total_size_bytes']} "
                 f"!= realized {count}/{size}")
        print(f"verify series={sid} samples={count} bytes={size}")
    print(f"verify ok trials={len(assets)} excluded={excluded} "
          f"upstream_duplicates={sum(map(len, dup_paths.values()))} nan_values={nan_total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
