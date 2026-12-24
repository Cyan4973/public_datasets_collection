#!/usr/bin/env python3
"""Build ooi_rca_optasense_quantx_das_unwrapped_phase_i32 from local files only.

For each of the five pinned OptaSense HDF5 files: check structure and
attributes, decode Acquisition/Raw[0]/RawDataTime (auxiliary validation only),
and emit the complete 12,000-sample int32 phase trace of every selected locus
(942, 974, ..., 32430) of Acquisition/Raw[0]/RawData as one raw little-endian
int32 sample.
"""
from __future__ import annotations

import argparse
import array
import calendar
import hashlib
import json
import mmap
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import optasense_h5 as h5  # noqa: E402
from common import (CHUNK, DATA_PATH, DATASET_ID, EXPECTED_ACQ_APPROX, EXPECTED_ACQ_ATTRS,  # noqa: E402
                    EXPECTED_RAW_ATTRS, FILES, GEOMETRY_FILE, LOCUS_FIRST, LOCUS_LAST, MIN_DISTINCT,
                    NLOCI, NTIME, SAMPLE_PERIOD_US, SELECTED_LOCI, SERIES_ID, TIME_PATH, VENDOR_PREFIX)


class BuildError(RuntimeError):
    pass


def file_stamp(name: str) -> str:
    # ..._2021-11-04T020702Z.h5 -> 20211104T020702Z
    stem = name.rsplit("_", 1)[1][:-3]
    return stem.replace("-", "")


def file_epoch_us(name: str) -> int:
    s = file_stamp(name)
    t = time.strptime(s, "%Y%m%dT%H%M%SZ")
    return calendar.timegm(t) * 1_000_000


def check_geometry(path: Path) -> None:
    loci = []
    with path.open() as fh:
        for line in fh:
            parts = line.split()
            if len(parts) != 4:
                raise BuildError(f"geometry line with {len(parts)} columns: {line!r}")
            loci.append(int(float(parts[0])))
    if loci != list(range(LOCUS_FIRST, LOCUS_LAST + 1)):
        raise BuildError(f"geometry table does not list loci {LOCUS_FIRST}..{LOCUS_LAST} contiguously "
                         f"(got {loci[:1]}..{loci[-1:]}, n={len(loci)})")


def open_checked(path: Path, size: int):
    """Open, map and structurally check one file; return (reader, ds, info)."""
    if path.stat().st_size != size:
        raise BuildError(f"{path.name}: size {path.stat().st_size} != pinned {size}")
    fh = path.open("rb")
    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    reader = h5.Reader(mm)
    acq = reader.group_attributes(DATA_PATH[:1])
    raw = reader.group_attributes(DATA_PATH[:2])
    for key, want in EXPECTED_ACQ_ATTRS.items():
        if acq.get(key) != want:
            raise BuildError(f"{path.name}: Acquisition@{key} = {acq.get(key)!r}, expected {want!r}")
    for key, want in EXPECTED_ACQ_APPROX.items():
        got = acq.get(key)
        if not isinstance(got, float) or abs(got - want) > 1e-6:
            raise BuildError(f"{path.name}: Acquisition@{key} = {got!r}, expected {want}")
    if not str(acq.get("VendorCode", "")).startswith(VENDOR_PREFIX):
        raise BuildError(f"{path.name}: VendorCode {acq.get('VendorCode')!r}")
    for key, want in EXPECTED_RAW_ATTRS.items():
        if raw.get(key) != want:
            raise BuildError(f"{path.name}: Raw[0]@{key} = {raw.get(key)!r}, expected {want!r}")
    ds = reader.dataset(DATA_PATH)
    if ds.shape != (NLOCI, NTIME) or ds.max_shape not in (None, (NLOCI, NTIME)):
        raise BuildError(f"{path.name}: RawData shape {ds.shape} max {ds.max_shape}")
    if (ds.kind, ds.signed, ds.element_size) != ("int", True, 4):
        raise BuildError(f"{path.name}: RawData datatype {ds.kind}/{ds.signed}/{ds.element_size} is not int32")
    if ds.layout_class != 2 or ds.chunk_shape != CHUNK + (4,):
        raise BuildError(f"{path.name}: RawData layout {ds.layout_class} chunk {ds.chunk_shape}")
    if [f[0] for f in ds.filters] != [h5.FILTER_SHUFFLE, h5.FILTER_DEFLATE]:
        raise BuildError(f"{path.name}: RawData filters {ds.filters}")
    if ds.attributes.get("Dimensions") != ["locus", "time"]:
        raise BuildError(f"{path.name}: RawData@Dimensions = {ds.attributes.get('Dimensions')!r}")
    tds = reader.dataset(TIME_PATH)
    if tds.shape != (NTIME,) or (tds.kind, tds.signed, tds.element_size) != ("int", True, 8):
        raise BuildError(f"{path.name}: RawDataTime shape/type {tds.shape} {tds.kind}{tds.element_size * 8}")
    times = array.array("q", h5.decode_1d(reader, tds))
    if sys.byteorder != "little":
        times.byteswap()
    diffs = [times[i + 1] - times[i] for i in range(len(times) - 1)]
    if min(diffs) <= 0:
        raise BuildError(f"{path.name}: RawDataTime not strictly increasing")
    off_period = sum(1 for d in diffs if d != SAMPLE_PERIOD_US)
    span = times[-1] - times[0]
    if abs(span - (NTIME - 1) * SAMPLE_PERIOD_US) > 1000:
        raise BuildError(f"{path.name}: RawDataTime span {span} us != {(NTIME - 1) * SAMPLE_PERIOD_US}")
    t_name = file_epoch_us(path.name)
    if abs(times[0] - t_name) > 120_000_000:
        raise BuildError(f"{path.name}: RawDataTime[0] {times[0]} far from file-name time {t_name}")
    info = {
        "raw_data_time_first_us": times[0],
        "raw_data_time_last_us": times[-1],
        "raw_data_time_steps_not_5000us": off_period,
        "acquisition_uuid": acq.get("uuid"),
        "spatial_sampling_interval_m": acq["SpatialSamplingInterval"],
    }
    return fh, mm, reader, ds, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        raise BuildError("this build assumes a little-endian host (array('i') output)")
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = Path(args.repo_root) / data_root
    dl = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID

    check_geometry(dl / GEOMETRY_FILE)
    if not (dl / "checksums.sha256").is_file():
        raise BuildError("downloads/checksums.sha256 missing: run download.sh first")

    if samples_root.exists():
        shutil.rmtree(samples_root)
    series_dir = samples_root / SERIES_ID
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)

    rows = []
    stats = {"dataset_id": DATASET_ID, "files": [], "dropped": [], "selected_loci": len(SELECTED_LOCI)}
    for listing_index, name, size in FILES:
        t0 = time.time()
        fh, mm, reader, ds, info = open_checked(dl / name, size)
        stamp = file_stamp(name)
        kept = 0
        wraps = 0
        for locus, payload in h5.iter_selected_rows(reader, ds, SELECTED_LOCI):
            vals = array.array("i", payload)
            if len(vals) != NTIME:
                raise BuildError(f"{name} locus {locus}: {len(vals)} values")
            distinct = len(set(vals))
            if distinct < MIN_DISTINCT:
                stats["dropped"].append({"source_file": name, "locus_index": locus,
                                         "reason": f"distinct_values={distinct} < {MIN_DISTINCT}"})
                continue
            vmin, vmax = min(vals), max(vals)
            # adjacent steps larger than 2^31 in magnitude only arise from int32 wrap-around
            big = 0
            if vmin < -(1 << 30) and vmax > (1 << 30):
                big = sum(1 for i in range(NTIME - 1) if abs(vals[i + 1] - vals[i]) > 0x7FFFFFFF)
            wraps += big
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stamp}_locus{locus:05d}.i32le.bin"
            (data_root / rel).write_bytes(payload)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": NTIME,
                "source_file": name,
                "source_listing_index": listing_index,
                "locus_index": locus,
                "locus_distance_m": round(locus * info["spatial_sampling_interval_m"], 3),
                "raw_data_time_first_us": info["raw_data_time_first_us"],
                "min_value": vmin,
                "max_value": vmax,
                "distinct_values": distinct,
                "int32_wrap_steps": big,
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            kept += 1
        info.update({"source_file": name, "kept_traces": kept, "int32_wrap_steps": wraps,
                     "seconds": round(time.time() - t0, 1)})
        stats["files"].append(info)
        print(f"{name}: kept {kept} traces, wrap steps {wraps}, "
              f"time steps != 5000 us: {info['raw_data_time_steps_not_5000us']}, {info['seconds']} s", flush=True)
        del reader, ds
        mm.close()
        fh.close()

    with (index_dir / "samples.jsonl").open("w") as out:
        for r in rows:
            out.write(json.dumps(r, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(f"samples={stats['sample_count']} bytes={stats['total_size_bytes']} dropped={len(stats['dropped'])}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BuildError, h5.H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)
