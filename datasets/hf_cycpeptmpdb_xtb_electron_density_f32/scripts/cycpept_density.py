#!/usr/bin/env python3
"""Pure-stdlib reader for the CycPeptMPDB GFN2-xTB electron-density NPZ files.

Subcommands:
  check-selection  confirm scripts/selection.tsv equals the deterministic rule
                   (homogeneity filter, then every 64th metadata row, 80 rows)
  check-npz        semantic validation of one downloaded NPZ (used by download.sh)
  build            emit one raw little-endian float32 volume per selected NPZ
  verify           independently re-derive and check every emitted volume
"""
from __future__ import annotations

import argparse
import array
import ast
import csv
import hashlib
import json
import math
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "hf_cycpeptmpdb_xtb_electron_density_f32"
SERIES_ID = "cycpept_xtb_gas_valence_density_f32"
STEP = 64
COUNT = 80
GRID_SPACING = 0.3
MAX_ZERO_FRACTION = 0.20  # observed ~2-5 % box-edge underflow; much larger => degenerate
MIN_DISTINCT_FRACTION = 0.25  # real volumes: ~95 % of cells carry a distinct float32
INTEGRAL_REL_TOL = 1e-9  # metadata electron_integral is a float64 sum of the same float32 cells
ITEM_SIZE = {"<f4": 4, "<f8": 8, "<i4": 4}
EXPECTED_MEMBERS = {
    "density.npy",
    "origin.npy",
    "grid_shape.npy",
    "grid_vectors.npy",
    "atomic_numbers.npy",
    "atomic_positions.npy",
}
HOMOGENEITY = {
    "conformation_origin_environment": "water",
    "density_calculation_environment": "gas",
    "method": "GFN2-xTB",
    "xtb_version": "6.7.1",
    "accuracy": "0.1",
    "charge": "0",
    "unpaired_electrons": "0",
    "density_dtype": "float32",
    "grid_spacing_Bohr": "0.3",
    "padding_Bohr": "6.0",
}

if sys.byteorder != "little":
    raise SystemExit("this script assumes a little-endian host for array('f')")


def parse_npy_header(blob: bytes) -> tuple[dict, int]:
    """Return (header dict, payload offset) for an NPY v1/v2/v3 blob."""
    if blob[:6] != b"\x93NUMPY":
        raise ValueError("missing NPY magic")
    major = blob[6]
    if major == 1:
        hlen = struct.unpack_from("<H", blob, 8)[0]
        start = 10
    elif major in (2, 3):
        hlen = struct.unpack_from("<I", blob, 8)[0]
        start = 12
    else:
        raise ValueError(f"unsupported NPY version {major}")
    text = blob[start : start + hlen].decode("latin1")
    header = ast.literal_eval(text)
    if not isinstance(header, dict) or set(header) != {"descr", "fortran_order", "shape"}:
        raise ValueError(f"bad NPY header {text!r}")
    offset = start + hlen
    if offset % 16:
        raise ValueError("NPY header not 16-byte aligned")
    return header, offset


def npy_array(zf: zipfile.ZipFile, name: str, descr: str, shape_len: int) -> tuple[tuple, bytes]:
    blob = zf.read(name)
    header, offset = parse_npy_header(blob)
    if header["descr"] != descr or header["fortran_order"] is not False:
        raise ValueError(f"{name}: unexpected header {header}")
    shape = tuple(header["shape"])
    if len(shape) != shape_len:
        raise ValueError(f"{name}: rank {len(shape)} != {shape_len}")
    payload = blob[offset:]
    count = math.prod(shape)
    if len(payload) != count * ITEM_SIZE[descr]:
        raise ValueError(f"{name}: payload length {len(payload)} disagrees with shape {shape}")
    return shape, payload


def det3(v: tuple) -> float:
    return (
        v[0] * (v[4] * v[8] - v[5] * v[7])
        - v[1] * (v[3] * v[8] - v[5] * v[6])
        + v[2] * (v[3] * v[7] - v[4] * v[6])
    )


def decode_npz(path: Path) -> dict:
    """Decode one NPZ, validate structure, return density payload and context."""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if names != EXPECTED_MEMBERS:
            raise ValueError(f"{path.name}: members {sorted(names)}")
        if zf.testzip() is not None:
            raise ValueError(f"{path.name}: CRC failure")
        shape, density = npy_array(zf, "density.npy", "<f4", 3)
        _, gs = npy_array(zf, "grid_shape.npy", "<i4", 1)
        _, gv = npy_array(zf, "grid_vectors.npy", "<f8", 2)
        _, org = npy_array(zf, "origin.npy", "<f8", 1)
        an_shape, an = npy_array(zf, "atomic_numbers.npy", "<i4", 1)
        ap_shape, _ = npy_array(zf, "atomic_positions.npy", "<f8", 2)
    grid_shape = struct.unpack("<3i", gs)
    if tuple(grid_shape) != shape:
        raise ValueError(f"{path.name}: grid_shape {grid_shape} != density shape {shape}")
    vectors = struct.unpack("<9d", gv)
    for i in range(3):
        for j in range(3):
            want = GRID_SPACING if i == j else 0.0
            if abs(vectors[3 * i + j] - want) > 1e-12:
                raise ValueError(f"{path.name}: grid_vectors {vectors} not diag({GRID_SPACING})")
    if ap_shape != (an_shape[0], 3):
        raise ValueError(f"{path.name}: atom arrays disagree {an_shape} {ap_shape}")
    return {
        "shape": shape,
        "density": density,
        "voxel_volume": abs(det3(vectors)),
        "origin": struct.unpack("<3d", org),
        "atom_count": an_shape[0],
        "valence_hint": sum(struct.unpack(f"<{an_shape[0]}i", an)),
    }


def volume_stats(payload: bytes, voxel_volume: float) -> dict:
    values = array.array("f")
    values.frombytes(payload)
    total = math.fsum(values)  # NaN/inf anywhere makes this non-finite
    if not math.isfinite(total):
        raise ValueError("non-finite density values")
    minimum = min(values)
    maximum = max(values)
    zeros = values.count(0.0)
    distinct = len(set(values))
    return {
        "value_count": len(values),
        "min": minimum,
        "max": maximum,
        "zero_count": zeros,
        "zero_fraction": zeros / len(values),
        "distinct_values": distinct,
        "electron_integral": total * voxel_volume,
    }


def check_stats(name: str, stats: dict, expected_integral: float | None) -> None:
    if stats["min"] < 0.0:
        raise ValueError(f"{name}: negative density {stats['min']}")
    if not (0.1 < stats["max"] < 100.0):
        raise ValueError(f"{name}: implausible peak density {stats['max']}")
    if stats["zero_fraction"] > MAX_ZERO_FRACTION:
        raise ValueError(f"{name}: zero fraction {stats['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}")
    if stats["distinct_values"] < MIN_DISTINCT_FRACTION * stats["value_count"]:
        raise ValueError(f"{name}: only {stats['distinct_values']} distinct values")
    if expected_integral is not None:
        rel = abs(stats["electron_integral"] - expected_integral) / expected_integral
        if rel > INTEGRAL_REL_TOL:
            raise ValueError(
                f"{name}: electron integral {stats['electron_integral']!r} != metadata {expected_integral!r} (rel {rel:.3e})"
            )


def read_metadata(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_selection(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def expected_selection(metadata: list[dict]) -> list[tuple[int, dict]]:
    kept = [(i, r) for i, r in enumerate(metadata) if all(r.get(k) == v for k, v in HOMOGENEITY.items())]
    chosen = kept[::STEP][:COUNT]
    if len(chosen) != COUNT:
        raise ValueError(f"only {len(chosen)} rows selectable from {len(kept)} homogeneous rows")
    return chosen


def cmd_check_selection(args: argparse.Namespace) -> None:
    metadata = read_metadata(args.metadata)
    if len(metadata) != 5137:
        raise SystemExit(f"metadata rows {len(metadata)} != 5137")
    chosen = expected_selection(metadata)
    pinned = read_selection(args.selection)
    if len(pinned) != COUNT:
        raise SystemExit(f"selection.tsv has {len(pinned)} rows")
    for (index, row), pin in zip(chosen, pinned):
        if (
            int(pin["metadata_row"]) != index
            or pin["sample_id"] != row["sample_id"]
            or pin["npz_file"] != row["npz_file"]
            or pin["sha256"] != row["npz_sha256"]
        ):
            raise SystemExit(f"selection mismatch at metadata row {index}: {pin} vs {row['sample_id']}")
    print(f"selection_check=ok rows={COUNT} step={STEP} homogeneous_rows={sum(1 for r in metadata if all(r.get(k) == v for k, v in HOMOGENEITY.items()))}")


def cmd_check_npz(args: argparse.Namespace) -> None:
    info = decode_npz(args.npz)
    print(f"npz_check=ok file={args.npz.name} shape={info['shape']} atoms={info['atom_count']}")


def selected_rows(args: argparse.Namespace) -> list[tuple[dict, dict]]:
    metadata = {r["sample_id"]: r for r in read_metadata(args.metadata)}
    out = []
    for pin in read_selection(args.selection):
        out.append((pin, metadata[pin["sample_id"]]))
    return out


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def cmd_build(args: argparse.Namespace) -> None:
    data_root = args.data_root.resolve()
    out_dir = args.samples_dir / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    args.index.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    for pin, meta in selected_rows(args):
        npz = args.downloads / pin["npz_file"]
        if sha256_file(npz) != pin["sha256"]:
            raise SystemExit(f"{npz}: sha256 mismatch")
        info = decode_npz(npz)
        stats = volume_stats(info["density"], info["voxel_volume"])
        check_stats(pin["sample_id"], stats, float(meta["electron_integral"]))
        target = out_dir / f"{pin['sample_id']}.bin"
        tmp = target.with_suffix(".part")
        tmp.write_bytes(info["density"])
        tmp.replace(target)
        rows_out.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(target.resolve().relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(info["density"]),
                "value_count": stats["value_count"],
                "shape": list(info["shape"]),
                "axes": ["x", "y", "z"],
                "source_npz": pin["npz_file"],
                "source_npz_sha256": pin["sha256"],
                "sample_sha256": hashlib.sha256(info["density"]).hexdigest(),
                "metadata_row": int(pin["metadata_row"]),
                "atom_count": info["atom_count"],
                "origin_bohr": list(info["origin"]),
                "min": stats["min"],
                "max": stats["max"],
                "zero_count": stats["zero_count"],
                "distinct_values": stats["distinct_values"],
                "electron_integral": stats["electron_integral"],
                "metadata_electron_integral": float(meta["electron_integral"]),
            }
        )
        print(
            f"sample {pin['sample_id']} shape={info['shape']} values={stats['value_count']} "
            f"zero_frac={stats['zero_fraction']:.4f} min={stats['min']:.3g} max={stats['max']:.6g} "
            f"integral={stats['electron_integral']:.6f}",
            flush=True,
        )
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows_out:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows_out)
    values = sorted(r["value_count"] for r in rows_out)
    zeros = sum(r["zero_count"] for r in rows_out)
    print(
        f"build_summary samples={len(rows_out)} bytes={total} values={sum(values)} "
        f"median_values={values[len(values) // 2]} zero_fraction={zeros / sum(values):.5f} "
        f"min={min(r['min'] for r in rows_out)!r} max={max(r['max'] for r in rows_out)!r}"
    )


def manifest_series(manifest: Path) -> dict:
    import tomllib

    with manifest.open("rb") as handle:
        data = tomllib.load(handle)
    return {s["id"]: s for s in data["series"]}


def cmd_verify(args: argparse.Namespace) -> None:
    data_root = args.data_root.resolve()
    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    pins = selected_rows(args)
    if len(index_rows) != len(pins) or len(pins) != COUNT:
        raise SystemExit(f"index rows {len(index_rows)} != selection {len(pins)}")
    files_on_disk = sorted((args.samples_dir / SERIES_ID).glob("*.bin"))
    if len(files_on_disk) != COUNT:
        raise SystemExit(f"{len(files_on_disk)} sample files on disk, expected {COUNT}")
    hashes = set()
    total_bytes = 0
    total_zero = 0
    total_values = 0
    for row, (pin, meta) in zip(index_rows, pins):
        for key, want in (
            ("dataset_id", DATASET_ID),
            ("series_id", SERIES_ID),
            ("numeric_kind", "float"),
            ("bit_width", 32),
            ("endianness", "little"),
            ("element_size_bytes", 4),
        ):
            if row.get(key) != want:
                raise SystemExit(f"{pin['sample_id']}: index {key}={row.get(key)!r}")
        sample = data_root / row["sample_path"]
        if sample.name != f"{pin['sample_id']}.bin":
            raise SystemExit(f"index order/name mismatch {sample.name} vs {pin['sample_id']}")
        payload = sample.read_bytes()
        # Independent re-decode of the source member, compared bit for bit.
        with zipfile.ZipFile(args.downloads / pin["npz_file"]) as zf:
            blob = zf.read("density.npy")
        header, offset = parse_npy_header(blob)
        if header["descr"] != "<f4" or header["fortran_order"] is not False or len(header["shape"]) != 3:
            raise SystemExit(f"{pin['sample_id']}: source header {header}")
        if blob[offset:] != payload:
            raise SystemExit(f"{pin['sample_id']}: sample bytes differ from source density.npy payload")
        value_count = math.prod(header["shape"])
        if len(payload) != 4 * value_count or row["value_count"] != value_count or row["sample_size_bytes"] != len(payload):
            raise SystemExit(f"{pin['sample_id']}: size/value_count mismatch")
        if list(header["shape"]) != row["shape"]:
            raise SystemExit(f"{pin['sample_id']}: shape mismatch")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            raise SystemExit(f"{pin['sample_id']}: sample hash mismatch or duplicate volume")
        hashes.add(digest)
        stats = volume_stats(payload, GRID_SPACING**3)
        check_stats(pin["sample_id"], stats, float(meta["electron_integral"]))
        for key in ("min", "max", "zero_count", "distinct_values"):
            if stats[key] != row[key]:
                raise SystemExit(f"{pin['sample_id']}: {key} recomputed {stats[key]!r} != index {row[key]!r}")
        total_bytes += len(payload)
        total_zero += stats["zero_count"]
        total_values += value_count
    series = manifest_series(args.manifest)[SERIES_ID]
    if series["sample_count"] != len(index_rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
            f"!= realized {len(index_rows)}/{total_bytes}"
        )
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    print(
        f"verify_ok samples={len(index_rows)} bytes={total_bytes} values={total_values} "
        f"zero_fraction={total_zero / total_values:.5f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-selection")
    p.add_argument("--metadata", type=Path, required=True)
    p.add_argument("--selection", type=Path, required=True)
    p = sub.add_parser("check-npz")
    p.add_argument("npz", type=Path)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--metadata", type=Path, required=True)
        p.add_argument("--selection", type=Path, required=True)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--samples-dir", type=Path, required=True)
        p.add_argument("--index", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        {
            "check-selection": cmd_check_selection,
            "check-npz": cmd_check_npz,
            "build": cmd_build,
            "verify": cmd_verify,
        }[args.cmd](args)
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}") from exc


if __name__ == "__main__":
    main()
