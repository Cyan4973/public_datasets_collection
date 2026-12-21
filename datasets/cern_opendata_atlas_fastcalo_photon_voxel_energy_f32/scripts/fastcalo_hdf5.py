#!/usr/bin/env python3
"""Range-plan, decode, build and verify ATLAS FastCaloSim photon showers.

Source: CERN Open Data record 93941, file regular_dataset_full_val.hdf5
(HDF5 superblock v0, v1 B-trees, chunked DEFLATE datasets). Pure standard
library: the HDF5 metadata needed for the selected row block is walked from
small HTTP range fetches (see download.sh), the compressed chunks are inflated
with zlib, and each shower is written as its 5 x 336 native float32 voxel
energies in fixed layer order (0, 1, 2, 3, 12).

Commands:
  plan       walk HDF5 metadata from fetched nodes; exit 3 with
             node_requests.tsv while nodes are missing; otherwise write
             chunk_plan.tsv / data_ranges.tsv / layout.json
  inventory  check every range file, inflate every chunk, hash ranges
  build      emit samples, index and ingest stats
  verify     independently re-derive every sample from the ranges and compare
  selftest   check both transposition paths on synthetic chunks
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import statistics
import struct
import sys
import zlib

DATASET_ID = "cern_opendata_atlas_fastcalo_photon_voxel_energy_f32"
SERIES_ID = "atlas_photon_shower_voxel_energy_fraction_f32"
RECORD_ID = "93941"
DOI = "10.7483/OPENDATA.ATLAS.8CT0.8CWA"
RECORD_TITLE = (
    "Photon showers in the ATLAS fast calorimeter simulation: A voxelized dataset "
    "with minimized information loss and improved ML models"
)
SOURCE_NAME = "regular_dataset_full_val.hdf5"
SOURCE_SIZE = 9_098_336_249
SOURCE_CHECKSUM = "adler32:e51b16d7"
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"

LAYERS = ("energy_layer_0", "energy_layer_1", "energy_layer_2", "energy_layer_3", "energy_layer_12")
LAYER_NUMBERS = (0, 1, 2, 3, 12)
AUX_DATASET = "incident_energy"
TOTAL_SHOWERS = 4_052_848
VOXELS = 336
CHUNK_ROWS = 15_832
CHUNK_COLS = 3
AUX_CHUNK_ROWS = 7_916
ROW_BLOCKS = 1
SHOWERS = CHUNK_ROWS * ROW_BLOCKS
SHOWER_VALUES = VOXELS * len(LAYERS)
SHOWER_BYTES = SHOWER_VALUES * 4
CHUNK_DECODED_BYTES = CHUNK_ROWS * CHUNK_COLS * 4
AUX_CHUNK_DECODED_BYTES = AUX_CHUNK_ROWS * 8

# Root-group membership observed at probe time (2026-12-21).
EXPECTED_LINKS = frozenset(
    [f"energy_layer_{n}" for n in LAYER_NUMBERS]
    + [f"{kind}_{axis}_layer_{n}" for kind in ("binstart", "binsize") for axis in ("alpha", "radius") for n in LAYER_NUMBERS]
    + ["center_eta", "incident_energy"]
)
H5T_IEEE_F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
H5T_IEEE_F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
DEFLATE9_PIPELINE = bytes.fromhex("010100000000000001000800010001006465666c617465000900000000000000")
NODE_FETCH_BYTES = 4096
MAX_RANGE_BYTES = 64 * 1024 * 1024
RANGE_GAP_BYTES = 65_536
# Pinned from the probe-time metadata walk (see README "Probe evidence").
EXPECTED_CHUNKS = len(LAYERS) * (VOXELS // CHUNK_COLS) * ROW_BLOCKS + (CHUNK_ROWS // AUX_CHUNK_ROWS) * ROW_BLOCKS
EXPECTED_COMPRESSED_BYTES = 35_977_822
EXPECTED_PLAN_SHA256 = "ea9ce788f3488bd9d10f1bc3f6ee8fd165152bd4c06a2b591b0c5610cad28933"


class Missing(Exception):
    def __init__(self, address: int) -> None:
        super().__init__(address)
        self.address = address


def u16(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<H", raw, offset)[0]


def u32(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<I", raw, offset)[0]


def u64(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<Q", raw, offset)[0]


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def render_tsv(rows: list[dict], fields: tuple[str, ...]) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


class SparseFile:
    """Reads byte spans from fetched metadata nodes (nodes/node_<addr>.bin)."""

    def __init__(self, node_dir: Path) -> None:
        self.spans: list[tuple[int, bytes]] = []
        if node_dir.is_dir():
            for path in sorted(node_dir.glob("node_*.bin")):
                address = int(path.stem.split("_", 1)[1])
                expected = min(NODE_FETCH_BYTES, SOURCE_SIZE - address)
                data = path.read_bytes()
                if len(data) != expected:
                    raise SystemExit(f"metadata node {path.name} has {len(data)} bytes, expected {expected}")
                self.spans.append((address, data))

    def read(self, address: int, size: int) -> bytes:
        if address < 0 or address + size > SOURCE_SIZE:
            raise SystemExit(f"metadata read outside file: {address}+{size}")
        for start, data in self.spans:
            if start <= address and address + size <= start + len(data):
                return data[address - start:address - start + size]
        raise Missing(address)


def object_messages(src: SparseFile, address: int) -> list[tuple[int, bytes]]:
    head = src.read(address, 16)
    if head[0] != 1:
        raise SystemExit(f"unsupported object header version at {address}")
    count = u16(head, 2)
    size = u32(head, 8)
    blocks = [src.read(address + 16, size)]
    messages: list[tuple[int, bytes]] = []
    while blocks and len(messages) < count:
        block = blocks.pop(0)
        cursor = 0
        while cursor + 8 <= len(block) and len(messages) < count:
            kind = u16(block, cursor)
            msize = u16(block, cursor + 2)
            payload = block[cursor + 8:cursor + 8 + msize]
            if len(payload) != msize:
                raise SystemExit(f"truncated object-header message at {address}")
            messages.append((kind, payload))
            cursor += 8 + msize
            if kind == 16:
                blocks.append(src.read(u64(payload, 0), u64(payload, 8)))
    if len(messages) != count:
        raise SystemExit(f"object header {address}: {len(messages)} of {count} messages decoded")
    return messages


def one(messages: list[tuple[int, bytes]], kind: int, name: str) -> bytes:
    found = [payload for mkind, payload in messages if mkind == kind]
    if len(found) != 1:
        raise SystemExit(f"{name}: expected one message of type {kind}, found {len(found)}")
    return found[0]


def root_links(src: SparseFile) -> dict[str, int]:
    sb = src.read(0, 96)
    if sb[:8] != HDF5_SIGNATURE or sb[8] != 0 or sb[13:15] != b"\x08\x08":
        raise SystemExit("source is not the expected HDF5 superblock v0 with 8-byte offsets")
    if u64(sb, 24) != 0 or u64(sb, 40) != SOURCE_SIZE:
        raise SystemExit("HDF5 base address or end-of-file address changed")
    btree, heap = u64(sb, 80), u64(sb, 88)
    bt_head = src.read(btree, 24)
    if bt_head[:4] != b"TREE" or bt_head[4] != 0 or bt_head[5] != 0:
        raise SystemExit("unexpected root-group B-tree")
    heap_head = src.read(heap, 32)
    if heap_head[:4] != b"HEAP":
        raise SystemExit("unexpected root-group local heap")
    heap_size, heap_data = u64(heap_head, 8), u64(heap_head, 24)
    names = src.read(heap_data, heap_size)
    entries = u16(bt_head, 6)
    body = src.read(btree + 24, entries * 16 + 8)
    links: dict[str, int] = {}
    missing: list[int] = []
    for index in range(entries):
        child = u64(body, index * 16 + 8)
        try:
            node_head = src.read(child, 8)
            if node_head[:4] != b"SNOD":
                raise SystemExit("unexpected symbol-table node")
            symbols = u16(node_head, 6)
            node = src.read(child + 8, symbols * 40)
        except Missing as error:
            missing.append(error.address)
            continue
        for k in range(symbols):
            name_offset = u64(node, k * 40)
            end = names.index(b"\0", name_offset)
            links[names[name_offset:end].decode("ascii")] = u64(node, k * 40 + 8)
    if missing:
        raise Missing(missing[0])
    if set(links) != EXPECTED_LINKS:
        raise SystemExit(f"root-group membership changed: {sorted(set(links) ^ EXPECTED_LINKS)}")
    return links


def dataset_layout(src: SparseFile, name: str, address: int) -> dict[str, object]:
    messages = object_messages(src, address)
    space = one(messages, 1, name)
    dtype = one(messages, 3, name)
    layout = one(messages, 8, name)
    pipeline = one(messages, 11, name)
    if space[0] != 1:
        raise SystemExit(f"{name}: unexpected dataspace version")
    rank = space[1]
    shape = struct.unpack_from("<" + "Q" * rank, space, 8)
    if layout[0] != 3 or layout[1] != 2:
        raise SystemExit(f"{name}: not an HDF5 v3 chunked layout")
    dims = layout[2]
    chunk = struct.unpack_from("<" + "I" * dims, layout, 11)
    if pipeline != DEFLATE9_PIPELINE:
        raise SystemExit(f"{name}: filter pipeline is not exactly DEFLATE level 9")
    if name == AUX_DATASET:
        expected_type, expected_shape, expected_chunk = H5T_IEEE_F64LE, (TOTAL_SHOWERS,), (AUX_CHUNK_ROWS, 8)
    else:
        expected_type, expected_shape, expected_chunk = H5T_IEEE_F32LE, (TOTAL_SHOWERS, VOXELS), (CHUNK_ROWS, CHUNK_COLS, 4)
    if dtype[:20] != expected_type or any(dtype[20:]):
        raise SystemExit(f"{name}: datatype changed: {dtype.hex()}")
    if tuple(shape) != expected_shape or tuple(chunk) != expected_chunk:
        raise SystemExit(f"{name}: shape/chunk changed: {shape} {chunk}")
    return {"shape": list(shape), "chunk": list(chunk), "btree": u64(layout, 3), "key_dims": dims}


def walk_chunks(src: SparseFile, name: str, root: int, key_dims: int, rows: int,
                chunks: list[dict], missing: set[int]) -> None:
    key_size = 8 + 8 * key_dims
    visited: set[int] = set()

    def visit(address: int, expected_level: int | None) -> None:
        if address in visited:
            raise SystemExit(f"{name}: cyclic B-tree at {address}")
        visited.add(address)
        try:
            head = src.read(address, 24)
            if head[:4] != b"TREE" or head[4] != 1:
                raise SystemExit(f"{name}: not a chunk B-tree node at {address}")
            level, entries = head[5], u16(head, 6)
            body = src.read(address + 24, entries * (key_size + 8) + key_size)
        except Missing as error:
            missing.add(error.address)
            return
        if expected_level is not None and level != expected_level:
            raise SystemExit(f"{name}: B-tree level mismatch at {address}")
        for index in range(entries):
            base = index * (key_size + 8)
            csize, mask = u32(body, base), u32(body, base + 4)
            offsets = struct.unpack_from("<" + "Q" * key_dims, body, base + 8)
            child = u64(body, base + key_size)
            if offsets[0] >= rows:
                break
            if level:
                visit(child, level - 1)
            else:
                chunks.append({
                    "dataset": name,
                    "row_offset": offsets[0],
                    "column_offset": offsets[1] if key_dims == 3 else 0,
                    "source_offset": child,
                    "compressed_bytes": csize,
                    "filter_mask": mask,
                })

    visit(root, None)


def plan(download_dir: Path) -> tuple[dict, list[dict], set[int]]:
    src = SparseFile(download_dir / "nodes")
    try:
        links = root_links(src)
    except Missing as error:
        return {}, [], {error.address}
    layouts: dict[str, dict] = {}
    chunks: list[dict] = []
    missing: set[int] = set()
    for name in LAYERS + (AUX_DATASET,):
        try:
            layouts[name] = dataset_layout(src, name, links[name])
        except Missing as error:
            missing.add(error.address)
            continue
        info = layouts[name]
        walk_chunks(src, name, int(info["btree"]), int(info["key_dims"]), SHOWERS, chunks, missing)
    return layouts, chunks, missing


def chunk_sort_key(chunk: dict) -> tuple:
    order = {name: i for i, name in enumerate(LAYERS + (AUX_DATASET,))}
    return (order[chunk["dataset"]], int(chunk["row_offset"]), int(chunk["column_offset"]))


def validate_grid(chunks: list[dict]) -> None:
    expected = {
        (name, row, col)
        for name in LAYERS
        for row in range(0, SHOWERS, CHUNK_ROWS)
        for col in range(0, VOXELS, CHUNK_COLS)
    } | {(AUX_DATASET, row, 0) for row in range(0, SHOWERS, AUX_CHUNK_ROWS)}
    actual = [(c["dataset"], int(c["row_offset"]), int(c["column_offset"])) for c in chunks]
    if set(actual) != expected or len(actual) != len(expected) or len(actual) != EXPECTED_CHUNKS:
        raise SystemExit(f"chunk grid mismatch: have {len(actual)}, expected {len(expected)}")
    for c in chunks:
        if int(c["filter_mask"]) != 0 or int(c["compressed_bytes"]) <= 0:
            raise SystemExit(f"unexpected chunk filter mask/size: {c}")


CHUNK_FIELDS = ("dataset", "row_offset", "column_offset", "source_offset", "compressed_bytes", "filter_mask")


def coalesce(chunks: list[dict]) -> list[dict]:
    spans = sorted((int(c["source_offset"]), int(c["source_offset"]) + int(c["compressed_bytes"]) - 1) for c in chunks)
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + RANGE_GAP_BYTES and end - merged[-1][0] + 1 <= MAX_RANGE_BYTES:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [
        {"range_id": f"range_{i:03d}_{s}_{e}", "start": s, "end": e, "length": e - s + 1}
        for i, (s, e) in enumerate(merged)
    ]


def command_plan(args: argparse.Namespace) -> None:
    layouts, chunks, missing = plan(args.download_dir)
    requests = [{"address": a, "length": min(NODE_FETCH_BYTES, SOURCE_SIZE - a)} for a in sorted(missing)]
    (args.download_dir / "node_requests.tsv").write_text(render_tsv(requests, ("address", "length")), encoding="utf-8")
    if missing:
        print(f"missing_metadata_nodes={len(missing)}")
        raise SystemExit(3)
    chunks.sort(key=chunk_sort_key)
    validate_grid(chunks)
    plan_text = render_tsv(chunks, CHUNK_FIELDS)
    plan_sha = hashlib.sha256(plan_text.encode()).hexdigest()
    compressed = sum(int(c["compressed_bytes"]) for c in chunks)
    if EXPECTED_PLAN_SHA256 and plan_sha != EXPECTED_PLAN_SHA256:
        raise SystemExit(f"chunk plan changed: sha256 {plan_sha} != pinned {EXPECTED_PLAN_SHA256}")
    if EXPECTED_COMPRESSED_BYTES and compressed != EXPECTED_COMPRESSED_BYTES:
        raise SystemExit(f"compressed chunk bytes changed: {compressed} != {EXPECTED_COMPRESSED_BYTES}")
    ranges = coalesce(chunks)
    (args.download_dir / "chunk_plan.tsv").write_text(plan_text, encoding="utf-8")
    (args.download_dir / "data_ranges.tsv").write_text(render_tsv(ranges, ("range_id", "start", "end", "length")), encoding="utf-8")
    (args.download_dir / "layout.json").write_text(json.dumps({
        "datasets": layouts,
        "selected_showers": SHOWERS,
        "selected_chunks": len(chunks),
        "compressed_chunk_bytes": compressed,
        "range_bytes": sum(r["length"] for r in ranges),
        "chunk_plan_sha256": plan_sha,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"plan_complete chunks={len(chunks)} compressed_bytes={compressed} ranges={len(ranges)} "
          f"range_bytes={sum(r['length'] for r in ranges)} plan_sha256={plan_sha}")


def validate_record(path: Path) -> None:
    if not path.is_file():
        raise SystemExit("missing record metadata")
    record = json.loads(path.read_text(encoding="utf-8"))
    meta = record.get("metadata", {})
    if str(meta.get("recid")) != RECORD_ID or meta.get("doi") != DOI or meta.get("title") != RECORD_TITLE:
        raise SystemExit("CERN Open Data record identity changed")
    if meta.get("type", {}).get("primary") != "Dataset":
        raise SystemExit("record is no longer typed as a Dataset (portal CC0 waiver covers datasets)")
    files = [f for f in meta.get("files", meta.get("_files", [])) if f.get("key") == SOURCE_NAME]
    if len(files) != 1 or int(files[0].get("size", 0)) != SOURCE_SIZE or files[0].get("checksum") != SOURCE_CHECKSUM:
        raise SystemExit("source file size or checksum changed in record metadata")


def load_plan(download_dir: Path) -> list[dict]:
    """Re-walk metadata and require it to match the stored chunk plan."""
    _layouts, chunks, missing = plan(download_dir)
    if missing:
        raise SystemExit(f"metadata nodes missing: {sorted(missing)[:5]}")
    chunks.sort(key=chunk_sort_key)
    validate_grid(chunks)
    stored = read_tsv(download_dir / "chunk_plan.tsv")
    fresh = [{k: str(c[k]) for k in CHUNK_FIELDS} for c in chunks]
    if stored != fresh:
        raise SystemExit("stored chunk plan differs from a fresh HDF5 B-tree walk")
    return chunks


class Ranges:
    def __init__(self, download_dir: Path, check_hashes: dict[str, str] | None) -> None:
        self.items: list[tuple[int, int, bytes]] = []
        for row in read_tsv(download_dir / "data_ranges.tsv"):
            path = download_dir / "ranges" / f"{row['range_id']}.bin"
            if not path.is_file() or path.stat().st_size != int(row["length"]):
                raise SystemExit(f"missing or truncated range file {path.name}")
            if check_hashes is not None and file_hash(path) != check_hashes.get(row["range_id"]):
                raise SystemExit(f"range sha256 mismatch: {path.name}")
            self.items.append((int(row["start"]), int(row["end"]), path.read_bytes()))

    def chunk(self, c: dict) -> bytes:
        start, size = int(c["source_offset"]), int(c["compressed_bytes"])
        for rs, re_, data in self.items:
            if rs <= start and start + size - 1 <= re_:
                raw = data[start - rs:start - rs + size]
                try:
                    decoded = zlib.decompress(raw)
                except zlib.error as error:
                    raise SystemExit(f"DEFLATE failure for {c['dataset']} chunk at {start}: {error}") from error
                expected = AUX_CHUNK_DECODED_BYTES if c["dataset"] == AUX_DATASET else CHUNK_DECODED_BYTES
                if len(decoded) != expected:
                    raise SystemExit(f"decoded size mismatch for {c['dataset']} chunk at {start}")
                return decoded
        raise SystemExit(f"chunk at {start} not covered by downloaded ranges")


def command_inventory(args: argparse.Namespace) -> None:
    validate_record(args.download_dir / "record.json")
    chunks = load_plan(args.download_dir)
    ranges = Ranges(args.download_dir, None)
    for c in chunks:
        ranges.chunk(c)
    hashes = []
    for row in read_tsv(args.download_dir / "data_ranges.tsv"):
        path = args.download_dir / "ranges" / f"{row['range_id']}.bin"
        hashes.append({"range_id": row["range_id"], "start": int(row["start"]), "end": int(row["end"]),
                       "size_bytes": int(row["length"]), "sha256": file_hash(path)})
    inventory = {
        "dataset_id": DATASET_ID, "record_id": RECORD_ID, "doi": DOI, "source_file": SOURCE_NAME,
        "source_size_bytes": SOURCE_SIZE, "source_checksum": SOURCE_CHECKSUM, "selected_showers": SHOWERS,
        "selected_chunks": len(chunks), "range_bytes": sum(h["size_bytes"] for h in hashes), "ranges": hashes,
        "chunk_plan_sha256": file_hash(args.download_dir / "chunk_plan.tsv"),
    }
    (args.download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"inventory=ok chunks={len(chunks)} inflated_ok ranges={len(hashes)} range_bytes={inventory['range_bytes']}")


# ----- two independent transposition paths ---------------------------------

def assemble_layer_strided(decoded: dict[int, bytes], rows: int) -> array.array:
    """Build path: array extended-slice assignment, raw float32 words only."""
    layer = array.array("f", bytes(rows * VOXELS * 4))
    for col, payload in decoded.items():
        strip = array.array("f")
        strip.frombytes(payload)
        for k in range(CHUNK_COLS):
            layer[col + k::VOXELS] = strip[k::CHUNK_COLS]
    return layer


def assemble_layer_bytewise(decoded: dict[int, bytes], rows: int) -> bytearray:
    """Verify path: per-row 12-byte copies into a row-major byte matrix."""
    row_bytes = VOXELS * 4
    out = bytearray(rows * row_bytes)
    width = CHUNK_COLS * 4
    for col, payload in decoded.items():
        target = col * 4
        source = 0
        for _ in range(rows):
            out[target:target + width] = payload[source:source + width]
            target += row_bytes
            source += width
    return out


def shower_profile(payload: bytes) -> dict:
    values = array.array("f")
    values.frombytes(payload)
    if len(values) != SHOWER_VALUES:
        raise SystemExit("shower value count mismatch")
    try:
        total = math.fsum(values)  # NaN -> nan, +/-inf -> inf or ValueError
    except (ValueError, OverflowError):
        total = math.nan
    if not math.isfinite(total):
        raise SystemExit("non-finite voxel energy")
    minimum, maximum = min(values), max(values)
    if minimum == maximum:
        raise SystemExit("constant shower payload")
    layer_zeros = [values[i * VOXELS:(i + 1) * VOXELS].count(0.0) for i in range(len(LAYERS))]
    negatives = sum(1 for v in values if v < 0.0) if minimum < 0.0 else 0
    return {
        "minimum": minimum, "maximum": maximum, "zero_count": sum(layer_zeros), "layer_zero_counts": layer_zeros,
        "negative_count": negatives, "voxel_sum": total, "sha256": hashlib.sha256(payload).hexdigest(),
    }


def scan(download_dir: Path, bytewise: bool, consumer) -> dict:
    validate_record(download_dir / "record.json")
    inv_path = download_dir / "download_inventory.json"
    if not inv_path.is_file():
        raise SystemExit("missing download inventory")
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    if inventory.get("selected_showers") != SHOWERS or inventory.get("source_checksum") != SOURCE_CHECKSUM:
        raise SystemExit("download inventory does not match this recipe")
    chunks = load_plan(download_dir)
    ranges = Ranges(download_dir, {r["range_id"]: r["sha256"] for r in inventory["ranges"]})
    layers: list[bytes] = []
    for name in LAYERS:
        decoded = {int(c["column_offset"]): ranges.chunk(c) for c in chunks if c["dataset"] == name}
        if bytewise:
            layers.append(bytes(assemble_layer_bytewise(decoded, SHOWERS)))
        else:
            layers.append(assemble_layer_strided(decoded, SHOWERS).tobytes())
    energy = array.array("d")
    for c in chunks:
        if c["dataset"] == AUX_DATASET:
            energy.frombytes(ranges.chunk(c))
    if len(energy) != SHOWERS:
        raise SystemExit("incident_energy length mismatch")
    if sys.byteorder != "little":
        raise SystemExit("this recipe expects a little-endian host")
    row_bytes = VOXELS * 4
    aggregate = hashlib.sha256()
    profiles = []
    seen: set[str] = set()
    duplicates = 0
    for row in range(SHOWERS):
        payload = b"".join(layer[row * row_bytes:(row + 1) * row_bytes] for layer in layers)
        profile = shower_profile(payload)
        if profile["sha256"] in seen:
            duplicates += 1
        seen.add(profile["sha256"])
        aggregate.update(payload)
        profile["incident_energy_mev"] = energy[row]
        profiles.append(profile)
        consumer(row, payload, profile)
    if duplicates > SHOWERS // 100:
        raise SystemExit(f"too many duplicate shower payloads: {duplicates}")
    total_values = SHOWERS * SHOWER_VALUES
    zero_total = sum(p["zero_count"] for p in profiles)
    if zero_total >= 0.95 * total_values:
        raise SystemExit("output is degenerate (>= 95% zeros)")
    zero_fracs = sorted(p["zero_count"] / SHOWER_VALUES for p in profiles)
    sums = sorted(p["voxel_sum"] for p in profiles)
    ratio = [p["voxel_sum"] for p in profiles]
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "record_id": RECORD_ID, "source_file": SOURCE_NAME,
        "layers": list(LAYERS), "sample_count": SHOWERS, "values_per_sample": SHOWER_VALUES,
        "value_count": total_values, "total_size_bytes": SHOWERS * SHOWER_BYTES,
        "minimum": min(p["minimum"] for p in profiles), "maximum": max(p["maximum"] for p in profiles),
        "zero_count": zero_total, "zero_fraction": zero_total / total_values,
        "negative_count": sum(p["negative_count"] for p in profiles),
        "median_shower_zero_fraction": statistics.median(zero_fracs),
        "max_shower_zero_fraction": zero_fracs[-1],
        "layer_zero_fraction": {
            name: sum(p["layer_zero_counts"][i] for p in profiles) / (SHOWERS * VOXELS) for i, name in enumerate(LAYERS)
        },
        "layer_median_shower_zero_fraction": {
            name: statistics.median(p["layer_zero_counts"][i] / VOXELS for p in profiles) for i, name in enumerate(LAYERS)
        },
        "voxel_sum_min": sums[0], "voxel_sum_median": statistics.median(sums), "voxel_sum_max": sums[-1],
        "voxel_sum_mean": math.fsum(ratio) / SHOWERS,
        "incident_energy_mev_min": min(energy), "incident_energy_mev_max": max(energy),
        "duplicate_payloads": duplicates, "aggregate_sha256": aggregate.hexdigest(),
    }


def index_row(row: int, rel_path: str, profile: dict) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "sample_path": rel_path,
        "source_file": SOURCE_NAME, "source_fields": list(LAYERS), "source_row": row,
        "source_incident_energy_mev": profile["incident_energy_mev"],
        "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
        "element_size_bytes": 4, "value_count": SHOWER_VALUES, "sample_size_bytes": SHOWER_BYTES,
        "sample_shape": [len(LAYERS), VOXELS], "sample_axes": ["calorimeter_layer_0_1_2_3_12", "voxel_source_order"],
        "natural_record_kind": "geant4_single_photon_calorimeter_shower",
        "minimum": profile["minimum"], "maximum": profile["maximum"], "zero_count": profile["zero_count"],
        "voxel_sum": profile["voxel_sum"], "sha256": profile["sha256"],
    }


def command_build(args: argparse.Namespace) -> None:
    out_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    rows: list[dict] = []

    def emit(row: int, payload: bytes, profile: dict) -> None:
        path = out_dir / f"photon_shower_row{row:07d}.bin"
        path.write_bytes(payload)
        rows.append(index_row(row, path.relative_to(args.data_root).as_posix(), profile))

    stats = scan(args.download_dir, False, emit)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "aggregate_sha256"}, sort_keys=True))
    print(f"built_samples={stats['sample_count']} values={stats['value_count']} bytes={stats['total_size_bytes']}")


def command_verify(args: argparse.Namespace) -> None:
    if not args.index.is_file() or not args.stats.is_file():
        raise SystemExit("missing sample index or ingest stats")
    indexed = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    stored = json.loads(args.stats.read_text(encoding="utf-8"))
    seen_paths = set()
    cursor = [0]

    def compare(row: int, payload: bytes, profile: dict) -> None:
        if cursor[0] >= len(indexed):
            raise SystemExit("index has fewer rows than showers")
        entry = indexed[cursor[0]]
        cursor[0] += 1
        expected = index_row(row, entry.get("sample_path", ""), profile)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            raise SystemExit(f"index mismatch row={row} fields={diff}")
        path = args.data_root / entry["sample_path"]
        if not path.is_file() or path.read_bytes() != payload:
            raise SystemExit(f"sample differs from fresh re-derivation: {path}")
        seen_paths.add(path.resolve())

    fresh = scan(args.download_dir, True, compare)
    if cursor[0] != len(indexed):
        raise SystemExit("index has extra rows")
    actual = {p.resolve() for p in args.samples_dir.rglob("*") if p.is_file()}
    if actual != seen_paths:
        raise SystemExit("samples directory has stale or missing files")
    if fresh != stored:
        diff = sorted(k for k in set(fresh) | set(stored) if fresh.get(k) != stored.get(k))
        raise SystemExit(f"ingest stats differ from fresh scan: {diff}")
    print(f"verified_samples={fresh['sample_count']} values={fresh['value_count']} bytes={fresh['total_size_bytes']} "
          f"zero_fraction={fresh['zero_fraction']:.4f} median_shower_zero_fraction={fresh['median_shower_zero_fraction']:.4f}")


def command_selftest(_args: argparse.Namespace) -> None:
    import random
    rng = random.Random(7)
    rows = 37
    matrix = array.array("f", [0.0] * (rows * VOXELS))
    for i in range(len(matrix)):
        matrix[i] = 0.0 if rng.random() < 0.4 else rng.uniform(1e-9, 0.2)
    raw = matrix.tobytes()
    decoded = {}
    for col in range(0, VOXELS, CHUNK_COLS):
        strip = bytearray()
        for r in range(rows):
            base = (r * VOXELS + col) * 4
            strip += raw[base:base + CHUNK_COLS * 4]
        decoded[col] = zlib.decompress(zlib.compress(bytes(strip), 9))
    a = assemble_layer_strided(decoded, rows).tobytes()
    b = bytes(assemble_layer_bytewise(decoded, rows))
    if a != raw or b != raw:
        raise SystemExit("selftest: transposition mismatch")
    # NaN payload / signed-zero bits must survive the strided path untouched.
    special = struct.pack("<3I", 0x7FC00001, 0x80000000, 0x00000001) * rows
    decoded = {col: special for col in range(0, VOXELS, CHUNK_COLS)}
    if assemble_layer_strided(decoded, rows).tobytes()[:12] != special[:12]:
        raise SystemExit("selftest: strided path altered float32 bit patterns")
    print("selftest=ok")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("plan", "inventory", "build", "verify", "selftest"))
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--samples-dir", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--stats", type=Path)
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()
    if args.command == "selftest":
        command_selftest(args)
        return
    if args.download_dir is None:
        parser.error("--download-dir is required")
    if args.command == "plan":
        command_plan(args)
    elif args.command == "inventory":
        command_inventory(args)
    else:
        if None in (args.samples_dir, args.index, args.stats, args.data_root):
            parser.error("build/verify need --samples-dir, --index, --stats, --data-root")
        (command_build if args.command == "build" else command_verify)(args)


if __name__ == "__main__":
    main()
