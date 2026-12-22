#!/usr/bin/env python3
"""DANDI:000718 (Zaki et al., Cai lab) raw UCLA Miniscope V4 OnePhotonSeries frames, one uint8 sample per session.

Subcommands (all offline; network I/O is done by download.sh with curl):

  check-metadata  validate the live dandiset version JSON (identity, name,
                  license, access, file count) and every pinned asset's JSON
                  (path, size, dandi-etag, sha2-256, API download URL)
  meta-plan       walk the HDF5 metadata of every pinned NWB file from cached
                  64 KiB blocks; exit 3 with block_requests.tsv when a block is
                  missing, else check every structural pin (Miniscope device
                  attributes, OnePhotonSeries attributes, dtype, shape,
                  chunking, deflate level, the complete chunk grid from a full
                  walk of the v1 chunk B-tree, the pinned chunk addresses and
                  sizes) and write chunk_ranges.tsv (one exact byte range per
                  selected chunk)
  inventory       inflate every fetched chunk to exactly 27*608*608 bytes,
                  check its SHA-256 against chunks.tsv (when pinned), reject an
                  all-constant chunk, and write inventory.tsv
  build           concatenate the selected chunks of each session in stored
                  frame order and write one raw uint8 [162, 608, 608] sample
                  per session

Material: /acquisition/OnePhotonSeries/data of each session NWB file, a core
NWB OnePhotonSeries ('Imaging data from Miniscope.', unit 'n.a.', conversion
1.0, offset 0.0): the 8-bit intensity values of the deposited NWB series,
recorded by a head-mounted UCLA Miniscope V4 (BNO) at 30 fps, imaging GCaMP fluorescence in mouse hippocampal CA1
through a GRIN lens. Stored as H5T_STD_U8LE [T, 608, 608] in deflate(4)
chunks of [27, 608, 608] (whole frames, 27 per chunk).
The stored values carry a fixed upstream level expansion (35 codes never used,
the same set in every session, about 221 levels on 0-255, clipping at both
ends); this module copies the stored bytes unchanged and does not undo it.

Sample boundary: one pinned contiguous block of whole chunks per session,
chunks START_CHUNK .. START_CHUNK + BLOCK_CHUNKS - 1 (frames 2700-2861, i.e.
90.0 s to 95.4 s after the start of the movie). A whole session is 8,161 to
17,876 frames (3.0-6.6 GB raw), so each sample is a bounded contiguous
excerpt of one session; the block rule is fixed and content-blind.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000718_miniscope_v4_onephoton_raw_frames_u8"
SERIES_ID = "miniscope_v4_onephoton_raw_frames_u8"
DANDISET = "000718"
VERSION = "0.261122.2159"
DANDISET_NAME = "Offline ensemble co-reactivation links memories across days"
LICENSE = "spdx:CC-BY-4.0"
EXPECTED_ASSET_COUNT = 20
API_DOWNLOAD = "https://api.dandiarchive.org/api/assets/{aid}/download/"

OPS_PATH = "/acquisition/OnePhotonSeries"
DEVICE_PATH = "/general/devices/Microscope"
OPS_DESCRIPTION = "Imaging data from Miniscope."
# H5T_STD_U8LE datatype message: class 0 (fixed-point) version 1, unsigned,
# size 1, bit offset 0, precision 8.
H5T_STD_U8LE = bytes.fromhex("10000000010000000000080000000000")
SIDE = 608
FRAME = SIDE * SIDE
CHUNK_FRAMES = 27
CHUNK_BYTES = CHUNK_FRAMES * FRAME  # 9,980,928
DEFLATE_LEVEL = 4
# Content-blind block rule, identical for every session: whole chunks 100..105.
START_CHUNK = 100
BLOCK_CHUNKS = 6
SAMPLE_FRAMES = BLOCK_CHUNKS * CHUNK_FRAMES  # 162
SAMPLE_VALUES = SAMPLE_FRAMES * FRAME  # 59,885,568
FRAME_START = START_CHUNK * CHUNK_FRAMES  # 2700
# ndx-miniscope Miniscope device attributes every kept session must carry
# exactly (led0 differs per animal and is recorded, not pinned to one value).
DEVICE_PINS = {
    "neurodata_type": "Miniscope",
    "namespace": "ndx-miniscope",
    "deviceType": "Miniscope_V4_BNO",
    "gain": "3.5",
    "frameRate": "30FPS",
    "compression": "FFV1",
    "framesPerFile": 1000,
}
# Degeneracy rule shared with verify_frames.py: a sample is rejected (fatal)
# if it holds fewer than MIN_DISTINCT distinct values or any frame is constant.
MIN_DISTINCT = 32
BLOCK_SIZE = H.BLOCK_SIZE  # the self-test lowers this to exercise multi-block walks

SESSION_HEADER = ["order", "subject_id", "session_id", "asset_id", "path", "size_bytes", "dandi_etag",
                  "dandi_sha256", "nwb_identifier", "frames", "led0", "chunk_btree", "meta_blocks"]
CHUNK_HEADER = ["asset_id", "chunk_index", "t0", "address", "stored_bytes", "sha256"]
UNPINNED = "-"  # chunks.tsv sha256 placeholder until the first download pins it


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


def selected_t0() -> list[int]:
    return [(START_CHUNK + k) * CHUNK_FRAMES for k in range(BLOCK_CHUNKS)]


def load_pins(recipe_dir: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    chunks: dict[str, list[dict[str, str]]] = {}
    for row in read_tsv(recipe_dir / "chunks.tsv"):
        chunks.setdefault(row["asset_id"], []).append(row)
    if set(chunks) != {s["asset_id"] for s in sessions} or len(sessions) != len(chunks):
        raise ValueError("chunks.tsv and sessions.tsv disagree on the asset set")
    for s in sessions:
        aid = s["asset_id"]
        chunks[aid].sort(key=lambda r: int(r["t0"]))
        if [int(r["t0"]) for r in chunks[aid]] != selected_t0():
            raise ValueError(f"{aid}: chunks.tsv does not list exactly the block chunks {selected_t0()}")
        for r in chunks[aid]:
            if int(r["chunk_index"]) * CHUNK_FRAMES != int(r["t0"]):
                raise ValueError(f"{aid}: chunk_index/t0 mismatch in chunks.tsv")
    return sessions, chunks


def sample_name(session: dict[str, str]) -> str:
    return f"sub-{session['subject_id']}_ses-{session['session_id']}_{session['asset_id'][:8]}.u8"


def chunk_file(download_dir: Path, aid: str, t0: int) -> Path:
    return download_dir / "sessions" / aid / "chunks" / f"chunk_t{t0:06d}.zlib"


# --------------------------------------------------------------------- HDF5
def read_layout(f: H.H5File) -> dict[str, object]:
    """Check the device and OnePhotonSeries and list the complete chunk grid.

    Raises H.MissingBlock when a metadata block is not cached and ValueError on
    any structural surprise.
    """
    identifier = f.scalar_string(f.resolve("/identifier"))
    device = f.attributes(f.messages(f.resolve(DEVICE_PATH)))
    for key, want in DEVICE_PINS.items():
        got = device.get(key)
        if type(got) is not type(want) or got != want:
            raise ValueError(f"device attribute {key}={got!r}, expected {want!r}")
    led0 = device.get("led0")
    if type(led0) is not int or not 0 < led0 <= 100:
        raise ValueError(f"device led0={led0!r} is not an integer percentage")
    ops = f.resolve(OPS_PATH)
    attrs = f.attributes(f.messages(ops))
    if attrs.get("neurodata_type") != "OnePhotonSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"{OPS_PATH} is {attrs.get('namespace')}:{attrs.get('neurodata_type')}")
    if attrs.get("description") != OPS_DESCRIPTION:
        raise ValueError(f"unexpected OnePhotonSeries description {attrs.get('description')!r}")
    links = f.group_links(ops)
    if links.get("data") is None:
        raise ValueError(f"{OPS_PATH} lacks a data dataset")
    info = f.dataset(links["data"])
    shape = tuple(info["shape"])
    if len(shape) != 3 or shape[1:] != (SIDE, SIDE) or shape[0] < (START_CHUNK + BLOCK_CHUNKS) * CHUNK_FRAMES:
        raise ValueError(f"OnePhotonSeries data has unexpected shape {shape}")
    dtype = bytes(info["datatype"])
    if dtype[:16] != H5T_STD_U8LE or any(dtype[16:]):
        raise ValueError(f"OnePhotonSeries data is not H5T_STD_U8LE ({dtype.hex()})")
    if info["layout_class"] != 2:
        raise ValueError(f"OnePhotonSeries data layout class {info['layout_class']} is not chunked")
    if tuple(info["chunk_shape"]) != (CHUNK_FRAMES, SIDE, SIDE) or int(info["element_size"]) != 1:
        raise ValueError(f"unexpected chunk geometry {info['chunk_shape']} element={info['element_size']}")
    filters = list(info["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        raise ValueError(f"filter pipeline must be deflate level {DEFLATE_LEVEL} only, got {filters}")
    dattrs = info["attributes"]
    if (dattrs.get("unit") != "n.a." or float(dattrs.get("conversion", -1)) != 1.0
            or float(dattrs.get("offset", -1)) != 0.0):
        raise ValueError(f"OnePhotonSeries data attributes changed: {dattrs}")
    frames = int(shape[0])
    btree = int(info["chunk_btree"])
    records = f.chunks(btree, 3)  # full walk: the whole grid must be present
    expected = {(t, 0, 0, 0) for t in range(0, frames, CHUNK_FRAMES)}
    offsets = [tuple(item["offsets"]) for item in records]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"chunk grid mismatch: {len(offsets)} chunks vs {len(expected)} expected")
    grid = []
    for item in sorted(records, key=lambda entry: entry["offsets"]):
        if int(item["filter_mask"]) != 0:
            raise ValueError("chunk skipped a filter (nonzero filter mask)")
        address, stored = int(item["address"]), int(item["stored_bytes"])
        if stored <= 0 or address == H.UNDEFINED_ADDRESS or address + stored > f.size:
            raise ValueError(f"chunk {item['offsets']} not allocated inside the file")
        grid.append((int(item["offsets"][0]), address, stored))
    spans = sorted((a, a + s) for _, a, s in grid)
    for (_, end), (start, _) in zip(spans, spans[1:]):
        if start < end:
            raise ValueError("chunks overlap in the file")
    by_t0 = {t0: (address, stored) for t0, address, stored in grid}
    block = [(t0 // CHUNK_FRAMES, t0, by_t0[t0][0], by_t0[t0][1]) for t0 in selected_t0()]
    return {"identifier": identifier, "frames": frames, "led0": led0, "chunk_btree": btree,
            "grid_chunks": len(grid), "block": block}


def check_layout_against_pins(session: dict[str, str], pinned: list[dict[str, str]], layout: dict[str, object]) -> None:
    aid = session["asset_id"]
    if layout["identifier"] != session["nwb_identifier"]:
        raise ValueError(f"{aid}: NWB identifier {layout['identifier']!r} != pinned {session['nwb_identifier']!r}")
    for key in ("frames", "led0", "chunk_btree"):
        if int(layout[key]) != int(session[key]):
            raise ValueError(f"{aid}: {key}={layout[key]} != pinned {session[key]}")
    want = [(int(p["chunk_index"]), int(p["t0"]), int(p["address"]), int(p["stored_bytes"])) for p in pinned]
    if list(layout["block"]) != want:
        raise ValueError(f"{aid}: block chunk list differs from chunks.tsv")


def inflate_chunk(payload: bytes) -> bytes:
    return H.inflate_exact(payload, CHUNK_BYTES)


def histogram(data: bytes) -> list[int]:
    return [data.count(v) for v in range(256)]


def degenerate_reason(sample: bytes, hist: list[int]) -> str:
    """Shared rule (verify_frames.py re-implements it independently)."""
    if sum(1 for c in hist if c) < MIN_DISTINCT:
        return f"fewer than {MIN_DISTINCT} distinct values"
    for k in range(len(sample) // FRAME):
        frame = sample[k * FRAME : (k + 1) * FRAME]
        if frame.count(frame[0]) == FRAME:
            return f"frame {k} is constant"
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
                or API_DOWNLOAD.format(aid=aid) not in asset.get("contentUrl", [])
                or asset.get("encodingFormat") != "application/x-nwb"
                or "dandi:OpenAccess" not in [a.get("status") for a in asset.get("access", [])]):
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
        url = API_DOWNLOAD.format(aid=aid)
        store = H.BlockStore(download_dir / "sessions" / aid / "meta", size, BLOCK_SIZE)
        pinned_blocks = [int(b) for b in s["meta_blocks"].split(",")]
        missing = [b for b in pinned_blocks if not store.block_path(b).is_file()]
        if missing:
            for b in missing:
                start, end = store.block_span(b)
                requests.append([aid, b, start, end - 1, url, size, s["dandi_etag"]])
            continue
        try:
            layout = read_layout(H.H5File(store, size))
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            requests.append([aid, exc.index, start, end - 1, url, size, s["dandi_etag"]])
            continue
        check_layout_against_pins(s, chunks[aid], layout)
        extra = sorted(store.used - set(pinned_blocks))
        if extra:
            print(f"note: {aid} walk used unpinned blocks {extra}")
        for p in chunks[aid]:
            start = int(p["address"])
            end = start + int(p["stored_bytes"]) - 1
            ranges.append([aid, p["t0"], start, end, url, size, s["dandi_etag"],
                           str(chunk_file(download_dir, aid, int(p["t0"])).relative_to(download_dir))])
    write_tsv(download_dir / "block_requests.tsv",
              ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
    if requests:
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "chunk_ranges.tsv",
              ["asset_id", "t0", "start", "end", "url", "total", "etag", "local_path"], ranges)
    print(f"meta-plan ok sessions={len(sessions)} chunk_ranges={len(ranges)} "
          f"bytes={sum(r[3] - r[2] + 1 for r in ranges)}")
    return 0


def cmd_inventory(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, chunks = load_pins(recipe_dir)
    rows = []
    total = unpinned = 0
    for s in sessions:
        aid = s["asset_id"]
        for p in chunks[aid]:
            path = chunk_file(download_dir, aid, int(p["t0"]))
            payload = path.read_bytes()
            if len(payload) != int(p["stored_bytes"]):
                raise SystemExit(f"ERROR: {path} has {len(payload)} bytes, expected {p['stored_bytes']}")
            sha = hashlib.sha256(payload).hexdigest()
            if p["sha256"] != UNPINNED:
                if sha != p["sha256"]:
                    raise SystemExit(f"ERROR: {path} sha256 {sha} != pinned {p['sha256']}")
            else:
                unpinned += 1
            data = inflate_chunk(payload)
            if data.count(data[0]) == len(data):
                raise SystemExit(f"ERROR: {path} inflates to a constant chunk")
            rows.append([aid, p["chunk_index"], p["t0"], len(payload), sha, data.count(0), data.count(255)])
            total += len(payload)
    write_tsv(download_dir / "inventory.tsv",
              ["asset_id", "chunk_index", "t0", "stored_bytes", "sha256", "zeros", "saturated"], rows)
    print(f"inventory ok chunks={len(rows)} bytes={total} unpinned_sha256={unpinned}")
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
    hist_total = [0] * 256
    total_bytes = 0
    for s in sessions:
        aid = s["asset_id"]
        parts = []
        for p in chunks[aid]:
            payload = chunk_file(download_dir, aid, int(p["t0"])).read_bytes()
            parts.append(inflate_chunk(payload))
        sample = b"".join(parts)  # chunks are whole frames: concatenation is frame order
        if len(sample) != SAMPLE_VALUES:
            raise SystemExit(f"ERROR: {aid} sample has {len(sample)} bytes")
        hist = histogram(sample)
        reason = degenerate_reason(sample, hist)
        if reason:
            raise SystemExit(f"ERROR: {aid} sample is degenerate: {reason}")
        name = sample_name(s)
        (sample_dir / name).write_bytes(sample)
        present = [v for v in range(256) if hist[v]]
        mean = sum(v * c for v, c in enumerate(hist)) / len(sample)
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
            "shape": [SAMPLE_FRAMES, SIDE, SIDE],
            "axes": ["frame", "sensor_row", "sensor_col"],
            "subject_id": s["subject_id"],
            "session_id": s["session_id"],
            "asset_id": aid,
            "nwb_identifier": s["nwb_identifier"],
            "led0": int(s["led0"]),
            "session_frames": int(s["frames"]),
            "frame_start": FRAME_START,
            "frame_stop": FRAME_START + SAMPLE_FRAMES,
            "chunk_indices": [int(p["chunk_index"]) for p in chunks[aid]],
            "distinct_values": len(present),
            "zero_count": hist[0],
            "saturated_count": hist[255],
            "min": present[0],
            "max": present[-1],
            "mean": round(mean, 4),
            "sha256": hashlib.sha256(sample).hexdigest(),
        })
        total_bytes += len(sample)
        for v, c in enumerate(hist):
            hist_total[v] += c
        print(f"sample {name} min={present[0]} max={present[-1]} mean={mean:.2f} distinct={len(present)} "
              f"saturated={hist[255]}", flush=True)
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "total_bytes": total_bytes, "total_values": total_bytes,
        "per_subject": {sub: sum(1 for r in index_rows if r["subject_id"] == sub)
                        for sub in sorted({r["subject_id"] for r in index_rows})},
        "value_histogram": {str(v): c for v, c in enumerate(hist_total) if c},
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build ok samples={len(index_rows)} bytes={total_bytes} per_subject={summary['per_subject']}")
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
