#!/usr/bin/env python3
"""Independent verifier for the MagicaVoxel palette-index volume recipe.

Does not import the build module. Re-walks every pinned .vox file with its own
chunk reader, rebuilds the {(x, y, z): colorIndex} map, and checks each emitted
raster cell-by-cell (solid cells equal the XYZI colour index, every other cell
is 0), plus index fields, manifest totals, degeneracy guards and an independent
re-implementation of the two selection rules (minimum occupancy > 5% solid,
then recolour / near-twin dedup against earlier kept models).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "github_mmmm_magicavoxel_palette_index_volumes_u8"
SERIES_ID = "magicavoxel_palette_index_u8"
MIN_SOLID = 1000
# Selection rules, re-implemented here without the build module.
OCCUPANCY_FRACTION = 0.05      # keep iff solid / cells > 0.05 (exact rational test)
SIZE_RATIO = 0.95
J_MIN, M_MIN, E_MIN = 0.98, 0.98, 0.95
REQUIRED_INDEX = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
    "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def chunks(data: bytes, start: int, end: int):
    off = start
    while off < end:
        cid = data[off:off + 4].decode("latin1")
        n_content, n_child = struct.unpack("<II", data[off + 4:off + 12])
        body = data[off + 12:off + 12 + n_content]
        yield cid, body, n_child
        off += 12 + n_content + n_child
    if off != end:
        fail("chunk walk does not land on end of MAIN")


def voxel_map(data: bytes, name: str) -> tuple[tuple[int, int, int], dict]:
    if data[0:4] != b"VOX " or struct.unpack("<I", data[4:8])[0] != 150:
        fail(f"{name}: not VOX v150")
    if data[8:12] != b"MAIN":
        fail(f"{name}: no MAIN")
    _c, n_child = struct.unpack("<II", data[12:20])
    if 20 + n_child != len(data):
        fail(f"{name}: MAIN does not span file")
    seen = [c for c in chunks(data, 20, len(data))]
    ids = [c[0] for c in seen]
    if ids[:2] != ["SIZE", "XYZI"] or ids.count("SIZE") != 1 or ids.count("XYZI") != 1:
        fail(f"{name}: chunk layout {ids}")
    if set(ids) & {"PACK", "nTRN", "nGRP", "nSHP"} or any(c[2] for c in seen):
        fail(f"{name}: scene graph / PACK / nested chunks present {ids}")
    dims = struct.unpack("<3I", seen[0][1])
    body = seen[1][1]
    count = struct.unpack("<I", body[:4])[0]
    if len(body) != 4 + 4 * count:
        fail(f"{name}: XYZI length")
    cells: dict[tuple[int, int, int], int] = {}
    for x, y, z, c in struct.iter_unpack("4B", body[4:]):
        if not (x < dims[0] and y < dims[1] and z < dims[2]) or c == 0:
            fail(f"{name}: bad voxel {(x, y, z, c)}")
        if (x, y, z) in cells:
            fail(f"{name}: duplicate cell {(x, y, z)}")
        cells[(x, y, z)] = c
    return dims, cells


def is_sparse(solid: int, dims: tuple[int, int, int]) -> bool:
    # solid/cells <= 1/20  <=>  model is NOT more than 5% solid
    from fractions import Fraction
    X, Y, Z = dims
    return Fraction(solid, X * Y * Z) <= Fraction(1, 20)


def normalise(cells: dict) -> dict:
    lo = [min(k[i] for k in cells) for i in range(3)]
    return {(x - lo[0], y - lo[1], z - lo[2]): c for (x, y, z), c in cells.items()}


def similarity(cand: dict, ref: dict) -> tuple[float, float, float]:
    keys = set(cand) | set(ref)
    total = len(keys)
    both = [k for k in cand if k in ref]
    same = sum(1 for k in both if cand[k] == ref[k])
    # contingency rows keyed by candidate value (0 = absent)
    table: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    for k in keys:
        table[cand.get(k, 0)][ref.get(k, 0)] += 1
    mapped = sum(row.most_common(1)[0][1] for row in table.values())
    return len(both) / total, same / total, mapped / total


def is_twin(scores: tuple[float, float, float]) -> bool:
    j, e, m = scores
    return (j >= J_MIN and m >= M_MIN) or e >= E_MIN


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--sources", "--vox-dir", "--index", "--stats", "--manifest", "--data-root"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest primary series missing")
    series = series[0]

    src_lines = Path(a.sources).read_text(encoding="utf-8").splitlines()[1:]
    sources = [line.split("\t") for line in src_lines]
    index_rows = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        fail("duplicate sample_path rows in index")
    stats = json.loads(Path(a.stats).read_text(encoding="utf-8"))

    expected_sparse = []
    expected_twins = []
    kept: list[tuple[str, dict]] = []
    digests: dict[str, str] = {}
    series_hist = collections.Counter()
    checked = 0
    for name, size_bytes, blob, sx, sy, sz, n in sources:
        data = (Path(a.vox_dir) / name).read_bytes()
        if len(data) != int(size_bytes):
            fail(f"{name}: size")
        if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != blob:
            fail(f"{name}: git blob id")
        dims, cells = voxel_map(data, name)
        if dims != (int(sx), int(sy), int(sz)) or len(cells) != int(n) or len(cells) < MIN_SOLID:
            fail(f"{name}: dims/count disagree with pin")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name[:-4]}.u8"
        X, Y, Z = dims
        # Independent reconstruction: z-major list of y-rows of x-runs.
        expect = bytearray(X * Y * Z)
        for (x, y, z), c in cells.items():
            expect[(z * Y + y) * X + x] = c
        digest = hashlib.sha256(expect).hexdigest()
        emitted = rel in by_path or (data_root / rel).exists()
        if is_sparse(len(cells), dims):
            if emitted:
                fail(f"{name}: emitted although not more than 5% solid")
            expected_sparse.append(name)
            continue
        norm = normalise(cells)
        twin_of = None
        for ref_name, ref in kept:
            if not (SIZE_RATIO * len(ref) <= len(norm) <= len(ref) / SIZE_RATIO):
                continue
            if is_twin(similarity(norm, ref)):
                twin_of = ref_name
                break
        if twin_of is not None:
            if emitted:
                fail(f"{name}: emitted although it is a recolour/near-twin of {twin_of}")
            expected_twins.append((name, twin_of))
            continue
        if not emitted:
            fail(f"{name}: not emitted but justified by neither selection rule")
        # Emitted samples must not be twins of ANY other emitted sample seen so far
        # (kept list covers this), nor byte-identical rasters.
        if digest in digests:
            fail(f"{name}: raster identical to {digests[digest]}")
        digests[digest] = name
        kept.append((name, norm))
        row = by_path.get(rel)
        if row is None:
            fail(f"{name}: no index row for {rel}")
        sample = (data_root / rel).read_bytes()
        if sample != expect:
            fail(f"{name}: sample bytes differ from independent reconstruction")
        hist = collections.Counter(sample)
        if len(hist) < 2 or hist.get(0, 0) + len(cells) != len(sample):
            fail(f"{name}: degenerate or inconsistent sample")
        for k, v in REQUIRED_INDEX.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r}")
        if row["sample_size_bytes"] != len(sample) or row["value_count"] != len(sample):
            fail(f"{name}: index size fields")
        if row["shape_zyx"] != [Z, Y, X] or row["solid_voxels"] != len(cells):
            fail(f"{name}: index shape/solid fields")
        if row["sample_sha256"] != digest or row["min"] != min(hist) or row["max"] != max(hist):
            fail(f"{name}: index digest/min/max")
        series_hist.update(hist)
        checked += 1

    if checked != len(index_rows):
        fail(f"index has {len(index_rows)} rows, verified {checked}")
    samples_dir = data_root / series["output_path"]
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if len(on_disk) != checked:
        fail(f"{len(on_disk)} files on disk vs {checked} verified samples")
    if [e["file"] for e in stats["excluded_sparse"]] != expected_sparse:
        fail("excluded_sparse list differs from independent recomputation")
    if [(e["file"], e["near_twin_of"]) for e in stats["dropped_near_twins"]] != expected_twins:
        fail("dropped_near_twins list differs from independent recomputation")
    if len(expected_sparse) + len(expected_twins) + checked != len(sources):
        fail("pinned files not fully accounted for by emitted + excluded + dropped")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    if series["sample_count"] != checked or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {checked}/{total}")
    sizes = sorted(r["value_count"] for r in index_rows)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if stats["median_sample_values"] != median:
        fail(f"build_stats median {stats['median_sample_values']} != {median}")
    if median < 1000 or total < 100_000:
        fail(f"floors: median={median} total={total}")
    slots = len(series_hist) - (1 if 0 in series_hist else 0)
    if slots < 16:
        fail(f"series uses only {slots} palette slots")
    zero = series_hist.get(0, 0) / total
    print(f"verify ok samples={checked} excluded_sparse={len(expected_sparse)} "
          f"dropped_near_twins={len(expected_twins)} total_bytes={total} "
          f"median_values={median} palette_slots={slots} overall_zero_fraction={zero:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
