#!/usr/bin/env python3
"""Validate, build and verify The Well Gray-Scott B-concentration snapshots.

Subcommands
  check-meta     validate the pinned Hugging Face revision/tree API responses and card
  check-headers  validate one curl header dump for an exact 206 byte range
  inspect-head   parse a file's two fetched metadata ranges, validate the layout
  plan           print the snapshot selection (trajectory, step, byte offset) of one file
  check-snapshot validate one fetched snapshot (size, finite, plausible B range)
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

DATASET_ID = "the_well_gray_scott_reaction_diffusion_b_f32"
SERIES_ID = "gray_scott_b_concentration_f32"
REPO = "polymathic-ai/gray_scott_reaction_diffusion"
REVISION = "913ef5679d5c4b4ccd6fcd52c055509dfbf190f9"
LICENSE = "cc-by-4.0"
CARD_SHA256 = "80c8bd2a6b16d1be59d28bb836d21c36b37419d4426225d463decdfc7f680c96"
REGIMES = ("bubbles", "gliders", "maze", "spirals", "spots", "worms")
TOTAL_HDF5_FILES = 18  # 6 regimes x (train, valid, test); only train is used

NTRAJ, NT, NX, NY = 160, 1001, 128, 128
SNAPSHOT_VALUES = NX * NY
SNAPSHOT_BYTES = SNAPSHOT_VALUES * 4
TIME_STEP = 10.0

EXPECTED = {
    "file_size": 21_021_851_648,
    "head_range": (0, 65_535),
    "dims_range": (8_392_704, 8_397_995),
    "field_path": "/t0_fields/B",
    "other_field_path": "/t0_fields/A",
    "field_shape": (NTRAJ, NT, NX, NY),
    # Asserted after being re-derived from each file's own layout message.
    "field_address": 10_519_314_432,
    "other_field_address": 16_777_216,
    "grid": (NX, NY),
    "n_time": NT,
    "n_traj": NTRAJ,
    "time_step": TIME_STEP,
}

# ------------------------------------------------------------ selection rule
# Trajectories 0, 4, 8, ..., 156 of each train file (40 per regime), minus the
# trajectories that the pinned dataset card lists as reaching a stationary
# state (Training set section). Trajectory with rank r = traj // 4 contributes
# 8 time indices 50 + 120 m + 30 (r mod 4), m = 0..7 (so 50..980; t < 50, the
# random-initial-condition transient, is never used, and the stagger spreads
# the family over 32 distinct time indices).
TRAJ_STRIDE = 4
STEPS_PER_TRAJ = 8
T_FIRST = 50
T_SPACING = 120
T_STAGGER = 30
STAGGER_PERIOD = 4
# Card-listed stationary training trajectories per regime (parsed from the
# pinned card; counts asserted so a parser drift is caught).
EXPECTED_STATIONARY_COUNTS = {"gliders": 70, "spirals": 4}

# Data-driven scope rule (build and verify): a selected trajectory is emitted
# only if all 8 of its fetched snapshots hold a live pattern, i.e. max >= 0.05
# and >= 50% distinct values. A trajectory that decays (B -> 0) anywhere in the
# window is dropped entirely, so decaying transients never enter the family.
ALIVE_MIN_MAX = 0.05
ALIVE_MIN_DISTINCT_FRACTION = 0.5
# Near-duplicate rule: walking a kept trajectory forward in time, a snapshot
# is dropped when its mean absolute difference from the last kept snapshot is
# below 1e-3 of that snapshot's value range (frozen late-time patterns).
NEAR_DUP_REL_MAD = 1.0e-3
# Emitted-sample floor: the modal value may cover at most 1% of cells.
MAX_MODE_FRACTION = 0.01
# Download-time plausibility: B is a concentration in [0, 1); the spectral
# solver leaves small undershoots below zero (realized >= -0.0013 in probes).
B_MIN_PLAUSIBLE = -0.05
B_MAX_PLAUSIBLE = 1.05
NEAR_ZERO = 1.0e-3
F32_EXP_MASK = 0x7F800000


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
        row["size_bytes"] = int(row["size_bytes"])
        row["F_value"] = float(row["F"])
        row["k_value"] = float(row["k"])
        expect = f"data/train/gray_scott_reaction_diffusion_{row['regime']}_F_{row['F']}_k_{row['k']}.hdf5"
        if row["repo_path"] != expect:
            raise RecipeError(f"sources.tsv row inconsistent: {row['repo_path']} != {expect}")
        rows.append(row)
    if tuple(r["regime"] for r in rows) != REGIMES:
        raise RecipeError(f"sources.tsv must list regimes {REGIMES} in order")
    return rows


# ------------------------------------------------------------ API metadata
def check_card_text(card: bytes) -> str:
    if hashlib.sha256(card).hexdigest() != CARD_SHA256:
        raise RecipeError(f"dataset card at the pinned revision changed: sha256={hashlib.sha256(card).hexdigest()}")
    text = card.decode("utf-8")
    front = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    if not front or not re.search(rf"^license:\s*{re.escape(LICENSE)}\s*$", front.group(1), flags=re.MULTILINE):
        raise RecipeError("README front matter does not declare license: cc-by-4.0")
    if "Gray-Scott" not in text or "128 \\\\(\\times\\\\) 128" not in text:
        raise RecipeError("README does not describe the 128x128 Gray-Scott dataset")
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
    stationary = card_stationary(check_card_text(readme.read_bytes()), sources)
    print(f"meta_validation=ok repo={REPO} revision={REVISION} license={LICENSE} files={len(sources)} "
          f"card_stationary={ {k: len(v) for k, v in stationary.items() if v} }")


def card_stationary(text: str, sources: list[dict]) -> dict[str, set[int]]:
    """Parse the card's 'Training set' list of stationary trajectories per regime."""
    start = text.find("- Training set:")
    end = text.find("- Test set:", start)
    if start < 0 or end < 0:
        raise RecipeError("card has no Training set / Test set stationary-trajectory lists")
    section = text[start:end]
    result: dict[str, set[int]] = {r["regime"]: set() for r in sources}
    current = None
    for line in section.splitlines():
        m = re.search(r"f\s*=\s*([0-9.]+)\s*,\s*k\s*=\s*([0-9.]+)", line)
        if m:
            f, k = float(m.group(1)), float(m.group(2))
            hits = [r["regime"] for r in sources if r["F_value"] == f and r["k_value"] == k]
            if len(hits) != 1:
                raise RecipeError(f"card stationary list names unknown parameters f={f} k={k}")
            current = hits[0]
            continue
        m = re.search(r"Trajectory\s+(\d+),\s*time\s*=\s*\d+", line)
        if m:
            if current is None:
                raise RecipeError("card trajectory entry before any parameter header")
            traj = int(m.group(1))
            if not 0 <= traj < NTRAJ or traj in result[current]:
                raise RecipeError(f"bad card stationary entry {current} trajectory {traj}")
            result[current].add(traj)
    counts = {k: len(v) for k, v in result.items() if v}
    if counts != EXPECTED_STATIONARY_COUNTS:
        raise RecipeError(f"card stationary counts {counts} != {EXPECTED_STATIONARY_COUNTS}")
    return result


def time_steps(rank: int) -> list[int]:
    steps = [T_FIRST + T_SPACING * m + T_STAGGER * (rank % STAGGER_PERIOD) for m in range(STEPS_PER_TRAJ)]
    if not (T_FIRST <= steps[0] and steps[-1] < NT):
        raise RecipeError(f"time steps {steps} out of range")
    return steps


def plan_regime(stationary: set[int], n_traj: int = NTRAJ) -> tuple[list[dict], list[int]]:
    selected, skipped = [], []
    for traj in range(0, n_traj, TRAJ_STRIDE):
        if traj in stationary:
            skipped.append(traj)
            continue
        selected.append({"trajectory": traj, "rank": traj // TRAJ_STRIDE, "steps": time_steps(traj // TRAJ_STRIDE)})
    return selected, skipped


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


def inspect_head(head: bytes, dims: bytes, F: float, k: float, expected: dict = EXPECTED) -> dict:
    """Parse the fetched metadata ranges and validate the pinned layout."""
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    if len(head) != h1 - h0 + 1 or len(dims) != d1 - d0 + 1:
        raise RecipeError(f"metadata range sizes {len(head)}/{len(dims)} differ from the pinned ranges")
    view = Sparse([(h0, head), (d0, dims)], expected["file_size"])
    try:
        h5 = H5(view)
        tree = h5.tree()
        root_attrs = h5.attributes(h5.messages(h5.root_header))
        need = [expected["field_path"], expected["other_field_path"], "/dimensions/time", "/dimensions/x",
                "/dimensions/y", "/scalars/F", "/scalars/k"]
        missing = [p for p in need if p not in tree]
        if missing:
            raise RecipeError(f"missing HDF5 objects {missing}")
        nvalues = math.prod(expected["field_shape"])
        fields = {}
        for key, path in (("B", expected["field_path"]), ("A", expected["other_field_path"])):
            info = h5.dataset(tree[path])
            if tuple(info["shape"]) != expected["field_shape"]:
                raise RecipeError(f"{path} shape {info['shape']} != {expected['field_shape']}")
            if not is_f32le(info["datatype"]):
                raise RecipeError(f"{path} datatype is not IEEE F32LE: {bytes(info['datatype']).hex()}")
            if info["filters"]:
                raise RecipeError(f"{path} has a filter pipeline {info['filters']}")
            if info["layout_class"] != 1:
                raise RecipeError(f"{path} layout class {info['layout_class']} is not contiguous")
            if info["size"] != nvalues * 4 or info["address"] + info["size"] > expected["file_size"]:
                raise RecipeError(f"{path} storage {info['address']}+{info['size']} inconsistent with shape/file")
            fields[key] = info
        b, a = fields["B"], fields["A"]
        if b["address"] != expected["field_address"] or a["address"] != expected["other_field_address"]:
            raise RecipeError(f"field addresses B={b['address']} A={a['address']} differ from the pinned layout")
        if not (a["address"] + a["size"] <= b["address"] or b["address"] + b["size"] <= a["address"]):
            raise RecipeError("A and B storage overlap")

        def vector(path: str, length: int | None) -> list[float]:
            info = h5.dataset(tree[path])
            if not is_f32le(info["datatype"]) or info["filters"] or info["layout_class"] != 1:
                raise RecipeError(f"{path} is not an unfiltered contiguous F32LE dataset")
            shape = tuple(info["shape"])
            if (length is None and shape != ()) or (length is not None and shape != (length,)):
                raise RecipeError(f"{path} shape {shape} unexpected")
            if not (d0 <= info["address"] and info["address"] + info["size"] <= d1 + 1):
                raise RecipeError(f"{path} storage lies outside the pinned dims range")
            return [float(v) for v in h5.read_values(info)]

        time = vector("/dimensions/time", expected["n_time"])
        x = vector("/dimensions/x", expected["grid"][0])
        y = vector("/dimensions/y", expected["grid"][1])
        f_scalar = vector("/scalars/F", None)[0]
        k_scalar = vector("/scalars/k", None)[0]
    except H5Error as exc:
        raise RecipeError(f"HDF5 metadata error: {exc}") from exc
    for name, values in (("time", time), ("x", x), ("y", y)):
        if not _increasing(values):
            raise RecipeError(f"/dimensions/{name} is not finite and strictly increasing")
    if any(t != expected["time_step"] * i for i, t in enumerate(time)):
        raise RecipeError("/dimensions/time is not 0, 10, 20, ... (10 s saving interval)")
    if not (x[0] == -1.0 and x[-1] == 1.0 and y[0] == -1.0 and y[-1] == 1.0):
        raise RecipeError("x/y extents changed from [-1, 1]")
    f_attr, k_attr, n_attr = root_attrs.get("F"), root_attrs.get("k"), root_attrs.get("n_trajectories")
    if not isinstance(f_attr, float) or not isinstance(k_attr, float):
        raise RecipeError(f"root attributes F/k missing: {f_attr!r} {k_attr!r}")
    if f_attr != F or k_attr != k or abs(f_scalar - F) > 1e-7 or abs(k_scalar - k) > 1e-7:
        raise RecipeError(f"file parameters F={f_attr}/{f_scalar} k={k_attr}/{k_scalar} != sources.tsv {F}/{k}")
    if n_attr != expected["n_traj"]:
        raise RecipeError(f"root attribute n_trajectories={n_attr!r} != {expected['n_traj']}")
    return {
        "superblock_version": h5.superblock_version,
        "field_address": b["address"],
        "field_size": b["size"],
        "field_shape": list(b["shape"]),
        "other_field_address": a["address"],
        "time": time,
        "F": f_attr,
        "k": k_attr,
    }


def snapshot_offset(layout: dict, traj: int, step: int, shape=None) -> int:
    ntraj, nt, nx, ny = shape or layout["field_shape"]
    if not (0 <= traj < ntraj and 0 <= step < nt):
        raise RecipeError(f"snapshot ({traj}, {step}) out of range")
    return int(layout["field_address"]) + (traj * nt + step) * nx * ny * 4


# --------------------------------------------------------- snapshot checks
def decode(raw: bytes) -> tuple[array.array, array.array]:
    if len(raw) != SNAPSHOT_BYTES:
        raise RecipeError(f"snapshot has {len(raw)} bytes, expected {SNAPSHOT_BYTES}")
    bits = array.array("I")
    bits.frombytes(raw)
    floats = array.array("f")
    floats.frombytes(raw)
    if sys.byteorder != "little":
        bits.byteswap()
        floats.byteswap()
    return bits, floats


def check_snapshot(raw: bytes) -> dict:
    """Download-time check: size, finite, plausible B concentration range."""
    bits, floats = decode(raw)
    bad = sum(1 for b in bits if b & F32_EXP_MASK == F32_EXP_MASK)
    if bad:
        raise RecipeError(f"{bad} values are NaN or infinite")
    lo, hi = min(floats), max(floats)
    if lo < B_MIN_PLAUSIBLE or hi > B_MAX_PLAUSIBLE:
        raise RecipeError(f"values {lo}..{hi} outside the plausible B range [{B_MIN_PLAUSIBLE}, {B_MAX_PLAUSIBLE}]")
    return {"min": lo + 0.0, "max": hi + 0.0}


def snapshot_stats(raw: bytes) -> dict:
    bits, floats = decode(raw)
    check_snapshot(raw)
    distinct = collections.Counter(bits)
    mode_bits, mode_count = distinct.most_common(1)[0]
    n = len(floats)
    return {
        "value_count": n,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": min(floats) + 0.0,  # + 0.0 folds -0.0 into 0.0
        "max": max(floats) + 0.0,
        "mean": math.fsum(floats) / n,
        "distinct_values": len(distinct),
        "mode_value": struct.unpack("<f", struct.pack("<I", mode_bits))[0] + 0.0,
        "mode_value_count": mode_count,
        "zero_values": distinct.get(0, 0) + distinct.get(0x80000000, 0),
        "negative_values": sum(1 for v in floats if v < 0),
        "near_zero_fraction": round(sum(1 for v in floats if abs(v) < NEAR_ZERO) / n, 6),
    }


def is_alive(stats: dict) -> bool:
    return stats["max"] >= ALIVE_MIN_MAX and stats["distinct_values"] >= ALIVE_MIN_DISTINCT_FRACTION * stats["value_count"]


def rel_mad(prev: bytes, cur: bytes) -> float:
    _, a = decode(prev)
    _, b = decode(cur)
    span = max(a) - min(a)
    if span <= 0:
        return 0.0
    return math.fsum(abs(x - y) for x, y in zip(a, b)) / len(a) / span


def check_emitted(stats: dict) -> None:
    if not is_alive(stats):
        raise RecipeError(f"emitted sample is not a live pattern: max={stats['max']} distinct={stats['distinct_values']}")
    if stats["mode_value_count"] > MAX_MODE_FRACTION * stats["value_count"]:
        raise RecipeError(f"modal value covers {stats['mode_value_count']}/{stats['value_count']} cells")


# -------------------------------------------------------------- build/verify
def snapshot_name(traj: int, step: int) -> str:
    return f"B_traj{traj:03d}_t{step:04d}.f32le"


def sample_name(regime: str, traj: int, step: int) -> str:
    return f"{regime}_traj{traj:03d}_t{step:04d}.bin"


def local_layout(downloads: Path, src: dict) -> dict:
    rdir = downloads / src["regime"]
    return inspect_head((rdir / "head.bin").read_bytes(), (rdir / "dims.bin").read_bytes(),
                        src["F_value"], src["k_value"])


def derive(downloads: Path, sources: list[dict], data_root: Path, samples_dir: Path) -> tuple[list[dict], dict]:
    """Re-derive the selection, scope and near-duplicate decisions from local files."""
    card = (downloads / "meta" / "README.md").read_bytes()
    stationary = card_stationary(check_card_text(card), sources)
    rows: list[dict] = []
    decisions: dict[str, dict] = {}
    for src in sources:
        regime = src["regime"]
        layout = local_layout(downloads, src)
        selected, skipped = plan_regime(stationary[regime])
        rdir = downloads / regime
        dropped_dead, near_dups, kept_traj = [], [], []
        for sel in selected:
            traj = sel["trajectory"]
            raws = [(step, (rdir / snapshot_name(traj, step)).read_bytes()) for step in sel["steps"]]
            stats = [snapshot_stats(raw) for _, raw in raws]
            dead = [step for (step, _), s in zip(raws, stats) if not is_alive(s)]
            if dead:
                dropped_dead.append({"trajectory": traj, "dead_steps": dead,
                                     "max_by_step": [s["max"] for s in stats]})
                continue
            kept_traj.append(traj)
            last = None
            for (step, raw), s in zip(raws, stats):
                mad = None if last is None else rel_mad(last, raw)
                if mad is not None and mad < NEAR_DUP_REL_MAD:
                    near_dups.append({"trajectory": traj, "step": step, "rel_mad_to_last_kept": mad})
                    continue
                last = raw
                path = samples_dir / SERIES_ID / sample_name(regime, traj, step)
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": SNAPSHOT_BYTES,
                    "value_count": SNAPSHOT_VALUES,
                    "sample_shape": [NX, NY],
                    "sample_axes": ["x", "y"],
                    "regime": regime,
                    "F": src["F_value"],
                    "k": src["k_value"],
                    "split": "train",
                    "trajectory": traj,
                    "time_index": step,
                    "sim_time": layout["time"][step],
                    "source_url": f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/{src['repo_path']}",
                    "source_lfs_sha256": src["lfs_sha256"],
                    "hdf5_dataset": f"{EXPECTED['field_path']}[{traj}, {step}, :, :]",
                    "source_byte_offset": snapshot_offset(layout, traj, step),
                    "rel_mad_to_previous": mad,
                    "_raw": raw,
                    "_stats": s,
                })
        decisions[regime] = {
            "planned_trajectories": [s["trajectory"] for s in selected],
            "card_stationary_skipped": skipped,
            "dropped_not_alive": dropped_dead,
            "kept_trajectories": kept_traj,
            "near_duplicates_dropped": near_dups,
        }
    return rows, decisions


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def summarize(index_rows: list[dict], aggregate_sha256: str, decisions: dict) -> dict:
    per_regime = {}
    for r in index_rows:
        s = per_regime.setdefault(r["regime"], {"F": r["F"], "k": r["k"], "samples": 0, "trajectories": set(),
                                                "min": math.inf, "max": -math.inf, "near_zero": []})
        s["samples"] += 1
        s["trajectories"].add(r["trajectory"])
        s["min"] = min(s["min"], r["min"])
        s["max"] = max(s["max"], r["max"])
        s["near_zero"].append(r["near_zero_fraction"])
    for s in per_regime.values():
        nz = sorted(s.pop("near_zero"))
        s["trajectories"] = len(s["trajectories"])
        s["near_zero_fraction"] = {"min": nz[0], "median": nz[len(nz) // 2], "max": nz[-1]}
    nz = sorted(r["near_zero_fraction"] for r in index_rows)
    distinct = sorted(r["distinct_values"] for r in index_rows)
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
        "distinct_values_per_sample": {"min": distinct[0], "median": distinct[len(distinct) // 2], "max": distinct[-1]},
        "mode_value_count_max": max(r["mode_value_count"] for r in index_rows),
        "near_zero_fraction_per_sample": {"min": nz[0], "median": nz[len(nz) // 2], "max": nz[-1],
                                          "threshold_abs": NEAR_ZERO},
        "negative_values_total": sum(r["negative_values"] for r in index_rows),
        "zero_values_total": sum(r["zero_values"] for r in index_rows),
        "distinct_time_indices": len({r["time_index"] for r in index_rows}),
        "per_regime": per_regime,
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
    for regime, d in decisions.items():
        print(f"regime={regime} planned={len(d['planned_trajectories'])} card_skipped={len(d['card_stationary_skipped'])} "
              f"dropped_not_alive={[x['trajectory'] for x in d['dropped_not_alive']]} "
              f"near_dups={len(d['near_duplicates_dropped'])} "
              f"samples={sum(1 for r in index_rows if r['regime'] == regime)}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = index.with_suffix(".jsonl.part")
    tmp_index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    tmp_index.rename(index)
    summary = summarize(index_rows, aggregate.hexdigest(), decisions)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("sample_count", "total_values", "total_bytes", "aggregate_sha256",
                                              "near_zero_fraction_per_sample", "distinct_values_per_sample")},
                     sort_keys=True))


def verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    sources = load_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = manifest.get("series") or []
    if len(series) != 1 or series[0].get("id") != SERIES_ID or series[0].get("role") != "primary":
        raise RecipeError("manifest must declare exactly the one primary B-concentration series")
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
        stats = snapshot_stats(sample)
        check_emitted(stats)
        for key, value in stats.items():
            if got.get(key) != value:
                raise RecipeError(f"recomputed {key} for {want['sample_path']}: {value!r} != index {got.get(key)!r}")
        # Second decode path (struct, independent of array): finite, extrema.
        values = struct.unpack(f"<{SNAPSHOT_VALUES}f", sample)
        if not all(map(math.isfinite, values)):
            raise RecipeError(f"{want['sample_path']} has non-finite values")
        if (min(values) + 0.0, max(values) + 0.0) != (got["min"], got["max"]):
            raise RecipeError(f"{want['sample_path']} struct-decoded extrema differ from the index")
        if len(set(values)) < ALIVE_MIN_DISTINCT_FRACTION * SNAPSHOT_VALUES:
            raise RecipeError(f"{want['sample_path']} is degenerate")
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
        raise RecipeError("recorded scope/near-duplicate decisions disagree with the re-derived ones")
    if {r["regime"] for r in index_rows} != set(REGIMES):
        raise RecipeError("not every regime contributes samples")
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
    p.add_argument("--sources", required=True)
    p.add_argument("--regime", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--dims", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("plan")
    p.add_argument("--sources", required=True)
    p.add_argument("--readme", required=True)
    p.add_argument("--regime", required=True)
    p.add_argument("--layout", required=True)

    p = sub.add_parser("check-snapshot")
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
            src = {r["regime"]: r for r in load_sources(Path(args.sources))}[args.regime]
            layout = inspect_head(Path(args.head).read_bytes(), Path(args.dims).read_bytes(), src["F_value"], src["k_value"])
            out = Path(args.out)
            out.with_suffix(".part").write_text(json.dumps(layout, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            out.with_suffix(".part").rename(out)
            print(f"layout_ok regime={args.regime} B={layout['field_address']}+{layout['field_size']} "
                  f"shape={layout['field_shape']} F={layout['F']} k={layout['k']}")
        elif args.cmd == "plan":
            sources = load_sources(Path(args.sources))
            stationary = card_stationary(check_card_text(Path(args.readme).read_bytes()), sources)
            layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
            selected, _ = plan_regime(stationary[args.regime])
            for sel in selected:
                for step in sel["steps"]:
                    print(f"{sel['trajectory']}\t{step}\t{snapshot_offset(layout, sel['trajectory'], step)}\t"
                          f"{snapshot_name(sel['trajectory'], step)}")
        elif args.cmd == "check-snapshot":
            check_snapshot(Path(args.file).read_bytes())
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (RecipeError, H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
