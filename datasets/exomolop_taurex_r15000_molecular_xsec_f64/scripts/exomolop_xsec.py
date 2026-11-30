#!/usr/bin/env python3
"""Validate and build ExoMolOP TauREx R15000 cross-section samples (stdlib only).

Commands:
  validate-source  structural + checksum validation of one downloaded .h5
                   (used by download.sh before a .part file is accepted)
  build            emit one little-endian float64 sample per (P, T) spectrum
                   plus auxiliary grid samples, the index and ingest stats
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import mmap
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5walk  # noqa: E402

DATASET_ID = "exomolop_taurex_r15000_molecular_xsec_f64"
PRIMARY_SERIES = "exomolop_xsec_cm2_per_molecule_f64"
AUX_WAVENUMBER = "exomolop_wavenumber_grid_cm1_f64"
AUX_PRESSURE = "exomolop_pressure_grid_bar_f64"
AUX_TEMPERATURE = "exomolop_temperature_grid_k_f64"
N_P, N_T, N_BIN = 22, 27, 76744
SPECTRUM_BYTES = N_BIN * 8
XSEC_BYTES = N_P * N_T * SPECTRUM_BYTES
# Fill rule shared with verify_xsec.py: a spectrum whose share of exact
# zeros exceeds this fraction is dropped (not emitted); non-finite or
# negative values anywhere are fatal.
MAX_ZERO_FRACTION = 0.5
MIN_DISTINCT_VALUES = 1000
P_GRID = [
    1e-05, 2.15443469e-05, 4.64158883e-05, 0.0001, 0.000215443469, 0.000464158883,
    0.001, 0.00215443469, 0.00464158883, 0.01, 0.0215443469, 0.0464158883, 0.1,
    0.215443469, 0.464158883, 1.0, 2.15443469, 4.64158883, 10.0, 21.5443469,
    46.4158883, 100.0,
]
T_GRID = [100.0 * k for k in range(1, 21)] + [2200.0, 2400.0, 2600.0, 2800.0, 3000.0, 3200.0, 3400.0]
UNITS = {"xsecarr": "cm^2/molecule", "p": "bar", "t": "kelvin", "bin_edges": "wavenumbers"}
# Pinned after the first driver download; empty means "not yet pinned".
EXPECTED_KEPT_SPECTRA = {"H2O": 594, "CH4": 594}
EXPECTED_AGGREGATE_SHA256 = ""


def load_sources(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "sources.tsv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE))
    for r in rows:
        if r["sha256"] == "-":  # "-" = not yet pinned (bash read collapses empty TSV fields)
            r["sha256"] = ""
    if [r["molecule"] for r in rows] != ["H2O", "CH4"]:
        raise ValueError("sources.tsv must list exactly H2O then CH4")
    return rows


def local_name(row: dict) -> str:
    return row["url"].rsplit("/", 1)[1]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(16 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def doubles(payload) -> array.array:
    values = array.array("d")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def spectrum_stats(values: array.array) -> dict:
    """Fill statistics of one spectrum; raises on non-finite or negative values."""
    if len(values) != N_BIN:
        raise ValueError(f"spectrum length {len(values)} != {N_BIN}")
    if any(v != v for v in values):
        raise ValueError("NaN in spectrum")
    lo, hi = min(values), max(values)
    if math.isinf(lo) or math.isinf(hi):
        raise ValueError("infinite value in spectrum")
    if lo < 0.0:
        raise ValueError(f"negative cross section {lo!r}")
    zeros = values.count(0.0)
    positive = [v for v in values if v > 0.0]
    distinct = len(set(values))
    return {
        "zero_count": zeros,
        "zero_fraction": zeros / N_BIN,
        "min_positive": min(positive) if positive else 0.0,
        "max": hi,
        "distinct_values": distinct,
        "below_1e-50": sum(1 for v in positive if v < 1e-50),
    }


def drop_reason(stats: dict) -> str:
    if stats["zero_fraction"] > MAX_ZERO_FRACTION:
        return "zero_fraction_gt_0.5"
    if stats["distinct_values"] < MIN_DISTINCT_VALUES:
        return "fewer_than_1000_distinct_values"
    return ""


def check_f64_contiguous(ds: dict, name: str, shape: tuple, address: int | None, file_size: int) -> None:
    if tuple(ds["shape"]) != shape:
        raise ValueError(f"{name}: shape {ds['shape']} != {shape}")
    if not h5walk.is_ieee_f64_le(ds["datatype"]):
        raise ValueError(f"{name}: datatype is not H5T_IEEE_F64LE: {ds['datatype']}")
    layout = ds["layout"]
    if layout.get("class") != 1:
        raise ValueError(f"{name}: layout class {layout.get('class')} is not contiguous")
    if ds["filtered"]:
        raise ValueError(f"{name}: filter pipeline present")
    if layout["size"] != math.prod(shape) * 8:
        raise ValueError(f"{name}: storage size {layout['size']} != {math.prod(shape) * 8}")
    if address is not None and layout["address"] != address:
        raise ValueError(f"{name}: storage address {layout['address']} != pinned {address}")
    if layout["address"] + layout["size"] > file_size:
        raise ValueError(f"{name}: storage exceeds file")
    unit = ds["attributes"].get("units")
    if name in UNITS and unit != [UNITS[name]]:
        raise ValueError(f"{name}: units attribute {unit!r} != {UNITS[name]!r}")


def inspect_source(raw, row: dict) -> dict:
    """Walk the HDF5 structure and return validated metadata."""
    size = int(row["size_bytes"])
    if len(raw) != size:
        raise ValueError(f"{row['molecule']}: file size {len(raw)} != pinned {size}")
    h = h5walk.H5(raw)
    links = h.group_links(h.root_header)
    if sorted(links) != sorted(row["root_links"].split(",")):
        raise ValueError(f"{row['molecule']}: root links {sorted(links)} != pinned {row['root_links']}")
    mol = h.read_dataset(h.dataset(links["mol_name"]))
    iso = h.read_dataset(h.dataset(links["key_iso_ll"]))
    if mol != [row["molecule"]] or iso != [row["line_list_key"]]:
        raise ValueError(f"identity mismatch: mol_name={mol} key_iso_ll={iso}")
    doi = h.read_dataset(h.dataset(links["DOI"]))
    xs = h.dataset(links["xsecarr"])
    check_f64_contiguous(xs, "xsecarr", (N_P, N_T, N_BIN), int(row["xsecarr_offset"]), size)
    grid_ds = h.dataset(links["bin_edges"])
    check_f64_contiguous(grid_ds, "bin_edges", (N_BIN,), int(row["grid_offset"]), size)
    p_ds = h.dataset(links["p"])
    t_ds = h.dataset(links["t"])
    check_f64_contiguous(p_ds, "p", (N_P,), None, size)
    check_f64_contiguous(t_ds, "t", (N_T,), None, size)
    p = h.read_dataset(p_ds)
    t = h.read_dataset(t_ds)
    if p != P_GRID or t != T_GRID:
        raise ValueError(f"P/T grid mismatch: p={p} t={t}")
    grid = h.read_dataset(grid_ds)
    if not all(b > a for a, b in zip(grid, grid[1:])):
        raise ValueError("wavenumber grid is not strictly increasing")
    if not (199.0 < grid[0] < 201.0 and abs(grid[-1] - 1e4 / 0.3) < 1e-6):
        raise ValueError(f"wavenumber grid span {grid[0]}..{grid[-1]} is not 0.3-50 um")
    return {
        "xsec_offset": xs["layout"]["address"],
        "grid_offset": grid_ds["layout"]["address"],
        "p_offset": p_ds["layout"]["address"],
        "t_offset": t_ds["layout"]["address"],
        "doi": doi,
        "grid_first": grid[0],
        "grid_last": grid[-1],
    }


def validate_source(args: argparse.Namespace) -> None:
    recipe_dir = Path(__file__).resolve().parents[1]
    row = next(r for r in load_sources(recipe_dir) if r["molecule"] == args.molecule)
    path = args.file
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        meta = inspect_source(raw, row)
        for p_i, t_i in ((0, 0), (N_P - 1, N_T - 1), (N_P // 2, N_T // 2)):
            start = meta["xsec_offset"] + (p_i * N_T + t_i) * SPECTRUM_BYTES
            stats = spectrum_stats(doubles(raw[start : start + SPECTRUM_BYTES]))
            if stats["max"] <= 0.0:
                raise ValueError(f"spot-check spectrum p{p_i} t{t_i} is all zero")
    digest = file_sha256(path)
    if row["sha256"] and digest != row["sha256"]:
        raise ValueError(f"{row['molecule']}: SHA-256 {digest} != pinned {row['sha256']}")
    print(json.dumps({"molecule": row["molecule"], "sha256": digest, "pinned": bool(row["sha256"]), **meta}))


def write_sample(tmp_dir: Path, final_dir: Path, name: str, payload: bytes, data_root: Path) -> tuple[str, str]:
    (tmp_dir / name).write_bytes(payload)
    return (final_dir / name).relative_to(data_root).as_posix(), hashlib.sha256(payload).hexdigest()


def base_row(series: str, role: str, rel: str, nvalues: int, digest: str, kind: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": series,
        "role": role,
        "sample_path": rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": nvalues * 8,
        "value_count": nvalues,
        "natural_record_kind": kind,
        "sample_sha256": digest,
    }


def build(args: argparse.Namespace) -> None:
    recipe_dir = Path(__file__).resolve().parents[1]
    data_root = args.data_root.resolve()
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    series_dirs = {s: samples_root / s for s in (PRIMARY_SERIES, AUX_WAVENUMBER, AUX_PRESSURE, AUX_TEMPERATURE)}
    tmp_root = samples_root / ".build.tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    for s in series_dirs:
        (tmp_root / s).mkdir(parents=True)

    rows: list[dict] = []
    aggregate = hashlib.sha256()
    per_source: list[dict] = []
    dropped: list[dict] = []
    grids: dict[str, bytes] = {}
    for src in load_sources(recipe_dir):
        mol = src["molecule"]
        key = src["line_list_key"]
        path = downloads / local_name(src)
        if not path.is_file():
            raise ValueError(f"missing download {path}; run download.sh first")
        digest = file_sha256(path)
        if src["sha256"] and digest != src["sha256"]:
            raise ValueError(f"{mol}: SHA-256 {digest} != pinned {src['sha256']}")
        if not src["sha256"]:
            print(f"WARNING: {mol} SHA-256 not pinned yet; observed {digest}", flush=True)
        kept = 0
        zero_total = 0
        value_min = math.inf
        value_max = 0.0
        with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            meta = inspect_source(raw, src)
            grid_bytes = bytes(raw[meta["grid_offset"] : meta["grid_offset"] + SPECTRUM_BYTES])
            grids[mol] = grid_bytes
            for series, payload, kind, nvalues in (
                (AUX_WAVENUMBER, grid_bytes, "exomolop_file_wavenumber_grid", N_BIN),
                (AUX_PRESSURE, bytes(raw[meta["p_offset"] : meta["p_offset"] + N_P * 8]), "exomolop_file_pressure_grid", N_P),
                (AUX_TEMPERATURE, bytes(raw[meta["t_offset"] : meta["t_offset"] + N_T * 8]), "exomolop_file_temperature_grid", N_T),
            ):
                rel, sha = write_sample(tmp_root / series, series_dirs[series], f"{key}.bin", payload, data_root)
                row = base_row(series, "auxiliary", rel, nvalues, sha, kind)
                row.update(molecule=mol, line_list_key=key)
                rows.append(row)
            for p_i in range(N_P):
                for t_i in range(N_T):
                    start = meta["xsec_offset"] + (p_i * N_T + t_i) * SPECTRUM_BYTES
                    payload = bytes(raw[start : start + SPECTRUM_BYTES])
                    stats = spectrum_stats(doubles(payload))
                    reason = drop_reason(stats)
                    record = {"molecule": mol, "p_index": p_i, "t_index": t_i,
                              "pressure_bar": P_GRID[p_i], "temperature_k": T_GRID[t_i]}
                    if reason:
                        dropped.append({**record, "reason": reason, **stats})
                        continue
                    name = f"{key}__p{p_i:02d}_t{t_i:02d}.bin"
                    rel, sha = write_sample(tmp_root / PRIMARY_SERIES, series_dirs[PRIMARY_SERIES], name, payload, data_root)
                    aggregate.update(payload)
                    row = base_row(PRIMARY_SERIES, "primary", rel, N_BIN, sha, "exomolop_pt_gridpoint_cross_section_spectrum")
                    row.update(record, line_list_key=key, source_offset=start,
                               zero_count=stats["zero_count"], min_positive=stats["min_positive"],
                               max=stats["max"], distinct_values=stats["distinct_values"])
                    rows.append(row)
                    kept += 1
                    zero_total += stats["zero_count"]
                    value_max = max(value_max, stats["max"])
                    if stats["min_positive"] > 0:
                        value_min = min(value_min, stats["min_positive"])
                print(f"{mol}: pressure level {p_i + 1}/{N_P} done, kept so far {kept}", flush=True)
        expected = EXPECTED_KEPT_SPECTRA.get(mol)
        if expected is not None and kept != expected:
            raise ValueError(f"{mol}: kept {kept} spectra, pinned {expected}")
        per_source.append({"molecule": mol, "line_list_key": key, "file": local_name(src), "sha256": digest,
                           "doi": meta["doi"], "kept_spectra": kept, "zero_values": zero_total,
                           "min_positive": value_min, "max": value_max,
                           "xsecarr_offset": meta["xsec_offset"], "grid_first": meta["grid_first"],
                           "grid_last": meta["grid_last"]})
    if grids["H2O"] != grids["CH4"]:
        raise ValueError("wavenumber grids differ between the two files")

    for s, final in series_dirs.items():
        if final.exists():
            shutil.rmtree(final)
        (tmp_root / s).replace(final)
    shutil.rmtree(tmp_root)

    aggregate_sha = aggregate.hexdigest()
    if EXPECTED_AGGREGATE_SHA256 and aggregate_sha != EXPECTED_AGGREGATE_SHA256:
        raise ValueError(f"aggregate primary SHA-256 {aggregate_sha} != pinned {EXPECTED_AGGREGATE_SHA256}")
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    tmp.replace(index_path)

    primary = [r for r in rows if r["role"] == "primary"]
    summary = {
        "dataset_id": DATASET_ID,
        "rule": {"max_zero_fraction": MAX_ZERO_FRACTION, "min_distinct_values": MIN_DISTINCT_VALUES},
        "sources": per_source,
        "primary_samples": len(primary),
        "primary_values": len(primary) * N_BIN,
        "primary_bytes": len(primary) * SPECTRUM_BYTES,
        "dropped_spectra": dropped,
        "series_totals": {
            s: {"samples": sum(1 for r in rows if r["series_id"] == s),
                "bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == s)}
            for s in series_dirs
        },
        "aggregate_primary_sha256": aggregate_sha,
    }
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped_spectra"}, indent=2, sort_keys=True))
    print(f"dropped_spectra={len(dropped)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    v = sub.add_parser("validate-source")
    v.add_argument("--file", type=Path, required=True)
    v.add_argument("--molecule", required=True, choices=["H2O", "CH4"])
    b = sub.add_parser("build")
    b.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "validate-source":
        validate_source(args)
    else:
        build(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{DATASET_ID}: {exc}") from exc
