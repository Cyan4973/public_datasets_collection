#!/usr/bin/env python3
"""Validate, build and verify The Well Rayleigh-Taylor (At = 0.25) density cubes.

Subcommands
  check-meta     validate the pinned Hugging Face revision/tree API responses
  check-headers  validate one curl header dump for an exact 206 byte range
  inspect-head   parse the fetched HDF5 metadata ranges, validate the layout
  plan           print the cube fetch plan derived from a parsed layout
  check-cube     validate one fetched density cube (size, finite, plausible)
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

DATASET_ID = "the_well_rayleigh_taylor_3d_density_f32"
SERIES_ID = "rayleigh_taylor_at25_density_f32"
REPO = "polymathic-ai/rayleigh_taylor_instability"
REVISION = "75166ae3304f95747519ce35c2e03c0c295a2691"
LICENSE = "cc-by-4.0"
CARD_SHA256 = "5785965183aa3815c69548068b826fccf3095dc3ebdedc2f004cdcc75eefe158"
TOTAL_HDF5_FILES = 15  # 5 Atwood numbers x train/valid/test

ATWOOD = 0.25
RHO_LIGHT = 0.6  # (1 - At) / (1 + At) * rho_heavy with rho_heavy = 1
RHO_HEAVY = 1.0
PLATEAU_TOL = 1.0e-5  # |rho - plateau| <= this counts as pure fluid (ulp-level noise)
COARSE_TOL = 1.0e-3

N = 128
NT = 119
NTRAJ = 9
TIME_T_MAX = 59.0

EXPECTED = {
    "file_size": 35_953_573_888,
    "head_range": (0, 65_535),
    "dims_range": (8_392_704, 8_395_103),
    "density_path": "/t0_fields/density",
    "velocity_path": "/t1_fields/velocity",
    "density_shape": (NTRAJ, NT, N, N, N),
    "velocity_shape": (NTRAJ, NT, N, N, N, 3),
    "density_address": 16_777_216,
    "velocity_address": 9_000_976_384,
}

# Selection: every train trajectory, five developed-turbulence saved steps.
TRAJECTORIES = tuple(range(NTRAJ))
TIME_INDICES = (86, 94, 102, 110, 118)
EXPECTED_CUBES = len(TRAJECTORIES) * len(TIME_INDICES)

# Download-time plausibility (any fetched cube).
RHO_MIN_PLAUSIBLE = 0.59
RHO_MAX_PLAUSIBLE = 1.01
MIN_DISTINCT_DOWNLOAD = 1000

# Emitted-sample floors.
MIN_MIXING_FRACTION = 0.45  # voxels farther than PLATEAU_TOL from both 0.6 and 1.0
MAX_MODE_FRACTION = 0.35
MIN_DISTINCT_FRACTION = 0.10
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
        rows.append(row)
    if [(r["file"], r["split"]) for r in rows] != [("At_25", "train")]:
        raise RecipeError(f"sources.tsv must list exactly the At_25 train file, got {rows}")
    return rows


# ------------------------------------------------------------ API metadata
def check_card_text(card: bytes) -> str:
    if hashlib.sha256(card).hexdigest() != CARD_SHA256:
        raise RecipeError(f"dataset card at the pinned revision changed: sha256={hashlib.sha256(card).hexdigest()}")
    text = card.decode("utf-8")
    front = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    if not front or not re.search(rf"^license:\s*{re.escape(LICENSE)}\s*$", front.group(1), flags=re.MULTILINE):
        raise RecipeError("README front matter does not declare license: cc-by-4.0")
    for needle in ("# Rayleigh-Taylor instability", "TurMix3D", "128 \\\\(\\times\\\\) 128 \\\\(\\times\\\\) 128 cubes",
                   "Density (scalar field), velocity (vector field)"):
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
    print(f"meta_validation=ok repo={REPO} revision={REVISION} license={LICENSE} files={[r['file'] for r in sources]}")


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
    """Parse the fetched metadata ranges and validate the pinned layout.

    Address, shape, datatype, layout class and filter pipeline of
    /t0_fields/density are all taken from the parsed object header; the
    pinned values are only asserted, never substituted.
    """
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    if len(head) != h1 - h0 + 1 or len(dims) != d1 - d0 + 1:
        raise RecipeError(f"metadata range sizes {len(head)}/{len(dims)} differ from the pinned ranges")
    view = Sparse([(h0, head), (d0, dims)], expected["file_size"])
    ntraj, nt, nx, ny, nz = expected["density_shape"]
    try:
        h5 = H5(view)
        tree = h5.tree()
        root_attrs = h5.attributes(h5.messages(h5.root_header))
        need = [expected["density_path"], expected["velocity_path"], "/dimensions/time", "/dimensions/x",
                "/dimensions/y", "/dimensions/z", "/scalars/At"]
        missing = [p for p in need if p not in tree]
        if missing:
            raise RecipeError(f"missing HDF5 objects {missing}")
        shapes = {expected["density_path"]: expected["density_shape"],
                  expected["velocity_path"]: expected["velocity_shape"]}
        fields = {}
        for path, shape in shapes.items():
            info = h5.dataset(tree[path])
            if tuple(info["shape"]) != tuple(shape):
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
        dens = fields[expected["density_path"]]
        vel = fields[expected["velocity_path"]]
        if dens["address"] + dens["size"] > vel["address"]:
            raise RecipeError("density and velocity storage overlap")
        if dens["address"] != expected["density_address"] or vel["address"] != expected["velocity_address"]:
            raise RecipeError(f"field addresses density={dens['address']} velocity={vel['address']} "
                              "differ from the pinned layout")
        if dens["address"] < d1 + 1:
            raise RecipeError("density storage overlaps the metadata ranges")

        def vector(path: str, shape: tuple) -> list[float]:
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
        z = vector("/dimensions/z", (nz,))
        at_scalar = vector("/scalars/At", ())
    except H5Error as exc:
        raise RecipeError(f"HDF5 metadata error: {exc}") from exc
    for name, values in (("time", time), ("x", x), ("y", y), ("z", z)):
        if not _increasing(values):
            raise RecipeError(f"/dimensions/{name} is not finite and strictly increasing")
    if time[0] != 0.0 or abs(time[-1] - TIME_T_MAX) > 1e-3:
        raise RecipeError(f"/dimensions/time spans {time[0]}..{time[-1]}, expected 0..{TIME_T_MAX}")
    for name, values in (("x", x), ("y", y), ("z", z)):
        if values[0] != 0.0 or values[-1] != 1.0:
            raise RecipeError(f"/dimensions/{name} extent changed from [0, 1]")
    if at_scalar != [ATWOOD]:
        raise RecipeError(f"/scalars/At = {at_scalar}, expected [{ATWOOD}]")
    at_attr = root_attrs.get("At")
    if not isinstance(at_attr, float) or abs(at_attr - ATWOOD) > 1e-6:
        raise RecipeError(f"root attribute At = {at_attr!r}, expected {ATWOOD}")
    if root_attrs.get("n_trajectories") != ntraj or root_attrs.get("n_spatial_dims") != 3:
        raise RecipeError(f"root attributes n_trajectories={root_attrs.get('n_trajectories')!r} "
                          f"n_spatial_dims={root_attrs.get('n_spatial_dims')!r} unexpected")
    return {
        "superblock_version": h5.superblock_version,
        "density_address": dens["address"],
        "density_size": dens["size"],
        "density_shape": list(dens["shape"]),
        "density_layout_class": dens["layout_class"],
        "density_filters": list(dens["filters"]),
        "atwood": at_attr,
        "time": time,
    }


def cube_geometry(layout: dict) -> tuple[int, int, int, int, int]:
    ntraj, nt, nx, ny, nz = (int(v) for v in layout["density_shape"])
    return ntraj, nt, nx, ny, nz


def cube_bytes(layout: dict) -> int:
    _, _, nx, ny, nz = cube_geometry(layout)
    return nx * ny * nz * 4


def cube_offset(layout: dict, traj: int, t: int) -> int:
    ntraj, nt, _, _, _ = cube_geometry(layout)
    if not (0 <= traj < ntraj and 0 <= t < nt):
        raise RecipeError(f"cube ({traj}, {t}) out of range")
    if layout.get("density_layout_class") != 1 or layout.get("density_filters"):
        raise RecipeError("density is not a contiguous unfiltered dataset")
    return int(layout["density_address"]) + (traj * nt + t) * cube_bytes(layout)


def cube_name(traj: int, t: int) -> str:
    return f"density_traj{traj}_t{t:03d}.f32le"


def sample_name(traj: int, t: int) -> str:
    return f"traj{traj}_t{t:03d}.bin"


def fetch_plan(layout: dict) -> list[tuple[int, int, int, int, str]]:
    plan = []
    nbytes = cube_bytes(layout)
    for traj in TRAJECTORIES:
        for t in TIME_INDICES:
            plan.append((traj, t, cube_offset(layout, traj, t), nbytes, cube_name(traj, t)))
    return plan


# ------------------------------------------------------------ cube checks
def decode(raw: bytes, n: int = N) -> array.array:
    if len(raw) != n * n * n * 4:
        raise RecipeError(f"cube has {len(raw)} bytes, expected {n * n * n * 4}")
    floats = array.array("f")
    floats.frombytes(raw)
    if sys.byteorder != "little":
        floats.byteswap()
    return floats


def check_cube(raw: bytes, n: int = N) -> dict:
    """Download-time check: exact size, all finite, physically plausible, not constant."""
    floats = decode(raw, n)
    if not all(map(math.isfinite, floats)):
        raise RecipeError("cube has non-finite values")
    lo, hi = min(floats), max(floats)
    if lo < RHO_MIN_PLAUSIBLE or hi > RHO_MAX_PLAUSIBLE:
        raise RecipeError(f"density range {lo}..{hi} outside [{RHO_MIN_PLAUSIBLE}, {RHO_MAX_PLAUSIBLE}]")
    distinct = len(set(raw[i : i + 4] for i in range(0, len(raw), 4)))
    if distinct < MIN_DISTINCT_DOWNLOAD:
        raise RecipeError(f"cube has only {distinct} distinct values")
    return {"min": lo, "max": hi, "distinct_values": distinct}


def cube_stats(raw: bytes, n: int = N) -> dict:
    floats = decode(raw, n)
    count = len(floats)
    if not all(map(math.isfinite, floats)):
        raise RecipeError("cube has non-finite values")
    bits = array.array("I")
    bits.frombytes(raw)
    if sys.byteorder != "little":
        bits.byteswap()
    counter = collections.Counter(bits)
    mode_bits, mode_count = counter.most_common(1)[0]
    l_lo, l_hi = RHO_LIGHT - PLATEAU_TOL, RHO_LIGHT + PLATEAU_TOL
    h_lo, h_hi = RHO_HEAVY - PLATEAU_TOL, RHO_HEAVY + PLATEAU_TOL
    light = sum(1 for v in floats if l_lo <= v <= l_hi)
    heavy = sum(1 for v in floats if h_lo <= v <= h_hi)
    cl_lo, cl_hi = RHO_LIGHT - COARSE_TOL, RHO_LIGHT + COARSE_TOL
    ch_lo, ch_hi = RHO_HEAVY - COARSE_TOL, RHO_HEAVY + COARSE_TOL
    coarse_pure = sum(1 for v in floats if cl_lo <= v <= cl_hi or ch_lo <= v <= ch_hi)
    total = math.fsum(floats)
    mean = total / count
    var = math.fsum((v - mean) ** 2 for v in floats) / count
    # z (the vertical, wall-bounded axis) varies fastest in the C-order cube.
    bottom = math.fsum(floats[0::n]) / (n * n)
    top = math.fsum(floats[n - 1 :: n]) / (n * n)
    return {
        "value_count": count,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "min": min(floats),
        "max": max(floats),
        "mean": mean,
        "std": math.sqrt(var),
        "distinct_values": len(counter),
        "mode_value": struct.unpack("<f", struct.pack("<I", mode_bits))[0],
        "mode_value_count": mode_count,
        "light_plateau_values": light,
        "heavy_plateau_values": heavy,
        "mixing_fraction": round(1.0 - (light + heavy) / count, 6),
        "mixing_fraction_coarse": round(1.0 - coarse_pure / count, 6),
        "bottom_layer_mean": bottom,
        "top_layer_mean": top,
    }


def check_emitted(stats: dict) -> None:
    count = stats["value_count"]
    if stats["min"] < RHO_MIN_PLAUSIBLE or stats["max"] > RHO_MAX_PLAUSIBLE:
        raise RecipeError(f"density range {stats['min']}..{stats['max']} implausible")
    if not stats["std"] > 0:
        raise RecipeError("constant cube")
    if stats["mixing_fraction"] < MIN_MIXING_FRACTION:
        raise RecipeError(f"mixing fraction {stats['mixing_fraction']} < {MIN_MIXING_FRACTION}")
    if stats["mode_value_count"] > MAX_MODE_FRACTION * count:
        raise RecipeError(f"modal value covers {stats['mode_value_count']}/{count} voxels")
    if stats["distinct_values"] < MIN_DISTINCT_FRACTION * count:
        raise RecipeError(f"only {stats['distinct_values']} distinct values (< {MIN_DISTINCT_FRACTION:.0%})")


# -------------------------------------------------------------- build/verify
def file_dir(downloads: Path, src: dict) -> Path:
    return downloads / src["file"]


def local_layout(downloads: Path, src: dict) -> dict:
    fdir = file_dir(downloads, src)
    return inspect_head((fdir / "head.bin").read_bytes(), (fdir / "dims.bin").read_bytes())


def expected_rows(downloads: Path, sources: list[dict], data_root: Path, samples_dir: Path) -> list[dict]:
    rows = []
    for src in sources:
        layout = local_layout(downloads, src)
        _, _, nx, ny, nz = cube_geometry(layout)
        nbytes = cube_bytes(layout)
        for traj, t, offset, size, name in fetch_plan(layout):
            path = samples_dir / SERIES_ID / sample_name(traj, t)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": nbytes,
                "value_count": nx * ny * nz,
                "sample_shape": [nx, ny, nz],
                "sample_axes": ["x", "y", "z"],
                "atwood": layout["atwood"],
                "split": src["split"],
                "source_url": f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/{src['repo_path']}",
                "source_lfs_sha256": src["lfs_sha256"],
                "hdf5_dataset": "/t0_fields/density",
                "trajectory": traj,
                "time_index": t,
                "sim_time": layout["time"][t],
                "source_byte_offset": offset,
                "_download": str(file_dir(downloads, src) / name),
            })
    return rows


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def summarize(index_rows: list[dict], aggregate_sha256: str) -> dict:
    def dist(key: str) -> dict:
        vals = sorted(r[key] for r in index_rows)
        return {"min": vals[0], "median": vals[len(vals) // 2], "max": vals[-1]}

    per_traj = {}
    for r in index_rows:
        per_traj.setdefault(str(r["trajectory"]), []).append(r["mixing_fraction"])
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "revision": REVISION,
        "trajectories": list(TRAJECTORIES),
        "time_indices": list(TIME_INDICES),
        "sample_count": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "aggregate_sha256": aggregate_sha256,
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "mixing_fraction": dist("mixing_fraction"),
        "mixing_fraction_coarse": dist("mixing_fraction_coarse"),
        "distinct_values": dist("distinct_values"),
        "mode_value_count": dist("mode_value_count"),
        "std": dist("std"),
        "mixing_fraction_per_trajectory": per_traj,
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
    rows = expected_rows(downloads, sources, data_root, samples_dir)
    if len(rows) != EXPECTED_CUBES:
        raise RecipeError(f"{len(rows)} planned cubes, expected {EXPECTED_CUBES}")
    index_rows = []
    hashes: dict[str, str] = {}
    aggregate = hashlib.sha256()
    for row in rows:
        raw = Path(row["_download"]).read_bytes()
        if len(raw) != row["sample_size_bytes"]:
            raise RecipeError(f"{row['_download']} has {len(raw)} bytes, expected {row['sample_size_bytes']}")
        stats = cube_stats(raw, row["sample_shape"][0])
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
        print(f"sample {row['sample_path']} t={row['sim_time']:.2f} min={stats['min']:.7f} max={stats['max']:.7f} "
              f"mix={stats['mixing_fraction']:.3f} distinct={stats['distinct_values']} "
              f"mode={stats['mode_value']:.7f}x{stats['mode_value_count']}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = index.with_suffix(".jsonl.part")
    tmp_index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    tmp_index.rename(index)
    summary = summarize(index_rows, aggregate.hexdigest())
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("sample_count", "total_values", "total_bytes", "aggregate_sha256",
                                              "mixing_fraction")}, sort_keys=True))


def verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    sources = load_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1 or series[0].get("role") != "primary":
        raise RecipeError("manifest must declare exactly the one primary density series")
    series = series[0]
    expected = expected_rows(downloads, sources, data_root, samples_dir)
    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(expected) or len(expected) != EXPECTED_CUBES:
        raise RecipeError(f"index has {len(index_rows)} rows, expected {len(expected)} / {EXPECTED_CUBES}")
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
        source = Path(want["_download"]).read_bytes()
        if sample != source:
            raise RecipeError(f"{want['sample_path']} differs from its downloaded source range")
        n = want["sample_shape"][0]
        stats = cube_stats(sample, n)
        check_emitted(stats)
        for key, value in stats.items():
            if got.get(key) != value:
                raise RecipeError(f"recomputed {key} for {want['sample_path']}: {value!r} != index {got.get(key)!r}")
        # Second decode path (struct, independent of array): finite, same
        # extrema, same plateau counts, top/bottom layer means.
        vals = struct.unpack(f"<{n * n * n}f", sample)
        if not all(math.isfinite(v) for v in vals):
            raise RecipeError(f"{want['sample_path']} has non-finite values")
        if (min(vals), max(vals)) != (got["min"], got["max"]):
            raise RecipeError(f"{want['sample_path']} struct extrema differ from the index")
        light = sum(1 for v in vals if abs(v - RHO_LIGHT) <= PLATEAU_TOL)
        heavy = sum(1 for v in vals if abs(v - RHO_HEAVY) <= PLATEAU_TOL)
        if (light, heavy) != (got["light_plateau_values"], got["heavy_plateau_values"]):
            raise RecipeError(f"{want['sample_path']} plateau counts {light}/{heavy} differ from the index")
        if len(set(vals)) == 1:
            raise RecipeError(f"{want['sample_path']} is constant")
        if stats["sha256"] in hashes:
            raise RecipeError(f"duplicate sample content {want['sample_path']}")
        hashes.add(stats["sha256"])
        aggregate.update(sample)
        total_bytes += len(sample)
    if series["sample_count"] != len(index_rows) or series["total_size_bytes"] != total_bytes:
        raise RecipeError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index_rows)}/{total_bytes}")
    for key, value in (("numeric_kind", "float"), ("bit_width", 32), ("endianness", "little")):
        if series.get(key) != value:
            raise RecipeError(f"manifest series {key} = {series.get(key)!r}, expected {value!r}")
    recorded = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if recorded.get("aggregate_sha256") != aggregate.hexdigest() or recorded.get("total_bytes") != total_bytes:
        raise RecipeError("ingest stats disagree with the verified samples")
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

    p = sub.add_parser("check-cube")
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
            print(f"layout_ok density={layout['density_address']}+{layout['density_size']} "
                  f"shape={layout['density_shape']} times={len(layout['time'])} At={layout['atwood']}")
        elif args.cmd == "plan":
            layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
            for traj, t, offset, nbytes, name in fetch_plan(layout):
                print(f"{traj}\t{t}\t{offset}\t{nbytes}\t{name}")
        elif args.cmd == "check-cube":
            stats = check_cube(Path(args.file).read_bytes())
            print(f"cube_ok min={stats['min']:.7f} max={stats['max']:.7f} distinct={stats['distinct_values']}")
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (RecipeError, H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
