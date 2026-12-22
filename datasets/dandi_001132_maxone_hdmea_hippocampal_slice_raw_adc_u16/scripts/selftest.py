#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the recipe's HDF5/NWB decode path.

Writes a tiny DANDI:001132-like NWB/HDF5 file byte by byte: superblock v0, v1
object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), /acquisition/ElectricalSeries holding a
compact scalar `starting_time` (rate/unit attributes) and a chunked 2-D
(frames, channels) H5T_STD_U16LE `data` with a deflate level-4 filter,
conversion/offset/unit attributes and a TWO-LEVEL v1 raw-data chunk B-tree over
a 3 x 3 chunk grid whose last row and column are HDF5 edge chunks. The file is
exposed through a sparse BlockStore exactly as download.sh caches it. With a
small geometry (6 frames x 4 channels per chunk, channel-chunks 0-1 kept):
mea.read_layout and verify_mea.walk must find the same chunks;
mea.assemble_payloads and verify_mea.reassemble must both rebuild the exact
electrode-major window computed directly from the synthetic values;
mea.value_policy and verify_mea.stats must agree field by field; MissingBlock
must be reported for an absent block; and every corrupted variant (low gain,
signed dtype, other chunk shape, deflate level 6, extra shuffle filter, other
rate, a chunk missing from the grid, a pin mismatch, a short chunk, a code
above 1023, a constant window) must be rejected.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import mea as M  # noqa: E402
import verify_mea as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I16LE = bytes.fromhex("10080000020000000000100000000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
CF, CC, KEPT = 6, 4, 2
FRAMES, CHANNELS = 14, 10
GEOM_D = {"chunk_frames": CF, "chunk_channels": CC, "channel_chunks": KEPT}
GEOM_T = (CF, CC, KEPT)
BLOCK = 512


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


def group(w: Writer, entries: list[tuple[str, int]], two_level: bool = False) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])

    def leaf(chunk: list[tuple[str, int]]) -> int:
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, address in chunk:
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


def group_header(w: Writer, entries: list[tuple[str, int]], attrs: list[bytes] = ()) -> int:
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
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])  # scalar
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def filter_message(filters: list[tuple[int, bytes, tuple[int, ...]]]) -> bytes:
    body = struct.pack("<BB6x", 1, len(filters))
    for fid, name, values in filters:
        name = pad8(name)
        body += struct.pack("<HHHH", fid, len(name), 1, len(values)) + name
        body += struct.pack(f"<{len(values)}I", *values) + (b"\0" * 4 if len(values) % 2 else b"")
    return body


def synthetic_values(mutate: str, seed: int = 1132) -> list[list[int]]:
    """values[frame][channel]: per-channel baseline plus a small random walk."""
    rng = random.Random(seed)
    base = [150 + 40 * c for c in range(CHANNELS)]
    out = []
    for t in range(FRAMES):
        out.append([base[c] + rng.randint(-9, 9) for c in range(CHANNELS)])
    if mutate == "over_10bit":
        out[2][5] = 1500
    if mutate == "constant":
        out = [[512] * CHANNELS for _ in range(FRAMES)]
    return out


def make_file(mutate: str = ""):
    values = synthetic_values(mutate)
    w = Writer()
    heap = GlobalHeap(w, ["volts", "seconds", "core", "ElectricalSeries", "NWBFile", "no comments",
                          "Acquisition traces for the ElectricalSeries."])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    cf = CF + 1 if mutate == "chunk_shape" else CF
    # chunks: (t, c) grid, edge chunks zero-padded; written in (t, c) order like the real files
    chunk_info, raw_chunks = {}, {}
    for t0 in range(0, FRAMES, cf):
        for c0 in range(0, CHANNELS, CC):
            piece = []
            for t in range(t0, t0 + cf):
                for c in range(c0, c0 + CC):
                    piece.append(values[t][c] if t < FRAMES and c < CHANNELS else 0)
            comp = zlib.compress(struct.pack(f"<{len(piece)}H", *piece), 6 if mutate == "level6" else 4)
            if mutate == "short_chunk" and (t0, c0) == (0, CC):
                comp = zlib.compress(struct.pack(f"<{len(piece) - 1}H", *piece[:-1]), 4)
            address = w.add(comp)
            chunk_info[(t0, c0)] = (address, len(comp))
            raw_chunks[(t0, c0)] = comp
    keys = sorted(chunk_info)
    if mutate == "grid_hole":
        keys.remove((cf, CC))
    key_size = 8 + 8 * 3

    def leaf(subset):
        node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(subset), UNDEF, UNDEF))
        for key in subset:
            address, stored = chunk_info[key]
            node += struct.pack("<II3Q", stored, 0, key[0], key[1], 0) + struct.pack("<Q", address)
        node += struct.pack("<II3Q", 0, 0, FRAMES, 0, 0)
        assert len(node) == 24 + len(subset) * (key_size + 8) + key_size
        return w.add(bytes(node))

    half = len(keys) // 2
    left, right = leaf(keys[:half]), leaf(keys[half:])
    root = bytearray(b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF))
    for key, child in ((keys[0], left), (keys[half], right)):
        root += struct.pack("<II3Q", chunk_info[key][1], 0, key[0], key[1], 0) + struct.pack("<Q", child)
    root += struct.pack("<II3Q", 0, 0, FRAMES, 0, 0)
    btree = w.add(bytes(root))
    dataspace = struct.pack("<BBBB4x2Q", 1, 2, 0, 0, FRAMES, CHANNELS)
    layout = struct.pack("<BBBQ3I", 3, 2, 3, btree, cf, CC, 2)
    filters = [(1, b"deflate\0", (6 if mutate == "level6" else 4,))]
    if mutate == "shuffle":
        filters.insert(0, (2, b"shuffle\0", (2,)))
    dtype = I16LE if mutate == "signed" else M.H5T_STD_U16LE
    conversion = M.LOW_GAIN if mutate == "low_gain" else M.HIGH_GAIN
    attrs = [vstr("unit", "volts"), f64("conversion", conversion), f64("offset", 0.0), f64("resolution", -1.0)]
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, filter_message(filters))] + [(H.MSG_ATTRIBUTE, a) for a in attrs]
    data = object_header(w, msgs, split=2)
    rate = 10000.0 if mutate == "rate" else 20000.0
    st_payload = struct.pack("<d", 0.0)
    st_msgs = [(H.MSG_DATASPACE, bytes([1, 0, 0, 0, 0, 0, 0, 0])), (H.MSG_DATATYPE, H.H5T_IEEE_F64LE),
               (H.MSG_LAYOUT, struct.pack("<BBH", 3, 0, len(st_payload)) + st_payload),
               (H.MSG_ATTRIBUTE, f64("rate", rate)), (H.MSG_ATTRIBUTE, vstr("unit", "seconds"))]
    starting_time = object_header(w, st_msgs)
    series = group_header(w, [("data", data), ("starting_time", starting_time)], [
        vstr("comments", "no comments"), vstr("description", "Acquisition traces for the ElectricalSeries."),
        vstr("namespace", "core"), vstr("neurodata_type", "ElectricalSeries")])
    acquisition = group_header(w, [("ElectricalSeries", series)])
    analysis = group_header(w, [("decoy_starting_time", starting_time)])
    root_btree, root_heap = group(w, [("acquisition", acquisition), ("analysis", analysis)], two_level=True)
    root_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                                 (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root_hdr, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), values, chunk_info, raw_chunks


def store_blocks(payload: bytes, directory: Path, skip: set[int] = frozenset()) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for number, start in enumerate(range(0, len(payload), BLOCK)):
        if number not in skip:
            (directory / f"blk_{number:06d}.bin").write_bytes(payload[start : start + BLOCK])


def expected_window(values: list[list[int]]) -> bytes:
    out = []
    for e in range(CC * KEPT):
        out.extend(values[t][e] for t in range(CF))
    return struct.pack(f"<{len(out)}H", *out)


def run(payload: bytes, values, chunk_info, raw_chunks, root: Path, pin_shift: int = 0):
    meta = root / "meta"
    store_blocks(payload, meta)
    layout = M.read_layout(H.H5File(H.BlockStore(meta, len(payload), BLOCK), len(payload)), GEOM_D)
    want = [chunk_info[(0, 0)], chunk_info[(0, CC)]]
    row = {"label": "synthetic", "frames": FRAMES, "channels": CHANNELS, "size": len(payload),
           "chunks": [(want[0][0] + pin_shift, want[0][1]), want[1]]}
    M.check_layout_pins(layout, row)
    walked = V.walk(H.BlockStore(meta, len(payload), BLOCK), len(payload), GEOM_T)
    if walked["chunks"] != layout["chunks"] or walked["grid"] != layout["grid_chunks"]:
        raise ValueError(f"walks disagree: {walked} vs {layout}")
    blobs = [raw_chunks[(0, 0)], raw_chunks[(0, CC)]]
    data = M.assemble_payloads(blobs, GEOM_D)
    if V.reassemble(blobs, GEOM_T) != data:
        raise ValueError("assemble and reassemble disagree")
    if data != expected_window(values):
        raise ValueError("assembled window is not the electrode-major leading window")
    a = M.value_policy(data, "synthetic", GEOM_D)
    b = V.stats(data, GEOM_T)
    if a != b:
        raise ValueError(f"value policies disagree: {a} vs {b}")
    return data, a


def expect_failure(label: str, mutate: str = "", pin_shift: int = 0) -> None:
    payload, values, chunk_info, raw_chunks = make_file(mutate)
    with tempfile.TemporaryDirectory(prefix="mea_selftest_") as tmp:
        try:
            run(payload, values, chunk_info, raw_chunks, Path(tmp), pin_shift)
        except (ValueError, SystemExit, KeyError, zlib.error) as exc:
            print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
            return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def main() -> int:
    payload, values, chunk_info, raw_chunks = make_file()
    with tempfile.TemporaryDirectory(prefix="mea_selftest_") as tmp:
        data, stats = run(payload, values, chunk_info, raw_chunks, Path(tmp))
        print(f"selftest ok bytes={len(data)} file={len(payload)} grid=9 min={stats['min']} max={stats['max']} "
              f"distinct={stats['distinct_values']}")
    with tempfile.TemporaryDirectory(prefix="mea_selftest_") as tmp:
        meta = Path(tmp) / "meta"
        last = (len(payload) - 1) // BLOCK  # holds the root object header
        store_blocks(payload, meta, skip={last})
        try:
            M.read_layout(H.H5File(H.BlockStore(meta, len(payload), BLOCK), len(payload)), GEOM_D)
        except H.MissingBlock as missing:
            print(f"selftest missing_block_ok block={missing.index}")
        else:
            raise SystemExit("selftest FAILED: absent block not reported")
    for label in ("low_gain", "signed", "chunk_shape", "level6", "shuffle", "rate", "grid_hole",
                  "short_chunk", "over_10bit", "constant"):
        expect_failure(label, label)
    expect_failure("pin_mismatch", "", pin_shift=8)
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
