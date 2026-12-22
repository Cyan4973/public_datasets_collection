#!/usr/bin/env python3
"""DANDI:001337 (Haesemeyer lab) raw two-photon photon counts, one uint8 sample per imaging-plane file.

Subcommands (all offline; network I/O is done by download.sh with curl):

  check-metadata  validate the live dandiset version JSON (identity, license,
                  access, asset count) and every pinned asset's JSON (path,
                  size, dandi-etag, sha2-256, blob URL)
  meta-plan       walk the HDF5 metadata of every pinned NWB file from cached
                  64 KiB blocks; exit 3 with block_requests.tsv when a block is
                  missing, else check every structural pin (TwoPhotonSeries
                  attributes, dtype, shape, chunking, deflate level, imaging
                  plane, device, time-row-0 chunk addresses) and write
                  span_ranges.tsv (the time-row-0 chunks coalesced into exact
                  byte spans, normally one per file)
  inventory       cut every time-row-0 chunk out of its fetched span, inflate it
                  to exactly one [161, 32, 32] uint8 chunk (164,864 bytes) and
                  record its SHA-256; reject an all-zero file
  build           reassemble the 256 spatial 32x32 tiles of time-row 0 into
                  frame-major [161, 512, 512] order and write one raw uint8
                  sample per file

Material: /acquisition/<tif name>/data, an NWB core TwoPhotonSeries described
'Raw acquisition photon counts' (unit 'Photon count', conversion 1.0): per
pixel and frame, the number of photons counted by the photon-counting detector
of the Haesemeyer lab's custom two-photon microscope (device OSU_2P_1) while
raster-scanning one 512x512 Z plane of a larval zebrafish hindbrain (imaging
plane location 'Medulla') at 2.3866 Hz.

Sample boundary: the first HDF5 time-chunk row (frames 0-160, 67.5 s) of one
imaging-plane file. A whole file is 2,576 frames x 512 x 512 = 675 MB raw, so
each sample is a fixed-length, coherent bounded prefix of one plane recording,
cut exactly on the file's own chunk-row boundary (no partial chunks).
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

DATASET_ID = "dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8"
SERIES_ID = "zebrafish_hindbrain_2p_photon_counts_u8"
DANDISET = "001337"
VERSION = "0.250814.1917"
DANDISET_NAME = "Fixed hot/cold stim medulla"
LICENSE = "spdx:CC-BY-4.0"
EXPECTED_ASSET_COUNT = 223

TPS_DESCRIPTION = "Raw acquisition photon counts"
UNIT = "Photon count"
DEVICE = "OSU_2P_1"
LOCATION = "Medulla"
RATE_HZ = 2.3866348448687353
# H5T_STD_U8LE datatype message: class 0 (fixed-point) version 1, unsigned,
# size 1, bit offset 0, precision 8.
H5T_STD_U8LE = bytes.fromhex("10000000010000000000080000000000")
FRAMES = 2576
CHUNK_T = 161
PREFIX_FRAMES = 161  # exactly time-chunk row 0
TILE = 32
SIDE = 512
DEFLATE_LEVEL = 4
SPAN_GAP = 262144
# Drop rule shared with verify_counts.py: a file prefix is kept only if at
# least 1% of its values are nonzero and it holds at least 5 distinct values.
# Dropped files are not replaced.
MIN_NONZERO_PER_MILLE = 10
MIN_DISTINCT = 5
BLOCK_SIZE = H.BLOCK_SIZE  # the self-test lowers these geometry constants

FILE_HEADER = ["order", "fish", "plane_z", "asset_id", "path", "blob_url", "size_bytes", "dandi_etag",
               "dandi_sha256", "series_name", "nwb_identifier", "subject_id", "genotype", "indicator",
               "frames", "chunk_btree", "meta_blocks"]
CHUNK_HEADER = ["asset_id", "t0", "y0", "x0", "address", "stored_bytes"]


def frame_values() -> int:
    return SIDE * SIDE


def sample_values() -> int:
    return PREFIX_FRAMES * SIDE * SIDE


def tile_bytes() -> int:
    return CHUNK_T * TILE * TILE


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
            cells = [str(value) for value in row]
            if any("\t" in c or "\n" in c for c in cells):
                raise ValueError(f"tab or newline inside a TSV cell: {cells}")
            handle.write("\t".join(cells) + "\n")
    tmp.replace(path)


def tile_origins() -> list[tuple[int, int, int]]:
    return [(0, y, x) for y in range(0, SIDE, TILE) for x in range(0, SIDE, TILE)]


def load_pins(recipe_dir: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    files = read_tsv(recipe_dir / "files.tsv")
    chunks: dict[str, list[dict[str, str]]] = {}
    for row in read_tsv(recipe_dir / "chunks.tsv"):
        chunks.setdefault(row["asset_id"], []).append(row)
    if set(chunks) != {s["asset_id"] for s in files} or len(files) != len(chunks):
        raise ValueError("chunks.tsv and files.tsv disagree on the asset set")
    want = tile_origins()
    for s in files:
        aid = s["asset_id"]
        chunks[aid].sort(key=lambda r: (int(r["t0"]), int(r["y0"]), int(r["x0"])))
        got = [(int(r["t0"]), int(r["y0"]), int(r["x0"])) for r in chunks[aid]]
        if got != want:
            raise ValueError(f"{aid}: chunks.tsv does not list exactly the {len(want)} time-row-0 tiles")
    return files, chunks


def sample_name(row: dict[str, str]) -> str:
    return f"{row['fish']}_Z{int(row['plane_z']):02d}_{row['asset_id'][:8]}.u8"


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


def _string(f: H.H5File, links: dict[str, int | None], name: str) -> str:
    if links.get(name) is None:
        raise ValueError(f"missing string dataset {name!r}")
    return f.scalar_string(links[name])


def read_layout(f: H.H5File) -> dict[str, object]:
    """Check the TwoPhotonSeries and its context, and list its time-row-0 chunks.

    Raises H.MissingBlock when a metadata block is not cached and ValueError on
    any structural surprise.
    """
    identifier = f.scalar_string(f.resolve("/identifier"))
    acq = f.group_links(f.resolve("/acquisition"))
    if len(acq) != 1:
        raise ValueError(f"/acquisition holds {sorted(acq)}, expected exactly one TwoPhotonSeries")
    (series_name, tps), = acq.items()
    if tps is None:
        raise ValueError("acquisition link is a soft link")
    attrs = f.attributes(f.messages(tps))
    if attrs.get("neurodata_type") != "TwoPhotonSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"acquisition object is {attrs.get('namespace')}:{attrs.get('neurodata_type')}")
    if attrs.get("description") != TPS_DESCRIPTION:
        raise ValueError(f"unexpected TwoPhotonSeries description {attrs.get('description')!r}")
    links = f.group_links(tps)
    if links.get("data") is None or links.get("starting_time") is None or "timestamps" in links:
        raise ValueError(f"TwoPhotonSeries members {sorted(links)}")
    st = f.dataset(links["starting_time"])
    st_attrs = st["attributes"]
    if st_attrs.get("rate") != RATE_HZ or st_attrs.get("unit") != "seconds":
        raise ValueError(f"starting_time attributes changed: {st_attrs}")
    info = f.dataset(links["data"])
    shape = tuple(info["shape"])
    if shape != (FRAMES, SIDE, SIDE):
        raise ValueError(f"TwoPhotonSeries data has shape {shape}, expected {(FRAMES, SIDE, SIDE)}")
    dtype = bytes(info["datatype"])
    if dtype[:16] != H5T_STD_U8LE or any(dtype[16:]):
        raise ValueError(f"TwoPhotonSeries data is not H5T_STD_U8LE ({dtype.hex()})")
    if info["layout_class"] != 2:
        raise ValueError(f"TwoPhotonSeries data layout class {info['layout_class']} is not chunked")
    if tuple(info["chunk_shape"]) != (CHUNK_T, TILE, TILE) or int(info["element_size"]) != 1:
        raise ValueError(f"unexpected chunk geometry {info['chunk_shape']} element={info['element_size']}")
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        raise ValueError(f"filter pipeline must be deflate level {DEFLATE_LEVEL} only, got {filters}")
    dattrs = info["attributes"]
    if (dattrs.get("unit") != UNIT or dattrs.get("conversion") != 1.0 or dattrs.get("offset") != 0.0):
        raise ValueError(f"TwoPhotonSeries data attributes changed: {dattrs}")
    # Context: one device (the OSU 2P rig), one imaging plane in the medulla.
    devices = f.group_links(f.resolve("/general/devices"))
    if sorted(devices) != [DEVICE]:
        raise ValueError(f"devices {sorted(devices)}, expected [{DEVICE!r}]")
    planes = f.group_links(f.resolve("/general/optophysiology"))
    if len(planes) != 1 or None in planes.values():
        raise ValueError(f"imaging planes {sorted(planes)}")
    plane_links = f.group_links(next(iter(planes.values())))
    location = _string(f, plane_links, "location")
    if location != LOCATION:
        raise ValueError(f"imaging plane location {location!r}, expected {LOCATION!r}")
    indicator = _string(f, plane_links, "indicator")
    subject = f.group_links(f.resolve("/general/subject"))
    subject_id = _string(f, subject, "subject_id")
    genotype = _string(f, subject, "genotype")
    btree = int(info["chunk_btree"])
    chunks = prefix_chunks(f, btree, 3, PREFIX_FRAMES)
    expected = {(t, y, x, 0) for t, y, x in tile_origins()}
    offsets = [tuple(item["offsets"]) for item in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"time-row-0 chunk grid mismatch: {len(offsets)} chunks vs {len(expected)} expected")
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
            raise ValueError("time-row-0 chunks overlap in the file")
    return {"identifier": identifier, "series_name": series_name, "subject_id": subject_id,
            "genotype": genotype, "indicator": indicator, "frames": shape[0], "chunk_btree": btree,
            "prefix": prefix}


def check_layout_against_pins(row: dict[str, str], pinned: list[dict[str, str]], layout: dict[str, object]) -> None:
    aid = row["asset_id"]
    for key in ("series_name", "subject_id", "genotype", "indicator"):
        if layout[key] != row[key]:
            raise ValueError(f"{aid}: {key}={layout[key]!r} != pinned {row[key]!r}")
    if layout["identifier"] != row["nwb_identifier"]:
        raise ValueError(f"{aid}: NWB identifier {layout['identifier']!r} != pinned {row['nwb_identifier']!r}")
    for key in ("frames", "chunk_btree"):
        if int(layout[key]) != int(row[key]):
            raise ValueError(f"{aid}: {key}={layout[key]} != pinned {row[key]}")
    want = [(int(p["t0"]), int(p["y0"]), int(p["x0"]), int(p["address"]), int(p["stored_bytes"])) for p in pinned]
    if list(layout["prefix"]) != want:
        raise ValueError(f"{aid}: time-row-0 chunk list differs from chunks.tsv")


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
    return download_dir / "files" / aid / "spans" / f"span_{start:012d}_{end:012d}.bin"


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


def assemble(tiles: dict[tuple[int, int, int], bytes]) -> bytearray:
    """Frame-major [PREFIX_FRAMES, SIDE, SIDE] uint8 frames from inflated [CHUNK_T, TILE, TILE] tiles.

    Element [t, i, j] of tile (0, y0, x0) is pixel (y0 + i, x0 + j) of frame t
    (HDF5 stores each chunk in C order of its own shape).
    """
    if sorted(tiles) != tile_origins():
        raise ValueError("tile set is incomplete")
    if PREFIX_FRAMES > CHUNK_T:
        raise ValueError("prefix longer than one chunk row")
    frame = frame_values()
    out = bytearray(sample_values())
    area = TILE * TILE
    for (t0, y0, x0), data in tiles.items():
        if len(data) != tile_bytes():
            raise ValueError(f"tile ({t0},{y0},{x0}) holds {len(data)} bytes")
        for i in range(TILE):
            for j in range(TILE):
                start = (y0 + i) * SIDE + (x0 + j)
                out[start : start + PREFIX_FRAMES * frame : frame] = \
                    data[i * TILE + j : i * TILE + j + PREFIX_FRAMES * area : area]
    return out


def histogram(sample: bytes) -> list[int]:
    return [sample.count(v) for v in range(256)]


def drop_reason(hist: list[int], total: int) -> str:
    """Shared with verify_counts.py."""
    nonzero = total - hist[0]
    if nonzero * 1000 < total * MIN_NONZERO_PER_MILLE:
        return "under_1pct_nonzero"
    if sum(1 for c in hist if c) < MIN_DISTINCT:
        return "under_5_distinct"
    return ""


# ------------------------------------------------------------ subcommands
def cmd_check_metadata(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    meta = download_dir / "metadata"
    files, _ = load_pins(recipe_dir)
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
    count = version.get("assetsSummary", {}).get("numberOfFiles")
    if count != EXPECTED_ASSET_COUNT:
        raise SystemExit(f"ERROR: version lists {count} files, expected {EXPECTED_ASSET_COUNT}")
    for s in files:
        aid = s["asset_id"]
        asset = json.loads((meta / f"asset_{aid}.json").read_text())
        digest = asset.get("digest", {})
        if (asset.get("path") != s["path"] or int(asset.get("contentSize", -1)) != int(s["size_bytes"])
                or digest.get("dandi:dandi-etag") != s["dandi_etag"]
                or digest.get("dandi:sha2-256") != s["dandi_sha256"]
                or s["blob_url"] not in asset.get("contentUrl", [])
                or asset.get("encodingFormat") != "application/x-nwb"):
            raise SystemExit(f"ERROR: asset {aid} metadata differs from files.tsv")
    print(f"metadata ok version={VERSION} license={LICENSE} files={count} pinned_files={len(files)}")
    return 0


def cmd_meta_plan(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    files, chunks = load_pins(recipe_dir)
    requests: list[list[object]] = []
    ranges: list[list[object]] = []
    for s in files:
        aid, size = s["asset_id"], int(s["size_bytes"])
        store = H.BlockStore(download_dir / "files" / aid / "meta", size, BLOCK_SIZE)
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
    print(f"meta-plan ok files={len(files)} span_ranges={len(ranges)} bytes={sum(r[3] for r in ranges)}")
    return 0


def cmd_inventory(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    files, chunks = load_pins(recipe_dir)
    rows = []
    total = 0
    for s in files:
        aid = s["asset_id"]
        stored = load_chunks(download_dir, aid, chunks[aid])
        nonzero = 0
        for (t0, y0, x0), payload in sorted(stored.items()):
            tile = H.inflate_exact(payload, tile_bytes())
            nonzero += len(tile) - tile.count(0)
            rows.append([aid, t0, y0, x0, len(payload), hashlib.sha256(payload).hexdigest()])
            total += len(payload)
        if nonzero == 0:
            raise SystemExit(f"ERROR: {aid} time-row-0 chunks are all zero")
    write_tsv(download_dir / "inventory.tsv", ["asset_id", "t0", "y0", "x0", "bytes", "sha256"], rows)
    print(f"inventory ok chunks={len(rows)} bytes={total}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    files, chunks = load_pins(recipe_dir)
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
    per_fish: dict[str, int] = {}
    total_bytes = zero_total = 0
    hist_total = [0] * 256
    values = sample_values()
    for s in files:
        aid = s["asset_id"]
        stored = load_chunks(download_dir, aid, chunks[aid])
        tiles = {key: H.inflate_exact(payload, tile_bytes()) for key, payload in stored.items()}
        sample = bytes(assemble(tiles))
        hist = histogram(sample)
        reason = drop_reason(hist, values)
        if reason:
            dropped.append({"asset_id": aid, "fish": s["fish"], "plane_z": int(s["plane_z"]),
                            "reason": reason, "nonzero": values - hist[0]})
            continue
        name = sample_name(s)
        (sample_dir / name).write_bytes(sample)
        present = [v for v in range(256) if hist[v]]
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
            "axes": ["frame", "row", "col"],
            "fish": s["fish"],
            "plane_z": int(s["plane_z"]),
            "asset_id": aid,
            "nwb_identifier": s["nwb_identifier"],
            "series_name": s["series_name"],
            "indicator": s["indicator"],
            "session_frames": int(s["frames"]),
            "frame_start": 0,
            "frame_stop": PREFIX_FRAMES,
            "rate_hz": RATE_HZ,
            "zero_count": hist[0],
            "distinct_values": len(present),
            "min": present[0],
            "max": present[-1],
            "sha256": hashlib.sha256(sample).hexdigest(),
        })
        per_fish[s["fish"]] = per_fish.get(s["fish"], 0) + 1
        total_bytes += len(sample)
        zero_total += hist[0]
        for v, c in enumerate(hist):
            hist_total[v] += c
        print(f"sample {name} max={present[-1]} zero_fraction={hist[0] / len(sample):.4f} "
              f"distinct={len(present)}", flush=True)
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "total_bytes": total_bytes, "total_values": total_bytes,
        "zero_fraction": zero_total / total_bytes if total_bytes else None,
        "per_fish": per_fish, "dropped": dropped,
        "value_histogram": {str(v): c for v, c in enumerate(hist_total) if c},
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    zf = summary["zero_fraction"]
    print(f"build ok samples={len(index_rows)} bytes={total_bytes} "
          f"zero_fraction={zf if zf is None else round(zf, 4)} fish={len(per_fish)} dropped={len(dropped)}")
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
