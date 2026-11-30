#!/usr/bin/env python3
"""Validate, build and verify The Well acoustic_scattering_maze pressure frames.

Subcommands
  check-meta     validate the pinned Hugging Face revision/tree API responses and card
  check-headers  validate one curl header dump for an exact 206 byte range
  inspect-head   parse a chunk file's two fetched metadata ranges, validate the layout
  plan           print the fetch plan (kind, trajectory, step, byte offset, bytes, name) of one chunk
  check-frame    validate one fetched pressure frame (size, finite, plausible range)
  check-density  validate one fetched density map (size, finite, positive, walls and paths present)
  build          emit samples + index from local downloads only
  verify         independently re-derive and check the emitted samples

Network I/O is done by download.sh with curl; this module only parses local
files. Pure standard library.
"""

from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import re
import shutil
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from well_h5 import H5, H5Error, Sparse, is_f32le  # noqa: E402

DATASET_ID = "the_well_acoustic_scattering_maze_pressure_f32"
SERIES_ID = "acoustic_maze_pressure_f32"
REPO = "polymathic-ai/acoustic_scattering_maze"
REVISION = "8df383a3223f40f7ce66fe77b4ff4d7006dbc272"
LICENSE = "cc-by-4.0"
CARD_SHA256 = "b5e1bb113e88ae307402dfee4600ad48b1f946b9d309db3efbbc563a79024eae"
TOTAL_HDF5_FILES = 20  # chunks 0-15 train, 16-17 valid, 18-19 test
CHUNKS = (0, 3, 6, 9, 12)

NTRAJ, NT, NX, NY = 100, 202, 256, 256
FRAME_VALUES = NX * NY
FRAME_BYTES = FRAME_VALUES * 4
T_MAX = 4.0

EXPECTED = {
    "file_size": 15_980_298_240,
    "head_range": (0, 65_535),
    "dims_range": (8_392_704, 8_396_583),
    "field_path": "/t0_fields/pressure",
    "field_shape": (NTRAJ, NT, NX, NY),
    "density_path": "/t0_fields/density",
    "sound_path": "/t0_fields/speed_of_sound",
    "velocity_path": "/t1_fields/velocity",
    # Asserted after being re-derived from each file's own layout messages.
    "field_address": 50_331_648,
    "density_address": 16_777_216,
    "grid": (NX, NY),
    "n_time": NT,
    "n_traj": NTRAJ,
}

# ------------------------------------------------------------ selection rule
# Trajectories 0, 4, 8, ..., 96 of each used train chunk (25 per chunk). The
# trajectory with rank r = traj // 4 contributes 5 saved steps
# 70 + 26 m + 6 (r mod 4), m = 0..4 (so 70..192 of 0..201; the 4 staggers give
# 20 distinct steps). Steps < 70 (t < 1.39) are never used: the field starts as
# flat zero with 1-6 rings and most maze cells are still exactly zero there.
TRAJ_STRIDE = 4
STEPS_PER_TRAJ = 5
T_FIRST = 70
T_SPACING = 26
T_STAGGER = 6
STAGGER_PERIOD = 4
EXPECTED_FRAMES = len(CHUNKS) * (NTRAJ // TRAJ_STRIDE) * STEPS_PER_TRAJ

# Scope rule (build and verify, per frame): a fetched frame is emitted only if
# at most half of its cells are exactly +-0.0 (the wavefront has not yet
# reached, or can never reach, those cells). Exact zeros are genuine stored
# values and are kept in emitted frames.
MAX_ZERO_FRACTION = 0.5
# Emitted-sample floors (verify): >= 25% distinct values, modal value <= 50%.
MIN_DISTINCT_FRACTION = 0.25
MAX_MODE_FRACTION = 0.5
# Download-time plausibility: rings have intensity U(3, 5); up to 6 rings may
# overlap. |p| above 32 would mean a decoding error, not physics.
P_ABS_PLAUSIBLE = 32.0
NEAR_ZERO = 1.0e-6
WALL_DENSITY_THRESHOLD = 1000.0
F32_EXP_MASK = 0x7F800000
F32_MANT_MASK = 0x007FFFFF


class RecipeError(RuntimeError):
    pass


# ----------------------------------------------------------------- sources
def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        row["chunk"] = int(row["chunk"])
        row["size_bytes"] = int(row["size_bytes"])
        expect = f"data/train/acoustic_scattering_maze_chunk_{row['chunk']}.hdf5"
        if row["split"] != "train" or row["repo_path"] != expect:
            raise RecipeError(f"sources.tsv row inconsistent: {row['repo_path']} != {expect}")
        rows.append(row)
    if tuple(r["chunk"] for r in rows) != CHUNKS:
        raise RecipeError(f"sources.tsv must list chunks {CHUNKS} in order")
    return rows


def chunk_dir(chunk: int) -> str:
    return f"chunk_{chunk:02d}"


# ------------------------------------------------------------ API metadata
def check_card_text(card: bytes) -> str:
    if hashlib.sha256(card).hexdigest() != CARD_SHA256:
        raise RecipeError(f"dataset card at the pinned revision changed: sha256={hashlib.sha256(card).hexdigest()}")
    text = card.decode("utf-8")
    front = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    if not front or not re.search(rf"^license:\s*{re.escape(LICENSE)}\s*$", front.group(1), flags=re.MULTILINE):
        raise RecipeError("README front matter does not declare license: cc-by-4.0")
    for needle in ("# Acoustic Scattering - Maze", r"201 steps of 256 \\(\times\\) 256 images", "Clawpack",
                   r"\\(K\\) is fixed at 4.0"):
        if needle not in text:
            raise RecipeError(f"README does not contain {needle!r}")
    return text


def check_meta(revision_json: Path, tree_json: Path, readme: Path, sources: list[dict]) -> None:
    info = json.loads(revision_json.read_text(encoding="utf-8"))
    if info.get("id") != REPO or info.get("sha") != REVISION:
        raise RecipeError(f"unexpected repository/revision {info.get('id')!r} {info.get('sha')!r}")
    if info.get("private") or info.get("gated") not in (False, None):
        raise RecipeError(f"repository is private or gated: private={info.get('private')} gated={info.get('gated')}")
    card_license = (info.get("cardData") or {}).get("license")
    if card_license != LICENSE or f"license:{LICENSE}" not in (info.get("tags") or []):
        raise RecipeError(f"dataset card license changed: cardData={card_license!r} tags={info.get('tags')}")
    siblings = {s.get("rfilename") for s in info.get("siblings") or []}
    hdf5 = sorted(p for p in siblings if p and p.endswith(".hdf5"))
    if len(hdf5) != TOTAL_HDF5_FILES or not {r["repo_path"] for r in sources} <= set(hdf5):
        raise RecipeError(f"revision HDF5 listing changed: {hdf5}")

    tree = json.loads(tree_json.read_text(encoding="utf-8"))
    files = {e["path"]: e for e in tree if e.get("type") == "file"}
    for row in sources:
        entry = files.get(row["repo_path"])
        if entry is None:
            raise RecipeError(f"tree API lacks {row['repo_path']}")
        lfs = entry.get("lfs") or {}
        if int(entry.get("size", -1)) != row["size_bytes"] or int(lfs.get("size", -1)) != row["size_bytes"]:
            raise RecipeError(f"size changed for {row['repo_path']}: {entry.get('size')}")
        if row["size_bytes"] != EXPECTED["file_size"]:
            raise RecipeError(f"unexpected file size in sources.tsv for {row['repo_path']}")
        if lfs.get("oid") != row["lfs_sha256"]:
            raise RecipeError(f"LFS sha256 changed for {row['repo_path']}: {lfs.get('oid')}")
        if entry.get("xetHash") not in (None, row["xet_hash"]):
            raise RecipeError(f"xet hash changed for {row['repo_path']}: {entry.get('xetHash')}")
    check_card_text(readme.read_bytes())
    print(f"meta_validation=ok repo={REPO} revision={REVISION} license={LICENSE} chunks={[r['chunk'] for r in sources]}")


# ------------------------------------------------------------ selection
def time_steps(rank: int) -> list[int]:
    steps = [T_FIRST + T_SPACING * m + T_STAGGER * (rank % STAGGER_PERIOD) for m in range(STEPS_PER_TRAJ)]
    if not (T_FIRST <= steps[0] and steps[-1] < NT):
        raise RecipeError(f"time steps {steps} out of range")
    return steps


def plan_chunk(n_traj: int = NTRAJ) -> list[dict]:
    return [{"trajectory": traj, "rank": traj // TRAJ_STRIDE, "steps": time_steps(traj // TRAJ_STRIDE)}
            for traj in range(0, n_traj, TRAJ_STRIDE)]


# ------------------------------------------------------------ HTTP headers
def check_headers(text: str, start: int, end: int, total: int, identities: set[str]) -> None:
    blocks = [b for b in re.split(r"(?=^HTTP/)", text, flags=re.MULTILINE) if b.strip()]
    responses = [b for b in blocks if not re.match(r"^HTTP/\S+\s+200\s+Connection established", b, re.IGNORECASE)]
    if not responses:
        raise RecipeError("no HTTP response in header dump")
    final = responses[-1]
    status = re.match(r"^HTTP/\S+\s+(\d+)", final)
    if not status or status.group(1) != "206":
        raise RecipeError(f"expected HTTP 206 for range {start}-{end}, got {status.group(1) if status else '?'}")
    content_range = re.search(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, re.IGNORECASE | re.MULTILINE)
    if not content_range or tuple(map(int, content_range.groups())) != (start, end, total):
        raise RecipeError(f"Content-Range mismatch: expected {start}-{end}/{total}, "
                          f"got {content_range.groups() if content_range else None}")
    seen = set()
    for block in responses:
        for name in ("etag", "x-linked-etag", "x-xet-hash"):
            for match in re.finditer(rf"^{name}:\s*\"?([0-9a-fA-F]{{64}})\"?\s*$", block, re.IGNORECASE | re.MULTILINE):
                seen.add(match.group(1).lower())
    if not seen & identities:
        raise RecipeError(f"response chain carries no pinned content identity (saw {sorted(seen)})")


# ------------------------------------------------------------ HDF5 layout
def _increasing(values: list[float]) -> bool:
    return all(math.isfinite(v) for v in values) and all(b > a for a, b in zip(values, values[1:]))


def inspect_head(head: bytes, dims: bytes, expected: dict = EXPECTED) -> dict:
    """Parse the fetched metadata ranges and validate the pinned layout."""
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    if len(head) != h1 - h0 + 1 or len(dims) != d1 - d0 + 1:
        raise RecipeError(f"metadata range sizes {len(head)}/{len(dims)} differ from the pinned ranges")
    view = Sparse([(h0, head), (d0, dims)], expected["file_size"])
    ntraj, nt, nx, ny = expected["field_shape"]
    try:
        h5 = H5(view)
        tree = h5.tree()
        root_attrs = h5.attributes(h5.messages(h5.root_header))
        need = [expected["field_path"], expected["density_path"], expected["sound_path"], expected["velocity_path"],
                "/dimensions/time", "/dimensions/x", "/dimensions/y"]
        missing = [p for p in need if p not in tree]
        if missing:
            raise RecipeError(f"missing HDF5 objects {missing}")
        shapes = {
            expected["field_path"]: (ntraj, nt, nx, ny),
            expected["density_path"]: (ntraj, nx, ny),
            expected["sound_path"]: (ntraj, nx, ny),
            expected["velocity_path"]: (ntraj, nt, nx, ny, 2),
        }
        fields = {}
        for path, shape in shapes.items():
            info = h5.dataset(tree[path])
            if tuple(info["shape"]) != shape:
                raise RecipeError(f"{path} shape {info['shape']} != {shape}")
            if not is_f32le(info["datatype"]):
                raise RecipeError(f"{path} datatype is not IEEE F32LE: {bytes(info['datatype']).hex()}")
            if info["filters"]:
                raise RecipeError(f"{path} has a filter pipeline {info['filters']}")
            if info["layout_class"] != 1:
                raise RecipeError(f"{path} layout class {info['layout_class']} is not contiguous")
            if info["size"] != math.prod(shape) * 4 or info["address"] + info["size"] > expected["file_size"]:
                raise RecipeError(f"{path} storage {info['address']}+{info['size']} inconsistent with shape/file")
            fields[path] = info
        spans = sorted((int(i["address"]), int(i["address"]) + int(i["size"])) for i in fields.values())
        if any(a_end > b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:])):
            raise RecipeError("field storage ranges overlap")
        p = fields[expected["field_path"]]
        dens = fields[expected["density_path"]]
        if p["address"] != expected["field_address"] or dens["address"] != expected["density_address"]:
            raise RecipeError(f"field addresses pressure={p['address']} density={dens['address']} "
                              "differ from the pinned layout")
        if p["address"] < d1 + 1 or dens["address"] < d1 + 1:
            raise RecipeError("field storage overlaps the metadata ranges")

        def vector(path: str, length: int) -> list[float]:
            info = h5.dataset(tree[path])
            if not is_f32le(info["datatype"]) or info["filters"] or info["layout_class"] != 1:
                raise RecipeError(f"{path} is not an unfiltered contiguous F32LE dataset")
            if tuple(info["shape"]) != (length,):
                raise RecipeError(f"{path} shape {tuple(info['shape'])} unexpected")
            if not (d0 <= info["address"] and info["address"] + info["size"] <= d1 + 1):
                raise RecipeError(f"{path} storage lies outside the pinned dims range")
            return [float(v) for v in h5.read_values(info)]

        time = vector("/dimensions/time", expected["n_time"])
        x = vector("/dimensions/x", expected["grid"][0])
        y = vector("/dimensions/y", expected["grid"][1])
    except H5Error as exc:
        raise RecipeError(f"HDF5 metadata error: {exc}") from exc
    for name, values in (("time", time), ("x", x), ("y", y)):
        if not _increasing(values):
            raise RecipeError(f"/dimensions/{name} is not finite and strictly increasing")
    n = expected["n_time"]
    if time[0] != 0.0 or time[-1] != T_MAX or any(abs(t - T_MAX * i / (n - 1)) > 1e-6 for i, t in enumerate(time)):
        raise RecipeError("/dimensions/time is not 0 .. 4 in 201 equal intervals")
    if not (x[0] == 0.0 and x[-1] == 1.0 and y[0] == 0.0 and y[-1] == 1.0):
        raise RecipeError("x/y extents changed from [0, 1]")
    if root_attrs.get("n_trajectories") != expected["n_traj"] or root_attrs.get("n_spatial_dims") != 2:
        raise RecipeError(f"root attributes n_trajectories={root_attrs.get('n_trajectories')!r} "
                          f"n_spatial_dims={root_attrs.get('n_spatial_dims')!r} unexpected")
    return {
        "superblock_version": h5.superblock_version,
        "field_address": p["address"],
        "field_size": p["size"],
        "field_shape": list(p["shape"]),
        "density_address": dens["address"],
        "time": time,
    }


def frame_offset(layout: dict, traj: int, step: int) -> int:
    ntraj, nt, nx, ny = layout["field_shape"]
    if not (0 <= traj < ntraj and 0 <= step < nt):
        raise RecipeError(f"frame ({traj}, {step}) out of range")
    return int(layout["field_address"]) + (traj * nt + step) * nx * ny * 4


def density_offset(layout: dict, traj: int) -> int:
    ntraj, _, nx, ny = layout["field_shape"]
    if not 0 <= traj < ntraj:
        raise RecipeError(f"density trajectory {traj} out of range")
    return int(layout["density_address"]) + traj * nx * ny * 4


# --------------------------------------------------------- frame checks
def decode(raw: bytes) -> tuple[array.array, array.array]:
    if len(raw) != FRAME_BYTES:
        raise RecipeError(f"frame has {len(raw)} bytes, expected {FRAME_BYTES}")
    bits = array.array("I")
    bits.frombytes(raw)
    floats = array.array("f")
    floats.frombytes(raw)
    if sys.byteorder != "little":
        bits.byteswap()
        floats.byteswap()
    return bits, floats


def check_frame(raw: bytes) -> dict:
    """Download-time check: size, finite, plausible pressure range, not all zero."""
    bits, floats = decode(raw)
    bad = sum(1 for b in bits if b & F32_EXP_MASK == F32_EXP_MASK)
    if bad:
        raise RecipeError(f"{bad} values are NaN or infinite")
    lo, hi = min(floats), max(floats)
    if lo < -P_ABS_PLAUSIBLE or hi > P_ABS_PLAUSIBLE:
        raise RecipeError(f"values {lo}..{hi} outside the plausible pressure range +-{P_ABS_PLAUSIBLE}")
    if lo == hi:
        raise RecipeError(f"constant frame ({lo})")
    return {"min": lo + 0.0, "max": hi + 0.0}


def check_density(raw: bytes) -> list[bool]:
    """Download-time check of one density map; returns the wall mask."""
    bits, floats = decode(raw)
    if any(b & F32_EXP_MASK == F32_EXP_MASK for b in bits) or min(floats) <= 0:
        raise RecipeError("density map has non-finite or non-positive values")
    wall = [v > WALL_DENSITY_THRESHOLD for v in floats]
    nwall = sum(wall)
    if not 0 < nwall < len(wall):
        raise RecipeError(f"density map has {nwall} wall cells of {len(wall)}; expected walls and paths")
    return wall


def frame_stats(raw: bytes, wall: list[bool]) -> dict:
    bits, floats = decode(raw)
    check_frame(raw)
    distinct = collections.Counter(bits)
    mode_bits, mode_count = distinct.most_common(1)[0]
    n = len(floats)
    zero = distinct.get(0, 0) + distinct.get(0x80000000, 0)
    nwall = sum(wall)
    path_vals = [v for v, w in zip(floats, wall) if not w]
    wall_abs = [abs(v) for v, w in zip(floats, wall) if w]
    path_zero = sum(1 for b, w in zip(bits, wall) if not w and b & 0x7FFFFFFF == 0)
    return {
        "value_count": n,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": min(floats) + 0.0,  # + 0.0 folds -0.0 into 0.0
        "max": max(floats) + 0.0,
        "mean": math.fsum(floats) / n,
        "rms": math.sqrt(math.fsum(v * v for v in floats) / n),
        "distinct_values": len(distinct),
        "mode_value": struct.unpack("<f", struct.pack("<I", mode_bits))[0] + 0.0,
        "mode_value_count": mode_count,
        "zero_values": zero,
        "zero_fraction": round(zero / n, 6),
        "negative_values": sum(1 for v in floats if v < 0),
        "subnormal_values": sum(1 for b in bits if b & F32_EXP_MASK == 0 and b & F32_MANT_MASK),
        "near_zero_fraction": round(sum(1 for v in floats if abs(v) < NEAR_ZERO) / n, 6),
        "wall_fraction": round(nwall / n, 6),
        "wall_abs_max": max(wall_abs) + 0.0 if wall_abs else 0.0,
        "path_zero_fraction": round(path_zero / max(1, n - nwall), 6),
        "path_rms": math.sqrt(math.fsum(v * v for v in path_vals) / max(1, len(path_vals))),
    }


def in_scope(stats: dict) -> bool:
    return stats["zero_values"] <= MAX_ZERO_FRACTION * stats["value_count"]


def check_emitted(stats: dict) -> None:
    if not in_scope(stats):
        raise RecipeError(f"emitted frame has {stats['zero_values']} exact zeros of {stats['value_count']}")
    if stats["distinct_values"] < MIN_DISTINCT_FRACTION * stats["value_count"]:
        raise RecipeError(f"emitted frame has only {stats['distinct_values']} distinct values")
    if stats["mode_value_count"] > MAX_MODE_FRACTION * stats["value_count"]:
        raise RecipeError(f"modal value covers {stats['mode_value_count']}/{stats['value_count']} cells")


# -------------------------------------------------------------- build/verify
def frame_name(traj: int, step: int) -> str:
    return f"p_traj{traj:03d}_t{step:03d}.f32le"


def density_name(traj: int) -> str:
    return f"density_traj{traj:03d}.f32le"


def sample_name(chunk: int, traj: int, step: int) -> str:
    return f"chunk{chunk:02d}_traj{traj:03d}_t{step:03d}.bin"


def fetch_plan(layout: dict) -> list[tuple[str, int, int, int, int, str]]:
    rows = []
    for sel in plan_chunk():
        traj = sel["trajectory"]
        rows.append(("density", traj, -1, density_offset(layout, traj), FRAME_BYTES, density_name(traj)))
        for step in sel["steps"]:
            rows.append(("pressure", traj, step, frame_offset(layout, traj, step), FRAME_BYTES, frame_name(traj, step)))
    return rows


def local_layout(downloads: Path, src: dict) -> dict:
    cdir = downloads / chunk_dir(src["chunk"])
    return inspect_head((cdir / "head.bin").read_bytes(), (cdir / "dims.bin").read_bytes())


def derive(downloads: Path, sources: list[dict], data_root: Path, samples_dir: Path) -> tuple[list[dict], dict]:
    """Re-derive the selection and scope decisions from local files."""
    check_card_text((downloads / "meta" / "README.md").read_bytes())
    rows: list[dict] = []
    decisions: dict[str, dict] = {}
    for src in sources:
        chunk = src["chunk"]
        layout = local_layout(downloads, src)
        cdir = downloads / chunk_dir(chunk)
        out_of_scope = []
        planned = 0
        for sel in plan_chunk():
            traj = sel["trajectory"]
            wall = check_density((cdir / density_name(traj)).read_bytes())
            for step in sel["steps"]:
                planned += 1
                raw = (cdir / frame_name(traj, step)).read_bytes()
                s = frame_stats(raw, wall)
                if not in_scope(s):
                    out_of_scope.append({"trajectory": traj, "step": step, "zero_fraction": s["zero_fraction"]})
                    continue
                path = samples_dir / SERIES_ID / sample_name(chunk, traj, step)
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": FRAME_BYTES,
                    "value_count": FRAME_VALUES,
                    "sample_shape": [NX, NY],
                    "sample_axes": ["x", "y"],
                    "chunk": chunk,
                    "split": "train",
                    "trajectory": traj,
                    "time_index": step,
                    "sim_time": layout["time"][step],
                    "source_url": f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/{src['repo_path']}",
                    "source_lfs_sha256": src["lfs_sha256"],
                    "hdf5_dataset": f"{EXPECTED['field_path']}[{traj}, {step}, :, :]",
                    "source_byte_offset": frame_offset(layout, traj, step),
                    "_raw": raw,
                    "_stats": s,
                })
        decisions[chunk_dir(chunk)] = {"planned_frames": planned, "dropped_out_of_scope": out_of_scope}
    return rows, decisions


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _dist(values: list[float]) -> dict:
    v = sorted(values)
    return {"min": v[0], "median": v[len(v) // 2], "max": v[-1]}


def summarize(index_rows: list[dict], aggregate_sha256: str, decisions: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "revision": REVISION,
        "sample_count": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "aggregate_sha256": aggregate_sha256,
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "trajectories": len({(r["chunk"], r["trajectory"]) for r in index_rows}),
        "distinct_time_indices": len({r["time_index"] for r in index_rows}),
        "samples_per_chunk": dict(collections.Counter(chunk_dir(r["chunk"]) for r in index_rows)),
        "distinct_values_per_sample": _dist([r["distinct_values"] for r in index_rows]),
        "zero_fraction_per_sample": _dist([r["zero_fraction"] for r in index_rows]),
        "near_zero_fraction_per_sample": {**_dist([r["near_zero_fraction"] for r in index_rows]),
                                          "threshold_abs": NEAR_ZERO},
        "wall_fraction_per_sample": _dist([r["wall_fraction"] for r in index_rows]),
        "path_zero_fraction_per_sample": _dist([r["path_zero_fraction"] for r in index_rows]),
        "subnormal_values_per_sample": _dist([r["subnormal_values"] for r in index_rows]),
        "rms_per_sample": _dist([r["rms"] for r in index_rows]),
        "mode_value_count_max": max(r["mode_value_count"] for r in index_rows),
        "decisions": decisions,
    }


def build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    sources = load_sources(Path(args.sources))
    out_dir = samples_dir / SERIES_ID
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, decisions = derive(downloads, sources, data_root, samples_dir)
    index_rows = []
    hashes: dict[str, str] = {}
    aggregate = hashlib.sha256()
    for row in rows:
        raw, stats = row["_raw"], row["_stats"]
        check_emitted(stats)
        if stats["sha256"] in hashes:
            raise RecipeError(f"{row['sample_path']} duplicates {hashes[stats['sha256']]}")
        hashes[stats["sha256"]] = row["sample_path"]
        tmp = data_root / (row["sample_path"] + ".part")
        tmp.write_bytes(raw)
        tmp.rename(data_root / row["sample_path"])
        aggregate.update(raw)
        out = public(row)
        out.update(stats)
        index_rows.append(out)
    for name, d in decisions.items():
        print(f"{name} planned={d['planned_frames']} dropped_out_of_scope={len(d['dropped_out_of_scope'])}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = index.with_suffix(".jsonl.part")
    tmp_index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    tmp_index.rename(index)
    summary = summarize(index_rows, aggregate.hexdigest(), decisions)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "decisions"}, sort_keys=True))


def verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    sources = load_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = manifest.get("series") or []
    if len(series) != 1 or series[0].get("id") != SERIES_ID or series[0].get("role") != "primary":
        raise RecipeError("manifest must declare exactly the one primary pressure series")
    series = series[0]
    expected, decisions = derive(downloads, sources, data_root, samples_dir)
    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(expected):
        raise RecipeError(f"index has {len(index_rows)} rows, expected {len(expected)}")
    on_disk = sorted(str(p.relative_to(data_root)) for p in samples_dir.rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in expected):
        raise RecipeError("sample directory contents differ from the expected sample set")
    hashes = set()
    aggregate = hashlib.sha256()
    total_bytes = 0
    for want, got in zip(expected, index_rows):
        for key, value in public(want).items():
            if got.get(key) != value:
                raise RecipeError(f"index field {key} for {want['sample_path']}: {got.get(key)!r} != {value!r}")
        sample = (data_root / want["sample_path"]).read_bytes()
        if sample != want["_raw"]:
            raise RecipeError(f"{want['sample_path']} differs from its downloaded source range")
        stats = want["_stats"]
        check_emitted(stats)
        for key, value in stats.items():
            if got.get(key) != value:
                raise RecipeError(f"recomputed {key} for {want['sample_path']}: {value!r} != index {got.get(key)!r}")
        # Second decode path (struct, independent of array): finite, extrema, zeros, distinct.
        values = struct.unpack(f"<{FRAME_VALUES}f", sample)
        if not all(map(math.isfinite, values)):
            raise RecipeError(f"{want['sample_path']} has non-finite values")
        if (min(values) + 0.0, max(values) + 0.0) != (got["min"], got["max"]):
            raise RecipeError(f"{want['sample_path']} struct-decoded extrema differ from the index")
        if sum(1 for v in values if v == 0.0) != got["zero_values"]:
            raise RecipeError(f"{want['sample_path']} struct-decoded zero count differs from the index")
        if len(set(struct.unpack(f"<{FRAME_VALUES}I", sample))) != got["distinct_values"]:
            raise RecipeError(f"{want['sample_path']} struct-decoded distinct count differs from the index")
        if min(values) == max(values):
            raise RecipeError(f"{want['sample_path']} is constant")
        if stats["sha256"] in hashes:
            raise RecipeError(f"duplicate sample content {want['sample_path']}")
        hashes.add(stats["sha256"])
        aggregate.update(sample)
        total_bytes += len(sample)
    if series["sample_count"] != len(index_rows) or series["total_size_bytes"] != total_bytes:
        raise RecipeError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index_rows)}/{total_bytes}")
    recorded = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if recorded.get("aggregate_sha256") != aggregate.hexdigest() or recorded.get("total_bytes") != total_bytes:
        raise RecipeError("ingest stats disagree with the verified samples")
    if recorded.get("decisions") != json.loads(json.dumps(decisions)):
        raise RecipeError("recorded scope decisions disagree with the re-derived ones")
    if {r["chunk"] for r in index_rows} != set(CHUNKS):
        raise RecipeError("not every chunk contributes samples")
    print(f"verify_ok samples={len(index_rows)} bytes={total_bytes} aggregate_sha256={aggregate.hexdigest()}")


# --------------------------------------------------------------------- cli
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check-meta")
    p.add_argument("--revision-json", required=True)
    p.add_argument("--tree-json", required=True)
    p.add_argument("--readme", required=True)
    p.add_argument("--sources", required=True)

    p = sub.add_parser("check-headers")
    p.add_argument("--headers", required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--total", type=int, required=True)
    p.add_argument("--identity", action="append", required=True)

    p = sub.add_parser("inspect-head")
    p.add_argument("--head", required=True)
    p.add_argument("--dims", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("plan")
    p.add_argument("--layout", required=True)

    p = sub.add_parser("check-frame")
    p.add_argument("--file", required=True)

    p = sub.add_parser("check-density")
    p.add_argument("--file", required=True)

    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)

    args = parser.parse_args()
    try:
        if args.cmd == "check-meta":
            check_meta(Path(args.revision_json), Path(args.tree_json), Path(args.readme), load_sources(Path(args.sources)))
        elif args.cmd == "check-headers":
            check_headers(Path(args.headers).read_text(encoding="iso-8859-1"), args.start, args.end, args.total,
                          {i.lower() for i in args.identity})
        elif args.cmd == "inspect-head":
            layout = inspect_head(Path(args.head).read_bytes(), Path(args.dims).read_bytes())
            out = Path(args.out)
            out.with_suffix(".part").write_text(json.dumps(layout, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            out.with_suffix(".part").rename(out)
            print(f"layout_ok pressure={layout['field_address']}+{layout['field_size']} "
                  f"shape={layout['field_shape']} density={layout['density_address']}")
        elif args.cmd == "plan":
            layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
            for kind, traj, step, offset, nbytes, name in fetch_plan(layout):
                print(f"{kind}\t{traj}\t{step}\t{offset}\t{nbytes}\t{name}")
        elif args.cmd == "check-frame":
            check_frame(Path(args.file).read_bytes())
        elif args.cmd == "check-density":
            check_density(Path(args.file).read_bytes())
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (RecipeError, H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
