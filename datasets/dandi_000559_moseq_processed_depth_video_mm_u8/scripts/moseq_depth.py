#!/usr/bin/env python3
"""DANDI:000559 (Markowitz et al. 2023, Datta lab) MoSeq processed depth video, one uint8 sample per session.

Subcommands (all offline; network I/O is done by download.sh with curl):

  check-metadata  validate the live dandiset version JSON (identity, license,
                  access, asset count) and every pinned asset's JSON (path,
                  size, dandi-etag, sha2-256, blob URL)
  meta-plan       walk the HDF5 metadata of every pinned NWB file from cached
                  64 KiB blocks; exit 3 with block_requests.tsv when a block is
                  missing, else check every structural pin (extraction
                  parameters, DepthImageSeries attributes, dtype, shape,
                  chunking, deflate level, prefix chunk addresses) and write
                  span_ranges.tsv (the prefix chunks coalesced into a few exact
                  byte spans per session)
  inventory       cut every prefix chunk out of its fetched span, inflate it to
                  exactly one [chunk_t, 5, 5] uint8 chunk, record its SHA-256
                  and reject values above the pinned max_height
  build           reassemble the 256 spatial tiles of the chunk row(s) covering
                  frames 0-2999 into frame-major [3000, 80, 80] order and write
                  one raw uint8 sample per session

Material: /processing/behavior/moseq_extract_group/processed_depth_video/data,
an ndx-depth-moseq DepthImageSeries (unit 'millimeters', conversion 1.0): the
moseq2-extract output of a top-down depth camera, i.e. an 80x80 px crop centred
on the mouse and rotated to its heading, each pixel the height above the arena
floor in mm (heights below min_height are 0, heights clipped at max_height).

Sample boundary: the first PREFIX_FRAMES = 3000 frames (100.0 s at 30 fps) of
one session, all 80x80 pixels. A whole session (~54,000-81,000 frames,
~345-520 MB) is too large for the family budget, so each sample is a fixed-
length, coherent bounded prefix of one session. The files are chunked
[chunk_t, 5, 5] with a per-file chunk_t (h5py auto-chunking, about ceil(T/16):
3,372-5,062 frames), so the recipe fetches only the chunk row(s) whose time
range intersects frames 0-2999 (normally just time row 0) and crops to 3000.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000559_moseq_processed_depth_video_mm_u8"
SERIES_ID = "moseq_processed_depth_mm_u8"
DANDISET = "000559"
VERSION = "0.261113.1911"
DANDISET_NAME = "Spontaneous behaviour is structured by reinforcement without explicit reward"
LICENSE = "spdx:CC-BY-4.0"
EXPECTED_ASSET_COUNT = 4425

PDV_PATH = "/processing/behavior/moseq_extract_group/processed_depth_video"
PARAM_PATH = "/processing/behavior/moseq_extract_group/parameters"
PDV_DESCRIPTION = "3D array of depth frames (nframes x w x h, in mm)"
# H5T_STD_U8LE datatype message: class 0 (fixed-point) version 1, unsigned,
# size 1, bit offset 0, precision 8.
H5T_STD_U8LE = bytes.fromhex("10000000010000000000080000000000")
PREFIX_FRAMES = 3000
TILE = 5
SIDE = 80
FRAME = SIDE * SIDE
SAMPLE_VALUES = PREFIX_FRAMES * FRAME
DEFLATE_LEVEL = 4
# moseq2-extract parameters every kept session must carry exactly (attributes
# of the MoSeqExtractParameterGroup; integers are stored as integer attributes).
PARAM_PINS = {
    "neurodata_type": "MoSeqExtractParameterGroup",
    "crop_size_height": 80,
    "crop_size_width": 80,
    "max_height": 100,
    "min_height": 10,
    "fps": 30,
    "frame_dtype": "uint8",
}
MAX_HEIGHT = 100
# The prefix chunks lie in a few contiguous runs of the file; runs closer than
# SPAN_GAP bytes are fetched as one span (the bytes in the gaps, other chunks
# or B-tree nodes, are discarded).
SPAN_GAP = 262144
# Drop rule shared with verify_depth.py: a session prefix is kept only if at
# least 1% of its values are nonzero (the mouse is in the crop) and it holds at
# least 20 distinct values. Dropped sessions are not replaced.
MIN_NONZERO_PER_MILLE = 10
MIN_DISTINCT = 20
BLOCK_SIZE = H.BLOCK_SIZE  # the self-test lowers this to exercise multi-block walks

SESSION_HEADER = ["order", "family", "subject_id", "asset_id", "path", "blob_url", "size_bytes", "dandi_etag",
                  "dandi_sha256", "nwb_identifier", "frames", "chunk_t", "distant_depth", "chunk_btree",
                  "meta_blocks"]
CHUNK_HEADER = ["asset_id", "t0", "y0", "x0", "address", "stored_bytes"]


def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        values = line.split("\t")
        if len(values) != len(header):
            raise ValueError(f"{path}: bad column count in {line[:80]!r}")
        rows.append(dict(zip(header, values)))
    return rows


def write_tsv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as handle:
        handle.write("\t".join(header) + "\n")
        for row in rows:
            handle.write("\t".join(str(value) for value in row) + "\n")
    tmp.replace(path)


def prefix_rows(chunk_t: int) -> list[int]:
    """Time offsets of the chunk rows that intersect frames [0, PREFIX_FRAMES)."""
    return list(range(0, PREFIX_FRAMES, chunk_t))


def load_pins(recipe_dir: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    chunks: dict[str, list[dict[str, str]]] = {}
    for row in read_tsv(recipe_dir / "chunks.tsv"):
        chunks.setdefault(row["asset_id"], []).append(row)
    if set(chunks) != {s["asset_id"] for s in sessions} or len(sessions) != len(chunks):
        raise ValueError("chunks.tsv and sessions.tsv disagree on the asset set")
    for s in sessions:
        aid = s["asset_id"]
        chunks[aid].sort(key=lambda r: (int(r["t0"]), int(r["y0"]), int(r["x0"])))
        want = len(prefix_rows(int(s["chunk_t"]))) * (SIDE // TILE) ** 2
        if len(chunks[aid]) != want:
            raise ValueError(f"{aid}: chunks.tsv lists {len(chunks[aid])} prefix chunks, expected {want}")
    return sessions, chunks


def sample_name(session: dict[str, str]) -> str:
    return f"{session['family']}_sub-{session['subject_id']}_{session['asset_id'][:8]}.u8"


# --------------------------------------------------------------------- HDF5
def prefix_chunks(f: H.H5File, btree: int, rank: int, limit: int) -> list[dict[str, object]]:
    """Leaf records of a v1 raw-data chunk B-tree whose first (time) offset is < limit.

    Keys are sorted lexicographically by chunk offset and key[i] <= every chunk
    of child[i] < key[i+1], so a child can hold such a chunk only if its key's
    time offset is < limit. Only those children are visited.
    """
    out: list[dict[str, object]] = []
    visited: set[int] = set()
    key_size = 8 + 8 * (rank + 1)

    def visit(node: int, expected_level: int | None) -> None:
        if node in visited:
            raise ValueError(f"cyclic chunk B-tree at {node}")
        visited.add(node)
        header = f.read(node, 24)
        if header[:4] != b"TREE" or header[4] != 1:
            raise ValueError(f"bad raw-data chunk B-tree node at {node}")
        level = header[5]
        if expected_level is not None and level != expected_level:
            raise ValueError(f"chunk B-tree level mismatch at {node}")
        entries = H.u16(header, 6)
        body = f.read(node + 24, entries * (key_size + 8) + key_size)
        previous = None
        for index in range(entries):
            base = index * (key_size + 8)
            stored, mask = struct.unpack_from("<II", body, base)
            offsets = struct.unpack_from("<" + "Q" * (rank + 1), body, base + 8)
            if previous is not None and offsets <= previous:
                raise ValueError(f"chunk B-tree keys not increasing at {node}")
            previous = offsets
            if offsets[0] >= limit:
                break  # sorted: no later child can hold a prefix chunk
            child = H.u64(body, base + key_size)
            if level:
                visit(child, level - 1)
            else:
                out.append({"offsets": tuple(offsets), "address": child,
                            "stored_bytes": stored, "filter_mask": mask})

    visit(btree, None)
    return out


def read_layout(f: H.H5File) -> dict[str, object]:
    """Check the extraction parameters and depth dataset, and list its prefix chunks.

    Raises H.MissingBlock when a metadata block is not cached and ValueError on
    any structural surprise.
    """
    identifier = f.scalar_string(f.resolve("/identifier"))
    params = f.attributes(f.messages(f.resolve(PARAM_PATH)))
    for key, want in PARAM_PINS.items():
        got = params.get(key)
        if type(got) is not type(want) or got != want:
            raise ValueError(f"extraction parameter {key}={params.get(key)!r}, expected {want!r}")
    pdv = f.resolve(PDV_PATH)
    attrs = f.attributes(f.messages(pdv))
    if attrs.get("neurodata_type") != "DepthImageSeries" or attrs.get("namespace") != "ndx-depth-moseq":
        raise ValueError(f"{PDV_PATH} is {attrs.get('namespace')}:{attrs.get('neurodata_type')}")
    if attrs.get("description") != PDV_DESCRIPTION:
        raise ValueError(f"unexpected processed_depth_video description {attrs.get('description')!r}")
    distant_depth = float(attrs.get("distant_depth"))
    links = f.group_links(pdv)
    if links.get("data") is None:
        raise ValueError(f"{PDV_PATH} lacks a data dataset")
    info = f.dataset(links["data"])
    shape = tuple(info["shape"])
    if len(shape) != 3 or shape[1:] != (SIDE, SIDE) or shape[0] < PREFIX_FRAMES:
        raise ValueError(f"processed_depth_video data has unexpected shape {shape}")
    dtype = bytes(info["datatype"])
    if dtype[:16] != H5T_STD_U8LE or any(dtype[16:]):
        raise ValueError(f"processed_depth_video data is not H5T_STD_U8LE ({dtype.hex()})")
    if info["layout_class"] != 2:
        raise ValueError(f"processed_depth_video layout class {info['layout_class']} is not chunked")
    chunk_shape = tuple(info["chunk_shape"])
    if len(chunk_shape) != 3 or chunk_shape[1:] != (TILE, TILE) or chunk_shape[0] < 1 \
            or int(info["element_size"]) != 1:
        raise ValueError(f"unexpected chunk geometry {info['chunk_shape']} element={info['element_size']}")
    chunk_t = int(chunk_shape[0])
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        raise ValueError(f"filter pipeline must be deflate level {DEFLATE_LEVEL} only, got {filters}")
    dattrs = info["attributes"]
    if (dattrs.get("unit") != "millimeters" or float(dattrs.get("conversion", -1)) != 1.0
            or float(dattrs.get("offset", -1)) != 0.0):
        raise ValueError(f"processed_depth_video data attributes changed: {dattrs}")
    btree = int(info["chunk_btree"])
    chunks = prefix_chunks(f, btree, 3, PREFIX_FRAMES)
    expected = {(t, y, x, 0) for t in prefix_rows(chunk_t) for y in range(0, SIDE, TILE) for x in range(0, SIDE, TILE)}
    offsets = [tuple(item["offsets"]) for item in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"prefix chunk grid mismatch: {len(offsets)} chunks vs {len(expected)} expected")
    prefix = []
    for item in sorted(chunks, key=lambda entry: entry["offsets"]):
        if int(item["filter_mask"]) != 0:
            raise ValueError("chunk skipped a filter (nonzero filter mask)")
        address, stored = int(item["address"]), int(item["stored_bytes"])
        if stored <= 0 or address == H.UNDEFINED_ADDRESS or address + stored > f.size:
            raise ValueError(f"chunk {item['offsets']} not allocated inside the file")
        prefix.append((int(item["offsets"][0]), int(item["offsets"][1]), int(item["offsets"][2]), address, stored))
    spans = sorted((a, a + s) for _, _, _, a, s in prefix)
    for (_, end), (start, _) in zip(spans, spans[1:]):
        if start < end:
            raise ValueError("prefix chunks overlap in the file")
    return {"identifier": identifier, "frames": shape[0], "chunk_t": chunk_t, "distant_depth": distant_depth,
            "chunk_btree": btree, "prefix": prefix}


def check_layout_against_pins(session: dict[str, str], pinned: list[dict[str, str]], layout: dict[str, object]) -> None:
    aid = session["asset_id"]
    if layout["identifier"] != session["nwb_identifier"]:
        raise ValueError(f"{aid}: NWB identifier {layout['identifier']!r} != pinned {session['nwb_identifier']!r}")
    for key in ("frames", "chunk_t", "chunk_btree"):
        if int(layout[key]) != int(session[key]):
            raise ValueError(f"{aid}: {key}={layout[key]} != pinned {session[key]}")
    if float(layout["distant_depth"]) != float(session["distant_depth"]):
        raise ValueError(f"{aid}: distant_depth changed")
    want = [(int(p["t0"]), int(p["y0"]), int(p["x0"]), int(p["address"]), int(p["stored_bytes"])) for p in pinned]
    if list(layout["prefix"]) != want:
        raise ValueError(f"{aid}: prefix chunk list differs from chunks.tsv")


def coalesce(pinned: list[dict[str, str]]) -> list[tuple[int, int]]:
    """Inclusive [start, end] byte spans covering every pinned chunk, merging gaps <= SPAN_GAP."""
    pieces = sorted((int(p["address"]), int(p["address"]) + int(p["stored_bytes"])) for p in pinned)
    spans: list[list[int]] = []
    for start, end in pieces:
        if spans and start - spans[-1][1] <= SPAN_GAP:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [(start, end - 1) for start, end in spans]


def span_file(download_dir: Path, aid: str, start: int, end: int) -> Path:
    return download_dir / "sessions" / aid / "spans" / f"span_{start:012d}_{end:012d}.bin"


def load_chunks(download_dir: Path, aid: str, pinned: list[dict[str, str]]) -> dict[tuple[int, int, int], bytes]:
    """Stored (still deflated) chunk payloads keyed by (t0, y0, x0), cut from the fetched spans."""
    spans = []
    for start, end in coalesce(pinned):
        path = span_file(download_dir, aid, start, end)
        data = path.read_bytes()
        if len(data) != end - start + 1:
            raise ValueError(f"{path.name}: {len(data)} bytes, expected {end - start + 1}")
        spans.append((start, end, data))
    out = {}
    for p in pinned:
        address, stored = int(p["address"]), int(p["stored_bytes"])
        for start, end, data in spans:
            if start <= address and address + stored - 1 <= end:
                out[(int(p["t0"]), int(p["y0"]), int(p["x0"]))] = data[address - start : address - start + stored]
                break
        else:
            raise ValueError(f"{aid}: chunk at {address} not covered by any span")
    return out


def assemble(tiles: dict[tuple[int, int, int], bytes], chunk_t: int) -> bytearray:
    """Frame-major [PREFIX_FRAMES, 80, 80] uint8 frames from inflated [chunk_t, 5, 5] tiles."""
    if sorted(tiles) != [(t, y, x) for t in prefix_rows(chunk_t)
                         for y in range(0, SIDE, TILE) for x in range(0, SIDE, TILE)]:
        raise ValueError("tile set is incomplete")
    out = bytearray(SAMPLE_VALUES)
    area = TILE * TILE
    for (t0, y0, x0), data in tiles.items():
        if len(data) != chunk_t * area:
            raise ValueError(f"tile ({t0},{y0},{x0}) holds {len(data)} bytes")
        valid = min(chunk_t, PREFIX_FRAMES - t0)  # frames past the prefix are not emitted
        for i in range(TILE):
            for j in range(TILE):
                # element [t, i, j] of the tile is pixel (y0+i, x0+j) of frame t0+t
                start = t0 * FRAME + (y0 + i) * SIDE + (x0 + j)
                out[start : start + valid * FRAME : FRAME] = data[i * TILE + j : i * TILE + j + valid * area : area]
    return out


def histogram(sample: bytes) -> list[int]:
    return [sample.count(v) for v in range(256)]


def drop_reason(hist: list[int], total: int) -> str:
    """Shared with verify_depth.py."""
    if any(hist[MAX_HEIGHT + 1 :]):
        raise ValueError(f"value above max_height {MAX_HEIGHT}")
    nonzero = total - hist[0]
    if nonzero * 1000 < total * MIN_NONZERO_PER_MILLE:
        return "under_1pct_nonzero"
    if sum(1 for c in hist if c) < MIN_DISTINCT:
        return "under_20_distinct"
    return ""


# ------------------------------------------------------------ subcommands
def cmd_check_metadata(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    meta = download_dir / "metadata"
    sessions, _ = load_pins(recipe_dir)
    version = json.loads((meta / "dandiset_version.json").read_text())
    if version.get("version") != VERSION or version.get("identifier") != f"DANDI:{DANDISET}":
        raise SystemExit(f"ERROR: unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DANDISET_NAME:
        raise SystemExit(f"ERROR: unexpected dandiset name {version.get('name')!r}")
    if version.get("license") != [LICENSE]:
        raise SystemExit(f"ERROR: license is {version.get('license')!r}, expected [{LICENSE!r}]")
    access = [a.get("status") for a in version.get("access", [])]
    if "dandi:OpenAccess" not in access:
        raise SystemExit(f"ERROR: access status {access!r} is not dandi:OpenAccess")
    files = version.get("assetsSummary", {}).get("numberOfFiles")
    if files != EXPECTED_ASSET_COUNT:
        raise SystemExit(f"ERROR: version lists {files} files, expected {EXPECTED_ASSET_COUNT}")
    for s in sessions:
        aid = s["asset_id"]
        asset = json.loads((meta / f"asset_{aid}.json").read_text())
        digest = asset.get("digest", {})
        if (asset.get("path") != s["path"] or int(asset.get("contentSize", -1)) != int(s["size_bytes"])
                or digest.get("dandi:dandi-etag") != s["dandi_etag"]
                or digest.get("dandi:sha2-256") != s["dandi_sha256"]
                or s["blob_url"] not in asset.get("contentUrl", [])
                or asset.get("encodingFormat") != "application/x-nwb"):
            raise SystemExit(f"ERROR: asset {aid} metadata differs from sessions.tsv")
    print(f"metadata ok version={VERSION} license={LICENSE} files={files} pinned_sessions={len(sessions)}")
    return 0


def cmd_meta_plan(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, chunks = load_pins(recipe_dir)
    requests: list[list[object]] = []
    ranges: list[list[object]] = []
    for s in sessions:
        aid, size = s["asset_id"], int(s["size_bytes"])
        store = H.BlockStore(download_dir / "sessions" / aid / "meta", size, BLOCK_SIZE)
        pinned_blocks = [int(b) for b in s["meta_blocks"].split(",")]
        missing = [b for b in pinned_blocks if not store.block_path(b).is_file()]
        if missing:
            for b in missing:
                start, end = store.block_span(b)
                requests.append([aid, b, start, end - 1, s["blob_url"], size, s["dandi_etag"]])
            continue
        try:
            layout = read_layout(H.H5File(store, size))
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            requests.append([aid, exc.index, start, end - 1, s["blob_url"], size, s["dandi_etag"]])
            continue
        check_layout_against_pins(s, chunks[aid], layout)
        extra = sorted(store.used - set(pinned_blocks))
        if extra:
            print(f"note: {aid} walk used unpinned blocks {extra}")
        for start, end in coalesce(chunks[aid]):
            ranges.append([aid, start, end, end - start + 1, s["blob_url"], size, s["dandi_etag"],
                           str(span_file(download_dir, aid, start, end).relative_to(download_dir))])
    write_tsv(download_dir / "block_requests.tsv",
              ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
    if requests:
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "span_ranges.tsv",
              ["asset_id", "start", "end", "length", "url", "total", "etag", "local_path"], ranges)
    print(f"meta-plan ok sessions={len(sessions)} span_ranges={len(ranges)} bytes={sum(r[3] for r in ranges)}")
    return 0


def cmd_inventory(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, chunks = load_pins(recipe_dir)
    rows = []
    total = 0
    for s in sessions:
        aid = s["asset_id"]
        stored = load_chunks(download_dir, aid, chunks[aid])
        chunk_bytes = int(s["chunk_t"]) * TILE * TILE
        hist = [0] * 256
        for (t0, y0, x0), payload in sorted(stored.items()):
            tile = H.inflate_exact(payload, chunk_bytes)
            for v, c in enumerate(histogram(tile)):
                hist[v] += c
            rows.append([aid, t0, y0, x0, len(payload), hashlib.sha256(payload).hexdigest()])
            total += len(payload)
        if any(hist[MAX_HEIGHT + 1 :]):
            raise SystemExit(f"ERROR: {aid} holds depth values above max_height {MAX_HEIGHT}")
        if hist[0] == sum(hist):
            raise SystemExit(f"ERROR: {aid} prefix chunks are all zero")
    write_tsv(download_dir / "inventory.tsv", ["asset_id", "t0", "y0", "x0", "bytes", "sha256"], rows)
    print(f"inventory ok chunks={len(rows)} bytes={total}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sessions, chunks = load_pins(recipe_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    dropped = []
    per_family: dict[str, int] = {}
    total_bytes = zero_total = 0
    hist_total = [0] * 256
    for s in sessions:
        aid = s["asset_id"]
        stored = load_chunks(download_dir, aid, chunks[aid])
        chunk_t = int(s["chunk_t"])
        tiles = {key: H.inflate_exact(payload, chunk_t * TILE * TILE) for key, payload in stored.items()}
        sample = bytes(assemble(tiles, chunk_t))
        hist = histogram(sample)
        reason = drop_reason(hist, SAMPLE_VALUES)
        if reason:
            dropped.append({"asset_id": aid, "family": s["family"], "subject_id": s["subject_id"],
                            "reason": reason, "nonzero": SAMPLE_VALUES - hist[0]})
            continue
        name = sample_name(s)
        (sample_dir / name).write_bytes(sample)
        maximum = max(v for v in range(256) if hist[v])
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(sample),
            "value_count": len(sample),
            "shape": [PREFIX_FRAMES, SIDE, SIDE],
            "axes": ["frame", "crop_row", "crop_col"],
            "family": s["family"],
            "subject_id": s["subject_id"],
            "asset_id": aid,
            "nwb_identifier": s["nwb_identifier"],
            "session_frames": int(s["frames"]),
            "frame_start": 0,
            "frame_stop": PREFIX_FRAMES,
            "chunk_t": chunk_t,
            "distant_depth_mm": float(s["distant_depth"]),
            "zero_count": hist[0],
            "distinct_values": sum(1 for c in hist if c),
            "min": min(v for v in range(256) if hist[v]),
            "max": maximum,
            "sha256": hashlib.sha256(sample).hexdigest(),
        })
        per_family[s["family"]] = per_family.get(s["family"], 0) + 1
        total_bytes += len(sample)
        zero_total += hist[0]
        for v, c in enumerate(hist):
            hist_total[v] += c
        print(f"sample {name} max={maximum} zero_fraction={hist[0] / len(sample):.4f} "
              f"distinct={index_rows[-1]['distinct_values']}", flush=True)
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "total_bytes": total_bytes, "total_values": total_bytes,
        "zero_fraction": zero_total / total_bytes if total_bytes else None,
        "per_family": per_family, "dropped": dropped,
        "value_histogram": {str(v): c for v, c in enumerate(hist_total) if c},
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    zf = summary["zero_fraction"]
    print(f"build ok samples={len(index_rows)} bytes={total_bytes} "
          f"zero_fraction={zf if zf is None else round(zf, 4)} per_family={per_family} dropped={len(dropped)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check-metadata", "meta-plan", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    return {"check-metadata": cmd_check_metadata, "meta-plan": cmd_meta_plan,
            "inventory": cmd_inventory, "build": cmd_build}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
