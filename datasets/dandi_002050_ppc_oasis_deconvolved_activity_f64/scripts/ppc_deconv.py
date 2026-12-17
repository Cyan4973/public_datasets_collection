#!/usr/bin/env python3
"""DANDI:002050 (Bandi et al., Runyan Lab) PPC OASIS deconvolved activity, one float64 sample per cell.

Subcommands (all offline; network I/O is done by download.sh with curl):

  check-metadata  validate the live dandiset version JSON (identity, license,
                  access), the asset listing and every pinned asset's JSON
  meta-plan       walk the HDF5 metadata of every pinned NWB file from cached
                  64 KiB blocks; exit 3 with block_requests.tsv when a block is
                  missing, else check every structural pin (shape, dtype,
                  chunking, deflate, attributes, paper_neuron_index, the full
                  chunk grid and the column-block-0 chunk addresses) and write
                  chunk_ranges.tsv (one exact byte range per needed chunk)
  inventory       inflate every fetched chunk to exactly one full chunk and
                  record its SHA-256
  build           assemble the first K Deconvolved columns of each session
                  from the row chunks of column block 0 (cropping HDF5
                  edge-chunk padding) and write one little-endian float64
                  sample per kept column

Selection rule: every one of the 39 sessions of version 0.261105.1344, and in
each the first K = 10 columns of /processing/ophys/Deconvolved/Deconvolved/data.
The file documents the column order itself: PlaneSegmentation column
paper_neuron_index is "column of this neuron in the paper arrays and in DfOverF
/ Deconvolved; -1 = not analysed", so column j is paper neuron j (suite2p ROIs
with iscell = True, in suite2p ROI order). meta-plan re-checks that mapping.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_002050_ppc_oasis_deconvolved_activity_f64"
SERIES_ID = "ppc_oasis_deconvolved_activity_f64"
DANDISET = "002050"
VERSION = "0.261105.1344"
DANDISET_NAME = "Shared and task-specific choice codes coexist across cortical populations"
LICENSE = "spdx:CC-BY-4.0"
EXPECTED_ASSET_COUNT = 39
K_CELLS = 10
CHUNK_ROWS = 2000
CHUNK_COLS = 64
ELEMENT = 8
CHUNK_BYTES = CHUNK_ROWS * CHUNK_COLS * ELEMENT
DEFLATE_LEVEL = 4
RRS_PATH = "/processing/ophys/Deconvolved/Deconvolved"
SEG_PATH = "/processing/ophys/ImageSegmentation/PlaneSegmentation"
DESCRIPTION_PREFIX = "OASIS AR(1) deconvolution of DfOverF (penalty 1). Not thresholded"
UNIT = "n.a."
H5T_STD_I64LE = bytes.fromhex("10080000080000000000400000000000")
MIN_FRAMES = 10000
# Drop rule shared with verify_deconv.py: a selected column is kept only if
# every value is finite, no value is below NEGATIVE_TOLERANCE, and at least
# 0.1% of its frames are nonzero (nonzero * 1000 >= frames); all-zero (silent)
# columns are therefore dropped too. Dropped columns are not replaced.
# OASIS output is non-negative up to solver round-off: the files carry a few
# values of magnitude ~1e-17..1e-16 below zero per trace. Those are kept
# bit-exact and counted (negative_count); a value below -1e-12 would be a real
# negative and drops the column.
NONZERO_PER_MILLE = 1
NEGATIVE_TOLERANCE = -1e-12
BLOCK_SIZE = H.BLOCK_SIZE  # the self-test lowers this to exercise multi-block walks

SESSION_HEADER = ["order", "subject_id", "session_date", "asset_id", "path", "blob_url", "size_bytes",
                  "dandi_etag", "dandi_sha256", "nwb_identifier", "frames", "cells", "rois", "chunk_btree",
                  "chunk_count", "selected_roi_ids", "meta_blocks"]
CHUNK_HEADER = ["asset_id", "row_offset", "address", "stored_bytes"]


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


def load_pins(recipe_dir: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    chunks: dict[str, list[dict[str, str]]] = {}
    for row in read_tsv(recipe_dir / "chunks.tsv"):
        chunks.setdefault(row["asset_id"], []).append(row)
    if set(chunks) != {s["asset_id"] for s in sessions}:
        raise ValueError("chunks.tsv and sessions.tsv disagree on the asset set")
    for aid in chunks:
        chunks[aid].sort(key=lambda r: int(r["row_offset"]))
    return sessions, chunks


def chunk_file(download_dir: Path, aid: str, row_offset: int) -> Path:
    return download_dir / "sessions" / aid / "chunks" / f"r{row_offset:06d}.zlib"


# --------------------------------------------------------------------- HDF5
def read_vector(f: H.H5File, info: dict[str, object], element_size: int) -> bytes:
    """Raw little-endian bytes of a small 1-D dataset (compact, contiguous or chunked[/deflate])."""
    shape = tuple(info["shape"])
    if len(shape) != 1:
        raise ValueError(f"expected a 1-D vector, got shape {shape}")
    n = shape[0]
    want = n * element_size
    layout = info["layout_class"]
    if layout == 0:
        raw = bytes(info["compact_data"])
    elif layout == 1:
        if int(info["contiguous_size"]) != want:
            raise ValueError(f"contiguous vector size {info['contiguous_size']} != {want}")
        if info["filters"]:
            raise ValueError("contiguous vector with a filter pipeline")
        raw = f.read(int(info["contiguous_address"]), want)
    elif layout == 2:
        chunk_len = int(info["chunk_shape"][0])
        if int(info["element_size"]) != element_size:
            raise ValueError("vector chunk element size mismatch")
        filters = list(info["filters"])
        deflate = bool(filters)
        if filters and (len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE):
            raise ValueError(f"vector filter pipeline {filters} is not deflate-only")
        plan = H.chunk_plan_1d(f.chunks(int(info["chunk_btree"]), 1), n, chunk_len)
        parts = []
        for item in plan:
            payload = f.read(item["address"], item["stored_bytes"])
            if deflate:
                payload = H.inflate_exact(payload, chunk_len * element_size)
            elif len(payload) != chunk_len * element_size:
                raise ValueError("unfiltered vector chunk has the wrong size")
            parts.append(payload[: item["valid_elements"] * element_size])
        raw = b"".join(parts)
    else:
        raise ValueError(f"unsupported vector layout {layout}")
    if len(raw) < want:
        raise ValueError("short vector")
    return raw[:want]


def read_layout(f: H.H5File) -> dict[str, object]:
    """Locate Deconvolved/data, check its structure, and list the column-block-0 chunks.

    Raises H.MissingBlock when a metadata block is not cached and ValueError on
    any structural surprise.
    """
    identifier = f.scalar_string(f.resolve("/identifier"))
    container = f.resolve("/processing/ophys/Deconvolved")
    if f.attributes(f.messages(container)).get("neurodata_type") != "Fluorescence":
        raise ValueError("/processing/ophys/Deconvolved is not a Fluorescence container")
    rrs = f.resolve(RRS_PATH)
    attrs = f.attributes(f.messages(rrs))
    if attrs.get("neurodata_type") != "RoiResponseSeries":
        raise ValueError(f"{RRS_PATH} is {attrs.get('neurodata_type')!r}, not RoiResponseSeries")
    description = str(attrs.get("description", ""))
    if not description.startswith(DESCRIPTION_PREFIX):
        raise ValueError(f"unexpected Deconvolved description {description[:100]!r}")
    links = f.group_links(rrs)
    if links.get("data") is None:
        raise ValueError(f"{RRS_PATH} lacks a data dataset")
    info = f.dataset(links["data"])
    shape = tuple(info["shape"])
    if len(shape) != 2 or shape[0] < MIN_FRAMES or shape[1] < K_CELLS:
        raise ValueError(f"Deconvolved data has unexpected shape {shape}")
    frames, cells = shape
    dtype = bytes(info["datatype"])
    if dtype[:20] != H.H5T_IEEE_F64LE or any(dtype[20:]):
        raise ValueError(f"Deconvolved data is not H5T_IEEE_F64LE ({dtype.hex()})")
    if info["layout_class"] != 2:
        raise ValueError(f"Deconvolved data layout class {info['layout_class']} is not chunked")
    if tuple(info["chunk_shape"]) != (CHUNK_ROWS, CHUNK_COLS) or int(info["element_size"]) != ELEMENT:
        raise ValueError(f"unexpected chunk geometry {info['chunk_shape']} element={info['element_size']}")
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        raise ValueError(f"filter pipeline must be deflate level {DEFLATE_LEVEL} only, got {filters}")
    dattrs = info["attributes"]
    if (dattrs.get("unit") != UNIT or float(dattrs.get("conversion", -1)) != 1.0
            or float(dattrs.get("offset", -1)) != 0.0):
        raise ValueError(f"Deconvolved data attributes changed: {dattrs}")
    btree = int(info["chunk_btree"])
    chunks = f.chunks(btree, 2)
    expected = {(r, c, 0) for r in range(0, frames, CHUNK_ROWS) for c in range(0, cells, CHUNK_COLS)}
    offsets = [tuple(item["offsets"]) for item in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"chunk grid mismatch: {len(offsets)} chunks vs {len(expected)} expected")
    col0 = []
    for item in sorted(chunks, key=lambda entry: entry["offsets"]):
        if int(item["filter_mask"]) != 0:
            raise ValueError("chunk skipped a filter (nonzero filter mask)")
        address, stored = int(item["address"]), int(item["stored_bytes"])
        if stored <= 0 or address == H.UNDEFINED_ADDRESS or address + stored > f.size:
            raise ValueError(f"chunk {item['offsets']} not allocated inside the file")
        if item["offsets"][1] == 0:
            col0.append((int(item["offsets"][0]), address, stored))
    # Column order documentation: PlaneSegmentation.paper_neuron_index maps each
    # suite2p ROI to its Deconvolved column (-1 = not analysed).
    seg = f.resolve(SEG_PATH)
    seg_links = f.group_links(seg)
    for needed in ("iscell", "paper_neuron_index", "id"):
        if seg_links.get(needed) is None:
            raise ValueError(f"PlaneSegmentation lacks {needed}")
    pni_info = f.dataset(seg_links["paper_neuron_index"])
    pdt = bytes(pni_info["datatype"])
    if pdt[:16] != H5T_STD_I64LE or any(pdt[16:]):
        raise ValueError(f"paper_neuron_index is not H5T_STD_I64LE ({pdt.hex()})")
    rois = int(tuple(pni_info["shape"])[0])
    pni = array.array("q")
    pni.frombytes(read_vector(f, pni_info, 8))
    if sys.byteorder != "little":
        pni.byteswap()
    isc_info = f.dataset(seg_links["iscell"])
    idt = bytes(isc_info["datatype"])
    if (idt[0] & 0x0F) not in (0, 8) or H.u32(idt, 4) != 1 or tuple(isc_info["shape"]) != (rois,):
        raise ValueError(f"iscell is not a 1-byte vector of {rois} ROIs ({idt.hex()} {isc_info['shape']})")
    iscell = read_vector(f, isc_info, 1)
    if tuple(f.dataset(seg_links["id"])["shape"]) != (rois,):
        raise ValueError("PlaneSegmentation id length differs from paper_neuron_index")
    analysed = [i for i, v in enumerate(pni) if v >= 0]
    if [pni[i] for i in analysed] != list(range(cells)):
        raise ValueError("paper_neuron_index of analysed ROIs is not 0..cells-1 in ROI order")
    if any(v != -1 for v in pni if v < 0):
        raise ValueError("paper_neuron_index uses a negative value other than -1")
    if any(bool(iscell[i]) != (pni[i] >= 0) for i in range(rois)):
        raise ValueError("iscell and paper_neuron_index disagree")
    return {"identifier": identifier, "frames": frames, "cells": cells, "rois": rois,
            "chunk_btree": btree, "chunk_count": len(chunks), "col0": col0,
            "selected_roi_ids": analysed[:K_CELLS], "description": description}


def check_layout_against_pins(session: dict[str, str], pinned: list[dict[str, str]], layout: dict[str, object]) -> None:
    aid = session["asset_id"]
    if layout["identifier"] != session["nwb_identifier"]:
        raise ValueError(f"{aid}: NWB identifier {layout['identifier']!r} != pinned {session['nwb_identifier']!r}")
    for key in ("frames", "cells", "rois", "chunk_btree", "chunk_count"):
        if int(layout[key]) != int(session[key]):
            raise ValueError(f"{aid}: {key}={layout[key]} != pinned {session[key]}")
    if ",".join(str(i) for i in layout["selected_roi_ids"]) != session["selected_roi_ids"]:
        raise ValueError(f"{aid}: selected ROI ids changed")
    got = [(r, a, s) for r, a, s in layout["col0"]]
    want = [(int(p["row_offset"]), int(p["address"]), int(p["stored_bytes"])) for p in pinned]
    if got != want:
        raise ValueError(f"{aid}: column-block-0 chunk list differs from chunks.tsv")


def gather_columns(chunk_data: dict[int, bytes], frames: int, cells: int, count: int) -> list[array.array]:
    """Columns 0..count-1 of a [frames x cells] float64 matrix from its column-block-0 row chunks.

    chunk_data maps row offset -> inflated full chunk (CHUNK_ROWS x CHUNK_COLS,
    row-major, little-endian). HDF5 stores edge chunks at full size; rows past
    ``frames`` are padding and are never emitted.
    """
    if count > min(cells, CHUNK_COLS):
        raise ValueError("requested columns exceed column block 0")
    if sorted(chunk_data) != list(range(0, frames, CHUNK_ROWS)):
        raise ValueError("row chunks of column block 0 are incomplete")
    columns = [array.array("d") for _ in range(count)]
    for r0 in sorted(chunk_data):
        block = array.array("d")
        data = chunk_data[r0]
        if len(data) != CHUNK_BYTES:
            raise ValueError(f"chunk at row {r0} inflated to {len(data)} bytes")
        block.frombytes(data)
        if sys.byteorder != "little":
            block.byteswap()
        valid = min(CHUNK_ROWS, frames - r0)
        for j in range(count):
            columns[j].extend(block[j : valid * CHUNK_COLS : CHUNK_COLS])
    for column in columns:
        if len(column) != frames:
            raise ValueError("assembled column has the wrong length")
    return columns


def column_stats(column: array.array, frames: int) -> dict[str, object]:
    finite = all(math.isfinite(v) for v in column)
    zeros = column.count(0.0)
    nonzero = frames - zeros
    stats: dict[str, object] = {"finite": finite, "zero_count": zeros, "nonzero_count": nonzero}
    negative = sum(1 for v in column if v < 0.0) if finite else 0
    stats["negative_count"] = negative
    if finite:
        stats.update(min=min(column), max=max(column))
    if not finite:
        reason = "non_finite"
    elif negative and min(column) < NEGATIVE_TOLERANCE:
        reason = "negative"
    elif nonzero == 0:
        reason = "all_zero"
    elif nonzero * 1000 < frames * NONZERO_PER_MILLE:
        reason = "under_0.1pct_nonzero"
    else:
        reason = ""
    stats["keep"] = reason == ""
    stats["drop_reason"] = reason
    return stats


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
    listing = json.loads((meta / "assets_listing.json").read_text())
    if listing.get("count") != EXPECTED_ASSET_COUNT or listing.get("next"):
        raise SystemExit(f"ERROR: asset listing count {listing.get('count')} (next={listing.get('next')})")
    by_id = {r["asset_id"]: r for r in listing["results"]}
    if len(sessions) != EXPECTED_ASSET_COUNT or set(by_id) != {s["asset_id"] for s in sessions}:
        raise SystemExit("ERROR: pinned sessions are not exactly the version's asset set")
    for s in sessions:
        aid = s["asset_id"]
        row = by_id[aid]
        if row["path"] != s["path"] or int(row["size"]) != int(s["size_bytes"]):
            raise SystemExit(f"ERROR: pinned asset {aid} changed in the listing")
        asset = json.loads((meta / f"asset_{aid}.json").read_text())
        digest = asset.get("digest", {})
        if (asset.get("path") != s["path"] or int(asset.get("contentSize", -1)) != int(s["size_bytes"])
                or digest.get("dandi:dandi-etag") != s["dandi_etag"]
                or digest.get("dandi:sha2-256") != s["dandi_sha256"]
                or s["blob_url"] not in asset.get("contentUrl", [])
                or asset.get("encodingFormat") != "application/x-nwb"):
            raise SystemExit(f"ERROR: asset {aid} metadata differs from sessions.tsv")
    print(f"metadata ok version={VERSION} license={LICENSE} assets={listing['count']} pinned_sessions={len(sessions)}")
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
        for p in chunks[aid]:
            start = int(p["address"])
            end = start + int(p["stored_bytes"]) - 1
            r0 = int(p["row_offset"])
            ranges.append([aid, r0, start, end, int(p["stored_bytes"]), s["blob_url"], size, s["dandi_etag"],
                           str(chunk_file(download_dir, aid, r0).relative_to(download_dir))])
    write_tsv(download_dir / "block_requests.tsv",
              ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
    if requests:
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "chunk_ranges.tsv",
              ["asset_id", "row_offset", "start", "end", "length", "url", "total", "etag", "local_path"], ranges)
    print(f"meta-plan ok sessions={len(sessions)} chunk_ranges={len(ranges)} bytes={sum(r[4] for r in ranges)}")
    return 0


def load_session_chunks(download_dir: Path, aid: str, pinned: list[dict[str, str]]) -> dict[int, bytes]:
    out = {}
    for p in pinned:
        r0 = int(p["row_offset"])
        payload = chunk_file(download_dir, aid, r0).read_bytes()
        if len(payload) != int(p["stored_bytes"]):
            raise ValueError(f"{aid} chunk r{r0}: {len(payload)} bytes, pinned {p['stored_bytes']}")
        out[r0] = H.inflate_exact(payload, CHUNK_BYTES)
    return out


def cmd_inventory(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, chunks = load_pins(recipe_dir)
    rows = []
    total = 0
    for s in sessions:
        aid = s["asset_id"]
        for p in chunks[aid]:
            r0 = int(p["row_offset"])
            payload = chunk_file(download_dir, aid, r0).read_bytes()
            if len(payload) != int(p["stored_bytes"]):
                raise SystemExit(f"ERROR: {aid} chunk r{r0} has {len(payload)} bytes, pinned {p['stored_bytes']}")
            H.inflate_exact(payload, CHUNK_BYTES)
            rows.append([aid, r0, len(payload), hashlib.sha256(payload).hexdigest()])
            total += len(payload)
        columns = gather_columns(load_session_chunks(download_dir, aid, chunks[aid]),
                                 int(s["frames"]), int(s["cells"]), K_CELLS)
        if not any(v > 0.0 for column in columns for v in column):
            raise SystemExit(f"ERROR: {aid} selected columns contain no positive activity")
    write_tsv(download_dir / "inventory.tsv", ["asset_id", "row_offset", "bytes", "sha256"], rows)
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
    drops: dict[str, int] = {}
    dropped = []
    per_session = []
    total_bytes = total_values = zero_total = negative_total = 0
    for s in sessions:
        aid = s["asset_id"]
        frames, cells = int(s["frames"]), int(s["cells"])
        roi_ids = [int(x) for x in s["selected_roi_ids"].split(",")]
        columns = gather_columns(load_session_chunks(download_dir, aid, chunks[aid]), frames, cells, K_CELLS)
        kept = 0
        for j, column in enumerate(columns):
            stats = column_stats(column, frames)
            if not stats["keep"]:
                drops[stats["drop_reason"]] = drops.get(stats["drop_reason"], 0) + 1
                dropped.append({"asset_id": aid, "paper_neuron_index": j, "reason": stats["drop_reason"],
                                "nonzero_count": stats["nonzero_count"]})
                continue
            out = column
            if sys.byteorder != "little":
                out = array.array("d", column)
                out.byteswap()
            payload = out.tobytes()
            name = f"sub-{s['subject_id']}_ses-{s['session_date']}_n{j:03d}.f64"
            (sample_dir / name).write_bytes(payload)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "float_format": "ieee754",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": frames,
                "subject_id": s["subject_id"],
                "session_date": s["session_date"],
                "asset_id": aid,
                "nwb_identifier": s["nwb_identifier"],
                "paper_neuron_index": j,
                "suite2p_roi_id": roi_ids[j],
                "zero_count": stats["zero_count"],
                "nonzero_count": stats["nonzero_count"],
                "negative_count": stats["negative_count"],
                "min": stats["min"],
                "max": stats["max"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            kept += 1
            total_bytes += len(payload)
            total_values += frames
            zero_total += stats["zero_count"]
            negative_total += stats["negative_count"]
        per_session.append({"subject_id": s["subject_id"], "session_date": s["session_date"], "asset_id": aid,
                            "frames": frames, "cells": cells, "kept": kept})
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "total_bytes": total_bytes, "total_values": total_values,
        "zero_fraction": zero_total / total_values if total_values else None,
        "negative_roundoff_values": negative_total,
        "dropped": drops, "dropped_columns": dropped, "per_session": per_session,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    zf = summary["zero_fraction"]
    print(f"build ok samples={len(index_rows)} bytes={total_bytes} values={total_values} "
          f"zero_fraction={zf if zf is None else round(zf, 4)} negative_roundoff_values={negative_total} "
          f"dropped={drops}")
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
