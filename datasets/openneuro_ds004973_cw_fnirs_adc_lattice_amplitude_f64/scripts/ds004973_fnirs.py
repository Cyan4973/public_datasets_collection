#!/usr/bin/env python3
"""OpenNeuro ds004973 CW-fNIRS detector amplitude (V): validate and build.

Subcommands (all local; the network is only touched by curl in download.sh):

  listing-next PAGE.xml   print the URL-encoded S3 continuation token, or nothing
  check-metadata          license / snapshot / listing checks against runs.tsv and
                          excluded_truncated.tsv (exact key set, sizes, ETags)
  check-file PATH SIZE MD5
                          size, MD5 (= S3 single-part ETag), HDF5 signature and
                          superblock end-of-file address of one downloaded SNIRF
  check-sidecars          every run's channels.tsv / nirs.json: 16 NIRSCWAMPLITUDE
                          channels in V at 50 Hz, pinned channel order
  build                   emit one channel-major little-endian float64 sample per run

The emitted quantity is /nirs/data1/dataTimeSeries of each SNIRF file: raw CW
amplitude in volts (every measurementList*/dataType must be 1), stored as
T x 16 (time, channel) float64. The build de-interleaves it to channel-major
order (all T values of measurementList1, then measurementList2, ...) and
copies every 8-byte pattern unchanged.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import struct
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "openneuro_ds004973_cw_fnirs_adc_lattice_amplitude_f64"
SERIES_ID = "cw_fnirs_detector_amplitude_v_f64"
BUCKET_URL = "https://s3.amazonaws.com/openneuro.org/"
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
LICENSE = "CC0"
DOI = "doi:10.18112/openneuro.ds004973.v1.0.1"
NAME_PREFIX = "An fNIRS dataset for driving risk cognition of passengers"
CHANGES_HEAD = "1.0.1 2024-02-17"
TASKS = (1, 2, 3, 4)
EXPECTED_RUNS = 62
EXPECTED_EXCLUDED = 14
CHANNELS = 16
WAVELENGTHS = (757.0, 844.0)
SAMPLE_PERIOD = 0.02
FORMAT_VERSION = 1.0
ML_FIELDS = ("sourceIndex", "detectorIndex", "wavelengthIndex", "dataType", "dataTypeIndex")
# Pinned channel table (source, detector, wavelength index, dataType, dataTypeIndex)
# in measurementList1..16 order, identical in every probed file.
CHANNEL_TABLE = tuple(
    (float(s), float(1 if s <= 4 else 2), float(w), 1.0, 0.0) for w in (1, 2) for s in range(1, 9)
)
CHANNEL_NAMES = tuple(
    f"S{s}_D{1 if s <= 4 else 2} {int(WAVELENGTHS[w - 1])}" for w in (1, 2) for s in range(1, 9)
)
# Run-level drop rule (applied identically by build and verify).
MIN_TIME_POINTS = 3000  # 60 s at 50 Hz
MIN_DISTINCT_PER_CHANNEL = 20
MAX_MODAL_FRACTION = 0.5
EXP_MASK = 0x7FF0000000000000


class LayoutError(ValueError):
    pass


# ----------------------------------------------------------------- tables
def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def run_key(subject: str, task: int | str) -> str:
    return f"ds004973/{subject}/nirs/{subject}_task-{task}_nirs.snirf"


def load_runs(recipe_dir: Path) -> list[dict[str, str]]:
    runs = read_tsv(recipe_dir / "runs.tsv")
    if len(runs) != EXPECTED_RUNS:
        raise SystemExit(f"runs.tsv must list {EXPECTED_RUNS} runs, found {len(runs)}")
    seen = set()
    for run in runs:
        if run["s3_key"] != run_key(run["subject"], run["task"]) or int(run["task"]) not in TASKS:
            raise SystemExit(f"runs.tsv row {run} is not a task 1-4 SNIRF key")
        if run["s3_key"] in seen:
            raise SystemExit(f"duplicate run {run['s3_key']}")
        seen.add(run["s3_key"])
    return runs


def load_excluded(recipe_dir: Path) -> list[dict[str, str]]:
    rows = read_tsv(recipe_dir / "excluded_truncated.tsv")
    if len(rows) != EXPECTED_EXCLUDED:
        raise SystemExit(f"excluded_truncated.tsv must list {EXPECTED_EXCLUDED} runs, found {len(rows)}")
    for row in rows:
        if int(row["hdf5_eof_address"]) <= int(row["size_bytes"]):
            raise SystemExit(f"excluded row {row['s3_key']} is not truncated")
    return rows


def run_stem(run: dict[str, str]) -> str:
    return f"{run['subject']}_task-{run['task']}"


def local_snirf(download_dir: Path, run: dict[str, str]) -> Path:
    return download_dir / "runs" / f"{run_stem(run)}_nirs.snirf"


# ----------------------------------------------------------------- metadata
def listing_next(path: Path) -> str:
    root = ET.parse(path).getroot()
    truncated = (root.findtext(f"{S3_NS}IsTruncated") or "").strip()
    token = (root.findtext(f"{S3_NS}NextContinuationToken") or "").strip()
    if truncated == "true":
        if not token:
            raise SystemExit(f"{path}: truncated listing without continuation token")
        return urllib.parse.quote(token, safe="")
    return ""


def listing_objects(meta_dir: Path) -> dict[str, tuple[int, str]]:
    objects: dict[str, tuple[int, str]] = {}
    pages = sorted(meta_dir.glob("listing_*.xml"))
    if not pages:
        raise SystemExit("no S3 listing pages")
    for page in pages:
        root = ET.parse(page).getroot()
        for item in root.findall(f"{S3_NS}Contents"):
            key = item.findtext(f"{S3_NS}Key")
            size = int(item.findtext(f"{S3_NS}Size"))
            etag = item.findtext(f"{S3_NS}ETag").strip().strip('"')
            if key in objects:
                raise SystemExit(f"duplicate key {key} in listing")
            objects[key] = (size, etag)
    return objects


def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    desc = json.loads((meta / "dataset_description.json").read_text(encoding="utf-8-sig"))
    if desc.get("License") != LICENSE:
        raise SystemExit(f"license changed: {desc.get('License')!r}")
    if desc.get("DatasetDOI") != DOI:
        raise SystemExit(f"DOI changed: {desc.get('DatasetDOI')!r}")
    if not str(desc.get("Name", "")).startswith(NAME_PREFIX):
        raise SystemExit(f"dataset name changed: {desc.get('Name')!r}")
    changes = (meta / "CHANGES").read_text(encoding="utf-8-sig").lstrip()
    if not changes.startswith(CHANGES_HEAD):
        raise SystemExit(f"CHANGES head is not {CHANGES_HEAD!r}: {changes[:40]!r}")
    objects = listing_objects(meta)
    runs, excluded = load_runs(recipe_dir), load_excluded(recipe_dir)
    pinned = {row["s3_key"]: (int(row["size_bytes"]), row["etag_md5"]) for row in runs + excluded}
    listed = {
        key: value for key, value in objects.items()
        if key.endswith("_nirs.snirf") and any(key.endswith(f"_task-{t}_nirs.snirf") for t in TASKS)
    }
    if set(listed) != set(pinned):
        raise SystemExit(f"task 1-4 SNIRF key set changed: missing={sorted(set(pinned) - set(listed))[:5]} "
                         f"extra={sorted(set(listed) - set(pinned))[:5]}")
    for key, want in pinned.items():
        if listed[key] != want:
            raise SystemExit(f"{key}: listing size/ETag {listed[key]} != pinned {want}")
        if "-" in want[1] or len(want[1]) != 32:
            raise SystemExit(f"{key}: ETag {want[1]} is not a single-part MD5")
    for run in runs:
        for suffix in ("_channels.tsv", "_nirs.json"):
            key = f"ds004973/{run['subject']}/nirs/{run_stem(run)}{suffix}"
            if key not in objects:
                raise SystemExit(f"sidecar {key} missing from listing")
    total = sum(int(r["size_bytes"]) for r in runs)
    print(f"check-metadata ok license={LICENSE} doi={DOI} runs={len(runs)} excluded_truncated={len(excluded)} "
          f"snirf_bytes={total} listing_keys={len(objects)}")


def check_file(path: Path, size: int, md5: str) -> None:
    if path.stat().st_size != size:
        raise SystemExit(f"{path}: size {path.stat().st_size} != {size}")
    digest = hashlib.md5()
    with path.open("rb") as handle:
        head = handle.read(96)
        digest.update(head)
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != md5:
        raise SystemExit(f"{path}: MD5 {digest.hexdigest()} != pinned ETag {md5}")
    if head[:8] != H.HDF5_SIGNATURE or head[8] != 0:
        raise SystemExit(f"{path}: not an HDF5 superblock-v0 file")
    eof = struct.unpack_from("<Q", head, 40)[0]
    if eof != size:
        raise SystemExit(f"{path}: HDF5 end-of-file address {eof} != size {size} (truncated object)")


def check_sidecars(download_dir: Path, recipe_dir: Path) -> None:
    for run in load_runs(recipe_dir):
        side = download_dir / "sidecars"
        info = json.loads((side / f"{run_stem(run)}_nirs.json").read_text(encoding="utf-8-sig"))
        want = {"SamplingFrequency": 50.0, "NIRSChannelCount": 16, "NIRSSourceOptodeCount": 8,
                "NIRSDetectorOptodeCount": 2}
        for key, value in want.items():
            if info.get(key) != value:
                raise SystemExit(f"{run_stem(run)}_nirs.json {key}={info.get(key)!r} != {value!r}")
        text = (side / f"{run_stem(run)}_channels.tsv").read_text(encoding="utf-8-sig")
        rows = [line.rstrip("\r").split("\t") for line in text.splitlines() if line.strip()]
        header = rows[0]
        table = [dict(zip(header, row)) for row in rows[1:]]
        if len(table) != CHANNELS:
            raise SystemExit(f"{run_stem(run)}_channels.tsv has {len(table)} channels")
        for row, name in zip(table, CHANNEL_NAMES):
            if (row.get("name"), row.get("type"), row.get("units"), row.get("sampling_frequency")) != (
                    name, "NIRSCWAMPLITUDE", "V", "50.0"):
                raise SystemExit(f"{run_stem(run)}_channels.tsv row {row} != ({name}, NIRSCWAMPLITUDE, V, 50.0)")
    print(f"check-sidecars ok runs={EXPECTED_RUNS} channels={CHANNELS} type=NIRSCWAMPLITUDE units=V fs=50")


# ----------------------------------------------------------------- HDF5
def dataset_bytes(f: H.H5File, info: dict[str, object]) -> bytes:
    """Whole dataset bytes, row-major, for a contiguous or unfiltered chunked 1-D/2-D F64LE dataset."""
    dtype = bytes(info["datatype"])
    if dtype[: len(H.H5T_IEEE_F64LE)] != H.H5T_IEEE_F64LE or any(dtype[len(H.H5T_IEEE_F64LE):]):
        raise LayoutError(f"datatype {dtype.hex()} is not H5T_IEEE_F64LE")
    if info["filters"]:
        raise LayoutError(f"filter pipeline present: {info['filters']}")
    shape = tuple(int(d) for d in info["shape"])
    if len(shape) not in (1, 2) or any(d <= 0 for d in shape):
        raise LayoutError(f"unsupported shape {shape}")
    rows, cols = (shape[0], 1) if len(shape) == 1 else shape
    total = rows * cols * 8
    if info["layout_class"] == 1:
        if int(info["contiguous_size"]) != total:
            raise LayoutError(f"contiguous size {info['contiguous_size']} != {total}")
        return f.read(int(info["contiguous_address"]), total)
    if info["layout_class"] != 2:
        raise LayoutError(f"layout class {info['layout_class']} out of scope")
    if int(info["element_size"]) != 8:
        raise LayoutError("chunk element size is not 8")
    chunk = tuple(int(c) for c in info["chunk_shape"])
    cr, cc = (chunk[0], 1) if len(shape) == 1 else chunk
    if cr <= 0 or cc <= 0:
        raise LayoutError(f"bad chunk shape {chunk}")
    chunks = f.chunks(int(info["chunk_btree"]), len(shape))
    expected = {(r, c) for r in range(0, rows, cr) for c in range(0, cols, cc)}
    got = {}
    for item in chunks:
        offsets = tuple(item["offsets"])
        if offsets[-1] != 0:
            raise LayoutError("nonzero element-dimension chunk offset")
        origin = (offsets[0], offsets[1] if len(shape) == 2 else 0)
        if origin in got:
            raise LayoutError(f"duplicate chunk {origin}")
        if int(item["filter_mask"]) != 0:
            raise LayoutError("chunk filter mask set")
        if int(item["stored_bytes"]) != cr * cc * 8:
            raise LayoutError(f"chunk stored bytes {item['stored_bytes']} != {cr * cc * 8} (unfiltered)")
        got[origin] = int(item["address"])
    if set(got) != expected:
        raise LayoutError(f"chunk grid mismatch: {len(got)} chunks, expected {len(expected)}")
    if len(got) == 1:  # the case of every probed file: one chunk equal to the dataset
        (address,) = got.values()
        if (cr, cc) == (rows, cols):
            return f.read(address, total)
    out = bytearray(total)
    for (r0, c0), address in got.items():
        data = f.read(address, cr * cc * 8)
        width = min(cc, cols - c0)
        for r in range(min(cr, rows - r0)):
            dst = ((r0 + r) * cols + c0) * 8
            out[dst : dst + width * 8] = data[r * cc * 8 : (r * cc + width) * 8]
    return bytes(out)


def doubles(f: H.H5File, path: str) -> tuple[float, ...]:
    data = dataset_bytes(f, f.dataset(f.resolve(path)))
    return struct.unpack(f"<{len(data) // 8}d", data)


def read_layout(raw: bytes, size: int) -> dict[str, object]:
    """Validate the SNIRF structure and return the T x 16 matrix bytes plus facts."""
    f = H.H5File(raw, expected_size=size)
    root_links = f.group_links(f.root_header)
    if set(root_links) != {"formatVersion", "nirs"}:
        raise LayoutError(f"root links {sorted(root_links)}")
    if doubles(f, "/formatVersion") != (FORMAT_VERSION,):
        raise LayoutError("formatVersion is not the stored double 1.0")
    nirs = f.group_links(f.resolve("/nirs"))
    if "data1" not in nirs or "probe" not in nirs or any(k.startswith("data") and k != "data1" for k in nirs):
        raise LayoutError(f"/nirs links {sorted(nirs)}")
    data1 = f.group_links(f.resolve("/nirs/data1"))
    want = {"dataTimeSeries", "time"} | {f"measurementList{i}" for i in range(1, CHANNELS + 1)}
    if set(data1) != want:
        raise LayoutError(f"/nirs/data1 links {sorted(data1)}")
    if doubles(f, "/nirs/probe/wavelengths") != WAVELENGTHS:
        raise LayoutError("wavelengths are not (757, 844)")
    table = []
    for i in range(1, CHANNELS + 1):
        row = []
        for name in ML_FIELDS:
            values = doubles(f, f"/nirs/data1/measurementList{i}/{name}")
            if len(values) != 1:
                raise LayoutError(f"measurementList{i}/{name} is not a single value")
            row.append(values[0])
        table.append(tuple(row))
    if tuple(table) != CHANNEL_TABLE:
        raise LayoutError(f"channel table changed: {table}")
    info = f.dataset(f.resolve("/nirs/data1/dataTimeSeries"))
    shape = tuple(info["shape"])
    if len(shape) != 2 or shape[1] != CHANNELS:
        raise LayoutError(f"dataTimeSeries shape {shape}")
    t_points = int(shape[0])
    matrix = dataset_bytes(f, info)
    time = doubles(f, "/nirs/data1/time")
    if len(time) != t_points:
        raise LayoutError(f"time vector length {len(time)} != {t_points}")
    if time[0] != 0.0 or any(abs((time[i + 1] - time[i]) - SAMPLE_PERIOD) > 1e-6 for i in range(t_points - 1)):
        raise LayoutError("time vector is not a uniform 50 Hz grid starting at 0")
    layout = {"time_points": t_points, "matrix": matrix, "layout_class": info["layout_class"]}
    if info["layout_class"] == 2:
        layout["chunk_shape"] = list(info["chunk_shape"])
    return layout


# ----------------------------------------------------------------- payload
def channel_major(matrix: bytes, t_points: int) -> bytes:
    """De-interleave (time, channel) to (channel, time) on raw 64-bit patterns."""
    words = array.array("Q")
    words.frombytes(matrix)
    if len(words) != t_points * CHANNELS:
        raise LayoutError("matrix size mismatch")
    out = array.array("Q")
    for c in range(CHANNELS):
        out.extend(words[c::CHANNELS])
    if sys.byteorder != "little":
        raise SystemExit("little-endian host required")
    return out.tobytes()


def payload_stats(sample: bytes, t_points: int) -> dict[str, object]:
    """Statistics of a channel-major sample and the run-level drop decision."""
    n = t_points * CHANNELS
    if len(sample) != n * 8:
        raise LayoutError("sample size mismatch")
    words = array.array("Q")
    words.frombytes(sample)
    values = array.array("d")
    values.frombytes(sample)
    reasons = []
    nonfinite = sum(1 for w in words if (w & EXP_MASK) == EXP_MASK)
    if nonfinite:
        reasons.append(f"{nonfinite} NaN/Inf values")
    if t_points < MIN_TIME_POINTS:
        reasons.append(f"only {t_points} time points")
    per_channel = []
    for c in range(CHANNELS):
        chunk = words[c * t_points : (c + 1) * t_points]
        counts: dict[int, int] = {}
        for w in chunk:
            counts[w] = counts.get(w, 0) + 1
        distinct = len(counts)
        modal = max(counts.values()) / t_points
        per_channel.append((distinct, round(modal, 6)))
        if distinct < MIN_DISTINCT_PER_CHANNEL:
            reasons.append(f"channel {c + 1} has {distinct} distinct values")
        if modal > MAX_MODAL_FRACTION:
            reasons.append(f"channel {c + 1} modal value fraction {modal:.3f}")
    finite = [v for v in values if math.isfinite(v)]
    negative = sum(1 for v in finite if v < 0)
    f32_exact = sum(1 for a, b in zip(finite, array.array("f", finite)) if a == b)
    distinct_all = len(set(words))
    return {
        "value_count": n,
        "time_points": t_points,
        "nonfinite_count": nonfinite,
        "distinct_count": distinct_all,
        "distinct_fraction": round(distinct_all / n, 6),
        "float32_exact_count": f32_exact,
        "negative_count": negative,
        "finite_min": min(finite) if finite else None,
        "finite_max": max(finite) if finite else None,
        "finite_mean": (math.fsum(finite) / len(finite)) if finite else None,
        "channel_distinct_counts": [d for d, _ in per_channel],
        "channel_modal_fractions": [m for _, m in per_channel],
        "drop_reasons": reasons,
    }


# ----------------------------------------------------------------- build
def build(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    rows, dropped = [], []
    for run in load_runs(recipe_dir):
        path = local_snirf(download_dir, run)
        if not path.is_file():
            raise SystemExit(f"missing local file {path}; run download.sh")
        size = int(run["size_bytes"])
        raw = path.read_bytes()
        layout = read_layout(raw, size)
        t_points = int(layout["time_points"])
        sample = channel_major(layout["matrix"], t_points)
        stats = payload_stats(sample, t_points)
        if stats["drop_reasons"]:
            dropped.append({"run": run_stem(run), "reasons": stats["drop_reasons"]})
            print(f"drop run={run_stem(run)} reasons={stats['drop_reasons']}")
            continue
        name = f"{run_stem(run)}_dataTimeSeries_chmajor.bin"
        (sample_dir / name).write_bytes(sample)
        record = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(sample),
            "value_count": stats["value_count"],
            "sample_shape": [CHANNELS, t_points],
            "sample_order": "channel-major (measurementList1..16, each the full time series)",
            "subject": run["subject"],
            "task": int(run["task"]),
            "source_key": run["s3_key"],
            "source_etag": run["etag_md5"],
            "sha256": hashlib.sha256(sample).hexdigest(),
        }
        record.update({k: v for k, v in stats.items() if k not in ("value_count", "drop_reasons")})
        rows.append(record)
        print(f"sample run={run_stem(run)} T={t_points} distinct={stats['distinct_count']} "
              f"f32_exact={stats['float32_exact_count']} min={stats['finite_min']:.6g} max={stats['finite_max']:.6g}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for record in rows:
            out.write(json.dumps(record, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "value_count": sum(r["value_count"] for r in rows),
        "distinct_fraction_range": [min(r["distinct_fraction"] for r in rows), max(r["distinct_fraction"] for r in rows)]
        if rows else None,
        "float32_exact_count": sum(r["float32_exact_count"] for r in rows),
        "nonfinite_count": sum(r["nonfinite_count"] for r in rows),
        "dropped_by_rule": dropped,
        "excluded_truncated": [run_stem(r) for r in load_excluded(recipe_dir)],
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"build summary samples={summary['sample_count']} bytes={summary['total_size_bytes']} "
          f"values={summary['value_count']} dropped={len(dropped)}")
    if not rows:
        raise SystemExit("no samples built")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listing-next")
    p.add_argument("page", type=Path)
    for name in ("check-metadata", "check-sidecars"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
    p = sub.add_parser("check-file")
    p.add_argument("path", type=Path)
    p.add_argument("size", type=int)
    p.add_argument("md5")
    p = sub.add_parser("build")
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "listing-next":
        print(listing_next(args.page))
    elif args.cmd == "check-metadata":
        check_metadata(args.download_dir, args.recipe_dir)
    elif args.cmd == "check-sidecars":
        check_sidecars(args.download_dir, args.recipe_dir)
    elif args.cmd == "check-file":
        check_file(args.path, args.size, args.md5)
    elif args.cmd == "build":
        build(args.data_root, args.recipe_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
