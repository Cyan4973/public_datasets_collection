#!/usr/bin/env python3
"""DANDI:001132 MaxOne HD-MEA raw ADC windows: metadata checks, HDF5 walk, inventory and build.

Pure standard library. The parser never touches the network: download.sh
fetches every byte with curl (scripts/range_lib.sh) and re-runs the
sub-commands below until they stop asking for more blocks.

Sub-commands (all take --download-dir and --recipe-dir; build also takes --data-root):

  check-metadata  live license/version/listing/asset records == selection.tsv
  meta-plan       walk each pinned NWB file over cached 64 KiB blocks down to
                  /acquisition/ElectricalSeries/data, assert dtype, chunk shape,
                  filter, conversion (high gain only), rate, the complete chunk
                  grid of the v1 chunk B-tree and the pinned addresses of chunks
                  (0, 0) and (0, 64); exit 3 with block_requests.tsv when blocks
                  are missing, else write data_ranges.tsv
  inventory       inflate every fetched chunk to exactly 10,000,000 bytes, apply
                  the value policy, record the SHA-256 of every compressed range
  build           emit one raw little-endian uint16 sample per recording
                  (128 electrodes x 78,125 frames, electrode-major) plus
                  index/<id>/samples.jsonl and filtered/<id>/ingest_stats.json
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import re
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001132_maxone_hdmea_hippocampal_slice_raw_adc_u16"
SERIES_ID = "maxone_hdmea_raw_adc_u16"
DANDISET = "DANDI:001132"
VERSION = "0.241130.1903"
DANDISET_NAME = "Multimodal evaluation of network activity and optogenetic interventions in human hippocampal slices"
LICENSE = ["spdx:CC-BY-4.0"]
ASSET_COUNT = 69
SELECTED_COUNT = 27
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"

HIGH_GAIN = 1.573562599332945e-06  # volts per ADC code; the only setting kept
LOW_GAIN = 6.29425039733178e-06  # the other setting of the dandiset; never mixed in
RATE = 20000.0
ADC_MAX = 1023  # 10-bit MaxOne ADC
# H5T_STD_U16LE datatype message: class 0 (fixed-point) version 1,
# little-endian, unsigned, size 2, bit offset 0, precision 16.
H5T_STD_U16LE = bytes.fromhex("10000000020000000000100000000000")
DEFLATE_LEVEL = 4
DATA_PATH = "/acquisition/ElectricalSeries/data"
RATE_PATH = "/acquisition/ElectricalSeries/starting_time"

# Fixed window rule: time-chunk row 0 x channel-chunks 0 and 1.
GEOM = {"chunk_frames": 78125, "chunk_channels": 64, "channel_chunks": 2}

# Value policy thresholds (shared by inventory/build; verify re-implements them).
FILL_FATAL = 0.80  # most common code share over the whole sample
MAX_FLAGGED_ELECTRODES = 64  # constant or rail-touching electrodes tolerated (recorded, not dropped)
MIN_DISTINCT = 20

SELECTION_FIELDS = ["asset_id", "path", "blob_id", "size", "etag", "sha256", "frames", "channels", "chunk0", "chunk1"]


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def fail_value(message: str) -> None:
    raise ValueError(message)


# --------------------------------------------------------------- selection
def blob_url(blob: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", blob):
        fail(f"bad blob id {blob!r}")
    return f"{S3_PREFIX}{blob[0:3]}/{blob[3:6]}/{blob}"


def load_selection(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "selection.tsv").open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames != SELECTION_FIELDS:
            fail(f"selection.tsv header {reader.fieldnames} != {SELECTION_FIELDS}")
        rows = list(reader)
    if len(rows) != SELECTED_COUNT:
        fail(f"selection.tsv has {len(rows)} rows, expected {SELECTED_COUNT}")
    labels = set()
    need_channels = GEOM["chunk_channels"] * GEOM["channel_chunks"]
    for row in rows:
        for key in ("size", "frames", "channels"):
            row[key] = int(row[key])
        row["chunks"] = []
        for key in ("chunk0", "chunk1"):
            address, stored = (int(part) for part in row[key].split(":"))
            row["chunks"].append((address, stored))
        match = re.fullmatch(r"(sub-[0-9A-Za-z]+-[0-9]+)/\1_ses-[0-9T]+_ecephys\.nwb", row["path"])
        if not match:
            fail(f"unexpected asset path {row['path']!r}")
        row["label"] = match.group(1)
        if row["label"] in labels:
            fail(f"label {row['label']} selected twice")
        labels.add(row["label"])
        if row["frames"] < GEOM["chunk_frames"] or row["channels"] < need_channels:
            fail(f"{row['label']}: {row['frames']} frames x {row['channels']} channels too small for the window")
        row["url"] = blob_url(row["blob_id"])
    return rows


def session_dir(download_dir: Path, row: dict) -> Path:
    return download_dir / "sessions" / row["asset_id"]


def chunk_path(download_dir: Path, row: dict, index: int) -> Path:
    return session_dir(download_dir, row) / f"chunk_t0_c{index}.zlib"


# ---------------------------------------------------------- metadata JSON
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    rows = load_selection(recipe_dir)
    meta = download_dir / "metadata"
    version = json.loads((meta / "dandiset_version.json").read_text())
    if version.get("identifier") != DANDISET or version.get("version") != VERSION:
        fail(f"version metadata is {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DANDISET_NAME:
        fail(f"dandiset name changed: {version.get('name')!r}")
    if version.get("license") != LICENSE:
        fail(f"license is {version.get('license')!r}, expected {LICENSE}")
    access = [item.get("status") for item in version.get("access", [])]
    if access != ["dandi:OpenAccess"]:
        fail(f"dandiset access is {access}")
    listing = json.loads((meta / "assets_listing.json").read_text())
    if listing.get("count") != ASSET_COUNT or len(listing.get("results", [])) != ASSET_COUNT or listing.get("next"):
        fail(f"asset listing has count={listing.get('count')} results={len(listing.get('results', []))}")
    listed = {item["asset_id"]: item for item in listing["results"]}
    for row in rows:
        item = listed.get(row["asset_id"])
        if item is None:
            fail(f"asset {row['asset_id']} missing from the listing")
        if (item.get("path"), item.get("size"), item.get("blob")) != (row["path"], row["size"], row["blob_id"]):
            fail(f"listing record of {row['asset_id']} differs from selection.tsv: {item}")
        record = json.loads((meta / f"asset_{row['asset_id']}.json").read_text())
        digest = record.get("digest", {})
        checks = {
            "identifier": (record.get("identifier"), row["asset_id"]),
            "path": (record.get("path"), row["path"]),
            "contentSize": (record.get("contentSize"), row["size"]),
            "etag": (digest.get("dandi:dandi-etag"), row["etag"]),
            "sha256": (digest.get("dandi:sha2-256"), row["sha256"]),
            "encodingFormat": (record.get("encodingFormat"), "application/x-nwb"),
        }
        for name, (seen, want) in checks.items():
            if seen != want:
                fail(f"asset {row['asset_id']} {name} = {seen!r}, expected {want!r}")
        if row["url"] not in record.get("contentUrl", []):
            fail(f"asset {row['asset_id']} contentUrl does not list {row['url']}")
        if [item.get("status") for item in record.get("access", [])] != ["dandi:OpenAccess"]:
            fail(f"asset {row['asset_id']} is not OpenAccess")
    print(f"check-metadata ok version={VERSION} license={LICENSE[0]} assets={ASSET_COUNT} selected={len(rows)}")


# ------------------------------------------------------------- HDF5 walk
def read_layout(h5: H.H5File, geom: dict = GEOM) -> dict:
    """Walk to /acquisition/ElectricalSeries/data and validate it strictly."""
    series = h5.resolve("/acquisition/ElectricalSeries")
    sattrs = h5.attributes(h5.messages(series))
    if sattrs.get("neurodata_type") != "ElectricalSeries" or sattrs.get("namespace") != "core":
        fail_value(f"ElectricalSeries group is {sattrs.get('namespace')}:{sattrs.get('neurodata_type')}")
    info = h5.dataset(h5.resolve(DATA_PATH))
    shape = tuple(info["shape"])
    if len(shape) != 2 or shape[0] <= 0 or shape[1] <= 0:
        fail_value(f"data shape {shape} is not (frames, channels)")
    frames, channels = shape
    if bytes(info["datatype"]) != H5T_STD_U16LE:
        fail_value(f"data datatype {bytes(info['datatype']).hex()} is not H5T_STD_U16LE")
    if info["layout_class"] != 2:
        fail_value("data is not chunked")
    cf, cc = geom["chunk_frames"], geom["chunk_channels"]
    if tuple(info["chunk_shape"]) != (cf, cc) or info["element_size"] != 2:
        fail_value(f"chunk shape {info['chunk_shape']} element {info['element_size']} != ({cf}, {cc}) x 2")
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        fail_value(f"filter pipeline {filters} is not deflate level {DEFLATE_LEVEL} alone")
    attrs = info["attributes"]
    conversion = attrs.get("conversion")
    if conversion == LOW_GAIN:
        fail_value("low-gain recording (6.294e-06 V/code) must not be mixed in")
    if conversion != HIGH_GAIN or attrs.get("offset") != 0.0 or attrs.get("unit") != "volts":
        fail_value(f"data attributes conversion={conversion} offset={attrs.get('offset')} unit={attrs.get('unit')}")
    rate_attrs = h5.dataset(h5.resolve(RATE_PATH))["attributes"]
    if rate_attrs.get("rate") != RATE or rate_attrs.get("unit") != "seconds":
        fail_value(f"starting_time rate={rate_attrs.get('rate')} unit={rate_attrs.get('unit')}")
    if frames < cf or channels < cc * geom["channel_chunks"]:
        fail_value(f"recording {shape} smaller than the fixed window")
    grid = {}
    for item in h5.chunks(int(info["chunk_btree"]), 2):
        key = tuple(item["offsets"])
        if key in grid:
            fail_value(f"duplicate chunk {key}")
        if item["filter_mask"] != 0 or item["stored_bytes"] <= 0:
            fail_value(f"chunk {key} skipped a filter or is empty")
        grid[key] = (int(item["address"]), int(item["stored_bytes"]))
    want = {(t, c, 0) for t in range(0, frames, cf) for c in range(0, channels, cc)}
    if set(grid) != want:
        fail_value(f"chunk grid has {len(grid)} chunks, expected {len(want)} "
                   f"(missing={sorted(want - set(grid))[:3]} extra={sorted(set(grid) - want)[:3]})")
    targets = [grid[(0, k * cc, 0)] for k in range(geom["channel_chunks"])]
    return {"frames": frames, "channels": channels, "conversion": conversion, "rate": rate_attrs["rate"],
            "grid_chunks": len(grid), "chunks": targets}


def check_layout_pins(layout: dict, row: dict) -> None:
    got = (layout["frames"], layout["channels"], layout["chunks"])
    want = (row["frames"], row["channels"], row["chunks"])
    if got != want:
        raise ValueError(f"{row['label']}: walked layout {got} != pinned {want}")
    for address, stored in layout["chunks"]:
        if address + stored > row["size"]:
            raise ValueError(f"{row['label']}: chunk beyond end of file")


def walk_row(download_dir: Path, row: dict) -> dict:
    store = H.BlockStore(session_dir(download_dir, row) / "meta", row["size"])
    layout = read_layout(H.H5File(store, row["size"]))
    check_layout_pins(layout, row)
    return layout


def meta_plan(download_dir: Path, recipe_dir: Path, quiet: bool = False) -> int:
    rows = load_selection(recipe_dir)
    requests, ranges = [], []
    for row in rows:
        try:
            walk_row(download_dir, row)
        except H.MissingBlock as missing:
            start, end = H.BlockStore(Path("."), row["size"]).block_span(missing.index)
            requests.append([row["asset_id"], missing.index, start, end - 1, row["url"], row["size"], row["etag"]])
            continue
        for index, (address, stored) in enumerate(row["chunks"]):
            local = chunk_path(download_dir, row, index).relative_to(download_dir)
            ranges.append([row["asset_id"], index, address, address + stored - 1, row["url"], row["size"],
                           row["etag"], str(local)])
    if requests:
        write_tsv(download_dir / "block_requests.tsv",
                  ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "data_ranges.tsv",
              ["asset_id", "chunk", "start", "end", "url", "total", "etag", "local_path"], ranges)
    if not quiet:
        total = sum(r[3] - r[2] + 1 for r in ranges)
        print(f"meta-plan ok recordings={len(rows)} chunks={len(ranges)} compressed_bytes={total}")
    return 0


def write_tsv(path: Path, header: list[str], rows: list[list]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    tmp.replace(path)


# ------------------------------------------------------------ inflation
def assemble_payloads(payloads: list[bytes], geom: dict = GEOM) -> bytes:
    """Inflate each (frames x 64) chunk exactly and emit the electrodes back to back."""
    cf, cc = geom["chunk_frames"], geom["chunk_channels"]
    out = array("H")
    for payload in payloads:
        data = H.inflate_exact(payload, cf * cc * 2)  # raises unless exactly 10,000,000 bytes
        values = array("H")
        values.frombytes(data)
        if sys.byteorder != "little":
            values.byteswap()
        for column in range(cc):
            out.extend(values[column::cc])
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def assemble(download_dir: Path, row: dict) -> tuple[bytes, list[str]]:
    payloads, digests = [], []
    for index, (_, stored) in enumerate(row["chunks"]):
        payload = chunk_path(download_dir, row, index).read_bytes()
        if len(payload) != stored:
            fail(f"{row['label']} chunk {index}: {len(payload)} bytes, expected {stored}")
        digests.append(hashlib.sha256(payload).hexdigest())
        payloads.append(payload)
    try:
        return assemble_payloads(payloads), digests
    except ValueError as exc:
        fail(f"{row['label']}: {exc}")


def value_policy(data: bytes, label: str, geom: dict = GEOM) -> dict:
    """Value policy shared by inventory and build (verify re-implements it differently).

    Every uint16 code is a valid sample (no sentinel, no missing value); nothing is
    dropped. Fatal: a code above 1023 (outside the 10-bit ADC), fewer than 20
    distinct codes, one code covering >= 80% of the sample, or more than 64 of the
    128 electrodes constant or touching a rail (code 0 or 1023). Constant/rail and
    per-electrode fill (>= 80%) electrodes are counted and recorded in the index.
    """
    frames = geom["chunk_frames"]
    electrodes = geom["chunk_channels"] * geom["channel_chunks"]
    values = array("H")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != frames * electrodes:
        fail(f"{label}: {len(values)} values, expected {frames * electrodes}")
    histogram = collections.Counter(values)
    n = len(values)
    lo, hi = min(histogram), max(histogram)
    if hi > ADC_MAX:
        fail(f"{label}: code {hi} above the 10-bit ADC range")
    if len(histogram) < MIN_DISTINCT:
        fail(f"{label}: only {len(histogram)} distinct codes")
    mode_count = max(histogram.values())
    mode_code = min(k for k, c in histogram.items() if c == mode_count)  # ties: lowest code
    if mode_count / n >= FILL_FATAL:
        fail(f"{label}: code {mode_code} fills {mode_count / n:.3f} of the sample")
    constant, rail, filled, ranges, steps = [], [], [], [], 0
    for e in range(electrodes):
        trace = values[e * frames : (e + 1) * frames]
        th = collections.Counter(trace)
        tmin, tmax = min(th), max(th)
        if len(th) == 1:
            constant.append(e)
        if tmin == 0 or tmax == ADC_MAX:
            rail.append(e)
        if th.most_common(1)[0][1] / frames >= FILL_FATAL:
            filled.append(e)
        ranges.append(tmax - tmin)
        steps += sum(1 for a, b in zip(trace, trace[1:]) if a != b)
    flagged = sorted(set(constant) | set(rail))
    if len(flagged) > MAX_FLAGGED_ELECTRODES:
        fail(f"{label}: {len(flagged)} electrodes constant or at a rail")
    entropy = -sum(c / n * math.log2(c / n) for c in histogram.values())
    ranges.sort()
    return {
        "min": lo,
        "max": hi,
        "distinct_values": len(histogram),
        "entropy_bits": round(entropy, 4),
        "mode_code": mode_code,
        "mode_share": round(mode_count / n, 6),
        "constant_electrodes": constant,
        "rail_electrodes": rail,
        "fill80_electrodes": filled,
        "electrode_range_min": ranges[0],
        "electrode_range_median": ranges[len(ranges) // 2],
        "electrode_range_max": ranges[-1],
        "changed_step_fraction": round(steps / (electrodes * (frames - 1)), 6),
    }


def inventory(download_dir: Path, recipe_dir: Path) -> None:
    rows = load_selection(recipe_dir)
    if meta_plan(download_dir, recipe_dir, quiet=True) != 0:
        fail("metadata incomplete")
    records = []
    for row in rows:
        data, digests = assemble(download_dir, row)
        stats = value_policy(data, row["label"])
        for index, digest in enumerate(digests):
            address, stored = row["chunks"][index]
            records.append([row["asset_id"], row["label"], index, address, stored, digest])
        print(f"inventory ok {row['label']} min={stats['min']} max={stats['max']} distinct={stats['distinct_values']} "
              f"H0={stats['entropy_bits']} mode={stats['mode_share']} constant={len(stats['constant_electrodes'])} "
              f"rail={len(stats['rail_electrodes'])} fill80={len(stats['fill80_electrodes'])}")
    write_tsv(download_dir / "range_sha256.tsv",
              ["asset_id", "label", "chunk", "address", "stored_bytes", "sha256"], records)


# ------------------------------------------------------------------ build
def build(download_dir: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_selection(recipe_dir)
    check_metadata(download_dir, recipe_dir)
    if meta_plan(download_dir, recipe_dir, quiet=True) != 0:
        fail("metadata blocks missing; run download.sh first")
    layouts = {row["asset_id"]: walk_row(download_dir, row) for row in rows}
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for directory in (out_dir, index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    pinned = {}
    with (download_dir / "range_sha256.tsv").open(newline="") as handle:
        for rec in csv.DictReader(handle, delimiter="\t"):
            pinned[(rec["asset_id"], int(rec["chunk"]))] = rec["sha256"]
    electrodes = GEOM["chunk_channels"] * GEOM["channel_chunks"]
    frames = GEOM["chunk_frames"]
    index_rows, sample_hashes = [], set()
    for row in rows:
        data, digests = assemble(download_dir, row)
        for index, digest in enumerate(digests):
            if pinned.get((row["asset_id"], index)) != digest:
                fail(f"{row['label']} chunk {index}: sha256 differs from download inventory")
        stats = value_policy(data, row["label"])
        sample = out_dir / f"{row['label']}.bin"
        tmp = sample.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(sample)
        digest = hashlib.sha256(data).hexdigest()
        if digest in sample_hashes:
            fail(f"{row['label']}: duplicate sample")
        sample_hashes.add(digest)
        layout = layouts[row["asset_id"]]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(data) // 2,
            "shape": [electrodes, frames],
            "axes": ["electrode", "frame"],
            "electrodes": electrodes,
            "electrode_columns": [0, electrodes - 1],
            "frames": frames,
            "frame_start": 0,
            "sampling_rate_hz": layout["rate"],
            "conversion_volts_per_code": layout["conversion"],
            "recording_frames": layout["frames"],
            "recording_channels": layout["channels"],
            "recording_hdf5_chunks": layout["grid_chunks"],
            "asset_id": row["asset_id"],
            "asset_path": row["path"],
            "source_field": DATA_PATH,
            "hdf5_chunks": [f"0.{k}" for k in range(GEOM["channel_chunks"])],
            "chunk_sha256": digests,
            "sha256": digest,
            **stats,
        })
        print(f"built {SERIES_ID}/{row['label']}.bin bytes={len(data)} min={stats['min']} max={stats['max']} "
              f"H0={stats['entropy_bits']} constant={len(stats['constant_electrodes'])} rail={len(stats['rail_electrodes'])}")
    index_rows.sort(key=lambda r: r["sample_path"])
    tmp = index_dir / "samples.jsonl.part"
    with tmp.open("w") as handle:
        for rec in index_rows:
            handle.write(json.dumps(rec, sort_keys=True) + "\n")
    tmp.replace(index_dir / "samples.jsonl")
    totals = {"sample_count": len(index_rows),
              "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
              "value_count": sum(r["value_count"] for r in index_rows),
              "constant_electrodes": sum(len(r["constant_electrodes"]) for r in index_rows),
              "rail_electrodes": sum(len(r["rail_electrodes"]) for r in index_rows),
              "fill80_electrodes": sum(len(r["fill80_electrodes"]) for r in index_rows)}
    (filtered_dir / "ingest_stats.json").write_text(json.dumps({"series": {SERIES_ID: totals}}, indent=1, sort_keys=True) + "\n")
    print(f"series {SERIES_ID} " + " ".join(f"{k}={v}" for k, v in sorted(totals.items())))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check-metadata", "meta-plan", "inventory", "build"])
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "check-metadata":
            check_metadata(args.download_dir, args.recipe_dir)
        elif args.command == "meta-plan":
            return meta_plan(args.download_dir, args.recipe_dir)
        elif args.command == "inventory":
            inventory(args.download_dir, args.recipe_dir)
        else:
            if args.data_root is None:
                fail("build needs --data-root")
            build(args.download_dir, args.recipe_dir, args.data_root)
    except ValueError as exc:
        fail(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
