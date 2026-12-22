#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the DANDI:000718 decode, build and verify path.

Writes small Miniscope-NWB-like HDF5 files byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (two-level
root B-tree, soft links), a variable-length scalar /identifier, an
ndx-miniscope Miniscope device /general/devices/Microscope with string and
integer attributes, and a core OnePhotonSeries /acquisition/OnePhotonSeries
whose data is a [26, 16, 16] H5T_STD_U8LE array in deflate(4) chunks of
[3, 16, 16] (9 whole-frame chunks, the last an HDF5 edge chunk padded with a
marker value). Chunk payloads are written to the file in a shuffled order, and
the chunk B-tree has one internal level over leaves of 2 entries, so chunk
addresses must come from the walk. The self-test lowers the block rule to
chunks 4..6 (frames 12-20) and the block size to 4 KiB.

It runs the real meta-plan (MissingBlock reporting), inventory (unpinned, then
pinned SHA-256), build and the independent verify_frames.py against a
temporary DATA_DIR on two sessions, then checks that a tampered sample, a
wrong pinned SHA-256, a truncated chunk and a constant chunk are rejected, and
that corrupted file variants fail the structural walk.
"""

from __future__ import annotations

import argparse
import hashlib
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
import miniscope as M  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I64LE = bytes.fromhex("10080000080000000000400000000000")
U16LE = bytes.fromhex("10000000020000000000100000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
BLOCK = 4096
SIDE = 16
CF = 3
FRAMES = 26
START, NBLOCK = 4, 3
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


def truth_frames(seed: int, constant_block: bool = False) -> bytes:
    """[FRAMES, 16, 16] uint8: vignetted background, a flickering blob and sensor noise."""
    rng = random.Random(seed)
    out = bytearray(FRAMES * SIDE * SIDE)
    for t in range(FRAMES):
        amp = rng.randint(0, 80)
        for y in range(SIDE):
            for x in range(SIDE):
                d2 = (y - 8) ** 2 + (x - 8) ** 2
                v = 120 - d2 * 2 + (amp if (y - 5) ** 2 + (x - 10) ** 2 < 6 else 0) + rng.randint(-12, 12)
                out[(t * SIDE + y) * SIDE + x] = max(0, min(255, v))
    if constant_block:
        for f in range(CF):  # make the whole first block chunk constant
            s = (START * CF + f) * SIDE * SIDE
            out[s : s + SIDE * SIDE] = bytes([9]) * (SIDE * SIDE)
    return bytes(out)


def make_file(seed: int, mutate: str = "") -> tuple[bytes, bytes]:
    w = Writer()
    ident = f"ident-{seed}"
    names = ["Miniscope", "ndx-miniscope", "Miniscope_V4_BNO", "Miniscope_V3", "3.5", "30FPS", "FFV1",
             "OnePhotonSeries", "core", M.OPS_DESCRIPTION, "other", "n.a.", "volts", "12", ident, "desc"]
    heap = GlobalHeap(w, names)
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    iattr = lambda name, value: attribute(name, I64LE, struct.pack("<q", value))  # noqa: E731
    fattr = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    ident_ds = object_header(w, [(H.MSG_DATASPACE, struct.pack("<BBBB4x", 1, 0, 0, 0)),
                                 (H.MSG_DATATYPE, pad8(VLEN_STR)),
                                 (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(heap.ref(ident)), 16))])
    frames = truth_frames(seed, constant_block=(mutate == "constant"))
    fb = SIDE * SIDE
    grid = list(range(0, FRAMES, CF))
    payloads = {}
    for t0 in grid:
        chunk = bytearray(frames[t0 * fb : min(FRAMES, t0 + CF) * fb])
        chunk += bytes([77]) * (CF * fb - len(chunk))  # edge-chunk padding (last chunk only)
        payloads[t0] = zlib.compress(bytes(chunk), 4)
    order = list(grid)
    random.Random(seed + 100).shuffle(order)
    addresses = {t0: w.add(payloads[t0]) for t0 in order}
    keys = []
    for t0 in grid:
        mask = 1 if mutate == "filter_mask" and t0 == START * CF else 0
        keys.append((len(payloads[t0]), mask, (t0, 0, 0, 0), addresses[t0]))
    if mutate == "missing_chunk":
        keys = [k for k in keys if k[2][0] != 3 * CF]
    btree = chunk_btree(w, keys, (FRAMES, SIDE, SIDE, 0), fanout=2)
    dtype = U16LE if mutate == "u16" else M.H5T_STD_U8LE
    layout = struct.pack("<BBBQIIII", 3, 2, 4, btree, CF, SIDE, 8 if mutate == "chunk_shape" else SIDE, 1)
    data = object_header(w, [(H.MSG_DATASPACE, dataspace((FRAMES, SIDE, SIDE))), (H.MSG_DATATYPE, pad8(dtype)),
                             (H.MSG_LAYOUT, layout),
                             (H.MSG_FILTER, deflate_pipeline(6 if mutate == "level" else 4, mutate == "shuffle")),
                             (H.MSG_ATTRIBUTE, fattr("conversion", 1.0)), (H.MSG_ATTRIBUTE, fattr("offset", 0.0)),
                             (H.MSG_ATTRIBUTE, fattr("resolution", -1.0)),
                             (H.MSG_ATTRIBUTE, vstr("unit", "volts" if mutate == "unit" else "n.a."))],
                         split=3)
    ts = object_header(w, [(H.MSG_DATASPACE, dataspace((FRAMES,))), (H.MSG_DATATYPE, pad8(H.H5T_IEEE_F64LE)),
                           (H.MSG_LAYOUT, struct.pack("<BBQQ", 3, 1, w.add(b"\0" * 8 * FRAMES), 8 * FRAMES))])
    ops = group_header(w, [("data", data), ("timestamps", ts), ("imaging_plane", None)],
                       [vstr("neurodata_type", "OnePhotonSeries"), vstr("namespace", "core"),
                        vstr("description", "other" if mutate == "description" else M.OPS_DESCRIPTION)])
    dattrs = [vstr("neurodata_type", "Miniscope"), vstr("namespace", "ndx-miniscope"),
              vstr("deviceType", "Miniscope_V3" if mutate == "device_type" else "Miniscope_V4_BNO"),
              vstr("gain", "3.5"), vstr("frameRate", "30FPS"), vstr("compression", "FFV1"),
              iattr("framesPerFile", 1000), vstr("description", "desc"),
              vstr("led0", "12") if mutate == "led_string" else iattr("led0", 12 if seed % 2 else 1)]
    if mutate == "frames_per_file_string":
        dattrs[6] = vstr("framesPerFile", "12")
    device = group_header(w, [("unused", ts)], dattrs)
    devices = group_header(w, [("Microscope", device)])
    general = group_header(w, [("devices", devices)])
    acquisition = group_header(w, [("OnePhotonSeries", ops), ("Video", None)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("general", general),
                                      ("identifier", ident_ds)], two_level=True)
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), frames[START * CF * fb : (START + NBLOCK) * CF * fb]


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


def write_pins(recipe: Path, files: list[bytes], shas: dict[tuple[str, int], str] | None = None) -> None:
    sessions, chunks = [], []
    for n, (aid, payload) in enumerate(zip(AIDS, files)):
        lay = memory_layout(payload)
        sessions.append([n + 1, f"syn-{n}", f"S{n}", aid, f"sub-syn-{n}/x.nwb", len(payload), "e-1", "0" * 64,
                         lay["identifier"], lay["frames"], lay["led0"], lay["chunk_btree"],
                         ",".join(str(b) for b in lay["used"])])
        chunks += [[aid, i, t0, a, s, (shas or {}).get((aid, t0), M.UNPINNED)] for i, t0, a, s in lay["block"]]
    M.write_tsv(recipe / "sessions.tsv", M.SESSION_HEADER, sessions)
    M.write_tsv(recipe / "chunks.tsv", M.CHUNK_HEADER, chunks)


def fetch_chunks(downloads: Path, files: dict[str, bytes]) -> list[dict[str, str]]:
    ranges = M.read_tsv(downloads / "chunk_ranges.tsv")
    for r in ranges:  # exactly what download.sh range-fetches
        out = downloads / r["local_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(files[r["asset_id"]][int(r["start"]) : int(r["end"]) + 1])
    return ranges


def run_verify(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(HERE / "verify_frames.py"), "--data-root", str(root / "data"),
                           "--recipe-dir", str(root / "recipe"), "--side", str(SIDE), "--chunk-frames", str(CF),
                           "--start-chunk", str(START), "--block-chunks", str(NBLOCK), "--min-samples", "2",
                           "--no-manifest", "--no-subject-check"], capture_output=True, text=True)


def setup(root: Path, files: dict[str, bytes]) -> argparse.Namespace:
    downloads = root / "data" / "downloads" / M.DATASET_ID
    ns = argparse.Namespace(download_dir=str(downloads), recipe_dir=str(root / "recipe"))
    for aid, payload in files.items():
        store_blocks(payload, downloads / "sessions" / aid / "meta")
    if M.cmd_meta_plan(ns) != 0:
        raise SystemExit("selftest FAILED: meta-plan did not resolve")
    fetch_chunks(downloads, files)
    return ns


def main() -> int:
    M.BLOCK_SIZE = BLOCK
    M.SIDE, M.FRAME, M.CHUNK_FRAMES = SIDE, SIDE * SIDE, CF
    M.CHUNK_BYTES = CF * SIDE * SIDE
    M.START_CHUNK, M.BLOCK_CHUNKS = START, NBLOCK
    M.SAMPLE_FRAMES = NBLOCK * CF
    M.SAMPLE_VALUES = M.SAMPLE_FRAMES * SIDE * SIDE
    M.FRAME_START = START * CF
    good1, truth1 = make_file(1)
    good2, truth2 = make_file(2)
    files = {AIDS[0]: good1, AIDS[1]: good2}
    lay = memory_layout(good1)
    if (lay["frames"], lay["grid_chunks"], lay["led0"], [b[1] for b in lay["block"]]) != (FRAMES, 9, 12, [12, 15, 18]):
        raise SystemExit(f"selftest FAILED: layout {lay}")
    with tempfile.TemporaryDirectory(prefix="dandi000718_selftest_") as tmp:
        root = Path(tmp)
        recipe = root / "recipe"
        recipe.mkdir()
        write_pins(recipe, [good1, good2])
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
        ranges = fetch_chunks(downloads, files)
        if len(ranges) != 2 * NBLOCK:
            raise SystemExit(f"selftest FAILED: {len(ranges)} chunk ranges")
        M.cmd_inventory(ns)
        inv = M.read_tsv(downloads / "inventory.tsv")
        shas = {(r["asset_id"], int(r["t0"])): r["sha256"] for r in inv}
        write_pins(recipe, [good1, good2], shas)  # pin the SHA-256 values, as done after the first download
        M.cmd_inventory(ns)
        M.cmd_build(argparse.Namespace(data_root=str(root / "data"), recipe_dir=str(recipe)))
        rows = [json.loads(x) for x in (root / "data" / "index" / M.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        if [r["asset_id"] for r in rows] != AIDS:
            raise SystemExit(f"selftest FAILED: kept {[r['asset_id'] for r in rows]}")
        for r, truth in zip(rows, (truth1, truth2)):
            if (root / "data" / r["sample_path"]).read_bytes() != truth:
                raise SystemExit("selftest FAILED: frames decoded wrongly")
            if r["chunk_indices"] != [4, 5, 6] or r["frame_start"] != 12 or r["shape"] != [9, SIDE, SIDE]:
                raise SystemExit(f"selftest FAILED: index row {r}")
        result = run_verify(root)
        if result.returncode != 0:
            raise SystemExit(f"selftest FAILED: verifier rejected a good build: {result.stdout}{result.stderr}")
        print("selftest " + result.stdout.strip())
        victim = root / "data" / rows[0]["sample_path"]
        blob = bytearray(victim.read_bytes())
        blob[5 * SIDE * SIDE + 77] ^= 0x01
        victim.write_bytes(bytes(blob))
        if run_verify(root).returncode == 0:
            raise SystemExit("selftest FAILED: verifier accepted a tampered sample")
        print("selftest tamper_reject_ok")
        bad = dict(shas)
        bad[(AIDS[1], 15)] = "0" * 64
        write_pins(recipe, [good1, good2], bad)
        try:
            M.cmd_inventory(ns)
        except SystemExit as exc:
            print(f"selftest sha_mismatch_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: wrong pinned sha256 accepted")
        write_pins(recipe, [good1, good2], shas)
        first = downloads / ranges[0]["local_path"]
        first.write_bytes(first.read_bytes()[:-5])
        try:
            M.cmd_inventory(ns)
        except (ValueError, SystemExit) as exc:
            print(f"selftest truncated_chunk_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: truncated chunk accepted")
    # A constant chunk passes the structural walk but must fail inventory.
    with tempfile.TemporaryDirectory(prefix="dandi000718_selftest_") as tmp:
        root = Path(tmp)
        (root / "recipe").mkdir()
        flat, _ = make_file(3, mutate="constant")
        write_pins(root / "recipe", [flat, good2])
        ns = setup(root, {AIDS[0]: flat, AIDS[1]: good2})
        try:
            M.cmd_inventory(ns)
        except SystemExit as exc:
            print(f"selftest constant_chunk_reject_ok reason={str(exc)[:70]!r}")
        else:
            raise SystemExit("selftest FAILED: constant chunk accepted")
    for case in ("u16", "chunk_shape", "level", "shuffle", "unit", "description", "missing_chunk",
                 "filter_mask", "device_type", "led_string", "frames_per_file_string"):
        try:
            memory_layout(make_file(1, mutate=case)[0])
        except (ValueError, KeyError) as exc:
            print(f"selftest reject_ok case={case} reason={str(exc)[:80]!r}")
            continue
        raise SystemExit(f"selftest FAILED: corrupted case {case!r} was accepted")
    # Real-geometry constants must be untouched by this process's patches in other runs.
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
