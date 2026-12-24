#!/usr/bin/env python3
"""Plan, inventory, build and verify ATLAS JetSet per-track silicon hit counts.

Source: CERN Open Data record 93940 (CC0-1.0), file mc-flavtag-ttbar-small.h5
(3,055,139,850 bytes, HDF5 superblock v0, v1 object headers, v1 chunk B-tree).
Only the 'tracks' compound dataset is used: shape (5,619,475 jets, 40 track
slots), 76-byte records, chunks of 2,048 jets x 40 slots, DEFLATE only.

The HDF5 metadata is walked from small HTTP range fetches (download.sh loops
on `plan`, which exits 3 with node_requests.tsv while nodes are missing). Every
3rd complete chunk (915 of the 2,743 complete chunks; the partial tail chunk is
never used) is range-fetched by its B-tree address and size, inflated with
zlib, and two one-byte members of the valid track records are written per
chunk, in jet-major then track-slot order:

  numberOfPixelHits  uint8 @4  -> pixel_hits_u8
  numberOfSCTHits    uint8 @7  -> sct_hits_u8
  valid              enum(int8: FALSE=0, TRUE=1) @75 selects the records

GN2v01_trackOrigin (int8 @9) is still parsed and its offset pinned as part of
the datatype check, but it is not emitted: it is a model-predicted class code
and a near-clone (Strict v2) of an existing 0..8 categorical family.

Commands:
  plan       walk HDF5 metadata; exit 3 with node_requests.tsv while nodes are
             missing; otherwise write chunk_inventory.tsv, selected_chunks.tsv
             and layout.json
  inventory  check every fetched chunk (size, inflate, valid enum), hash them
  build      emit samples, index and ingest stats (slice/compress path)
  verify     independently re-derive every sample (per-record struct path) and
             compare bytes, index rows and stats
  selftest   synthetic chunk + synthetic compound datatype checks
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import itertools
import json
from pathlib import Path
import shutil
import statistics
import struct
import zlib

DATASET_ID = "cern_opendata_atlas_jetset_track_silicon_hit_counts_u8"
RECORD_ID = "93940"
DOI = "10.7483/OPENDATA.ATLAS.QG8W.TO8P"
RECORD_TITLE = r"ATLAS $t\bar{t}$ simulation for ML-based jet flavour tagging (JetSet)"
SOURCE_NAME = "mc-flavtag-ttbar-small.h5"
SOURCE_SIZE = 3_055_139_850
SOURCE_CHECKSUM = "adler32:8d7e9098"
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"

TOTAL_JETS = 5_619_475
SLOTS = 40
RECORD_BYTES = 76
CHUNK_JETS = 2048
TOTAL_CHUNKS = 2744  # ceil(5,619,475 / 2,048); the last holds 1,811 jets
CHUNK_RECORDS = CHUNK_JETS * SLOTS
CHUNK_DECODED_BYTES = CHUNK_RECORDS * RECORD_BYTES  # 6,225,920
STRIDE = 3
SELECTED = tuple(i for i in range(0, TOTAL_CHUNKS, STRIDE) if (i + 1) * CHUNK_JETS <= TOTAL_JETS)
NATURAL_RECORD_KIND = "jetset_tracks_hdf5_chunk_2048_jets_valid_tracks"

EXPECTED_LINKS = frozenset(["eventwise", "jets", "tracks", "truth_hadrons"])
# version 1, one filter: id 1 (deflate), name "deflate", flags 1, one client value 7.
DEFLATE7_PIPELINE = bytes.fromhex("010100000000000001000800010001006465666c617465000700000000000000")
# sha256 of the 2,600-byte compound datatype message of /tracks (36 members).
EXPECTED_DTYPE_SHA256 = "5bedac21bca51f07bea9fed210bd327ec5a63eb8b5d6c7382e50a9a2be84e4da"
# Pinned from the probe-time B-tree walk (2026-12-24).
EXPECTED_INVENTORY_SHA256 = "c173067b85a36cbbc3c05abb0562e5a9caccdb621cf3f63001b0c9d6f07ca240"
EXPECTED_TOTAL_COMPRESSED = 2_553_481_239
NODE_FETCH_BYTES = 4096

# Members used: name -> (offset, signed). 'valid' is an enum over int8.
MEMBERS = {
    "numberOfPixelHits": (4, False),
    "numberOfSCTHits": (7, False),
    "GN2v01_trackOrigin": (9, True),
    "valid": (75, True),
}
VALID_ENUM = {"TRUE": 1, "FALSE": 0}

# series_id -> (member, numeric_kind, signed, sanity max, minimum distinct values)
SERIES = {
    "pixel_hits_u8": ("numberOfPixelHits", "uint", False, 30, 5),
    "sct_hits_u8": ("numberOfSCTHits", "uint", False, 40, 8),
}
MIN_VALID_TRACKS_PER_CHUNK = 5000
MAX_MODE_SHARE = 0.80


class Missing(Exception):
    def __init__(self, address: int, size: int) -> None:
        super().__init__(address)
        self.address = address
        self.size = size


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


# ----- HDF5 metadata walk ---------------------------------------------------

class SparseFile:
    """Byte spans of fetched metadata nodes (nodes/node_<addr>_<len>.bin)."""

    def __init__(self, node_dir: Path) -> None:
        self.spans: list[tuple[int, bytes]] = []
        if node_dir.is_dir():
            for path in sorted(node_dir.glob("node_*.bin")):
                _, address, length = path.stem.split("_")
                data = path.read_bytes()
                if len(data) != int(length):
                    raise SystemExit(f"metadata node {path.name} has {len(data)} bytes, expected {length}")
                self.spans.append((int(address), data))

    def read(self, address: int, size: int) -> bytes:
        if address < 0 or size < 0 or address + size > SOURCE_SIZE:
            raise SystemExit(f"metadata read outside file: {address}+{size}")
        for start, data in self.spans:
            if start <= address and address + size <= start + len(data):
                return data[address - start:address - start + size]
        raise Missing(address, size)


def object_messages(src: SparseFile, address: int) -> list[tuple[int, bytes]]:
    head = src.read(address, 16)
    if head[0] != 1:
        raise SystemExit(f"unsupported object header version {head[0]} at {address}")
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
    names = src.read(u64(heap_head, 24), u64(heap_head, 8))
    entries = u16(bt_head, 6)
    body = src.read(btree + 24, entries * 16 + 8)
    links: dict[str, int] = {}
    for index in range(entries):
        child = u64(body, index * 16 + 8)
        node_head = src.read(child, 8)
        if node_head[:4] != b"SNOD":
            raise SystemExit("unexpected symbol-table node")
        symbols = u16(node_head, 6)
        node = src.read(child + 8, symbols * 40)
        for k in range(symbols):
            name_offset = u64(node, k * 40)
            end = names.index(b"\0", name_offset)
            links[names[name_offset:end].decode("ascii")] = u64(node, k * 40 + 8)
    if set(links) != EXPECTED_LINKS:
        raise SystemExit(f"root-group membership changed: {sorted(set(links) ^ EXPECTED_LINKS)}")
    return links


def parse_datatype(payload: bytes, offset: int = 0) -> tuple[dict, int]:
    """Decode the HDF5 datatype classes that occur in /tracks."""
    class_version = payload[offset]
    version, cls = class_version >> 4, class_version & 15
    bits = payload[offset + 1:offset + 4]
    size = u32(payload, offset + 4)
    cursor = offset + 8
    if cls == 0:  # fixed point
        if bits[0] & 1:
            raise SystemExit("big-endian integer member")
        return {"class": "int" if bits[0] & 8 else "uint", "size": size,
                "bit_offset": u16(payload, cursor), "precision": u16(payload, cursor + 2)}, cursor + 4
    if cls == 1:  # floating point
        return {"class": "float", "size": size}, cursor + 12
    if cls == 6:  # compound, version 1 layout
        if version != 1:
            raise SystemExit(f"unsupported compound datatype version {version}")
        members = []
        for _ in range(u16(bits, 0)):
            end = payload.index(b"\0", cursor)
            name = payload[cursor:end].decode("ascii")
            cursor += (end - cursor + 1 + 7) // 8 * 8
            member_offset = u32(payload, cursor)
            if payload[cursor + 4] != 0:
                raise SystemExit(f"array-dimension compound member {name}")
            cursor += 32
            member, cursor = parse_datatype(payload, cursor)
            member["name"], member["offset"] = name, member_offset
            members.append(member)
        return {"class": "compound", "size": size, "members": members}, cursor
    if cls == 8:  # enumeration
        base, cursor = parse_datatype(payload, cursor)
        names = []
        for _ in range(u16(bits, 0)):
            end = payload.index(b"\0", cursor)
            names.append(payload[cursor:end].decode("ascii"))
            cursor += (end - cursor + 1 + 7) // 8 * 8
        values = [int.from_bytes(payload[cursor + i * base["size"]:cursor + (i + 1) * base["size"]], "little",
                                 signed=base["class"] == "int") for i in range(len(names))]
        cursor += len(names) * base["size"]
        return {"class": "enum", "size": size, "base": base, "values": dict(zip(names, values))}, cursor
    raise SystemExit(f"unsupported datatype class {cls}")


def check_members(dtype: dict) -> None:
    if dtype["class"] != "compound" or dtype["size"] != RECORD_BYTES:
        raise SystemExit("tracks datatype is not the expected 76-byte compound")
    by_name = {m["name"]: m for m in dtype["members"]}
    for name, (offset, signed) in MEMBERS.items():
        m = by_name.get(name)
        if m is None or m["offset"] != offset or m["size"] != 1:
            raise SystemExit(f"member {name} moved or resized: {m}")
        base = m["base"] if m["class"] == "enum" else m
        if base["class"] != ("int" if signed else "uint") or base["precision"] != 8 or base["bit_offset"] != 0:
            raise SystemExit(f"member {name} type changed: {m}")
    if by_name["valid"]["class"] != "enum" or by_name["valid"]["values"] != VALID_ENUM:
        raise SystemExit(f"valid enum changed: {by_name['valid']}")


def tracks_layout(src: SparseFile, address: int) -> dict:
    messages = object_messages(src, address)
    space = one(messages, 1, "tracks")
    dtype_msg = one(messages, 3, "tracks")
    layout = one(messages, 8, "tracks")
    pipeline = one(messages, 11, "tracks")
    if space[0] != 1 or space[1] != 2:
        raise SystemExit("tracks: unexpected dataspace version or rank")
    shape = struct.unpack_from("<2Q", space, 8)
    if tuple(shape) != (TOTAL_JETS, SLOTS):
        raise SystemExit(f"tracks: shape changed {shape}")
    if layout[0] != 3 or layout[1] != 2 or layout[2] != 3:
        raise SystemExit("tracks: not an HDF5 v3 chunked layout of rank 2")
    chunk = struct.unpack_from("<3I", layout, 11)
    if tuple(chunk) != (CHUNK_JETS, SLOTS, RECORD_BYTES):
        raise SystemExit(f"tracks: chunk shape changed {chunk}")
    # Exact pipeline: DEFLATE only. Any shuffle, fletcher32, szip or other
    # filter changes these bytes and is fatal.
    if pipeline != DEFLATE7_PIPELINE:
        raise SystemExit(f"tracks: filter pipeline is not exactly DEFLATE level 7: {pipeline.hex()}")
    dtype_sha = hashlib.sha256(dtype_msg).hexdigest()
    if dtype_sha != EXPECTED_DTYPE_SHA256:
        raise SystemExit(f"tracks: datatype message changed (sha256 {dtype_sha})")
    dtype, _ = parse_datatype(dtype_msg)
    check_members(dtype)
    return {"shape": list(shape), "chunk": list(chunk), "btree": u64(layout, 3), "dtype_sha256": dtype_sha,
            "members": [[m["name"], m["offset"], m["class"], m["size"]] for m in dtype["members"]]}


def walk_chunks(src: SparseFile, root: int, missing: set[tuple[int, int]]) -> list[dict]:
    key_size = 8 + 8 * 3
    chunks: list[dict] = []
    visited: set[int] = set()

    def visit(address: int, expected_level: int | None) -> None:
        if address in visited:
            raise SystemExit(f"cyclic B-tree at {address}")
        visited.add(address)
        try:
            head = src.read(address, 24)
            if head[:4] != b"TREE" or head[4] != 1:
                raise SystemExit(f"not a chunk B-tree node at {address}")
            level, entries = head[5], u16(head, 6)
            body = src.read(address + 24, entries * (key_size + 8) + key_size)
        except Missing as error:
            missing.add((error.address, error.size))
            return
        if expected_level is not None and level != expected_level:
            raise SystemExit(f"B-tree level mismatch at {address}")
        for index in range(entries):
            base = index * (key_size + 8)
            csize, mask = u32(body, base), u32(body, base + 4)
            offsets = struct.unpack_from("<3Q", body, base + 8)
            child = u64(body, base + key_size)
            if level:
                visit(child, level - 1)
            else:
                if offsets[1:] != (0, 0):
                    raise SystemExit(f"unexpected chunk key {offsets}")
                chunks.append({"row_offset": offsets[0], "source_offset": child,
                               "compressed_bytes": csize, "filter_mask": mask})

    visit(root, None)
    return chunks


INVENTORY_FIELDS = ("chunk_index", "row_offset", "jets", "source_offset", "compressed_bytes", "filter_mask")


def plan(download_dir: Path) -> tuple[dict, list[dict], set[tuple[int, int]]]:
    src = SparseFile(download_dir / "nodes")
    try:
        links = root_links(src)
        layout = tracks_layout(src, links["tracks"])
    except Missing as error:
        return {}, [], {(error.address, error.size)}
    missing: set[tuple[int, int]] = set()
    chunks = walk_chunks(src, int(layout["btree"]), missing)
    if missing:
        return layout, [], missing
    chunks.sort(key=lambda c: c["row_offset"])
    if [c["row_offset"] for c in chunks] != list(range(0, TOTAL_CHUNKS * CHUNK_JETS, CHUNK_JETS)):
        raise SystemExit(f"chunk grid mismatch: {len(chunks)} chunks")
    for i, c in enumerate(chunks):
        if c["filter_mask"] != 0 or not 0 < c["compressed_bytes"] < CHUNK_DECODED_BYTES:
            raise SystemExit(f"unexpected chunk filter mask/size: {c}")
        if c["source_offset"] + c["compressed_bytes"] > SOURCE_SIZE:
            raise SystemExit(f"chunk outside file: {c}")
        c["chunk_index"] = i
        c["jets"] = min(CHUNK_JETS, TOTAL_JETS - c["row_offset"])
    return layout, chunks, set()


def inventory_text(chunks: list[dict]) -> str:
    return render_tsv([{k: c[k] for k in INVENTORY_FIELDS} for c in chunks], INVENTORY_FIELDS)


def command_plan(args: argparse.Namespace) -> None:
    layout, chunks, missing = plan(args.download_dir)
    requests = [{"address": a, "length": min(max(NODE_FETCH_BYTES, s + 64), SOURCE_SIZE - a)} for a, s in sorted(missing)]
    (args.download_dir / "node_requests.tsv").write_text(render_tsv(requests, ("address", "length")), encoding="utf-8")
    if missing:
        print(f"missing_metadata_nodes={len(missing)}")
        raise SystemExit(3)
    text = inventory_text(chunks)
    sha = hashlib.sha256(text.encode()).hexdigest()
    total = sum(c["compressed_bytes"] for c in chunks)
    print(f"dtype_sha256={layout['dtype_sha256']} inventory_sha256={sha} total_compressed={total}")
    if sha != EXPECTED_INVENTORY_SHA256:
        raise SystemExit(f"chunk inventory changed: sha256 {sha} != pinned {EXPECTED_INVENTORY_SHA256}")
    if total != EXPECTED_TOTAL_COMPRESSED:
        raise SystemExit(f"total compressed chunk bytes changed: {total} != {EXPECTED_TOTAL_COMPRESSED}")
    selected = [chunks[i] for i in SELECTED]
    (args.download_dir / "chunk_inventory.tsv").write_text(text, encoding="utf-8")
    (args.download_dir / "selected_chunks.tsv").write_text(inventory_text(selected), encoding="utf-8")
    sel_bytes = sum(c["compressed_bytes"] for c in selected)
    (args.download_dir / "layout.json").write_text(json.dumps({
        "tracks": layout, "total_chunks": len(chunks), "inventory_sha256": sha,
        "total_compressed_bytes": total, "stride": STRIDE, "selected_chunks": len(selected),
        "selected_compressed_bytes": sel_bytes,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"plan_complete chunks={len(chunks)} selected={len(selected)} selected_compressed_bytes={sel_bytes}")


def validate_record(path: Path) -> None:
    if not path.is_file():
        raise SystemExit("missing record metadata")
    meta = json.loads(path.read_text(encoding="utf-8")).get("metadata", {})
    if str(meta.get("recid")) != RECORD_ID or meta.get("doi") != DOI or meta.get("title") != RECORD_TITLE:
        raise SystemExit("CERN Open Data record identity changed")
    if meta.get("license", {}).get("attribution") != "CC0-1.0":
        raise SystemExit(f"record license changed: {meta.get('license')}")
    files = [f for f in meta.get("files", meta.get("_files", [])) if f.get("key") == SOURCE_NAME]
    if len(files) != 1 or int(files[0].get("size", 0)) != SOURCE_SIZE or files[0].get("checksum") != SOURCE_CHECKSUM:
        raise SystemExit("source file size or checksum changed in record metadata")


def load_selected(download_dir: Path) -> list[dict]:
    """Re-walk the metadata and require it to match the stored inventories."""
    _layout, chunks, missing = plan(download_dir)
    if missing:
        raise SystemExit(f"metadata nodes missing: {sorted(missing)[:5]}")
    if (download_dir / "chunk_inventory.tsv").read_text(encoding="utf-8") != inventory_text(chunks):
        raise SystemExit("stored chunk inventory differs from a fresh B-tree walk")
    selected = [chunks[i] for i in SELECTED]
    if (download_dir / "selected_chunks.tsv").read_text(encoding="utf-8") != inventory_text(selected):
        raise SystemExit("stored chunk selection differs from the recipe's stride")
    return selected


def chunk_path(download_dir: Path, c: dict) -> Path:
    return download_dir / "chunks" / f"chunk_{c['chunk_index']:04d}.bin"


def inflate_chunk(download_dir: Path, c: dict, expected_sha: str | None = None) -> bytes:
    path = chunk_path(download_dir, c)
    if not path.is_file() or path.stat().st_size != c["compressed_bytes"]:
        raise SystemExit(f"missing or wrong-size chunk file {path.name} (expected {c['compressed_bytes']} bytes)")
    raw = path.read_bytes()
    if expected_sha is not None and hashlib.sha256(raw).hexdigest() != expected_sha:
        raise SystemExit(f"chunk sha256 changed since inventory: {path.name}")
    try:
        inflater = zlib.decompressobj()
        decoded = inflater.decompress(raw) + inflater.flush()
    except zlib.error as error:
        raise SystemExit(f"DEFLATE failure in {path.name}: {error}") from error
    if not inflater.eof or inflater.unused_data:
        raise SystemExit(f"{path.name}: zlib stream incomplete or trailing bytes")
    if len(decoded) != CHUNK_DECODED_BYTES:
        raise SystemExit(f"{path.name}: decoded {len(decoded)} bytes, expected {CHUNK_DECODED_BYTES}")
    return decoded


def command_inventory(args: argparse.Namespace) -> None:
    validate_record(args.download_dir / "record.json")
    selected = load_selected(args.download_dir)
    rows = []
    for c in selected:
        decoded = inflate_chunk(args.download_dir, c)
        valid = decoded[75::RECORD_BYTES]
        if valid.count(0) + valid.count(1) != CHUNK_RECORDS:
            raise SystemExit(f"chunk {c['chunk_index']}: valid enum outside {{0,1}}")
        rows.append({"chunk_index": c["chunk_index"], "compressed_bytes": c["compressed_bytes"],
                     "sha256": file_hash(chunk_path(args.download_dir, c)), "valid_tracks": valid.count(1)})
    inventory = {
        "dataset_id": DATASET_ID, "record_id": RECORD_ID, "doi": DOI, "source_file": SOURCE_NAME,
        "source_size_bytes": SOURCE_SIZE, "source_checksum": SOURCE_CHECKSUM, "stride": STRIDE,
        "selected_chunks": len(rows), "compressed_bytes": sum(r["compressed_bytes"] for r in rows),
        "chunk_inventory_sha256": file_hash(args.download_dir / "chunk_inventory.tsv"), "chunks": rows,
    }
    (args.download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"inventory=ok chunks={len(rows)} compressed_bytes={inventory['compressed_bytes']} "
          f"valid_tracks={sum(r['valid_tracks'] for r in rows)}")


# ----- two independent extraction paths ---------------------------------------

def extract_sliced(decoded: bytes) -> tuple[dict[str, bytes], list[int], int]:
    """Build path: strided byte slices + itertools.compress on the valid mask."""
    valid = decoded[75::RECORD_BYTES]
    if valid.count(0) + valid.count(1) != CHUNK_RECORDS:
        raise SystemExit("valid enum outside {0,1}")
    out = {}
    for sid, (member, _kind, _signed, _mx, _nd) in SERIES.items():
        offset = MEMBERS[member][0]
        out[sid] = bytes(itertools.compress(decoded[offset::RECORD_BYTES], valid))
    per_jet = [valid[j * SLOTS:(j + 1) * SLOTS].count(1) for j in range(CHUNK_JETS)]
    # valid slots lying outside each jet's leading prefix of length per_jet[j]
    holes = sum(per_jet[j] - valid[j * SLOTS:j * SLOTS + per_jet[j]].count(1) for j in range(CHUNK_JETS))
    return out, per_jet, holes


RECORD_STRUCT = struct.Struct("<4xB2xB67xb")  # pixel@4 u8, SCT@7 u8, valid@75 i8


def extract_records(decoded: bytes) -> tuple[dict[str, bytes], list[int], int]:
    """Verify path: per-record struct unpack, jet by jet, slot by slot."""
    pix, sct = bytearray(), bytearray()
    per_jet = []
    holes = 0
    records = RECORD_STRUCT.iter_unpack(decoded)
    for _jet in range(CHUNK_JETS):
        positions = []
        for slot in range(SLOTS):
            p, s, v = next(records)
            if v == 1:
                pix.append(p)
                sct.append(s)
                positions.append(slot)
            elif v != 0:
                raise SystemExit(f"valid enum value {v}")
        # valid slots lying outside the leading prefix of length len(positions)
        holes += sum(1 for slot in positions if slot >= len(positions))
        per_jet.append(len(positions))
    return {"pixel_hits_u8": bytes(pix), "sct_hits_u8": bytes(sct)}, per_jet, holes


def value_histogram(payload: bytes, signed: bool) -> dict[int, int]:
    counts = collections.Counter(payload)
    if signed:
        return {(k - 256 if k >= 128 else k): v for k, v in sorted(counts.items())}
    return dict(sorted(counts.items()))


def scan(download_dir: Path, record_path: bool, consumer) -> dict:
    validate_record(download_dir / "record.json")
    inv_path = download_dir / "download_inventory.json"
    if not inv_path.is_file():
        raise SystemExit("missing download inventory")
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    if inventory.get("stride") != STRIDE or inventory.get("source_checksum") != SOURCE_CHECKSUM:
        raise SystemExit("download inventory does not match this recipe")
    hashes = {int(r["chunk_index"]): r["sha256"] for r in inventory["chunks"]}
    selected = load_selected(download_dir)
    if sorted(hashes) != [c["chunk_index"] for c in selected]:
        raise SystemExit("download inventory chunk set differs from the selection")
    totals = {sid: collections.Counter() for sid in SERIES}
    per_jet_hist: collections.Counter = collections.Counter()
    seen = {sid: set() for sid in SERIES}
    hole_slots = 0
    jets = 0
    sample_tracks = []
    for c in selected:
        decoded = inflate_chunk(download_dir, c, hashes[c["chunk_index"]])
        payloads, per_jet, holes = (extract_records if record_path else extract_sliced)(decoded)
        hole_slots += holes
        n = len(payloads["pixel_hits_u8"])
        if n != sum(per_jet) or n < MIN_VALID_TRACKS_PER_CHUNK:
            raise SystemExit(f"chunk {c['chunk_index']}: {n} valid tracks (minimum {MIN_VALID_TRACKS_PER_CHUNK})")
        jets += CHUNK_JETS
        per_jet_hist.update(per_jet)
        sample_tracks.append(n)
        profiles = {}
        for sid, (member, kind, signed, maximum, _nd) in SERIES.items():
            payload = payloads[sid]
            if len(payload) != n:
                raise SystemExit(f"chunk {c['chunk_index']} {sid}: length mismatch")
            hist = value_histogram(payload, signed)
            lo, hi = min(hist), max(hist)
            if lo < 0:
                raise SystemExit(f"chunk {c['chunk_index']} {sid}: negative value {lo} (sentinel?)")
            if hi > maximum:
                raise SystemExit(f"chunk {c['chunk_index']} {sid}: value {hi} above sanity bound {maximum}")
            if lo == hi:
                raise SystemExit(f"chunk {c['chunk_index']} {sid}: constant sample")
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen[sid]:
                raise SystemExit(f"chunk {c['chunk_index']} {sid}: duplicate sample payload")
            seen[sid].add(digest)
            totals[sid].update(hist)
            mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
            profiles[sid] = {"minimum": lo, "maximum": hi, "mode_value": mode_value,
                             "mode_share": round(mode_count / n, 6), "distinct_values": len(hist), "sha256": digest}
        consumer(c, payloads, profiles)
    series_stats = {}
    for sid, (member, kind, signed, _mx, min_distinct) in SERIES.items():
        hist = totals[sid]
        count = sum(hist.values())
        mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
        if mode_count / count >= MAX_MODE_SHARE:
            raise SystemExit(f"{sid}: top value {mode_value} holds {mode_count / count:.3f} of values (fill)")
        if len(hist) < min_distinct:
            raise SystemExit(f"{sid}: only {len(hist)} distinct values")
        series_stats[sid] = {
            "source_member": member, "numeric_kind": kind, "value_count": count, "size_bytes": count,
            "minimum": min(hist), "maximum": max(hist), "mode_value": mode_value,
            "mode_share": round(mode_count / count, 6), "histogram": {str(k): v for k, v in sorted(hist.items())},
        }
    return {
        "dataset_id": DATASET_ID, "record_id": RECORD_ID, "source_file": SOURCE_NAME, "stride": STRIDE,
        "sample_count_per_series": len(sample_tracks), "jets": jets, "valid_tracks": sum(sample_tracks),
        "median_valid_tracks_per_chunk": statistics.median(sample_tracks),
        "min_valid_tracks_per_chunk": min(sample_tracks), "max_valid_tracks_per_chunk": max(sample_tracks),
        "jets_without_valid_tracks": per_jet_hist.get(0, 0),
        "valid_slots_outside_leading_prefix": hole_slots,
        "valid_tracks_per_jet_histogram": {str(k): v for k, v in sorted(per_jet_hist.items())},
        "series": series_stats,
    }


def index_row(c: dict, sid: str, rel_path: str, n: int, profile: dict) -> dict:
    member, kind, _signed, _mx, _nd = SERIES[sid]
    return {
        "dataset_id": DATASET_ID, "series_id": sid, "role": "primary", "sample_path": rel_path,
        "numeric_kind": kind, "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
        "sample_size_bytes": n, "value_count": n, "natural_record_kind": NATURAL_RECORD_KIND,
        "source_file": SOURCE_NAME, "source_dataset": "tracks", "source_field": member,
        "source_chunk_index": c["chunk_index"], "source_jet_offset": c["row_offset"], "jets": CHUNK_JETS,
        "source_chunk_offset": c["source_offset"], "source_chunk_compressed_bytes": c["compressed_bytes"],
        **profile,
    }


def sample_rel(sid: str, c: dict) -> str:
    return f"samples/{DATASET_ID}/{sid}/chunk_{c['chunk_index']:04d}_jets_{c['row_offset']:07d}.bin"


def command_build(args: argparse.Namespace) -> None:
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    for sid in SERIES:
        (args.samples_dir / sid).mkdir(parents=True)
    rows: list[dict] = []

    def emit(c: dict, payloads: dict[str, bytes], profiles: dict) -> None:
        for sid in SERIES:
            rel = sample_rel(sid, c)
            (args.data_root / rel).write_bytes(payloads[sid])
            rows.append(index_row(c, sid, rel, len(payloads[sid]), profiles[sid]))

    stats = scan(args.download_dir, False, emit)
    rows.sort(key=lambda r: (list(SERIES).index(r["series_id"]), r["source_chunk_index"]))
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for sid, s in stats["series"].items():
        print(f"series={sid} samples={stats['sample_count_per_series']} values={s['value_count']} "
              f"range={s['minimum']}..{s['maximum']} mode={s['mode_value']} share={s['mode_share']}")
    print(f"built jets={stats['jets']} valid_tracks={stats['valid_tracks']} index_rows={len(rows)}")


def command_verify(args: argparse.Namespace) -> None:
    if not args.index.is_file() or not args.stats.is_file():
        raise SystemExit("missing sample index or ingest stats")
    indexed = {}
    for line in args.index.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            key = (row["series_id"], row["source_chunk_index"])
            if key in indexed:
                raise SystemExit(f"duplicate index row {key}")
            indexed[key] = row
    stored = json.loads(args.stats.read_text(encoding="utf-8"))
    seen_paths: set[Path] = set()
    matched = [0]

    def compare(c: dict, payloads: dict[str, bytes], profiles: dict) -> None:
        for sid in SERIES:
            rel = sample_rel(sid, c)
            expected = index_row(c, sid, rel, len(payloads[sid]), profiles[sid])
            entry = indexed.get((sid, c["chunk_index"]))
            if entry != expected:
                diff = sorted(k for k in set(entry or {}) | set(expected) if (entry or {}).get(k) != expected.get(k))
                raise SystemExit(f"index mismatch {sid} chunk={c['chunk_index']} fields={diff}")
            path = args.data_root / rel
            if not path.is_file() or path.read_bytes() != payloads[sid]:
                raise SystemExit(f"sample differs from fresh re-derivation: {path}")
            seen_paths.add(path.resolve())
            matched[0] += 1

    fresh = scan(args.download_dir, True, compare)
    if matched[0] != len(indexed):
        raise SystemExit(f"index has {len(indexed)} rows, re-derived {matched[0]}")
    actual = {p.resolve() for p in args.samples_dir.rglob("*") if p.is_file()}
    if actual != seen_paths:
        raise SystemExit("samples directory has stale or missing files")
    if fresh != stored:
        diff = sorted(k for k in set(fresh) | set(stored) if fresh.get(k) != stored.get(k))
        raise SystemExit(f"ingest stats differ from fresh scan: {diff}")
    if fresh["sample_count_per_series"] != len(SELECTED):
        raise SystemExit("sample count differs from the selection")
    if args.manifest is not None:
        import tomllib
        manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
        for series in manifest.get("series", []):
            sid = series["id"]
            if sid not in SERIES:
                raise SystemExit(f"manifest declares unknown series {sid}")
            s = fresh["series"][sid]
            if series.get("sample_count") != len(SELECTED) or series.get("total_size_bytes") != s["size_bytes"]:
                raise SystemExit(f"manifest scope for {sid} differs from realized output")
    for sid, s in fresh["series"].items():
        print(f"verified series={sid} samples={fresh['sample_count_per_series']} values={s['value_count']} "
              f"range={s['minimum']}..{s['maximum']} mode_share={s['mode_share']}")
    print(f"verify=ok jets={fresh['jets']} valid_tracks={fresh['valid_tracks']}")


# ----- self-test ---------------------------------------------------------------

def command_selftest(_args: argparse.Namespace) -> None:
    import random
    rng = random.Random(11)
    records = bytearray()
    expect = {sid: bytearray() for sid in SERIES}
    expect_per_jet = []
    for _jet in range(CHUNK_JETS):
        n = rng.choice([0, 1, 3, 7, 12, 40])
        expect_per_jet.append(n)
        for slot in range(SLOTS):
            rec = bytearray(rng.randrange(256) for _ in range(RECORD_BYTES))
            if slot < n:
                rec[4], rec[7], rec[9], rec[75] = rng.randrange(12), rng.randrange(20), rng.randrange(8), 1
                expect["pixel_hits_u8"].append(rec[4])
                expect["sct_hits_u8"].append(rec[7])
            else:
                rec[75] = 0  # padding keeps random (fill-like) bytes elsewhere
            records += rec
    decoded = zlib.decompress(zlib.compress(bytes(records), 7))
    for fn in (extract_sliced, extract_records):
        out, per_jet, holes = fn(decoded)
        if per_jet != expect_per_jet or holes != 0:
            raise SystemExit(f"selftest: {fn.__name__} per-jet counts wrong")
        for sid in SERIES:
            if out[sid] != bytes(expect[sid]):
                raise SystemExit(f"selftest: {fn.__name__} {sid} mismatch")
    if value_histogram(b"\xff\x01", True) != {-1: 1, 1: 1}:
        raise SystemExit("selftest: signed histogram")
    # Valid slots outside the leading prefix are counted identically by both paths
    # (jet 0 pattern 1,0,1,1 -> n=3, slot 3 outside prefix; jet 1 pattern 0,0,1 -> 1).
    rec = bytearray(RECORD_BYTES * CHUNK_RECORDS)
    for slot in (0, 2, 3):
        rec[75 + slot * RECORD_BYTES] = 1
    rec[75 + (SLOTS + 2) * RECORD_BYTES] = 1
    _, _, holes_a = extract_sliced(bytes(rec))
    _, _, holes_b = extract_records(bytes(rec))
    if holes_a != 2 or holes_b != 2:
        raise SystemExit(f"selftest: hole counting {holes_a} {holes_b}")
    # Synthetic compound datatype: version-1 compound with uint8, int8 and an int8 enum.
    def member(name: str, offset: int, body: bytes) -> bytes:
        raw = name.encode() + b"\0"
        raw += b"\0" * (-len(raw) % 8)
        return raw + struct.pack("<I", offset) + b"\0" * 28 + body
    u8 = bytes([0x10, 0, 0, 0]) + struct.pack("<I", 1) + struct.pack("<HH", 0, 8)
    i8 = bytes([0x10, 8, 0, 0]) + struct.pack("<I", 1) + struct.pack("<HH", 0, 8)
    enum = bytes([0x18, 2, 0, 0]) + struct.pack("<I", 1) + i8 + b"TRUE\0\0\0\0" + b"FALSE\0\0\0" + b"\x01\x00"
    members = [member("numberOfPixelHits", 4, u8), member("numberOfSCTHits", 7, u8),
               member("GN2v01_trackOrigin", 9, i8), member("valid", 75, enum)]
    msg = bytes([0x16, len(members), 0, 0]) + struct.pack("<I", RECORD_BYTES) + b"".join(members)
    dtype, end = parse_datatype(msg)
    if end != len(msg):
        raise SystemExit("selftest: datatype parser length")
    check_members(dtype)
    print("selftest=ok")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("plan", "inventory", "build", "verify", "selftest"))
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--samples-dir", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--stats", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--manifest", type=Path)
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
