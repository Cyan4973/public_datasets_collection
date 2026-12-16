#!/usr/bin/env python3
"""Synthetic self-test of the decode path (run by build.sh before decoding).

* shuffle/unshuffle round trip, including leftover bytes
* binary16: the bit-level decoder agrees with struct 'e' on all 65,536
  patterns, and uint16 order equals float order on non-negative finite words
* a synthetic HDF5 fragment: GCOL global-heap collections holding binary16
  sequences, a two-level v1 raw-data chunk B-tree, chunks of 16-byte hvl_t
  refs filtered with shuffle+deflate (one chunk with deflate masked off),
  decoded through H5File.iter_vlen exactly as the real files are
* superblock / old-style group / v1 object header parsing on a synthetic
  minimal file (root group -> spikes group -> times dataset header)
"""
from __future__ import annotations

import math
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shd_h5  # noqa: E402
from f16bits import F16_EXP_ALL_ONES, half_bits_to_float  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"SELFTEST FAIL: {message}")


def test_shuffle() -> None:
    rng = random.Random(7)
    for elem in (1, 2, 4, 16):
        for length in (0, 1, 15, 16, 17, 160, 333):
            data = bytes(rng.randrange(256) for _ in range(length))
            shuffled = shd_h5.shuffle(data, elem)
            check(shd_h5.unshuffle(shuffled, elem) == data, f"shuffle round trip {elem}/{length}")
    data = bytes(range(8))  # two 4-byte elements
    check(shd_h5.shuffle(data, 4) == bytes([0, 4, 1, 5, 2, 6, 3, 7]), "shuffle layout")


def test_half() -> None:
    for word in range(1 << 16):
        ref = struct.unpack("<e", struct.pack("<H", word))[0]
        mine = half_bits_to_float(word)
        if math.isnan(ref):
            check(math.isnan(mine), f"nan 0x{word:04x}")
        else:
            check(ref == mine and math.copysign(1, ref) == math.copysign(1, mine), f"half 0x{word:04x}")
    prev = -1.0
    for word in range(F16_EXP_ALL_ONES):
        value = half_bits_to_float(word)
        check(value > prev, f"non-negative order at 0x{word:04x}")
        prev = value


class Buf:
    def __init__(self, base: int = 4096):
        self.data = bytearray(base)

    def put(self, blob: bytes, align: int = 8) -> int:
        while len(self.data) % align:
            self.data.append(0)
        addr = len(self.data)
        self.data += blob
        return addr


def gcol(objects: list[bytes]) -> bytes:
    body = bytearray()
    for index, obj in enumerate(objects, 1):
        body += struct.pack("<HHIQ", index, 1, 0, len(obj)) + obj
        while len(body) % 8:
            body.append(0)
    body += struct.pack("<HHIQ", 0, 0, 0, 64) + bytes(48)  # free space
    return b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(body)) + bytes(body)


def chunk_btree_node(level: int, entries: list[tuple[int, int, int, int]], end_row: int) -> bytes:
    """entries: (stored_size, filter_mask, row_offset, child)."""
    node = bytearray(b"TREE" + bytes([1, level]) + struct.pack("<H", len(entries)))
    node += struct.pack("<QQ", shd_h5.UNDEFINED_ADDRESS, shd_h5.UNDEFINED_ADDRESS)
    for size, mask, row, child in entries:
        node += struct.pack("<IIQQ", size, mask, row, 0) + struct.pack("<Q", child)
    node += struct.pack("<IIQQ", 0, 0, end_row, 0)
    return bytes(node)


def test_vlen_pipeline() -> None:
    rng = random.Random(11)
    rows, per_chunk = 10, 4
    sequences = []
    for row in range(rows):
        n = 1 + rng.randrange(40)
        times = sorted(rng.uniform(0, 1.3) for _ in range(n))
        sequences.append(struct.pack(f"<{n}e", *times))
    buf = Buf()
    # Times interleaved with dummy uint16 objects in shared collections, as upstream.
    refs = []
    for start in range(0, rows, 3):
        objs = []
        for seq in sequences[start:start + 3]:
            objs.append(seq)
            objs.append(bytes(rng.randrange(256) for _ in range(len(seq))))
        addr = buf.put(gcol(objs))
        for k, seq in enumerate(sequences[start:start + 3]):
            refs.append(struct.pack("<IQI", len(seq) // 2, addr, 2 * k + 1))
    ref_bytes = b"".join(refs)
    leaves = []
    for chunk_index, row0 in enumerate(range(0, rows, per_chunk)):
        raw = ref_bytes[row0 * 16:(row0 + per_chunk) * 16]
        raw += bytes(per_chunk * 16 - len(raw))
        shuffled = shd_h5.shuffle(raw, 16)
        if chunk_index == 1:
            stored, mask = shuffled, 0b10  # deflate (pipeline position 1) skipped
        else:
            stored, mask = zlib.compress(shuffled, 1), 0
        leaves.append((len(stored), mask, row0, buf.put(stored)))
    leaf_a = buf.put(chunk_btree_node(0, leaves[:2], leaves[2][2]))
    leaf_b = buf.put(chunk_btree_node(0, leaves[2:], rows))
    root = buf.put(chunk_btree_node(1, [(0, 0, 0, leaf_a), (0, 0, leaves[2][2], leaf_b)], rows))
    # Fake superblock so H5File accepts the buffer.
    sb = bytearray(96)
    sb[:8] = shd_h5.HDF5_SIGNATURE
    sb[13], sb[14] = 8, 8
    struct.pack_into("<Q", sb, 40, len(buf.data))
    struct.pack_into("<I", sb, 72, 1)
    buf.data[:96] = sb
    h5 = shd_h5.H5File(bytes(buf.data))
    ds = shd_h5.Dataset("synthetic/times", (rows,), shd_h5.DTYPE_VLEN_F16LE, 16,
                        [(2, (16,)), (1, (1,))], (per_chunk, 16), root)
    got = list(h5.iter_vlen(ds, 2))
    check([r for r, _ in got] == list(range(rows)), "row order")
    check([p for _, p in got] == sequences, "vlen payloads")
    # Corrupt one heap object size -> must be rejected.
    bad = bytearray(buf.data)
    first = bytes(buf.data).find(b"GCOL", 4096)
    struct.pack_into("<Q", bad, first + 16 + 8, 2)
    h5bad = shd_h5.H5File(bytes(bad))
    try:
        list(h5bad.iter_vlen(ds, 2))
    except shd_h5.H5Error:
        pass
    else:
        raise SystemExit("SELFTEST FAIL: corrupted heap object accepted")


def object_header(messages: list[tuple[int, bytes]]) -> bytes:
    body = bytearray()
    for mtype, payload in messages:
        payload = payload + bytes((-len(payload)) % 8)
        body += struct.pack("<HHB3x", mtype, len(payload), 0) + payload
    return struct.pack("<BBHII", 1, 0, len(messages), 1, len(body)) + bytes(4) + bytes(body)


def group_tables(buf: Buf, links: dict[str, tuple[int, bytes]]) -> tuple[int, int]:
    names = bytearray(8)  # offset 0 = empty string
    offsets = {}
    for name in sorted(links):
        offsets[name] = len(names)
        names += name.encode() + b"\0"
        while len(names) % 8:
            names.append(0)
    heap_data = buf.put(bytes(names))
    heap = buf.put(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(names), shd_h5.UNDEFINED_ADDRESS, heap_data))
    snod = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(links)))
    for name in sorted(links):
        header, scratch = links[name]
        snod += struct.pack("<QQI4x", offsets[name], header, 1 if scratch else 0) + (scratch or bytes(16))
    snod_addr = buf.put(bytes(snod))
    tree = bytearray(b"TREE" + bytes([0, 0]) + struct.pack("<H", 1))
    tree += struct.pack("<QQ", shd_h5.UNDEFINED_ADDRESS, shd_h5.UNDEFINED_ADDRESS)
    tree += struct.pack("<Q", 0) + struct.pack("<Q", snod_addr) + struct.pack("<Q", offsets[sorted(links)[-1]])
    return buf.put(bytes(tree)), heap


def test_metadata() -> None:
    buf = Buf(96)
    rows = 5
    space = struct.pack("<BBB5xQQ", 1, 1, 1, rows, shd_h5.UNDEFINED_ADDRESS)
    filters = (struct.pack("<BB6x", 1, 2)
               + struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<I", 16) + bytes(4)
               + struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<I", 1) + bytes(4))
    layout = struct.pack("<BBBQII", 3, 2, 2, 12345, 128, 16)
    times = buf.put(object_header([
        (0x0001, space), (0x0003, shd_h5.DTYPE_VLEN_F16LE + bytes(4)),
        (0x000B, filters), (0x0008, layout),
    ]))
    t_btree, t_heap = group_tables(buf, {"times": (times, b"")})
    spikes = buf.put(object_header([(0x0011, struct.pack("<QQ", t_btree, t_heap))]))
    r_btree, r_heap = group_tables(buf, {"spikes": (spikes, struct.pack("<QQ", t_btree, t_heap))})
    root = buf.put(object_header([(0x0011, struct.pack("<QQ", r_btree, r_heap))]))
    sb = bytearray(96)
    sb[:8] = shd_h5.HDF5_SIGNATURE
    sb[13], sb[14] = 8, 8
    struct.pack_into("<Q", sb, 40, len(buf.data))
    struct.pack_into("<QQI4xQQ", sb, 56, 0, root, 1, r_btree, r_heap)
    buf.data[:96] = sb
    h5 = shd_h5.H5File(bytes(buf.data))
    ds = h5.dataset("spikes/times")
    check(ds.shape == (rows,), "metadata shape")
    check(ds.filters == [(2, (16,)), (1, (1,))], f"metadata filters {ds.filters}")
    check(ds.chunk_dims == (128, 16) and ds.btree == 12345, "metadata layout")
    check(ds.dtype_raw[:len(shd_h5.DTYPE_VLEN_F16LE)] == shd_h5.DTYPE_VLEN_F16LE, "metadata dtype")


def main() -> None:
    test_shuffle()
    test_half()
    test_vlen_pipeline()
    test_metadata()
    print("selftest=ok")


if __name__ == "__main__":
    main()
