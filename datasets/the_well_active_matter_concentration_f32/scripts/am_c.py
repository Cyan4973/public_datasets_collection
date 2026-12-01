#!/usr/bin/env python3
"""Validate, build and verify The Well active_matter concentration frames.

Subcommands
  check-meta     validate the pinned Hugging Face revision/tree API responses and card
  check-headers  validate one curl header dump for an exact 206 byte range
  inspect-head   parse one file's two fetched metadata ranges, validate the layout
  plan           print the fetch plan (trajectory, step, byte offset, bytes, name) of one file
  check-frame    validate one fetched concentration frame (size, finite, range, mass)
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
import operator
import re
import shutil
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from well_h5 import H5, H5Error, Sparse, is_f32le  # noqa: E402

DATASET_ID = "the_well_active_matter_concentration_f32"
SERIES_ID = "active_matter_concentration_f32"
REPO = "polymathic-ai/active_matter"
REVISION = "dc3e9135a75b4e5a0d979086219fc97fe668f7a3"
LICENSE = "cc-by-4.0"
CARD_SHA256 = "94c99b8586ca0468c249d908b39a32cac1a7b4204ca6285a1f5987bad1797683"
TOTAL_HDF5_FILES = 82  # 45 train, 16 valid, 21 test
ZETAS = (1.0, 3.0, 5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0)
ALPHAS = (-1.0, -2.0, -3.0, -4.0, -5.0)
TOTAL_TRAJECTORIES = 175
# The Well writer allocates whole-file sizes by trajectory count.
SIZE_BY_NTRAJ = {1: 276_824_064, 2: 511_705_088, 3: 738_197_504, 4: 973_078_528, 5: 1_199_570_944}

NT, NX, NY = 81, 256, 256
FRAME_VALUES = NX * NY
FRAME_BYTES = FRAME_VALUES * 4
DT = 0.25
L_BOX = 10.0

EXPECTED = {
    "head_range": (0, 65_535),
    "dims_range": (8_392_704, 8_395_599),
    "field_path": "/t0_fields/concentration",
    "velocity_path": "/t1_fields/velocity",
    "d_path": "/t2_fields/D",
    "e_path": "/t2_fields/E",
    # Asserted after being re-derived from each file's own layout message.
    "field_address": 16_777_216,
    "grid": (NX, NY),
    "n_time": NT,
    "dt": DT,
    "box": L_BOX,
}

# ------------------------------------------------------------ selection rule
# Every trajectory of every train file. Trajectory k of file i contributes the
# 6 saved steps 10 + 12 m + 2 s, m = 0..5, with stagger s = (i + k) mod 6
# (steps 10..80, all 36 even steps). Steps < 10 (t < 2.5) are never used: all
# simulations start from a small set of shared initial states (the t = 0 frames
# of different parameter files are byte-identical), so early frames of
# different parameter sets are near copies.
STEPS_PER_TRAJ = 6
T_FIRST = 10
T_SPACING = 12
T_STAGGER = 2
STAGGER_PERIOD = 6

# Scope rule (build and verify, per frame): emitted only if it has at least
# 8,192 distinct float32 values (1/8 of the cells) and at most 1% of its cells
# are exactly 1.0. Late frames of strongly damped runs decay to a +-1e-4 band
# around 1 with ~5,000 distinct values; those are dropped and recorded.
MIN_DISTINCT = 8192
MAX_ONES_FRACTION = 0.01
# Emitted-sample floor (build and verify): modal value covers <= 1% of cells.
MAX_MODE_FRACTION = 0.01
# Near-duplicate rule (build and verify): every frame is fingerprinted by the
# 32 x 32 block means of (c - 1), centred (mean subtracted) and L2-normalised,
# so the dot product of two fingerprints is their Pearson pattern correlation,
# invariant to amplitude. Candidates are processed in file / trajectory / time
# order; a candidate whose correlation with ANY already-emitted frame (any file,
# trajectory or step) is >= 0.95 is dropped. This removes the scaled near-copies
# produced by shared initial states across parameter files and by frozen,
# amplitude-decaying patterns within a trajectory. A zero-norm fingerprint is a
# degenerate frame and is dropped too.
BLOCK = 8
NEAR_DUP_CORR = 0.95
# Download-time plausibility: c is a number density normalised to mean 1 and is
# conserved by the solver. Values outside (0, 2) or a mean off by more than
# 1e-3 would mean a decoding error, not physics.
C_LO, C_HI = 0.0, 2.0
MEAN_TOL = 1.0e-3
F32_EXP_MASK = 0x7F800000
F32_ONE = 0x3F800000


class RecipeError(RuntimeError):
    pass


# ----------------------------------------------------------------- sources
def repo_path_for(zeta: float, alpha: float) -> str:
    return f"data/train/active_matter_L_10.0_zeta_{zeta:.1f}_alpha_{alpha:.1f}.hdf5"


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["file_index", "zeta", "alpha", "n_trajectories", "repo_path", "size_bytes", "lfs_sha256", "xet_hash"]
    if header != want:
        raise RecipeError(f"sources.tsv header {header} != {want}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        row["file_index"] = int(row["file_index"])
        row["zeta"] = float(row["zeta"])
        row["alpha"] = float(row["alpha"])
        row["n_trajectories"] = int(row["n_trajectories"])
        row["size_bytes"] = int(row["size_bytes"])
        if row["file_index"] != len(rows):
            raise RecipeError(f"sources.tsv file_index {row['file_index']} out of order")
        if row["repo_path"] != repo_path_for(row["zeta"], row["alpha"]):
            raise RecipeError(f"sources.tsv row inconsistent: {row['repo_path']}")
        if SIZE_BY_NTRAJ.get(row["n_trajectories"]) != row["size_bytes"]:
            raise RecipeError(f"size {row['size_bytes']} inconsistent with {row['n_trajectories']} trajectories")
        for key in ("lfs_sha256", "xet_hash"):
            if not re.fullmatch(r"[0-9a-f]{64}", row[key]):
                raise RecipeError(f"bad {key} for {row['repo_path']}")
        rows.append(row)
    grid = sorted((r["zeta"], r["alpha"]) for r in rows)
    if grid != sorted((z, a) for z in ZETAS for a in ALPHAS):
        raise RecipeError("sources.tsv must list the full 9 x 5 zeta/alpha train grid exactly once")
    if sum(r["n_trajectories"] for r in rows) != TOTAL_TRAJECTORIES:
        raise RecipeError("sources.tsv trajectory total changed")
    return rows


def source_by_index(sources: list[dict], index: int) -> dict:
    if not 0 <= index < len(sources):
        raise RecipeError(f"file index {index} out of range")
    return sources[index]


def file_dir(index: int) -> str:
    return f"file_{index:02d}"


# ------------------------------------------------------------ API metadata
def check_card_text(card: bytes) -> str:
    if hashlib.sha256(card).hexdigest() != CARD_SHA256:
        raise RecipeError(f"dataset card at the pinned revision changed: sha256={hashlib.sha256(card).hexdigest()}")
    text = card.decode("utf-8")
    front = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    if not front or not re.search(rf"^license:\s*{re.escape(LICENSE)}\s*$", front.group(1), flags=re.MULTILINE):
        raise RecipeError("README front matter does not declare license: cc-by-4.0")
    for needle in ("# Active matter simulations", r"81 time-steps of 256 \\(\times\\) 256 images",
                   "Periodic boundary conditions", "double precision", r"\\(L_x=10\\)"):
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
    train = [p for p in hdf5 if p.startswith("data/train/")]
    if len(hdf5) != TOTAL_HDF5_FILES or sorted(train) != sorted(r["repo_path"] for r in sources):
        raise RecipeError(f"revision HDF5 listing changed ({len(hdf5)} files, {len(train)} train)")

    tree = json.loads(tree_json.read_text(encoding="utf-8"))
    files = {e["path"]: e for e in tree if e.get("type") == "file"}
    for row in sources:
        entry = files.get(row["repo_path"])
        if entry is None:
            raise RecipeError(f"tree API lacks {row['repo_path']}")
        lfs = entry.get("lfs") or {}
        if int(entry.get("size", -1)) != row["size_bytes"] or int(lfs.get("size", -1)) != row["size_bytes"]:
            raise RecipeError(f"size changed for {row['repo_path']}: {entry.get('size')}")
        if lfs.get("oid") != row["lfs_sha256"]:
            raise RecipeError(f"LFS sha256 changed for {row['repo_path']}: {lfs.get('oid')}")
        if entry.get("xetHash") not in (None, row["xet_hash"]):
            raise RecipeError(f"xet hash changed for {row['repo_path']}: {entry.get('xetHash')}")
    check_card_text(readme.read_bytes())
    print(f"meta_validation=ok repo={REPO} revision={REVISION} license={LICENSE} files={len(sources)}")


# ------------------------------------------------------------ selection
def time_steps(file_index: int, traj: int) -> list[int]:
    s = (file_index + traj) % STAGGER_PERIOD
    steps = [T_FIRST + T_SPACING * m + T_STAGGER * s for m in range(STEPS_PER_TRAJ)]
    if not (T_FIRST <= steps[0] and steps[-1] < NT):
        raise RecipeError(f"time steps {steps} out of range")
    return steps


def plan_file(file_index: int, n_traj: int) -> list[dict]:
    return [{"trajectory": k, "steps": time_steps(file_index, k)} for k in range(n_traj)]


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


def expected_for(src: dict) -> dict:
    exp = dict(EXPECTED)
    exp.update({"file_size": src["size_bytes"], "n_traj": src["n_trajectories"],
                "zeta": src["zeta"], "alpha": src["alpha"]})
    return exp


def inspect_head(head: bytes, dims: bytes, expected: dict) -> dict:
    """Parse the fetched metadata ranges and validate the layout of one file."""
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    if len(head) != h1 - h0 + 1 or len(dims) != d1 - d0 + 1:
        raise RecipeError(f"metadata range sizes {len(head)}/{len(dims)} differ from the pinned ranges")
    view = Sparse([(h0, head), (d0, dims)], expected["file_size"])
    n, nt = expected["n_traj"], expected["n_time"]
    nx, ny = expected["grid"]
    try:
        h5 = H5(view)
        tree = h5.tree()
        root_attrs = h5.attributes(h5.messages(h5.root_header))
        need = [expected["field_path"], expected["velocity_path"], expected["d_path"], expected["e_path"],
                "/dimensions/time", "/dimensions/x", "/dimensions/y", "/scalars/L", "/scalars/alpha", "/scalars/zeta"]
        missing = [p for p in need if p not in tree]
        if missing:
            raise RecipeError(f"missing HDF5 objects {missing}")
        shapes = {
            expected["field_path"]: (n, nt, nx, ny),
            expected["velocity_path"]: (n, nt, nx, ny, 2),
            expected["d_path"]: (n, nt, nx, ny, 2, 2),
            expected["e_path"]: (n, nt, nx, ny, 2, 2),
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
            if info["address"] < d1 + 1:
                raise RecipeError(f"{path} storage overlaps the metadata ranges")
            fields[path] = info
        spans = sorted((int(i["address"]), int(i["address"]) + int(i["size"])) for i in fields.values())
        if any(a_end > b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:])):
            raise RecipeError("field storage ranges overlap")
        c = fields[expected["field_path"]]
        if c["address"] != expected["field_address"]:
            raise RecipeError(f"concentration address {c['address']} differs from the pinned layout")

        def vector(path: str, shape: tuple[int, ...]) -> list[float]:
            info = h5.dataset(tree[path])
            if not is_f32le(info["datatype"]) or info["filters"] or info["layout_class"] != 1:
                raise RecipeError(f"{path} is not an unfiltered contiguous F32LE dataset")
            if tuple(info["shape"]) != shape:
                raise RecipeError(f"{path} shape {tuple(info['shape'])} unexpected")
            if not (d0 <= info["address"] and info["address"] + info["size"] <= d1 + 1):
                raise RecipeError(f"{path} storage lies outside the pinned dims range")
            return [float(v) for v in h5.read_values(info)]

        time = vector("/dimensions/time", (nt,))
        x = vector("/dimensions/x", (nx,))
        y = vector("/dimensions/y", (ny,))
        scalars = {k: vector(f"/scalars/{k}", ())[0] for k in ("L", "alpha", "zeta")}
    except H5Error as exc:
        raise RecipeError(f"HDF5 metadata error: {exc}") from exc
    for name, values in (("time", time), ("x", x), ("y", y)):
        if not _increasing(values):
            raise RecipeError(f"/dimensions/{name} is not finite and strictly increasing")
    if any(t != expected["dt"] * i for i, t in enumerate(time)):
        raise RecipeError(f"/dimensions/time is not {expected['dt']} * i, i = 0..{nt - 1}")
    box = expected["box"]
    for name, values in (("x", x), ("y", y)):
        m = len(values) - 1
        if any(abs(v - box * i / m) > 1e-5 for i, v in enumerate(values)):
            raise RecipeError(f"/dimensions/{name} is not the uniform lattice 0..{box}")
    if root_attrs.get("n_trajectories") != n or root_attrs.get("n_spatial_dims") != 2:
        raise RecipeError(f"root attributes n_trajectories={root_attrs.get('n_trajectories')!r} "
                          f"n_spatial_dims={root_attrs.get('n_spatial_dims')!r} unexpected")
    for key in ("zeta", "alpha"):
        if root_attrs.get(key) != expected[key] or scalars[key] != expected[key]:
            raise RecipeError(f"{key}: root attribute {root_attrs.get(key)!r} / scalar {scalars[key]!r} "
                              f"!= file name value {expected[key]}")
    if root_attrs.get("L") != box or scalars["L"] != box:
        raise RecipeError(f"box size L {root_attrs.get('L')!r} / {scalars['L']!r} != {box}")
    return {
        "superblock_version": h5.superblock_version,
        "field_address": c["address"],
        "field_size": c["size"],
        "field_shape": list(c["shape"]),
        "time": time,
        "zeta": expected["zeta"],
        "alpha": expected["alpha"],
    }


def frame_offset(layout: dict, traj: int, step: int) -> int:
    ntraj, nt, nx, ny = layout["field_shape"]
    if not (0 <= traj < ntraj and 0 <= step < nt):
        raise RecipeError(f"frame ({traj}, {step}) out of range")
    return int(layout["field_address"]) + (traj * nt + step) * nx * ny * 4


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
    """Download-time check: size, finite, plausible range, conserved mean, not constant."""
    bits, floats = decode(raw)
    bad = sum(1 for b in bits if b & F32_EXP_MASK == F32_EXP_MASK)
    if bad:
        raise RecipeError(f"{bad} values are NaN or infinite")
    lo, hi = min(floats), max(floats)
    if not (C_LO < lo and hi < C_HI):
        raise RecipeError(f"values {lo}..{hi} outside the plausible concentration range ({C_LO}, {C_HI})")
    if lo == hi:
        raise RecipeError(f"constant frame ({lo})")
    mean = math.fsum(floats) / len(floats)
    if abs(mean - 1.0) > MEAN_TOL:
        raise RecipeError(f"frame mean {mean} is not the conserved mean 1 (+-{MEAN_TOL})")
    return {"min": lo, "max": hi, "mean": mean}


def frame_stats(raw: bytes) -> dict:
    bits, floats = decode(raw)
    chk = check_frame(raw)
    distinct = collections.Counter(bits)
    mode_bits, mode_count = distinct.most_common(1)[0]
    n = len(floats)
    mean = chk["mean"]
    sd = math.sqrt(math.fsum((v - mean) * (v - mean) for v in floats) / n)
    return {
        "value_count": n,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": float(chk["min"]),
        "max": float(chk["max"]),
        "mean": mean,
        "std": sd,
        "max_abs_deviation": max(abs(chk["min"] - 1.0), abs(chk["max"] - 1.0)),
        "distinct_values": len(distinct),
        "mode_value": struct.unpack("<f", struct.pack("<I", mode_bits))[0],
        "mode_value_count": mode_count,
        "ones_count": distinct.get(F32_ONE, 0),
        "below_one_fraction": round(sum(1 for v in floats if v < 1.0) / n, 6),
    }


def in_scope(stats: dict) -> bool:
    return (stats["distinct_values"] >= MIN_DISTINCT
            and stats["ones_count"] <= MAX_ONES_FRACTION * stats["value_count"])


def check_emitted(stats: dict) -> None:
    if not in_scope(stats):
        raise RecipeError(f"emitted frame has {stats['distinct_values']} distinct values / "
                          f"{stats['ones_count']} exact ones")
    if stats["mode_value_count"] > MAX_MODE_FRACTION * stats["value_count"]:
        raise RecipeError(f"modal value covers {stats['mode_value_count']}/{stats['value_count']} cells")


def fingerprint(raw: bytes, nx: int = NX, ny: int = NY, block: int = BLOCK) -> list[float]:
    """Block means of (c - 1) on a (nx/block) x (ny/block) grid."""
    if len(raw) != nx * ny * 4 or nx % block or ny % block:
        raise RecipeError(f"fingerprint input of {len(raw)} bytes does not match {nx} x {ny} / block {block}")
    floats = _floats(raw)
    bx, by = nx // block, ny // block
    acc = [0.0] * (bx * by)
    for r in range(nx):
        base = r * ny
        row_off = (r // block) * by
        for j in range(by):
            acc[row_off + j] += sum(floats[base + j * block: base + (j + 1) * block])
    scale = 1.0 / (block * block)
    return [a * scale - 1.0 for a in acc]


def _floats(raw: bytes) -> array.array:
    floats = array.array("f")
    floats.frombytes(raw)
    if sys.byteorder != "little":
        floats.byteswap()
    return floats


def normalize_fp(fp: list[float]) -> list[float] | None:
    """Centre and L2-normalise a fingerprint; None if it has zero norm."""
    mean = math.fsum(fp) / len(fp)
    centred = [v - mean for v in fp]
    norm = math.sqrt(math.fsum(v * v for v in centred))
    if not norm > 0.0:
        return None
    return [v / norm for v in centred]


def corr(a: list[float], b: list[float]) -> float:
    """Pearson correlation of two normalised fingerprints."""
    return sum(map(operator.mul, a, b))


# -------------------------------------------------------------- build/verify
def frame_name(traj: int, step: int) -> str:
    return f"c_traj{traj}_t{step:02d}.f32le"


def sample_name(src: dict, traj: int, step: int) -> str:
    return f"zeta{int(src['zeta']):02d}_alpha{int(-src['alpha'])}_traj{traj}_t{step:02d}.bin"


def fetch_plan(layout: dict, file_index: int) -> list[tuple[int, int, int, int, str]]:
    rows = []
    for sel in plan_file(file_index, layout["field_shape"][0]):
        traj = sel["trajectory"]
        for step in sel["steps"]:
            rows.append((traj, step, frame_offset(layout, traj, step), FRAME_BYTES, frame_name(traj, step)))
    return rows


def local_layout(downloads: Path, src: dict) -> dict:
    fdir = downloads / file_dir(src["file_index"])
    return inspect_head((fdir / "head.bin").read_bytes(), (fdir / "dims.bin").read_bytes(), expected_for(src))


def derive(downloads: Path, sources: list[dict], data_root: Path, samples_dir: Path) -> tuple[list[dict], dict]:
    """Re-derive the selection, scope and near-duplicate decisions from local files."""
    check_card_text((downloads / "meta" / "README.md").read_bytes())
    candidates: list[dict] = []
    decisions: dict[str, dict] = {}
    for src in sources:
        idx = src["file_index"]
        layout = local_layout(downloads, src)
        if layout["field_shape"][0] != src["n_trajectories"]:
            raise RecipeError(f"file {idx}: trajectory count drifted")
        fdir = downloads / file_dir(idx)
        out_of_scope = []
        planned = 0
        for sel in plan_file(idx, src["n_trajectories"]):
            traj = sel["trajectory"]
            for step in sel["steps"]:
                planned += 1
                raw = (fdir / frame_name(traj, step)).read_bytes()
                s = frame_stats(raw)
                if not in_scope(s):
                    out_of_scope.append({"trajectory": traj, "step": step, "distinct_values": s["distinct_values"],
                                         "ones_count": s["ones_count"], "std": s["std"]})
                    continue
                path = samples_dir / SERIES_ID / sample_name(src, traj, step)
                candidates.append({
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
                    "file_index": idx,
                    "zeta": src["zeta"],
                    "alpha": src["alpha"],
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
        decisions[file_dir(idx)] = {"zeta": src["zeta"], "alpha": src["alpha"], "planned_frames": planned,
                                    "dropped_out_of_scope": out_of_scope, "dropped_near_duplicate": [],
                                    "dropped_degenerate_fingerprint": []}
    rows: list[dict] = []
    kept: list[tuple[str, list[float]]] = []
    max_kept = -math.inf
    for row in candidates:
        fp = normalize_fp(fingerprint(row["_raw"]))
        fdec = decisions[file_dir(row["file_index"])]
        if fp is None:
            fdec["dropped_degenerate_fingerprint"].append({"trajectory": row["trajectory"], "step": row["time_index"]})
            continue
        best, best_name = -math.inf, None
        for name, other in kept:
            c = corr(fp, other)
            if c > best:
                best, best_name = c, name
        if best >= NEAR_DUP_CORR:
            fdec["dropped_near_duplicate"].append(
                {"trajectory": row["trajectory"], "step": row["time_index"],
                 "correlation": round(best, 6), "nearest": best_name})
            continue
        max_kept = max(max_kept, best)
        kept.append((row["sample_path"], fp))
        rows.append(row)
    # Every kept pair is compared once (the later frame against the earlier),
    # so this is the maximum pairwise correlation among emitted frames.
    decisions["_near_duplicate_max_kept_correlation"] = round(max_kept, 6) if math.isfinite(max_kept) else None
    return rows, decisions


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _dist(values: list[float]) -> dict:
    v = sorted(values)
    return {"min": v[0], "median": v[len(v) // 2], "max": v[-1]}


def summarize(index_rows: list[dict], aggregate_sha256: str, decisions: dict) -> dict:
    per_file = {}
    for r in index_rows:
        key = f"zeta{int(r['zeta']):02d}_alpha{int(r['alpha'])}"
        d = per_file.setdefault(key, {"samples": 0, "min": math.inf, "max": -math.inf,
                                      "std_min": math.inf, "std_max": 0.0})
        d["samples"] += 1
        d["min"] = min(d["min"], r["min"])
        d["max"] = max(d["max"], r["max"])
        d["std_min"] = min(d["std_min"], r["std"])
        d["std_max"] = max(d["std_max"], r["std"])
    files = [k for k in decisions if not k.startswith("_")]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "revision": REVISION,
        "sample_count": len(index_rows),
        "planned_frames": sum(decisions[k]["planned_frames"] for k in files),
        "dropped_out_of_scope": sum(len(decisions[k]["dropped_out_of_scope"]) for k in files),
        "dropped_near_duplicate": sum(len(decisions[k]["dropped_near_duplicate"]) for k in files),
        "dropped_degenerate_fingerprint": sum(len(decisions[k]["dropped_degenerate_fingerprint"]) for k in files),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "aggregate_sha256": aggregate_sha256,
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "parameter_sets": len(per_file),
        "trajectories": len({(r["file_index"], r["trajectory"]) for r in index_rows}),
        "distinct_time_indices": len({r["time_index"] for r in index_rows}),
        "distinct_values_per_sample": _dist([r["distinct_values"] for r in index_rows]),
        "std_per_sample": _dist([r["std"] for r in index_rows]),
        "max_abs_deviation_per_sample": _dist([r["max_abs_deviation"] for r in index_rows]),
        "ones_count_per_sample": _dist([r["ones_count"] for r in index_rows]),
        "mode_value_count_max": max(r["mode_value_count"] for r in index_rows),
        "per_parameter_set": per_file,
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
    if not index_rows:
        raise RecipeError("no samples emitted")
    for name, d in decisions.items():
        if not name.startswith("_"):
            print(f"{name} zeta={d['zeta']} alpha={d['alpha']} planned={d['planned_frames']} "
                  f"dropped_out_of_scope={len(d['dropped_out_of_scope'])} "
                  f"dropped_near_duplicate={len(d['dropped_near_duplicate'])} "
                  f"dropped_degenerate_fingerprint={len(d['dropped_degenerate_fingerprint'])}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = index.with_suffix(".jsonl.part")
    tmp_index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    tmp_index.rename(index)
    summary = summarize(index_rows, aggregate.hexdigest(), decisions)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("decisions", "per_parameter_set")},
                     sort_keys=True))


def verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    sources = load_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = manifest.get("series") or []
    if len(series) != 1 or series[0].get("id") != SERIES_ID or series[0].get("role") != "primary":
        raise RecipeError("manifest must declare exactly the one primary concentration series")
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
        # Second decode path (struct, independent of array): finite, extrema, ones, distinct, mean.
        values = struct.unpack(f"<{FRAME_VALUES}f", sample)
        if not all(map(math.isfinite, values)):
            raise RecipeError(f"{want['sample_path']} has non-finite values")
        if (min(values), max(values)) != (got["min"], got["max"]):
            raise RecipeError(f"{want['sample_path']} struct-decoded extrema differ from the index")
        if sum(1 for v in values if v == 1.0) != got["ones_count"]:
            raise RecipeError(f"{want['sample_path']} struct-decoded exact-one count differs from the index")
        words = struct.unpack(f"<{FRAME_VALUES}I", sample)
        if len(set(words)) != got["distinct_values"] or len(set(words)) < MIN_DISTINCT:
            raise RecipeError(f"{want['sample_path']} struct-decoded distinct count differs or is too low")
        if abs(math.fsum(values) / FRAME_VALUES - 1.0) > MEAN_TOL:
            raise RecipeError(f"{want['sample_path']} struct-decoded mean is not 1")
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
        raise RecipeError("recorded scope / near-duplicate decisions disagree with the re-derived ones")
    if {r["file_index"] for r in index_rows} != {s["file_index"] for s in sources}:
        raise RecipeError("not every parameter file contributes samples")
    max_pair = independent_pairwise_max(data_root, [r["sample_path"] for r in index_rows])
    if max_pair[0] >= NEAR_DUP_CORR:
        raise RecipeError(f"emitted frames {max_pair[1]} have pattern correlation {max_pair[0]:.6f} >= {NEAR_DUP_CORR}")
    if abs(max_pair[0] - decisions["_near_duplicate_max_kept_correlation"]) > 1e-5:
        raise RecipeError(f"independent max pairwise correlation {max_pair[0]:.6f} != recorded "
                          f"{decisions['_near_duplicate_max_kept_correlation']}")
    print(f"pairwise_ok pairs={len(index_rows) * (len(index_rows) - 1) // 2} max_correlation={max_pair[0]:.6f} "
          f"between {max_pair[1]}")
    print(f"verify_ok samples={len(index_rows)} bytes={total_bytes} aggregate_sha256={aggregate.hexdigest()}")


def independent_pairwise_max(data_root: Path, paths: list[str]) -> tuple[float, tuple[str, str]]:
    """Second implementation of the fingerprint (struct decode, column-wise
    block sums) and an all-pairs correlation scan over the emitted samples."""
    nb = NX // BLOCK
    fps = []
    for path in paths:
        vals = struct.unpack(f"<{FRAME_VALUES}f", (data_root / path).read_bytes())
        blocks = []
        for bi in range(nb):
            for bj in range(nb):
                tot = math.fsum(vals[(bi * BLOCK + r) * NY + bj * BLOCK + c]
                                for r in range(BLOCK) for c in range(BLOCK))
                blocks.append(tot / (BLOCK * BLOCK) - 1.0)
        m = math.fsum(blocks) / len(blocks)
        centred = [b - m for b in blocks]
        norm = math.sqrt(math.fsum(b * b for b in centred))
        if not norm > 0.0:
            raise RecipeError(f"{path} has a degenerate (zero-norm) fingerprint")
        fps.append([b / norm for b in centred])
    best, pair = -math.inf, ("", "")
    mul = operator.mul
    for i in range(1, len(fps)):
        a = fps[i]
        for j in range(i):
            c = sum(map(mul, a, fps[j]))
            if c > best:
                best, pair = c, (paths[j], paths[i])
    return best, pair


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
    p.add_argument("--sources", required=True)
    p.add_argument("--file-index", type=int, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--dims", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("plan")
    p.add_argument("--layout", required=True)
    p.add_argument("--file-index", type=int, required=True)

    p = sub.add_parser("check-frame")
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
            src = source_by_index(load_sources(Path(args.sources)), args.file_index)
            layout = inspect_head(Path(args.head).read_bytes(), Path(args.dims).read_bytes(), expected_for(src))
            out = Path(args.out)
            out.with_suffix(".part").write_text(json.dumps(layout, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            out.with_suffix(".part").rename(out)
            print(f"layout_ok concentration={layout['field_address']}+{layout['field_size']} "
                  f"shape={layout['field_shape']} zeta={layout['zeta']} alpha={layout['alpha']}")
        elif args.cmd == "plan":
            layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
            for traj, step, offset, nbytes, name in fetch_plan(layout, args.file_index):
                print(f"{traj}\t{step}\t{offset}\t{nbytes}\t{name}")
        elif args.cmd == "check-frame":
            check_frame(Path(args.file).read_bytes())
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (RecipeError, H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
