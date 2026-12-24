#!/usr/bin/env python3
"""DREAM.3D FeatureIds section planes from the AM Bench 2022 serial-sectioning
reconstructions (NIST mds2-2765 IN625, mds2-2767 IN718), via HTTP byte ranges.

Pure standard library. Network I/O happens only in ``download.sh`` (curl); the
``discover`` subcommand is the authoring-time exception and shells out to curl.

Subcommands
-----------
selftest      synthetic checks of the plane rules (plus h5range's own self-test)
discover      authoring only: walk both files over curl ranges, print the exact
              metadata byte ranges (meta_ranges.tsv rows) and the resolved pins
plan          one line per pinned plane: key url size z start end_inclusive name
check-meta    strict walk of one file from its local metadata pieces only;
              asserts every pin (dataset address, dims, datatype, layout,
              filters, feature count, geometry) and prints the address
check-plane   validate one downloaded plane (length, int32 domain [0, N-1],
              not constant)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from h5range import H5Error, H5Reader, SparseFile, merge_ranges  # noqa: E402

DATASET_ID = "nist_ambench2022_dream3d_ebsd_grain_feature_id_i32"
SERIES_ID = "feature_ids_i32"
Z_STEP = 10
ZERO_SKIP_FRACTION = 0.80
# H5T_STD_I32LE datatype message body: class 0 (fixed point) version 1,
# bit field 0x08 (little-endian, signed), size 4, bit offset 0, precision 32.
I32LE_DATATYPE = bytes.fromhex("100800000400000000002000")
I64LE_DATATYPE = bytes.fromhex("100800000800000000004000")  # int64 LE signed (DIMENSIONS)
F32LE_DATATYPE = bytes.fromhex("11201f000400000000002000170800177f000000")

VOLUMES = {
    "in625": {
        "record": "ark:/88434/mds2-2765",
        "filepath": "Serial Sectioning/Reconstructed Data/AlignedEBSDStack 1um OrientationAnalysis_2deg.dream3d",
        "url": "https://data.nist.gov/od/ds/mds2-2765/Serial%20Sectioning%2FReconstructed%20Data%2FAlignedEBSDStack%201um%20OrientationAnalysis_2deg.dream3d",
        "size": 17380486886,
        "sha256": "78d5456912b7371cdbc7dce96c0ddfc33058e600f1f6ab93e7cdd53355d6d72f",
        "container": "ImageDataContainer",
        "shape": (510, 900, 900, 1),
        "address": 7022778391,
        "storage_size": 1652400000,
        "n_feature_tuples": 324615,
        "geometry_dimensions": (900, 900, 510),
        "geometry_spacing": (1.0, 1.0, 1.8),
    },
    "in718": {
        "record": "ark:/88434/mds2-2767",
        "filepath": "Reconstructed Data with Analysis/9 - EBSD_1um_OrientationAnalysis_2deg.dream3d",
        "url": "https://data.nist.gov/od/ds/ark:/88434/mds2-2767/Reconstructed%20Data%20with%20Analysis/9%20-%20EBSD_1um_OrientationAnalysis_2deg.dream3d",
        "size": 13799285245,
        "sha256": "55fd4a44b99085be4fc8f278f5c5dfcd555e5b091cc60be0266dab4ca5560f8a",
        "container": "EBSDDataContainer",
        "shape": (525, 849, 734, 1),
        "address": 5561894271,
        "storage_size": 1308648600,
        "n_feature_tuples": 620398,
        "geometry_dimensions": (734, 849, 525),
        "geometry_spacing": (1.0, 1.0, 2.12),
    },
}


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def planes(key: str) -> list[dict]:
    vol = VOLUMES[key]
    nz, ny, nx, nc = vol["shape"]
    plane_bytes = ny * nx * nc * 4
    out = []
    for z in range(0, nz, Z_STEP):
        start = vol["address"] + z * plane_bytes
        out.append({
            "key": key, "z": z, "ny": ny, "nx": nx, "values": ny * nx,
            "start": start, "end": start + plane_bytes,  # half-open
            "name": f"{key}_z{z:03d}.bin",
        })
    return out


def all_planes() -> list[dict]:
    return [p for key in VOLUMES for p in planes(key)]


# ------------------------------------------------------------------ HDF5 walk
def walk(reader: H5Reader, key: str) -> dict:
    """Resolve and assert every pin of one file. Returns the resolved facts."""
    vol = VOLUMES[key]
    root = reader.links(reader.root_addr)
    if "DataContainers" not in root:
        fail(f"{key}: no /DataContainers")
    containers = reader.links(root["DataContainers"])
    if list(containers) != [vol["container"]]:
        fail(f"{key}: data containers {sorted(containers)} != [{vol['container']}]")
    dc = reader.links(containers[vol["container"]])
    for name in ("CellData", "CellFeatureData", "_SIMPL_GEOMETRY"):
        if name not in dc:
            fail(f"{key}: container lacks {name}")
    cell_attrs = reader.attributes(dc["CellData"], wanted={"AttributeMatrixType", "TupleDimensions"})
    if cell_attrs.get("TupleDimensions") != list(vol["geometry_dimensions"]):
        fail(f"{key}: CellData TupleDimensions {cell_attrs.get('TupleDimensions')}")
    if cell_attrs.get("AttributeMatrixType") != [3]:
        fail(f"{key}: CellData AttributeMatrixType {cell_attrs.get('AttributeMatrixType')} != [3] (Cell)")
    cell = reader.links(dc["CellData"])
    if "FeatureIds" not in cell:
        fail(f"{key}: CellData lacks FeatureIds")
    fid_addr = cell["FeatureIds"]
    msgs = reader.messages(fid_addr)
    ds = reader.dataset(fid_addr, msgs)
    if ds["shape"] != vol["shape"]:
        fail(f"{key}: FeatureIds dims {ds['shape']} != {vol['shape']}")
    if ds["datatype"] != I32LE_DATATYPE:
        fail(f"{key}: FeatureIds datatype {ds['datatype'].hex()} is not int32 LE signed")
    if ds["layout_class"] != 1:
        fail(f"{key}: FeatureIds layout class {ds['layout_class']} is not CONTIGUOUS")
    if ds["filters"]:
        fail(f"{key}: FeatureIds has a filter pipeline {ds['filters']}")
    if ds["address"] != vol["address"] or ds["storage_size"] != vol["storage_size"]:
        fail(f"{key}: FeatureIds extent {ds['address']}+{ds['storage_size']} != pinned "
             f"{vol['address']}+{vol['storage_size']}")
    nz, ny, nx, nc = vol["shape"]
    if ds["storage_size"] != nz * ny * nx * nc * 4:
        fail(f"{key}: storage size does not equal dims x 4")
    if ds["address"] + ds["storage_size"] > vol["size"]:
        fail(f"{key}: FeatureIds extent runs past end of file")
    fattrs = reader.attributes(fid_addr, msgs, wanted={"ObjectType", "TupleDimensions", "ComponentDimensions"})
    if fattrs.get("ObjectType") != "DataArray<int32_t>":
        fail(f"{key}: FeatureIds ObjectType {fattrs.get('ObjectType')!r}")
    if fattrs.get("TupleDimensions") != list(vol["geometry_dimensions"]) or fattrs.get("ComponentDimensions") != [1]:
        fail(f"{key}: FeatureIds tuple/component dims {fattrs}")
    feat_attrs = reader.attributes(dc["CellFeatureData"], wanted={"AttributeMatrixType", "TupleDimensions"})
    if feat_attrs.get("AttributeMatrixType") != [7]:
        fail(f"{key}: CellFeatureData AttributeMatrixType {feat_attrs.get('AttributeMatrixType')} != [7] (CellFeature)")
    if feat_attrs.get("TupleDimensions") != [vol["n_feature_tuples"]]:
        fail(f"{key}: CellFeatureData TupleDimensions {feat_attrs.get('TupleDimensions')} != [{vol['n_feature_tuples']}]")
    geom = reader.links(dc["_SIMPL_GEOMETRY"])
    dims = _small_dataset(reader, geom["DIMENSIONS"], I64LE_DATATYPE, "<3q")
    spacing = _small_dataset(reader, geom["SPACING"], F32LE_DATATYPE, "<3f")
    if tuple(dims) != vol["geometry_dimensions"]:
        fail(f"{key}: _SIMPL_GEOMETRY/DIMENSIONS {dims} != {vol['geometry_dimensions']}")
    want_sp = tuple(struct.unpack("<3f", struct.pack("<3f", *vol["geometry_spacing"])))
    if tuple(spacing) != want_sp:
        fail(f"{key}: _SIMPL_GEOMETRY/SPACING {spacing} != {want_sp}")
    return {
        "key": key, "featureids_object_header": fid_addr, "address": ds["address"],
        "storage_size": ds["storage_size"], "shape": list(ds["shape"]),
        "n_feature_tuples": vol["n_feature_tuples"], "dimensions_xyz": list(dims),
        "spacing_xyz": [round(v, 6) for v in spacing], "checked_blocks": reader.checked_blocks,
    }


def _small_dataset(reader: H5Reader, addr: int, datatype: bytes, fmt: str) -> tuple:
    ds = reader.dataset(addr)
    if ds["datatype"] != datatype or ds["layout_class"] != 1 or ds["filters"]:
        fail(f"geometry dataset at {addr} has unexpected type/layout")
    size = struct.calcsize(fmt)
    if ds["storage_size"] != size:
        fail(f"geometry dataset at {addr} has {ds['storage_size']} bytes, expected {size}")
    return struct.unpack(fmt, reader.read(ds["address"], size))


def load_pieces(meta_dir: Path, key: str, size: int) -> SparseFile:
    segments = {}
    kdir = meta_dir / key
    if not kdir.is_dir():
        fail(f"metadata pieces for {key} missing under {kdir}")
    for path in sorted(kdir.glob("*.bin")):
        start, end = (int(v) for v in path.stem.split("-"))
        blob = path.read_bytes()
        if len(blob) != end - start:
            fail(f"metadata piece {path} has {len(blob)} bytes, expected {end - start}")
        segments[start] = blob
    return SparseFile(size, segments)


# -------------------------------------------------------------- plane checks
def plane_stats(blob: bytes, n_feature_tuples: int) -> dict:
    """Decode a raw LE int32 plane and compute the stats/rules used by build."""
    if len(blob) % 4:
        fail("plane length is not a multiple of 4")
    vals = array("i")
    vals.frombytes(blob)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    if n == 0:
        fail("empty plane")
    lo, hi = min(vals), max(vals)
    if lo < 0:
        fail(f"negative FeatureId {lo}")
    if hi >= n_feature_tuples:
        fail(f"FeatureId {hi} >= CellFeatureData tuple count {n_feature_tuples}")
    zeros = vals.count(0)
    distinct = len(set(vals))
    runs = 1 + sum(1 for i in range(1, n) if vals[i] != vals[i - 1])
    return {
        "value_count": n, "min": lo, "max": hi, "zero_fraction": zeros / n,
        "distinct": distinct, "runs": runs,
        "above_u16_fraction": sum(1 for v in vals if v > 65535) / n,
    }


def keep_plane(stats: dict) -> bool:
    return stats["zero_fraction"] < ZERO_SKIP_FRACTION


# --------------------------------------------------------------- subcommands
def cmd_plan(_args) -> None:
    for p in all_planes():
        vol = VOLUMES[p["key"]]
        print(p["key"], vol["url"], vol["size"], p["z"], p["start"], p["end"] - 1, p["name"])


def cmd_check_meta(args) -> None:
    vol = VOLUMES[args.key]
    reader = H5Reader(load_pieces(Path(args.meta_dir), args.key, vol["size"]))
    info = walk(reader, args.key)
    print(json.dumps(info, sort_keys=True), file=sys.stderr)
    print(info["address"])


def cmd_check_plane(args) -> None:
    vol = VOLUMES[args.key]
    match = [p for p in planes(args.key) if p["z"] == args.z]
    if len(match) != 1:
        fail(f"z={args.z} is not a pinned plane of {args.key}")
    p = match[0]
    blob = Path(args.path).read_bytes()
    if len(blob) != p["end"] - p["start"]:
        fail(f"{args.path}: {len(blob)} bytes, expected {p['end'] - p['start']}")
    st = plane_stats(blob, vol["n_feature_tuples"])
    if st["distinct"] < 2:
        fail(f"{args.path}: constant plane")
    print(f"plane_ok key={args.key} z={args.z} zero_fraction={st['zero_fraction']:.4f} "
          f"distinct={st['distinct']} max={st['max']} keep={keep_plane(st)}")


def curl_range(url: str, lo: int, hi: int) -> bytes:
    res = subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "120",
                          "--retry", "5", "-r", f"{lo}-{hi - 1}", url], capture_output=True)
    if res.returncode != 0:
        fail(f"curl range {lo}-{hi - 1} failed: {res.stderr.decode(errors='replace')}")
    if len(res.stdout) != hi - lo:
        fail(f"curl range {lo}-{hi - 1} returned {len(res.stdout)} bytes")
    return res.stdout


def cmd_discover(args) -> None:
    """Authoring-time: print meta_ranges.tsv rows (key start end sha256)."""
    out_dir = Path(args.save_dir) if args.save_dir else None
    print("# key\tstart\tend\tsha256  (half-open [start, end) metadata byte ranges touched by the strict walk)")
    for key, vol in VOLUMES.items():
        src = SparseFile(vol["size"], fetch=lambda lo, hi, u=vol["url"]: curl_range(u, lo, hi), fetch_block=16384)
        info = walk(H5Reader(src), key)
        print("# " + json.dumps(info, sort_keys=True))
        for start, end in merge_ranges(src.reads):
            blob = src.read(start, end - start)
            print(f"{key}\t{start}\t{end}\t{hashlib.sha256(blob).hexdigest()}")
            if out_dir:
                (out_dir / key).mkdir(parents=True, exist_ok=True)
                (out_dir / key / f"{start}-{end}.bin").write_bytes(blob)


def cmd_selftest(_args) -> None:
    here = Path(__file__).resolve().parent
    res = subprocess.run([sys.executable, "-I", str(here / "selftest_h5range.py")], capture_output=True, text=True)
    if res.returncode != 0 or "selftest_h5range=ok" not in res.stdout:
        print(res.stdout[-2000:], res.stderr[-2000:])
        fail("h5range self-test failed")
    # Plane rules on synthetic little-endian int32 planes.
    vals = [0] * 40 + [70000] * 30 + [5] * 20 + [324614] * 10
    blob = struct.pack(f"<{len(vals)}i", *vals)
    st = plane_stats(blob, 324615)
    assert st == {"value_count": 100, "min": 0, "max": 324614, "zero_fraction": 0.4, "distinct": 4,
                  "runs": 4, "above_u16_fraction": 0.4}, st
    assert keep_plane(st)
    assert not keep_plane(plane_stats(struct.pack("<10i", *([0] * 8 + [3, 4])), 10))  # exactly 80% zeros
    assert keep_plane(plane_stats(struct.pack("<10i", *([0] * 7 + [3, 4, 4])), 10))
    for bad, needle in ((struct.pack("<3i", 1, -1, 2), "negative"), (struct.pack("<2i", 1, 10), ">= CellFeatureData")):
        try:
            plane_stats(bad, 10)
        except SystemExit as exc:
            assert needle in str(exc), exc
        else:
            raise AssertionError(f"plane_stats accepted {needle}")
    # Plane geometry: planes are consecutive z slabs of the contiguous extent.
    for key, vol in VOLUMES.items():
        ps = planes(key)
        nz, ny, nx, _ = vol["shape"]
        assert ps[0]["start"] == vol["address"] and ps[0]["z"] == 0
        assert all(p["end"] - p["start"] == ny * nx * 4 for p in ps)
        assert ps[-1]["end"] <= vol["address"] + vol["storage_size"]
        assert [p["z"] for p in ps] == list(range(0, nz, Z_STEP))
    assert len(planes("in625")) == 51 and len(planes("in718")) == 53
    assert I32LE_DATATYPE[0] & 0x0F == 0 and I32LE_DATATYPE[1] == 0x08 and struct.unpack_from("<I", I32LE_DATATYPE, 4)[0] == 4
    print("selftest=ok (h5range synthetic walk, plane rules, plane geometry)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    d = sub.add_parser("discover")
    d.add_argument("--save-dir")
    sub.add_parser("plan")
    m = sub.add_parser("check-meta")
    m.add_argument("--key", required=True, choices=sorted(VOLUMES))
    m.add_argument("--meta-dir", required=True)
    c = sub.add_parser("check-plane")
    c.add_argument("--key", required=True, choices=sorted(VOLUMES))
    c.add_argument("--z", required=True, type=int)
    c.add_argument("--path", required=True)
    args = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "discover": cmd_discover, "plan": cmd_plan,
         "check-meta": cmd_check_meta, "check-plane": cmd_check_plane}[args.cmd](args)
    except H5Error as exc:
        fail(f"HDF5: {exc}")


if __name__ == "__main__":
    main()
