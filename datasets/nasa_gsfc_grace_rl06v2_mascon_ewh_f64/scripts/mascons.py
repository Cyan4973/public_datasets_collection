#!/usr/bin/env python3
"""Build / verify the NASA GSFC RL06 v2.0 mascon EWH recipe.

build:  decode `/solution/cmwe` (HDF5 dims [n_mascons, n_months], row-major
        little-endian float64, contiguous, unfiltered), transpose in memory with
        array('d') extended slicing, and write one contiguous little-endian
        float64 sample per monthly solution (all mascons in source order).
verify: re-derive every month independently through a strided memoryview of
        the mmap'd source, byte-compare, and check finiteness, non-constancy,
        index fields, time tags, and the manifest totals.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gsfc_h5  # noqa: E402

DATASET_ID = "nasa_gsfc_grace_rl06v2_mascon_ewh_f64"
SERIES_ID = "gsfc_rl06v2_mascon_cmwe_f64"
RESOURCE_ID = "gsfc_rl06v2_obp_ice6gd_h5"
CMWE_PATH = "/solution/cmwe"
N_MASCONS = 41168
N_MONTHS = 258


def log(message: str) -> None:
    print(message, flush=True)


def load_manifest(recipe_dir: Path) -> dict:
    return tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))


def resource(manifest: dict) -> dict:
    found = [r for r in manifest.get("resources", []) if r.get("id") == RESOURCE_ID]
    if len(found) != 1:
        raise SystemExit(f"manifest must declare exactly one resource {RESOURCE_ID}")
    return found[0]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def check_source(path: Path, res: dict) -> str:
    if not path.is_file():
        raise SystemExit(f"missing source file {path}; run download.sh first")
    size = path.stat().st_size
    if size != int(res["size_bytes"]):
        raise SystemExit(f"source size {size} != pinned {res['size_bytes']}")
    actual = sha256_file(path)
    pinned = str(res.get("sha256") or "")
    if pinned and actual != pinned:
        raise SystemExit(f"source sha256 {actual} != pinned {pinned}")
    if not pinned:
        log(f"WARNING: manifest sha256 not pinned yet; observed sha256={actual}")
    return actual


# ------------------------------------------------------------ shared reads
def read_f64(h5: gsfc_h5.H5File, path: str, shape: tuple[int, ...]) -> tuple[float, ...]:
    info = h5.dataset(path)
    if tuple(info["shape"]) != tuple(shape):
        raise SystemExit(f"{path}: shape {info['shape']} != expected {shape}")
    if info["dtype"] != gsfc_h5.IEEE_F64_LE:
        raise SystemExit(f"{path}: datatype {info['dtype']} is not IEEE float64 little-endian")
    raw = h5.read_raw(info)
    return struct.unpack(f"<{len(raw) // 8}d", raw)


def read_time(h5: gsfc_h5.H5File, n_months: int) -> list[dict]:
    ydy = read_f64(h5, "/time/yyyy_doy_yrplot_middle", (3, n_months))
    middle = read_f64(h5, "/time/ref_days_middle", (1, n_months))
    years, doys, decimal = ydy[:n_months], ydy[n_months:2 * n_months], ydy[2 * n_months:]
    out = []
    for j in range(n_months):
        year = years[j]
        if year != int(year) or not 2002 <= year <= 2100:
            raise SystemExit(f"time tag {j}: implausible year {year}")
        if not 1 <= doys[j] <= 366.5:
            raise SystemExit(f"time tag {j}: implausible day of year {doys[j]}")
        if j and not (middle[j] > middle[j - 1] and decimal[j] > decimal[j - 1]):
            raise SystemExit(f"time tag {j}: solution epochs are not strictly increasing")
        out.append({
            "solution_index": j,
            "year": int(year),
            "doy_middle": doys[j],
            "decimal_year_middle": decimal[j],
            "ref_days_middle": middle[j],
        })
    return out


def check_sizes(h5: gsfc_h5.H5File, n_mascons: int, n_months: int) -> None:
    got_mascons = read_f64(h5, "/size/N_mascons", (1, 1))[0]
    got_months = read_f64(h5, "/size/N_mascon_times", (1, 1))[0]
    if (got_mascons, got_months) != (float(n_mascons), float(n_months)):
        raise SystemExit(f"/size says {got_mascons} mascons x {got_months} months, expected {n_mascons} x {n_months}")


def cmwe_info(h5: gsfc_h5.H5File, n_mascons: int, n_months: int, path: str = CMWE_PATH) -> dict:
    info = h5.dataset(path)
    if tuple(info["shape"]) != (n_mascons, n_months):
        raise SystemExit(f"{path}: shape {info['shape']} != ({n_mascons}, {n_months})")
    if info["dtype"] != gsfc_h5.IEEE_F64_LE:
        raise SystemExit(f"{path}: datatype {info['dtype']} is not IEEE float64 little-endian")
    if info["filters"]:
        raise SystemExit(f"{path}: unexpected filter pipeline {info['filters']}")
    if info["layout_class"] != "contiguous" or info["data_size"] != n_mascons * n_months * 8:
        raise SystemExit(f"{path}: layout {info['layout_class']} size {info.get('data_size')} not contiguous full array")
    return info


def sample_name(tag: dict) -> str:
    return f"cmwe_s{tag['solution_index']:03d}_{tag['year']}_doy{int(tag['doy_middle']):03d}.bin"


def month_columns_build(h5: gsfc_h5.H5File, info: dict, n_mascons: int, n_months: int) -> list[array.array]:
    """Transpose the row-major [mascon, month] matrix with array extended slicing."""
    values = array.array("d")
    values.frombytes(h5.read_raw(info))
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != n_mascons * n_months:
        raise SystemExit("cmwe value count mismatch")
    return [values[j::n_months] for j in range(n_months)]


def column_bytes_le(column: array.array) -> bytes:
    if sys.byteorder != "little":
        column = array.array("d", column)
        column.byteswap()
    return column.tobytes()


def check_month(values, label: str) -> tuple[float, float, int]:
    """Missing-value policy: every value must be finite; a month must not be constant."""
    bad = sum(1 for v in values if not math.isfinite(v))
    if bad:
        raise SystemExit(f"{label}: {bad} non-finite values (NaN/Inf are fatal; no fill policy)")
    lo, hi = min(values), max(values)
    if lo == hi:
        raise SystemExit(f"{label}: constant month vector")
    distinct = len(set(values))
    if distinct < len(values) // 2:
        raise SystemExit(f"{label}: only {distinct} distinct values of {len(values)}")
    return lo, hi, distinct


# ----------------------------------------------------------------- build
def build(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    manifest = load_manifest(recipe_dir)
    res = resource(manifest)
    source = data_root / res["local_path"]
    observed_sha = check_source(source, res)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for path in (samples_dir, index_path.parent, stats_path.parent):
        path.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*.bin"):
        stale.unlink()

    src = gsfc_h5.MmapSource(source)
    try:
        h5 = gsfc_h5.H5File(src)
        listing = h5.walk()
        check_sizes(h5, N_MASCONS, N_MONTHS)
        tags = read_time(h5, N_MONTHS)
        info = cmwe_info(h5, N_MASCONS, N_MONTHS)
        columns = month_columns_build(h5, info, N_MASCONS, N_MONTHS)
    finally:
        src.close()

    rows = []
    previous = None
    for tag, column in zip(tags, columns):
        label = f"month {tag['solution_index']}"
        lo, hi, distinct = check_month(column, label)
        payload = column_bytes_le(column)
        if payload == previous:
            raise SystemExit(f"{label}: identical to the previous month")
        previous = payload
        name = sample_name(tag)
        out = samples_dir / name
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(column),
            "source_dataset": CMWE_PATH,
            "source_column": tag["solution_index"],
            **tag,
            "unit": "cm equivalent water height",
            "min": lo,
            "max": hi,
            "distinct_values": distinct,
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with index_path.with_suffix(".jsonl.part").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path.with_suffix(".jsonl.part"), index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "source": str(source.relative_to(data_root)),
        "source_sha256": observed_sha,
        "hdf5_objects": listing,
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "first_epoch": tags[0],
        "last_epoch": tags[-1],
        "excluded": {
            "/uncertainty/noise_2sigma": "rank-1 (static spatial pattern x monthly factor): near-duplicate monthly vectors",
            "/uncertainty/leakage_*, /mascon/*, /time/*, /size/*": "per-mascon constants, coordinates and bookkeeping",
        },
    }
    stats_path.write_text(json.dumps(stats, indent=1, default=str) + "\n", encoding="utf-8")
    log(f"build ok: samples={len(rows)} values={stats['values']} bytes={stats['bytes']} "
        f"range=[{stats['global_min']:.4f}, {stats['global_max']:.4f}] "
        f"epochs={tags[0]['decimal_year_middle']:.3f}..{tags[-1]['decimal_year_middle']:.3f}")


# ---------------------------------------------------------------- verify
def month_column_verify(mm_view: memoryview, data_addr: int, n_mascons: int, n_months: int, j: int) -> bytes:
    """Independent extraction: strided memoryview over the stored bytes."""
    block = mm_view[data_addr:data_addr + n_mascons * n_months * 8]
    # every row is n_months little-endian doubles; pick bytes [8j, 8j+8) of each row
    out = bytearray(n_mascons * 8)
    for lane in range(8):
        lane_bytes = block[8 * j + lane::n_months * 8].tobytes()
        if len(lane_bytes) != n_mascons:
            raise SystemExit("strided lane length mismatch")
        out[lane::8] = lane_bytes
    block.release()
    return bytes(out)


def verify(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    manifest = load_manifest(recipe_dir)
    res = resource(manifest)
    source = data_root / res["local_path"]
    check_source(source, res)
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        raise SystemExit(f"manifest must declare series {SERIES_ID}")
    series = series[0]
    if [s.get("id") for s in manifest["series"] if s.get("role") == "primary"] != [SERIES_ID]:
        raise SystemExit("unexpected primary series set")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != N_MONTHS:
        raise SystemExit(f"index has {len(rows)} rows, expected {N_MONTHS}")

    src = gsfc_h5.MmapSource(source)
    try:
        h5 = gsfc_h5.H5File(src)
        check_sizes(h5, N_MASCONS, N_MONTHS)
        tags = read_time(h5, N_MONTHS)
        info = cmwe_info(h5, N_MASCONS, N_MONTHS)
        view = memoryview(src.mm)
        samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
        on_disk = sorted(p.name for p in samples_dir.glob("*.bin"))
        expected_names = sorted(sample_name(t) for t in tags)
        if on_disk != expected_names:
            raise SystemExit("sample directory contents differ from the expected month set")
        total_bytes = 0
        previous = None
        for j, (row, tag) in enumerate(zip(rows, tags)):
            label = f"month {j}"
            expected = month_column_verify(view, info["data_addr"], N_MASCONS, N_MONTHS, j)
            path = data_root / row["sample_path"]
            if path.name != sample_name(tag):
                raise SystemExit(f"{label}: index row order/name mismatch {path.name}")
            payload = path.read_bytes()
            if payload != expected:
                raise SystemExit(f"{label}: sample bytes differ from independent re-derivation")
            if payload == previous:
                raise SystemExit(f"{label}: identical to previous month")
            previous = payload
            values = struct.unpack(f"<{N_MASCONS}d", payload)
            lo, hi, distinct = check_month(values, label)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": N_MASCONS * 8,
                "value_count": N_MASCONS, "solution_index": j, "year": tag["year"],
                "min": lo, "max": hi, "distinct_values": distinct,
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    raise SystemExit(f"{label}: index field {key}={row.get(key)!r} != {value!r}")
            total_bytes += len(payload)
        view.release()
    finally:
        src.close()
    if series.get("sample_count") != N_MONTHS or series.get("total_size_bytes") != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/"
                         f"{series.get('total_size_bytes')} != realized {N_MONTHS}/{total_bytes}")
    log(f"verify ok: samples={N_MONTHS} bytes={total_bytes} all months byte-identical to strided re-derivation")


def validate(args) -> None:
    """Semantic check of a downloaded file (used by download.sh before rename)."""
    src = gsfc_h5.MmapSource(args.source)
    try:
        h5 = gsfc_h5.H5File(src)
        check_sizes(h5, N_MASCONS, N_MONTHS)
        tags = read_time(h5, N_MONTHS)
        info = cmwe_info(h5, N_MASCONS, N_MONTHS)
        values = array.array("d")
        values.frombytes(h5.read_raw(info))
        if sys.byteorder != "little":
            values.byteswap()
        bad = sum(1 for v in values if not math.isfinite(v))
        if bad:
            raise SystemExit(f"{CMWE_PATH}: {bad} non-finite values")
        if min(values) == max(values):
            raise SystemExit(f"{CMWE_PATH}: constant array")
    finally:
        src.close()
    log(f"hdf5_validation=ok {CMWE_PATH} shape=({N_MASCONS}, {N_MONTHS}) float64-le contiguous unfiltered "
        f"epochs={tags[0]['year']}/{tags[0]['doy_middle']}..{tags[-1]['year']}/{tags[-1]['doy_middle']} "
        f"range=[{min(values):.4f}, {max(values):.4f}]")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["build", "verify", "validate"])
    parser.add_argument("--recipe-dir")
    parser.add_argument("--data-root")
    parser.add_argument("--source")
    args = parser.parse_args()
    if args.command == "validate":
        if not args.source:
            parser.error("validate needs --source")
        validate(args)
        return
    if not (args.recipe_dir and args.data_root):
        parser.error("build/verify need --recipe-dir and --data-root")
    build(args) if args.command == "build" else verify(args)


if __name__ == "__main__":
    main()
