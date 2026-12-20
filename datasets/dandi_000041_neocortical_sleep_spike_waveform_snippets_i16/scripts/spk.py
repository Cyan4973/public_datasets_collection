#!/usr/bin/env python3
"""DANDI:000041 spike-waveform snippets: metadata checks, HDF5 walk, inventory and build.

Pure standard library. The parser never touches the network: download.sh
fetches every byte with curl (scripts/range_lib.sh) and re-runs the
sub-commands below until they stop asking for more blocks.

Sub-commands (all take --download-dir and --recipe-dir; build also takes --data-root):

  check-metadata  live license/version/listing/asset records == selection.tsv
  meta-plan       walk each pinned NWB file over cached 64 KiB blocks down to
                  /processing/ecephys/SpikeWaveforms<k>/data, validate it and its
                  chunk B-tree against selection.tsv; exit 3 with
                  block_requests.tsv when blocks are missing, else write
                  data_ranges.tsv (one row per HDF5 chunk)
  inventory       inflate every fetched chunk with exact framing, apply the value
                  policy, record the SHA-256 of every compressed range
  build           emit one raw little-endian int16 sample per shank array plus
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

DATASET_ID = "dandi_000041_neocortical_sleep_spike_waveform_snippets_i16"
DANDISET = "DANDI:000041"
VERSION = "0.261104.0300"
DANDISET_NAME = "Network Homeostasis and State Dynamics of Neocortical Sleep"
LICENSE = ["spdx:CC-BY-4.0"]
ASSET_COUNT = 22
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"

CONVERSION = 3.814697265625e-07  # volts per int16 code (= 2**-18 * 0.1)
CHANNELS = 8
SNIPPET = 32
ROW_BYTES = CHANNELS * SNIPPET * 2  # one spike = 8 channels x 32 samples x int16
MAX_CHUNK_ROWS = 131072
# H5T_STD_I16LE datatype message: class 0 (fixed-point) version 1,
# little-endian, signed, size 2, bit offset 0, precision 16.
H5T_STD_I16LE = bytes.fromhex("10080000020000000000100000000000")
DEFLATE_LEVEL = 4
MIN_SPIKES = 10000
MAX_OFF_LATTICE = 1e-5  # lattice4 sessions: tolerated share of glitch codes off the x4 lattice
MAX_SAMPLE_BYTES = 150_000_000
MAX_EXTRA_ARRAYS = 2  # per session, beyond the smallest eligible array
MAX_EXTRA_BYTES = 60_000_000
SERIES = {
    "lattice4": "spike_waveform_snippets_lattice4_i16",
    "lattice1": "spike_waveform_snippets_lattice1_i16",
}
DESCRIPTION_RE = r"waveforms of all spikes detected on shank{k}, from the \.spk\.{k} file(, by way of the earlier DANDI file)?"

SELECTION_FIELDS = ["series", "asset_id", "path", "subject", "session", "blob_id", "size", "etag",
                    "sha256", "shank", "spikes", "chunk_rows", "n_chunks", "chunks", "description"]


class Missing(Exception):
    pass


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------- selection
def load_selection(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "selection.tsv"
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames != SELECTION_FIELDS:
            fail(f"selection.tsv header {reader.fieldnames} != {SELECTION_FIELDS}")
        rows = list(reader)
    if not rows:
        fail("selection.tsv is empty")
    seen_arrays = set()
    for row in rows:
        if row["series"] not in SERIES:
            fail(f"unknown series {row['series']!r}")
        for key in ("size", "shank", "spikes", "chunk_rows", "n_chunks"):
            row[key] = int(row[key])
        # 1-3 shank arrays per session may be selected; one array never twice.
        if (row["asset_id"], row["shank"]) in seen_arrays:
            fail(f"asset {row['asset_id']} shank {row['shank']} selected twice")
        seen_arrays.add((row["asset_id"], row["shank"]))
        chunks = []
        for item in row["chunks"].split(";"):
            element, address, stored = (int(part) for part in item.split(":"))
            chunks.append((element, address, stored))
        row["chunks"] = chunks
        if len(chunks) != row["n_chunks"]:
            fail(f"{row['session']}: n_chunks mismatch")
        expected_rows = min(row["spikes"], MAX_CHUNK_ROWS)
        if row["chunk_rows"] != expected_rows:
            fail(f"{row['session']}: chunk_rows {row['chunk_rows']} != {expected_rows}")
        if [c[0] for c in chunks] != list(range(0, row["spikes"], row["chunk_rows"])):
            fail(f"{row['session']}: chunk grid does not tile the spike axis")
        if row["spikes"] < MIN_SPIKES or row["spikes"] * ROW_BYTES > MAX_SAMPLE_BYTES:
            fail(f"{row['session']}: {row['spikes']} spikes outside the selection rule")
        if not re.fullmatch(DESCRIPTION_RE.format(k=row["shank"]), row["description"]):
            fail(f"{row['session']}: unexpected pinned description {row['description']!r}")
        row["url"] = blob_url(row["blob_id"])
        row["label"] = f"{row['session']}_shank{row['shank']}"
    # Selection rule: the smallest eligible array of a session (<= MAX_SAMPLE_BYTES,
    # checked above) plus at most MAX_EXTRA_ARRAYS more of <= MAX_EXTRA_BYTES each.
    for asset in dict.fromkeys(row["asset_id"] for row in rows):
        sizes = sorted(row["spikes"] * ROW_BYTES for row in rows if row["asset_id"] == asset)
        if len(sizes) > 1 + MAX_EXTRA_ARRAYS or any(size > MAX_EXTRA_BYTES for size in sizes[1:]):
            fail(f"asset {asset}: array sizes {sizes} break the selection rule")
    return rows


def blob_url(blob: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", blob):
        fail(f"bad blob id {blob!r}")
    return f"{S3_PREFIX}{blob[0:3]}/{blob[3:6]}/{blob}"


def session_dir(download_dir: Path, row: dict) -> Path:
    return download_dir / "sessions" / row["asset_id"]


def chunk_path(download_dir: Path, row: dict, index: int) -> Path:
    return session_dir(download_dir, row) / f"shank{row['shank']}_chunk{index:02d}.zlib"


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
        subjects = [p for p in record.get("wasAttributedTo", []) if p.get("schemaKey") == "Participant"]
        if len(subjects) != 1 or subjects[0].get("identifier") != row["subject"]:
            fail(f"asset {row['asset_id']} participant differs from {row['subject']}")
        if not subjects[0].get("species", {}).get("name", "").startswith("Rattus norvegicus"):
            fail(f"asset {row['asset_id']} species is {subjects[0].get('species')}")
    print(f"check-metadata ok version={VERSION} license={LICENSE[0]} assets={ASSET_COUNT} selected={len(rows)}")


# ------------------------------------------------------------- HDF5 walk
def read_layout(h5: H.H5File, shank: int, max_chunk_rows: int = MAX_CHUNK_ROWS) -> dict:
    """Walk to /processing/ecephys/SpikeWaveforms<shank>/data and validate it strictly."""
    group_path = f"/processing/ecephys/SpikeWaveforms{shank}"
    group = h5.resolve(group_path)
    gattrs = h5.attributes(h5.messages(group))
    if gattrs.get("neurodata_type") != "SpikeEventSeries" or gattrs.get("namespace") != "core":
        fail_value(f"{group_path} is {gattrs.get('namespace')}:{gattrs.get('neurodata_type')}")
    description = gattrs.get("description")
    if not isinstance(description, str) or not re.fullmatch(DESCRIPTION_RE.format(k=shank), description):
        fail_value(f"{group_path} description {description!r}")
    info = h5.dataset(h5.resolve(group_path + "/data"))
    shape = tuple(info["shape"])
    if len(shape) != 3 or shape[1] != CHANNELS or shape[2] != SNIPPET or shape[0] <= 0:
        fail_value(f"data shape {shape} is not (n, {CHANNELS}, {SNIPPET})")
    if bytes(info["datatype"]) != H5T_STD_I16LE:
        fail_value(f"data datatype {bytes(info['datatype']).hex()} is not H5T_STD_I16LE")
    if info["layout_class"] != 2:
        fail_value("data is not chunked")
    chunk_shape = tuple(info["chunk_shape"])
    chunk_rows = min(shape[0], max_chunk_rows)
    if chunk_shape != (chunk_rows, CHANNELS, SNIPPET) or info["element_size"] != 2:
        fail_value(f"chunk shape {chunk_shape} element {info['element_size']}")
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        fail_value(f"filter pipeline {filters} is not deflate level {DEFLATE_LEVEL} alone")
    attrs = info["attributes"]
    if attrs.get("conversion") != CONVERSION or attrs.get("offset") != 0.0 or attrs.get("unit") != "volts":
        fail_value(f"data attributes conversion={attrs.get('conversion')} offset={attrs.get('offset')} unit={attrs.get('unit')}")
    entries = h5.chunks(int(info["chunk_btree"]), 3)
    grid = sorted(entries, key=lambda item: item["offsets"])
    want = [(start, 0, 0, 0) for start in range(0, shape[0], chunk_rows)]
    if [tuple(item["offsets"]) for item in grid] != want:
        fail_value(f"chunk grid {[item['offsets'] for item in grid]} != {want}")
    chunks = []
    for item in grid:
        if item["filter_mask"] != 0 or item["stored_bytes"] <= 0:
            fail_value(f"chunk {item} skipped a filter or is empty")
        chunks.append((int(item["offsets"][0]), int(item["address"]), int(item["stored_bytes"])))
    return {"spikes": shape[0], "chunk_rows": chunk_rows, "chunks": chunks, "description": description}


def fail_value(message: str) -> None:
    raise ValueError(message)


def check_layout_pins(layout: dict, row: dict) -> None:
    got = (layout["spikes"], layout["chunk_rows"], layout["chunks"], layout["description"])
    want = (row["spikes"], row["chunk_rows"], row["chunks"], row["description"])
    if got != want:
        raise ValueError(f"{row['label']}: walked layout {got} != pinned {want}")
    for _, address, stored in layout["chunks"]:
        if address + stored > row["size"]:
            raise ValueError(f"{row['label']}: chunk beyond end of file")


def walk_row(download_dir: Path, row: dict, block_size: int = H.BLOCK_SIZE) -> dict:
    store = H.BlockStore(session_dir(download_dir, row) / "meta", row["size"], block_size)
    layout = read_layout(H.H5File(store, row["size"]), row["shank"])
    check_layout_pins(layout, row)
    return layout


def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    rows = load_selection(recipe_dir)
    requests, ranges = [], []
    for row in rows:
        try:
            layout = walk_row(download_dir, row)
        except H.MissingBlock as missing:
            start, end = H.BlockStore(Path("."), row["size"]).block_span(missing.index)
            requests.append([row["asset_id"], missing.index, start, end - 1, row["url"], row["size"], row["etag"]])
            continue
        for index, (_, address, stored) in enumerate(layout["chunks"]):
            local = chunk_path(download_dir, row, index).relative_to(download_dir)
            ranges.append([row["asset_id"], index, address, address + stored - 1, row["url"], row["size"],
                           row["etag"], str(local)])
    if requests:
        # Several shanks of one file can miss the same block; request it once.
        requests = [list(key) for key in dict.fromkeys(tuple(r) for r in requests)]
        write_tsv(download_dir / "block_requests.tsv",
                  ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "data_ranges.tsv",
              ["asset_id", "chunk", "start", "end", "url", "total", "etag", "local_path"], ranges)
    total = sum(r[3] - r[2] + 1 for r in ranges)
    print(f"meta-plan ok samples={len(rows)} chunks={len(ranges)} compressed_bytes={total}")
    return 0


def write_tsv(path: Path, header: list[str], rows: list[list]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    tmp.replace(path)


# ------------------------------------------------------------ inflation
def assemble(download_dir: Path, row: dict) -> tuple[bytes, list[str]]:
    """Inflate every chunk with exact framing and return (sample bytes, chunk sha256s)."""
    out = bytearray()
    digests = []
    chunk_bytes = row["chunk_rows"] * ROW_BYTES
    for index, (element, _, stored) in enumerate(row["chunks"]):
        payload = chunk_path(download_dir, row, index).read_bytes()
        if len(payload) != stored:
            fail(f"{row['label']} chunk {index}: {len(payload)} bytes, expected {stored}")
        digests.append(hashlib.sha256(payload).hexdigest())
        try:
            data = H.inflate_exact(payload, chunk_bytes)
        except ValueError as exc:
            fail(f"{row['label']} chunk {index}: {exc}")
        valid = min(row["chunk_rows"], row["spikes"] - element) * ROW_BYTES
        if data[valid:].strip(b"\0"):
            fail(f"{row['label']} chunk {index}: nonzero bytes in the HDF5 edge-chunk padding")
        out += data[:valid]
    if len(out) != row["spikes"] * ROW_BYTES:
        fail(f"{row['label']}: assembled {len(out)} bytes")
    return bytes(out), digests


NOT_X4 = bytes(b for b in range(256) if b % 4)
X4 = bytes(b for b in range(256) if b % 4 == 0)
EVEN = bytes(b for b in range(256) if b % 2 == 0)


def value_policy(data: bytes, row: dict) -> dict:
    """Value policy shared by inventory and build (verify re-implements it differently).

    Every int16 code is a valid sample (no sentinel, no missing value); codes are
    kept as stored, including the rare off-lattice glitch codes of lattice4
    sessions. Enforced: the session's lattice (lattice4: at most 1e-5 of the codes
    off the x4 lattice; lattice1: odd codes 40-60% and codes off the x4 lattice
    65-85%), a non-degenerate
    distribution (>= 200 distinct codes, every one of the 8 channels non-constant),
    and a snippet-aligned negative trough (channel-mean waveform minimum at
    samples 10-20 over the first 2,000 spikes).
    """
    low = data[0::2]
    off_x4 = len(low.translate(None, X4))
    if row["series"] == "lattice4":
        if off_x4 > MAX_OFF_LATTICE * len(low):
            fail(f"{row['label']}: {off_x4} codes off the x4 lattice in a lattice4 session")
    else:
        odd = len(low.translate(None, EVEN)) / len(low)
        if not 0.40 <= odd <= 0.60 or not 0.65 <= off_x4 / len(low) <= 0.85:
            fail(f"{row['label']}: odd-code share {odd:.3f}, off-x4 share {off_x4 / len(low):.3f} in a lattice1 session")
    values = array("h")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    histogram = collections.Counter(values)
    n = len(values)
    if len(histogram) < 200:
        fail(f"{row['label']}: only {len(histogram)} distinct codes")
    lo, hi = min(histogram), max(histogram)
    entropy = -sum(c / n * math.log2(c / n) for c in histogram.values())
    head = min(row["spikes"], 2000)
    mean = [0.0] * SNIPPET
    for channel in range(CHANNELS):
        seen = set()
        for spike in range(head):
            base = (spike * CHANNELS + channel) * SNIPPET
            snippet = values[base : base + SNIPPET]
            seen.update(snippet)
            for t in range(SNIPPET):
                mean[t] += snippet[t]
        if len(seen) < 2:
            fail(f"{row['label']}: channel {channel} is constant over the first {head} spikes")
    mean = [m / (head * CHANNELS) for m in mean]
    trough = min(range(SNIPPET), key=lambda t: mean[t])
    if not 10 <= trough <= 20 or mean[trough] >= 0:
        fail(f"{row['label']}: channel-mean trough at sample {trough} ({mean[trough]:.1f})")
    return {
        "min": lo,
        "max": hi,
        "distinct_values": len(histogram),
        "x4_off_codes": off_x4,
        "zero_fraction": round(histogram.get(0, 0) / n, 6),
        "abs_gt_127_fraction": round(sum(c for v, c in histogram.items() if abs(v) > 127) / n, 6),
        "entropy_bits": round(entropy, 4),
        "mean_trough_sample": trough,
        "mean_trough_code": round(mean[trough], 2),
    }


def inventory(download_dir: Path, recipe_dir: Path) -> None:
    rows = load_selection(recipe_dir)
    if meta_plan(download_dir, recipe_dir) != 0:
        fail("metadata incomplete")
    records = []
    for row in rows:
        data, digests = assemble(download_dir, row)
        stats = value_policy(data, row)
        for index, digest in enumerate(digests):
            element, address, stored = row["chunks"][index]
            records.append([row["asset_id"], row["label"], index, address, stored, digest])
        print(f"inventory ok {row['label']} series={row['series']} spikes={row['spikes']} "
              f"min={stats['min']} max={stats['max']} distinct={stats['distinct_values']} H0={stats['entropy_bits']}")
    write_tsv(download_dir / "range_sha256.tsv",
              ["asset_id", "label", "chunk", "address", "stored_bytes", "sha256"], records)


# ------------------------------------------------------------------ build
def build(download_dir: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_selection(recipe_dir)
    check_metadata(download_dir, recipe_dir)
    if meta_plan(download_dir, recipe_dir) != 0:
        fail("metadata blocks missing; run download.sh first")
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for directory in (index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for series_id in SERIES.values():
        out = samples_root / series_id
        out.mkdir(parents=True, exist_ok=True)
        for stale in out.glob("*.bin"):
            stale.unlink()
    pinned = {}
    sha_file = download_dir / "range_sha256.tsv"
    if sha_file.is_file():
        with sha_file.open(newline="") as handle:
            for rec in csv.DictReader(handle, delimiter="\t"):
                pinned[(rec["asset_id"], rec["label"], int(rec["chunk"]))] = rec["sha256"]
    index_rows, sample_hashes = [], set()
    for row in rows:
        data, digests = assemble(download_dir, row)
        for index, digest in enumerate(digests):
            if pinned and pinned.get((row["asset_id"], row["label"], index)) != digest:
                fail(f"{row['label']} chunk {index}: sha256 differs from download inventory")
        stats = value_policy(data, row)
        series_id = SERIES[row["series"]]
        sample = samples_root / series_id / f"{row['label']}.bin"
        tmp = sample.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(sample)
        digest = hashlib.sha256(data).hexdigest()
        if digest in sample_hashes:
            fail(f"{row['label']}: duplicate sample")
        sample_hashes.add(digest)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": series_id,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(data) // 2,
            "shape": [row["spikes"], CHANNELS, SNIPPET],
            "axes": ["spike", "channel", "sample"],
            "channels": CHANNELS,
            "snippet_samples": SNIPPET,
            "spikes": row["spikes"],
            "conversion_volts_per_code": CONVERSION,
            "lattice": 4 if row["series"] == "lattice4" else 1,
            "asset_id": row["asset_id"],
            "asset_path": row["path"],
            "subject": row["subject"],
            "session": row["session"],
            "shank": row["shank"],
            "source_field": f"/processing/ecephys/SpikeWaveforms{row['shank']}/data",
            "hdf5_chunks": len(row["chunks"]),
            "chunk_sha256": digests,
            "sha256": digest,
            **stats,
        })
        print(f"built {series_id}/{row['label']}.bin spikes={row['spikes']} bytes={len(data)} "
              f"min={stats['min']} max={stats['max']} H0={stats['entropy_bits']}")
    index_rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    tmp = index_dir / "samples.jsonl.part"
    with tmp.open("w") as handle:
        for rec in index_rows:
            handle.write(json.dumps(rec, sort_keys=True) + "\n")
    tmp.replace(index_dir / "samples.jsonl")
    totals = {}
    for rec in index_rows:
        entry = totals.setdefault(rec["series_id"], {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        entry["sample_count"] += 1
        entry["total_size_bytes"] += rec["sample_size_bytes"]
        entry["value_count"] += rec["value_count"]
    (filtered_dir / "ingest_stats.json").write_text(json.dumps({"series": totals}, indent=1, sort_keys=True) + "\n")
    for series_id, entry in sorted(totals.items()):
        print(f"series {series_id} samples={entry['sample_count']} bytes={entry['total_size_bytes']} values={entry['value_count']}")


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
