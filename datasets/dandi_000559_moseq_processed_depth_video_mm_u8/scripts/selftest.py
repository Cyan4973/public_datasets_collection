#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the DANDI:000559 decode, build and verify path.

Writes small MoSeq-NWB-like HDF5 files byte by byte: superblock v0, v1 object
headers (one with a continuation block), symbol-table groups (two-level root
B-tree, soft links), a variable-length scalar /identifier, a
MoSeqExtractParameterGroup with integer/string attributes and a
DepthImageSeries /processing/behavior/moseq_extract_group/processed_depth_video
whose data is a [27, 80, 80] H5T_STD_U8LE array in deflate(4) chunks of
[12, 5, 5] (3 chunk rows, the last one an HDF5 edge chunk padded with a marker
value). The self-test lowers the prefix to 20 frames, so the prefix needs chunk
rows 0 and 1 and must be cropped inside row 1 (the walk and assembly code are
geometry-generic), and the block size to 4 KiB. The chunk B-tree has one
internal level over 8 leaves of 100 entries, so the 512 prefix chunks span six
leaves and the pruned walk must stop inside the sixth. Prefix chunks are
interleaved in the file with row-2 chunks and a large gap, so span coalescing
produces more than one span.

It runs the real meta-plan (MissingBlock reporting), inventory, build and the
independent verify_depth.py against a temporary DATA_DIR on two sessions (one
kept, one dropped as under 1% nonzero), checks that a tampered sample, a
truncated span and a value above max_height are rejected, and that corrupted
file variants fail the structural walk.
"""

from __future__ import annotations

import argparse
import json
import random
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nwb_hdf5 as H  # noqa: E402
import moseq_depth as M  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I64LE = bytes.fromhex("10080000080000000000400000000000")
U16LE = bytes.fromhex("10000000020000000000100000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
BLOCK = 4096
T_CHUNK = 12
PREFIX = 20
FRAMES = 2 * T_CHUNK + 3
SIDE, TILE = M.SIDE, M.TILE
AIDS = ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"]


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def add(self, data: bytes) -> int:
        self.buf += b"\0" * (-len(self.buf) % 8)
        address = len(self.buf)
        self.buf += data
        return address


def message(kind: int, payload: bytes) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", kind, len(payload), 0) + payload


def object_header(w: Writer, messages: list[tuple[int, bytes]], split: int | None = None) -> int:
    if split is None:
        body = b"".join(message(k, p) for k, p in messages)
        return w.add(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
    tail = b"".join(message(k, p) for k, p in messages[split:])
    tail_address = w.add(tail)
    head = b"".join(message(k, p) for k, p in messages[:split])
    head += message(H.MSG_CONTINUATION, struct.pack("<QQ", tail_address, len(tail)))
    return w.add(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)


def local_heap(w: Writer, names: list[str]) -> tuple[int, dict[str, int]]:
    data = bytearray(8)
    offsets = {}
    for name in names:
        offsets[name] = len(data)
        data += pad8(name.encode() + b"\0")
    data_address = w.add(bytes(data))
    return w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address)), offsets


def group(w: Writer, entries: list[tuple[str, int | None]], two_level: bool = False) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])

    def leaf(chunk: list[tuple[str, int | None]]) -> int:
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, address in chunk:
            if address is None:  # soft link: cache type 2
                body += struct.pack("<QQII16s", offsets[name], UNDEF, 2, 0, b"\0" * 16)
            else:
                body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
        child = w.add(bytes(body))
        node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
        return w.add(node + struct.pack("<QQQ", 0, child, offsets[chunk[-1][0]]))

    if not two_level:
        return leaf(entries), heap
    half = len(entries) // 2
    left, right = leaf(entries[:half]), leaf(entries[half:])
    node = b"TREE" + bytes([0, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF)
    node += struct.pack("<QQQQQ", 0, left, offsets[entries[half - 1][0]], right, offsets[entries[-1][0]])
    return w.add(node), heap


def group_header(w: Writer, entries: list[tuple[str, int | None]], attrs: list[bytes] = ()) -> int:
    btree, heap = group(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))]
    msgs += [(H.MSG_ATTRIBUTE, attr) for attr in attrs]
    return object_header(w, msgs)


class GlobalHeap:
    def __init__(self, w: Writer, strings: list[str]) -> None:
        body = bytearray()
        self.index = {}
        for number, text in enumerate(dict.fromkeys(strings), 1):
            raw = text.encode()
            body += struct.pack("<HHIQ", number, 1, 0, len(raw)) + pad8(raw)
            self.index[text] = number
        body += struct.pack("<HHIQ", 0, 0, 0, 16)
        self.address = w.add(b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(body)) + bytes(body))

    def ref(self, text: str) -> bytes:
        return struct.pack("<IQI", len(text.encode()), self.address, self.index[text])


def attribute(name: str, dtype: bytes, data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def dataspace(shape: tuple[int, ...]) -> bytes:
    return struct.pack("<BBBB4x", 1, len(shape), 0, 0) + struct.pack("<" + "Q" * len(shape), *shape)


def deflate_pipeline(level: int, shuffle: bool = False) -> bytes:
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", level, 0)
    filters = [deflate]
    if shuffle:
        filters.insert(0, struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", 1, 0))
    return struct.pack("<BB6x", 1, len(filters)) + b"".join(filters)


def contiguous(w: Writer, raw: bytes, shape: tuple[int, ...], dtype: bytes) -> int:
    address = w.add(raw)
    msgs = [(H.MSG_DATASPACE, dataspace(shape)), (H.MSG_DATATYPE, pad8(dtype)),
            (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, address, len(raw)))]
    return object_header(w, msgs)


def chunk_btree(w: Writer, keys: list[tuple[int, int, tuple[int, ...], int]], end: tuple[int, ...],
                fanout: int) -> int:
    """keys sorted by offsets: (stored, mask, offsets incl. trailing 0, address); one internal level."""
    rank1 = len(end)

    def key(stored: int, mask: int, offsets: tuple[int, ...]) -> bytes:
        return struct.pack("<II" + "Q" * rank1, stored, mask, *offsets)

    def node(level: int, entries: list[tuple[bytes, int]], last: bytes) -> int:
        body = b"TREE" + bytes([1, level]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
        for k, child in entries:
            body += k + struct.pack("<Q", child)
        return w.add(body + last)

    end_key = key(0, 0, end)
    groups = [keys[i : i + fanout] for i in range(0, len(keys), fanout)]
    leaves = []
    for n, part in enumerate(groups):
        last = key(0, 0, groups[n + 1][0][2]) if n + 1 < len(groups) else end_key
        leaves.append((key(*part[0][:3]), node(0, [(key(s, m, o), a) for s, m, o, a in part], last)))
    return node(1, leaves, end_key)


def truth_frames(seed: int, sparse: bool = False) -> bytes:
    """[FRAMES, 80, 80] uint8: a moving, rotating-ish blob of heights 10..100 on a zero floor."""
    rng = random.Random(seed)
    out = bytearray(FRAMES * SIDE * SIDE)
    for t in range(FRAMES):
        cy, cx = 40 + rng.randint(-3, 3), 40 + rng.randint(-3, 3)
        for y in range(SIDE):
            for x in range(SIDE):
                d2 = (y - cy) ** 2 + ((x - cx) ** 2) // 3
                radius = 2 if sparse else 400
                if d2 < radius:
                    v = min(100, 105 - d2 // 4 + rng.randint(-3, 3))
                    out[(t * SIDE + y) * SIDE + x] = v if v >= 10 else 0
    return bytes(out)


def make_file(seed: int, sparse: bool = False, mutate: str = "") -> tuple[bytes, bytes]:
    w = Writer()
    ident = f"ident-{seed}"
    names = ["MoSeqExtractParameterGroup", "uint8", "DepthImageSeries", "ndx-depth-moseq", M.PDV_DESCRIPTION,
             "other", "millimeters", "volts", ident]
    heap = GlobalHeap(w, names)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    iattr = lambda name, value: attribute(name, I64LE, struct.pack("<q", value))  # noqa: E731
    fattr = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    ident_ds = object_header(w, [(H.MSG_DATASPACE, struct.pack("<BBBB4x", 1, 0, 0, 0)),
                                 (H.MSG_DATATYPE, pad8(VLEN_STR)),
                                 (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(heap.ref(ident)), 16))])
    frames = truth_frames(seed, sparse)
    if mutate == "too_high":  # beyond the prefix, still inside a fetched chunk
        spot = (PREFIX + 1) * SIDE * SIDE + 40 * SIDE + 40
        frames = frames[:spot] + bytes([120]) + frames[spot + 1 :]
    tc = T_CHUNK
    grid = [(t, y, x) for t in range(0, FRAMES, tc) for y in range(0, SIDE, TILE) for x in range(0, SIDE, TILE)]
    payloads = {}
    for t0, y0, x0 in grid:
        tile = bytearray(tc * TILE * TILE)
        for t in range(tc):
            for i in range(TILE):
                for j in range(TILE):
                    if t0 + t < FRAMES:
                        tile[(t * TILE + i) * TILE + j] = frames[((t0 + t) * SIDE + y0 + i) * SIDE + x0 + j]
                    else:
                        tile[(t * TILE + i) * TILE + j] = 77  # edge-chunk padding (never in row 0)
        payloads[(t0, y0, x0)] = zlib.compress(bytes(tile), 4)
    # File order: row-2 chunks interleaved with prefix chunks, plus a big gap
    # after the first 100 row-0 chunks so that coalescing yields several spans.
    order = sorted(grid, key=lambda k: (k[1], k[2], k[0]))
    addresses = {}
    row0_seen = 0
    for k in order:
        addresses[k] = w.add(payloads[k])
        if k[0] == 0:
            row0_seen += 1
            if row0_seen == 100:
                w.add(b"\x55" * 9000)
    keys = []
    for k in sorted(grid):
        mask = 1 if mutate == "filter_mask" and k == (0, 40, 40) else 0
        keys.append((len(payloads[k]), mask, (*k, 0), addresses[k]))
    if mutate == "missing_chunk":
        keys = [entry for entry in keys if entry[2] != (12, 75, 75, 0)]
    btree = chunk_btree(w, keys, (FRAMES, SIDE, SIDE, 0), fanout=100)
    dtype = U16LE if mutate == "u16" else M.H5T_STD_U8LE
    layout = struct.pack("<BBBQIIII", 3, 2, 4, btree, tc, TILE, 4 if mutate == "chunk_shape" else TILE, 1)
    data = object_header(w, [(H.MSG_DATASPACE, dataspace((FRAMES, SIDE, SIDE))), (H.MSG_DATATYPE, pad8(dtype)),
                             (H.MSG_LAYOUT, layout),
                             (H.MSG_FILTER, deflate_pipeline(6 if mutate == "level" else 4, mutate == "shuffle")),
                             (H.MSG_ATTRIBUTE, fattr("conversion", 1.0)), (H.MSG_ATTRIBUTE, fattr("offset", 0.0)),
                             (H.MSG_ATTRIBUTE, fattr("resolution", -1.0)),
                             (H.MSG_ATTRIBUTE, vstr("unit", "volts" if mutate == "unit" else "millimeters"))],
                         split=3)
    pdv = group_header(w, [("data", data), ("timestamps", None), ("device", None)],
                       [vstr("neurodata_type", "DepthImageSeries"), vstr("namespace", "ndx-depth-moseq"),
                        vstr("description", "other" if mutate == "description" else M.PDV_DESCRIPTION),
                        fattr("distant_depth", 707.0 + seed)])
    dummy = contiguous(w, b"\0" * 8, (8,), M.H5T_STD_U8LE)
    pattrs = [vstr("neurodata_type", "MoSeqExtractParameterGroup"), vstr("frame_dtype", "uint8"),
              iattr("crop_size_height", 80), iattr("crop_size_width", 80), iattr("fps", 30),
              iattr("max_height", 120 if mutate == "max_height" else 100), iattr("min_height", 10)]
    if mutate == "string_param":
        pattrs[2] = vstr("crop_size_height", "uint8")
    params = group_header(w, [("unused", dummy)], pattrs)
    extract = group_header(w, [("parameters", params), ("processed_depth_video", pdv)])
    behavior = group_header(w, [("moseq_extract_group", extract)])
    processing = group_header(w, [("behavior", behavior)])
    root_btree, root_heap = group(w, [("identifier", ident_ds), ("processing", processing)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), frames[: PREFIX * SIDE * SIDE]


def memory_layout(payload: bytes) -> dict[str, object]:
    store = H.BlockStore(Path("/nonexistent"), len(payload), BLOCK)
    store.cache = {i: payload[i * BLOCK : (i + 1) * BLOCK] for i in range(store.block_count())}
    layout = M.read_layout(H.H5File(store, len(payload)))
    layout["used"] = sorted(store.used)
    return layout


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("blk_*.bin"):
        old.unlink()
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def write_pins(recipe: Path, files: list[bytes]) -> None:
    sessions, chunks = [], []
    for n, (aid, payload) in enumerate(zip(AIDS, files)):
        lay = memory_layout(payload)
        family = ["reinforcement", "photometry"][n]
        sessions.append([n + 1, family, f"syn-{n}", aid, f"sub-syn-{n}/x.nwb", "https://example.invalid/blob",
                         len(payload), "e-1", "0" * 64, lay["identifier"], lay["frames"], lay["chunk_t"],
                         lay["distant_depth"],
                         lay["chunk_btree"], ",".join(str(b) for b in lay["used"])])
        chunks += [[aid, t0, y0, x0, a, s] for t0, y0, x0, a, s in lay["prefix"]]
    M.write_tsv(recipe / "sessions.tsv", M.SESSION_HEADER, sessions)
    M.write_tsv(recipe / "chunks.tsv", M.CHUNK_HEADER, chunks)


def fetch_spans(downloads: Path, files: dict[str, bytes]) -> list[dict[str, str]]:
    ranges = M.read_tsv(downloads / "span_ranges.tsv")
    for r in ranges:  # exactly what download.sh range-fetches
        out = downloads / r["local_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(files[r["asset_id"]][int(r["start"]) : int(r["end"]) + 1])
    return ranges


def run_verify(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(HERE / "verify_depth.py"), "--data-root", str(root / "data"),
                           "--recipe-dir", str(root / "recipe"), "--prefix", str(PREFIX), "--min-samples", "1",
                           "--no-manifest"], capture_output=True, text=True)


def main() -> int:
    M.BLOCK_SIZE = BLOCK
    M.PREFIX_FRAMES = PREFIX
    M.SAMPLE_VALUES = PREFIX * SIDE * SIDE
    M.SPAN_GAP = 4096
    good, truth = make_file(1)
    sparse, _ = make_file(2, sparse=True)
    files = {AIDS[0]: good, AIDS[1]: sparse}
    with tempfile.TemporaryDirectory(prefix="dandi000559_selftest_") as tmp:
        root = Path(tmp)
        recipe = root / "recipe"
        recipe.mkdir()
        write_pins(recipe, [good, sparse])
        lay = memory_layout(good)
        if (lay["frames"], lay["chunk_t"], len(lay["prefix"]), lay["distant_depth"]) != (FRAMES, T_CHUNK, 512, 708.0):
            raise SystemExit(f"selftest FAILED: layout {lay['frames']} {len(lay['prefix'])} {lay['distant_depth']}")
        downloads = root / "data" / "downloads" / M.DATASET_ID
        ns = argparse.Namespace(download_dir=str(downloads), recipe_dir=str(recipe))
        for aid, payload in files.items():
            store_blocks(payload, downloads / "sessions" / aid / "meta", skip={0} if aid == AIDS[0] else set())
        if M.cmd_meta_plan(ns) != 3:
            raise SystemExit("selftest FAILED: missing block not reported")
        for aid, payload in files.items():
            store_blocks(payload, downloads / "sessions" / aid / "meta")
        if M.cmd_meta_plan(ns) != 0:
            raise SystemExit("selftest FAILED: meta-plan did not resolve")
        ranges = fetch_spans(downloads, files)
        per_asset = [sum(1 for r in ranges if r["asset_id"] == aid) for aid in AIDS]
        if min(per_asset) < 2:
            raise SystemExit(f"selftest FAILED: expected >= 2 spans per session, got {per_asset}")
        M.cmd_inventory(ns)
        M.cmd_build(argparse.Namespace(data_root=str(root / "data"), recipe_dir=str(recipe)))
        rows = [json.loads(x) for x in (root / "data" / "index" / M.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        if [r["asset_id"] for r in rows] != [AIDS[0]]:
            raise SystemExit(f"selftest FAILED: kept {[r['asset_id'] for r in rows]}")
        if (root / "data" / rows[0]["sample_path"]).read_bytes() != truth:
            raise SystemExit("selftest FAILED: frames decoded wrongly")
        stats = json.loads((root / "data" / "filtered" / M.DATASET_ID / "build_stats.json").read_text())
        if [d["reason"] for d in stats["dropped"]] != ["under_1pct_nonzero"]:
            raise SystemExit(f"selftest FAILED: drops {stats['dropped']}")
        result = run_verify(root)
        if result.returncode != 0:
            raise SystemExit(f"selftest FAILED: verifier rejected a good build: {result.stdout}{result.stderr}")
        print("selftest " + result.stdout.strip())
        victim = root / "data" / rows[0]["sample_path"]
        blob = bytearray(victim.read_bytes())
        blob[15 * SIDE * SIDE + 40 * SIDE + 40] ^= 0x01
        victim.write_bytes(bytes(blob))
        if run_verify(root).returncode == 0:
            raise SystemExit("selftest FAILED: verifier accepted a tampered sample")
        print("selftest tamper_reject_ok")
        first = downloads / ranges[0]["local_path"]
        first.write_bytes(first.read_bytes()[:-5])
        try:
            M.cmd_inventory(ns)
        except (ValueError, SystemExit) as exc:
            print(f"selftest truncated_span_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: truncated span accepted")
    # A value above max_height passes the structural walk but must fail inventory.
    with tempfile.TemporaryDirectory(prefix="dandi000559_selftest_") as tmp:
        root = Path(tmp)
        recipe = root / "recipe"
        recipe.mkdir()
        high, _ = make_file(3, mutate="too_high")
        files = {AIDS[0]: high, AIDS[1]: sparse}
        write_pins(recipe, [high, sparse])
        downloads = root / "data" / "downloads" / M.DATASET_ID
        ns = argparse.Namespace(download_dir=str(downloads), recipe_dir=str(recipe))
        for aid, payload in files.items():
            store_blocks(payload, downloads / "sessions" / aid / "meta")
        M.cmd_meta_plan(ns)
        fetch_spans(downloads, files)
        try:
            M.cmd_inventory(ns)
        except SystemExit as exc:
            print(f"selftest too_high_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: value above max_height accepted")
    for case in ("u16", "chunk_shape", "level", "shuffle", "unit", "description", "missing_chunk",
                 "filter_mask", "max_height", "string_param"):
        try:
            memory_layout(make_file(1, mutate=case)[0])
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:80]!r}")
            continue
        raise SystemExit(f"selftest FAILED: corrupted case {case!r} was accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
