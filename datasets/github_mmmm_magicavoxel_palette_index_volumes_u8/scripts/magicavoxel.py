#!/usr/bin/env python3
"""MagicaVoxel .vox (v150, single model) parser, download validator and builder.

Pure standard library. Commands:
  check-downloads  validate every pinned file (size, git blob sha1, strict parse)
  build            emit one dense uint8 palette-index raster per model + index
  selftest         parse synthetic .vox files (valid and invalid) and exit
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "github_mmmm_magicavoxel_palette_index_volumes_u8"
SERIES_ID = "magicavoxel_palette_index_u8"
MIN_SOLID = 1000
VERSION = 150
# Minimum occupancy: keep a model only if it is more than 5% solid,
# i.e. drop it when 20*solid <= SIZE_x*SIZE_y*SIZE_z (integer test).
SPARSE_DIVISOR = 20
# Recolour / near-twin dedup thresholds on bounding-box-aligned voxel maps.
TWIN_SIZE_RATIO = 0.95
TWIN_J = 0.98
TWIN_M = 0.98
TWIN_E = 0.95
# Chunks allowed after the single SIZE/XYZI pair. Palette and material
# chunks are auxiliary and never emitted.
ALLOWED_TRAILING = {b"RGBA", b"MATT", b"MATL", b"LAYR", b"rOBJ", b"rCAM", b"NOTE", b"IMAP"}
FORBIDDEN = {b"PACK", b"nTRN", b"nGRP", b"nSHP"}


class VoxError(ValueError):
    pass


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def parse_vox(data: bytes) -> dict:
    """Strictly parse a single-model v150 .vox; return SIZE, XYZI bytes, chunk ids."""
    if len(data) < 20 or data[:4] != b"VOX ":
        raise VoxError("missing 'VOX ' magic")
    version = struct.unpack_from("<i", data, 4)[0]
    if version != VERSION:
        raise VoxError(f"version {version} != {VERSION}")
    if data[8:12] != b"MAIN":
        raise VoxError("first chunk is not MAIN")
    main_content, main_children = struct.unpack_from("<ii", data, 12)
    if main_content != 0:
        raise VoxError("MAIN has content")
    if 20 + main_children != len(data):
        raise VoxError(f"MAIN children size {main_children} does not reach EOF ({len(data)} bytes)")
    p = 20
    chunks: list[tuple[bytes, int, int]] = []
    while p < len(data):
        if p + 12 > len(data):
            raise VoxError("truncated chunk header")
        cid = data[p:p + 4]
        cs, ch = struct.unpack_from("<ii", data, p + 4)
        if cs < 0 or ch < 0 or p + 12 + cs + ch > len(data):
            raise VoxError(f"chunk {cid!r} overruns file")
        chunks.append((cid, p + 12, cs))
        if ch != 0:
            raise VoxError(f"chunk {cid!r} has children")
        p += 12 + cs + ch
    ids = [c[0] for c in chunks]
    for cid in ids:
        if cid in FORBIDDEN:
            raise VoxError(f"forbidden chunk {cid!r}")
    if ids.count(b"SIZE") != 1 or ids.count(b"XYZI") != 1:
        raise VoxError(f"need exactly one SIZE and one XYZI, got {ids}")
    if ids[0] != b"SIZE" or ids[1] != b"XYZI":
        raise VoxError(f"SIZE/XYZI must lead MAIN children, got {ids}")
    for cid in ids[2:]:
        if cid not in ALLOWED_TRAILING:
            raise VoxError(f"unexpected chunk {cid!r}")
    _, so, scs = chunks[0]
    if scs != 12:
        raise VoxError("SIZE content is not 12 bytes")
    sx, sy, sz = struct.unpack_from("<iii", data, so)
    if not all(1 <= v <= 256 for v in (sx, sy, sz)):
        raise VoxError(f"SIZE out of range {(sx, sy, sz)}")
    _, xo, xcs = chunks[1]
    n = struct.unpack_from("<i", data, xo)[0]
    if n < 0 or xcs != 4 + 4 * n:
        raise VoxError(f"XYZI size mismatch n={n} content={xcs}")
    return {
        "size": (sx, sy, sz),
        "n": n,
        "xyzi": data[xo + 4:xo + 4 + 4 * n],
        "chunk_ids": [c.decode("latin1") for c in ids],
    }


def rasterize(parsed: dict) -> bytearray:
    """Dense palette-index raster, index = x + X*(y + Y*z); 0 = empty."""
    sx, sy, sz = parsed["size"]
    raster = bytearray(sx * sy * sz)
    xyzi = parsed["xyzi"]
    for i in range(0, len(xyzi), 4):
        x, y, z, c = xyzi[i], xyzi[i + 1], xyzi[i + 2], xyzi[i + 3]
        if x >= sx or y >= sy or z >= sz:
            raise VoxError(f"voxel ({x},{y},{z}) outside SIZE {(sx, sy, sz)}")
        if c == 0:
            raise VoxError(f"voxel ({x},{y},{z}) has colorIndex 0 (reserved for empty)")
        idx = x + sx * (y + sy * z)
        if raster[idx]:
            raise VoxError(f"duplicate voxel cell ({x},{y},{z})")
        raster[idx] = c
    return raster


def aligned_map(parsed: dict) -> dict:
    """{(x-xmin, y-ymin, z-zmin): colorIndex} over the solid voxels."""
    xyzi = parsed["xyzi"]
    xs = xyzi[0::4]
    ys = xyzi[1::4]
    zs = xyzi[2::4]
    x0, y0, z0 = min(xs), min(ys), min(zs)
    return {(xyzi[i] - x0, xyzi[i + 1] - y0, xyzi[i + 2] - z0): xyzi[i + 3]
            for i in range(0, len(xyzi), 4)}


def twin_scores(a: dict, b: dict) -> tuple[float, float, float]:
    """Return (J, E, M) for candidate map a against kept map b."""
    union = a.keys() | b.keys()
    nu = len(union)
    inter = 0
    equal = 0
    pairs: collections.Counter = collections.Counter()
    for c in union:
        va = a.get(c, 0)
        vb = b.get(c, 0)
        if va and vb:
            inter += 1
            if va == vb:
                equal += 1
        pairs[(va, vb)] += 1
    best: dict[int, int] = {}
    for (va, _vb), k in pairs.items():
        if k > best.get(va, 0):
            best[va] = k
    return inter / nu, equal / nu, sum(best.values()) / nu


def find_twin(a: dict, kept: list[tuple[str, dict]]):
    """First kept (name, map) that the candidate is a recolour/near-twin of."""
    na = len(a)
    for name, b in kept:
        nb = len(b)
        if not (TWIN_SIZE_RATIO * nb <= na <= nb / TWIN_SIZE_RATIO):
            continue
        j, e, m = twin_scores(a, b)
        if (j >= TWIN_J and m >= TWIN_M) or e >= TWIN_E:
            return name, j, e, m
    return None


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    expected = ["file", "size_bytes", "git_blob_sha1", "size_x", "size_y", "size_z", "xyzi_voxels"]
    if header != expected:
        raise SystemExit(f"unexpected sources.tsv header {header}")
    rows = []
    for line in lines[1:]:
        f = line.split("\t")
        rows.append({
            "file": f[0], "size_bytes": int(f[1]), "git_blob_sha1": f[2],
            "size": (int(f[3]), int(f[4]), int(f[5])), "n": int(f[6]),
        })
    names = [r["file"] for r in rows]
    if len(set(names)) != len(names) or names != sorted(names):
        raise SystemExit("sources.tsv names must be unique and sorted")
    if len({r["git_blob_sha1"] for r in rows}) != len(rows):
        raise SystemExit("sources.tsv contains byte-identical files (duplicate git blob ids)")
    return rows


def load_checked(row: dict, vox_dir: Path) -> tuple[bytes, dict]:
    path = vox_dir / row["file"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise SystemExit(f"{row['file']}: size {len(data)} != pinned {row['size_bytes']}")
    blob = git_blob_sha1(data)
    if blob != row["git_blob_sha1"]:
        raise SystemExit(f"{row['file']}: git blob {blob} != pinned {row['git_blob_sha1']}")
    try:
        parsed = parse_vox(data)
    except VoxError as exc:
        raise SystemExit(f"{row['file']}: {exc}")
    if parsed["size"] != row["size"] or parsed["n"] != row["n"]:
        raise SystemExit(f"{row['file']}: SIZE/XYZI {parsed['size']}/{parsed['n']} != pinned {row['size']}/{row['n']}")
    if parsed["n"] < MIN_SOLID:
        raise SystemExit(f"{row['file']}: {parsed['n']} voxels below MIN_SOLID {MIN_SOLID}")
    return data, parsed


def cmd_check_downloads(a) -> int:
    rows = read_sources(Path(a.sources))
    trailing = collections.Counter()
    for row in rows:
        data, parsed = load_checked(row, Path(a.vox_dir))
        rasterize(parsed)  # range / duplicate / zero-index checks
        trailing.update(parsed["chunk_ids"][2:])
    print(f"download_validation=ok files={len(rows)} bytes={sum(r['size_bytes'] for r in rows)} "
          f"trailing_chunks={dict(sorted(trailing.items()))}")
    return 0


def cmd_build(a) -> int:
    rows = read_sources(Path(a.sources))
    data_root = Path(a.data_root)
    out_dir = Path(a.samples_dir) / SERIES_ID
    if Path(a.samples_dir).exists():
        shutil.rmtree(a.samples_dir)
    out_dir.mkdir(parents=True)
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    seen: dict[str, str] = {}
    excluded_sparse = []
    dropped_twins = []
    kept_maps: list[tuple[str, dict]] = []
    index_rows = []
    per_sample = []
    hist = collections.Counter()
    for row in rows:
        _data, parsed = load_checked(row, Path(a.vox_dir))
        raster = bytes(rasterize(parsed))
        sx, sy, sz = parsed["size"]
        cells = sx * sy * sz
        # Rule 1 (before dedup): keep only models more than 5% solid.
        if SPARSE_DIVISOR * parsed["n"] <= cells:
            excluded_sparse.append({
                "file": row["file"], "solid_voxels": parsed["n"], "cells": cells,
                "zero_fraction": round(1 - parsed["n"] / cells, 6),
            })
            continue
        # Rule 2: drop recolours / near-twins of an earlier kept model.
        amap = aligned_map(parsed)
        twin = find_twin(amap, kept_maps)
        if twin is not None:
            name, j, e, m = twin
            dropped_twins.append({
                "file": row["file"], "near_twin_of": name,
                "J": round(j, 4), "E": round(e, 4), "M": round(m, 4),
            })
            continue
        kept_maps.append((row["file"], amap))
        digest = hashlib.sha256(raster).hexdigest()
        if digest in seen:
            raise SystemExit(f"{row['file']}: raster identical to {seen[digest]} survived near-twin dedup")
        seen[digest] = row["file"]
        stem = row["file"][:-4]
        sample = out_dir / f"{stem}.u8"
        sample.write_bytes(raster)
        counts = collections.Counter(raster)
        hist.update(counts)
        zero = counts.get(0, 0)
        if zero != len(raster) - parsed["n"]:
            raise SystemExit(f"{row['file']}: solid count mismatch")
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raster),
            "value_count": len(raster),
            "shape_zyx": [sz, sy, sx],
            "axis_order": "x_fastest_then_y_then_z",
            "solid_voxels": parsed["n"],
            "zero_fraction": round(zero / len(raster), 6),
            "distinct_values": len(counts),
            "min": min(counts),
            "max": max(counts),
            "sample_sha256": digest,
            "source_file": f"vox/{row['file']}",
            "source_git_blob_sha1": row["git_blob_sha1"],
        })
        per_sample.append((stem, len(raster), parsed["n"], round(zero / len(raster), 4)))
    with open(a.index, "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total_cells = sum(r["value_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    zf = sorted(r["zero_fraction"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "pinned_files": len(rows),
        "samples": len(index_rows),
        "rules": {
            "min_solid_voxels": MIN_SOLID,
            "min_occupancy": "keep iff 20*solid_voxels > SIZE_x*SIZE_y*SIZE_z (more than 5% solid); applied before dedup",
            "near_twin": "bbox-aligned maps, compare to every kept model with 0.95*|B| <= |A| <= |B|/0.95; "
                         "drop if (J >= 0.98 and M >= 0.98) or E >= 0.95; first kept match in name order",
        },
        "excluded_sparse": excluded_sparse,
        "dropped_near_twins": dropped_twins,
        "total_values": total_cells,
        "total_solid_voxels": sum(r["solid_voxels"] for r in index_rows),
        "overall_zero_fraction": round(hist.get(0, 0) / total_cells, 6),
        "median_sample_values": (sizes[len(sizes) // 2] if len(sizes) % 2
                                 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2),  # mean of middle pair
        "min_sample_values": sizes[0],
        "max_sample_values": sizes[-1],
        "zero_fraction_min_median_max": [zf[0], (zf[len(zf) // 2] if len(zf) % 2
                                                 else round((zf[len(zf) // 2 - 1] + zf[len(zf) // 2]) / 2, 6)), zf[-1]],
        "samples_zero_fraction_ge_0_8": sum(1 for v in zf if v >= 0.8),
        "distinct_palette_slots_used": len(hist) - (1 if 0 in hist else 0),
        "top_values": hist.most_common(12),
        "per_sample_values_solid_zero_fraction": per_sample,
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} excluded_sparse={len(excluded_sparse)} "
          f"dropped_near_twins={len(dropped_twins)} total_values={total_cells} "
          f"median={stats['median_sample_values']} zero_fraction={stats['overall_zero_fraction']} "
          f">=80%_zero_samples={stats['samples_zero_fraction_ge_0_8']}")
    return 0


def _synthetic(size, voxels, version=VERSION, extra=b"", second_model=False):
    def chunk(cid, content):
        return cid + struct.pack("<ii", len(content), 0) + content
    body = chunk(b"SIZE", struct.pack("<iii", *size))
    body += chunk(b"XYZI", struct.pack("<i", len(voxels)) + b"".join(bytes(v) for v in voxels))
    if second_model:
        body += chunk(b"SIZE", struct.pack("<iii", *size))
        body += chunk(b"XYZI", struct.pack("<i", 0))
    body += extra
    return b"VOX " + struct.pack("<i", version) + b"MAIN" + struct.pack("<ii", 0, len(body)) + body


def cmd_selftest(_a) -> int:
    rgba = b"RGBA" + struct.pack("<ii", 1024, 0) + bytes(range(256)) * 4
    vox = [(0, 0, 0, 5), (2, 1, 0, 7), (1, 2, 3, 255), (2, 2, 3, 1)]
    p = parse_vox(_synthetic((3, 3, 4), vox, extra=rgba))
    r = rasterize(p)
    assert len(r) == 36 and p["chunk_ids"] == ["SIZE", "XYZI", "RGBA"]
    assert r[0] == 5 and r[2 + 3 * 1] == 7 and r[1 + 3 * (2 + 3 * 3)] == 255 and r[2 + 3 * (2 + 3 * 3)] == 1
    assert sum(1 for v in r if v) == 4
    bad = {
        "version": _synthetic((3, 3, 4), vox, version=200),
        "outside": _synthetic((3, 3, 4), vox + [(3, 0, 0, 2)]),
        "duplicate": _synthetic((3, 3, 4), vox + [(0, 0, 0, 9)]),
        "zero_index": _synthetic((3, 3, 4), vox + [(1, 1, 1, 0)]),
        "two_models": _synthetic((3, 3, 4), vox, second_model=True),
        "scene_graph": _synthetic((3, 3, 4), vox, extra=b"nTRN" + struct.pack("<ii", 0, 0)),
        "unknown": _synthetic((3, 3, 4), vox, extra=b"ABCD" + struct.pack("<ii", 0, 0)),
    }
    pack = b"VOX " + struct.pack("<i", VERSION) + b"MAIN" + struct.pack("<ii", 0, 16) + b"PACK" + struct.pack("<iii", 4, 0, 1)
    bad["pack"] = pack
    bad["truncated"] = _synthetic((3, 3, 4), vox)[:-3]
    for label, blob in bad.items():
        try:
            rasterize(parse_vox(blob))
        except VoxError:
            continue
        raise SystemExit(f"selftest: {label} was not rejected")
    # Near-twin scores: a pure recolour has J = M = 1, E = 0; a shifted copy
    # aligns to its bounding box; an unrelated shape is not a twin.
    base = {(x, y, z): 1 + (x + y + z) % 3 for x in range(4) for y in range(4) for z in range(4)}
    recol = {k: {1: 9, 2: 8, 3: 7}[v] for k, v in base.items()}
    assert twin_scores(recol, base) == (1.0, 0.0, 1.0)
    shifted = _synthetic((8, 8, 8), [(x + 2, y + 1, z + 3, c) for (x, y, z), c in base.items()])
    assert aligned_map(parse_vox(shifted)) == base
    assert find_twin(recol, [("base", base)])[0] == "base"
    other = {(x, 0, 0): 1 for x in range(64)}
    assert find_twin(other, [("base", base)]) is None
    edit = dict(base)
    edit[(0, 0, 0)] = 3  # one cell changed out of 64: E = 63/64 < 0.95? no, 0.984
    j, e, m = twin_scores(edit, base)
    assert j == 1.0 and abs(e - 63 / 64) < 1e-12
    assert git_blob_sha1(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--sources", required=True)
    c.add_argument("--vox-dir", required=True)
    b = sub.add_parser("build")
    for k in ("--sources", "--vox-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(k, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    return {"check-downloads": cmd_check_downloads, "build": cmd_build, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
