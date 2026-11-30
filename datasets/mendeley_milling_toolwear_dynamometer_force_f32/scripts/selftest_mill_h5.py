#!/usr/bin/env python3
"""Synthetic self-test for mill_h5 (run by build.sh and verify.sh).

Builds small HDF5 files byte by byte (superblock v0, version-1 object headers
with 8-byte padded Link messages, a compact-link group, a dense-link group
stored in a fractal heap indexed by a v2 B-tree, int32 contiguous labels,
chunked float32 datasets with deflate or shuffle+deflate and a two-level v1
chunk B-tree with a partial edge chunk), decodes them with mill_h5 and checks
the values bit-exactly.  Also checks lookup3 against reference vectors and
that corruption is rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mill_h5 as m  # noqa: E402


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def put(self, blob: bytes, align: int = 8) -> int:
        self.buf += b"\x00" * (-len(self.buf) % align)
        addr = len(self.buf)
        self.buf += blob
        return addr

    def finish(self, root: int) -> bytes:
        sb = bytearray(m.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]))
        sb += struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<4Q", 0, m.UNDEF, len(self.buf), m.UNDEF)
        sb += struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def v1_header(messages: list[tuple[int, bytes]]) -> bytes:
    body = b""
    for mtype, payload in messages:
        payload = pad8(payload)
        body += struct.pack("<HHB3x", mtype, len(payload), 0) + payload
    return struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body


def link_payload(name: str, addr: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x10, 0, len(raw)]) + raw + struct.pack("<Q", addr)


def dataspace(dims) -> bytes:
    return struct.pack("<BBBB4x", 1, len(dims), 0, 0) + struct.pack(f"<{len(dims)}Q", *dims)


FLOAT32 = bytes.fromhex("11201f00040000000000200017080017" + "7f000000")
INT32 = bytes.fromhex("10080000040000000000200000000000")


def filters_v1(ids) -> bytes:
    out = struct.pack("<BB6x", 1, len(ids))
    for fid in ids:
        values = (4,) if fid == m.FILTER_SHUFFLE else (6,)
        out += struct.pack("<4H", fid, 0, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
        out += b"\x00" * 4  # odd number of values -> pad
    return out


def chunked_dataset(w: Writer, values: list[float], chunk: int, filters, per_leaf: int = 2) -> int:
    n = len(values)
    raw = struct.pack(f"<{n}f", *values)
    entries = []
    for start in range(0, n, chunk):
        part = raw[start * 4:(start + chunk) * 4]
        part += b"\x00" * (chunk * 4 - len(part))
        data = part
        for fid in filters:
            data = m.shuffle(data, 4) if fid == m.FILTER_SHUFFLE else zlib.compress(data, 6)
        entries.append((len(data), (0, start, 0), w.put(data, 1)))
    final_key = (0, ((n + chunk - 1) // chunk) * chunk, 0)

    def node(level: int, items: list, last_key) -> int:
        body = b""
        for size, key, child in items:
            body += struct.pack("<II3Q", size, 0, *key) + struct.pack("<Q", child)
        body += struct.pack("<II3Q", 0, 0, *last_key)
        head = b"TREE" + struct.pack("<BBH", 1, level, len(items)) + struct.pack("<QQ", m.UNDEF, m.UNDEF)
        return w.put(head + body)

    leaves = []
    for i in range(0, len(entries), per_leaf):
        group = entries[i:i + per_leaf]
        nxt = entries[i + per_leaf][1] if i + per_leaf < len(entries) else final_key
        leaves.append((group[0][0], group[0][1], node(0, group, nxt)))
    root = node(1, leaves, final_key) if len(leaves) > 1 else leaves[0][2]
    layout = struct.pack("<BBBQ", 3, 2, 3, root) + struct.pack("<3I", 1, chunk, 4)
    msgs = [(0x01, dataspace((1, n))), (0x03, FLOAT32), (0x0B, filters_v1(filters)), (0x08, layout)]
    return w.put(v1_header(msgs))


def int_dataset(w: Writer, value: int) -> int:
    data = w.put(struct.pack("<i", value))
    layout = struct.pack("<BBQQ", 3, 1, data, 4)
    return w.put(v1_header([(0x01, dataspace((1, 1))), (0x03, INT32), (0x08, layout)]))


def compact_group(w: Writer, links: dict[str, int]) -> int:
    info = struct.pack("<BBQQ", 0, 0, m.UNDEF, m.UNDEF)
    msgs = [(0x0A, b"\x00" * 8), (0x02, info)] + [(0x06, link_payload(k, v)) for k, v in links.items()]
    return w.put(v1_header(msgs))


def dense_group(w: Writer, links: dict[str, int]) -> int:
    off_size, len_size, id_len, block_size = 4, 2, 7, 1024
    # direct block: header (sig, ver, heap addr, block offset) then objects
    header_len = 4 + 1 + 8 + off_size
    objects = b""
    ids = []
    for name, addr in links.items():
        payload = link_payload(name, addr)
        offset = header_len + len(objects)
        ids.append((name, bytes([0]) + offset.to_bytes(off_size, "little") + len(payload).to_bytes(len_size, "little")))
        objects += payload
    assert header_len + len(objects) <= block_size
    # Reserve addresses: heap header first so the direct block can point back.
    heap_hdr_len = 4 + 1 + 2 + 2 + 1 + 4 + 96 + 2 + 16 + 4 + 8 + 2 + 4
    heap_addr = w.put(b"\x00" * heap_hdr_len)
    dblock = b"FHDB" + bytes([0]) + struct.pack("<Q", heap_addr) + (0).to_bytes(off_size, "little") + objects
    dblock += b"\x00" * (block_size - len(dblock))
    dblock_addr = w.put(dblock)
    hdr = b"FRHP" + bytes([0]) + struct.pack("<HH", id_len, 0) + bytes([0]) + struct.pack("<I", 4096)
    fields = [0, m.UNDEF, 0, m.UNDEF, block_size, block_size, block_size, len(links), 0, 0, 0, 0]
    hdr += struct.pack("<12Q", *fields)
    hdr += struct.pack("<H", 4) + struct.pack("<QQ", block_size, 65536) + struct.pack("<HH", 32, 1)
    hdr += struct.pack("<Q", dblock_addr) + struct.pack("<H", 0)
    hdr += struct.pack("<I", m.lookup3(hdr))
    assert len(hdr) == heap_hdr_len
    w.buf[heap_addr:heap_addr + heap_hdr_len] = hdr
    # v2 B-tree (type 5: name hash + heap id), single leaf
    record_size = 4 + id_len
    leaf = b"BTLF" + bytes([0, 5])
    for name, hid in sorted(ids, key=lambda t: m.lookup3(t[0].encode())):
        leaf += struct.pack("<I", m.lookup3(name.encode())) + hid
    leaf += struct.pack("<I", m.lookup3(leaf))
    leaf_addr = w.put(leaf)
    bthd = b"BTHD" + bytes([0, 5]) + struct.pack("<IHHBB", 512, record_size, 0, 100, 40)
    bthd += struct.pack("<QHQ", leaf_addr, len(ids), len(ids))
    bthd += struct.pack("<I", m.lookup3(bthd))
    bthd_addr = w.put(bthd)
    info = struct.pack("<BBQQ", 0, 0, heap_addr, bthd_addr)
    return w.put(v1_header([(0x0A, b"\x00" * 8), (0x02, info)])), heap_addr


def build_file(rng: random.Random, n: int, chunk: int, dense_sensor: bool, filters):
    w = Writer()
    series = {}
    links = {}
    for axis, offset in (("x", 300.0), ("y", 0.0), ("z", 10.0)):
        vals = [struct.unpack("<f", struct.pack("<f", offset + rng.uniform(-200, 200)))[0] for _ in range(n)]
        series[axis] = vals
        links[f"force_sensor_{axis}"] = chunked_dataset(w, vals, chunk, filters)
    links["time_sensor"] = chunked_dataset(w, [i * 4e-5 for i in range(n)], chunk, filters)
    heap_addr = None
    if dense_sensor:
        sensor, heap_addr = dense_group(w, links)
    else:
        sensor = compact_group(w, links)
    labels = compact_group(w, {k: int_dataset(w, v) for k, v in
                               (("machine", 2), ("tool", 5), ("run", 77), ("wear", 41))})
    root = compact_group(w, {"signals_sensor": sensor, "labels": labels})
    return w.finish(root), series, heap_addr


def main() -> None:
    assert m.lookup3(b"") == 0xDEADBEEF
    assert m.lookup3(b"Four score and seven years ago") == 0x17770551
    assert m.lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    rng = random.Random(20261130)
    cases = [
        (1000, 256, False, [m.FILTER_DEFLATE]),
        (1000, 256, True, [m.FILTER_DEFLATE]),
        (777, 100, True, [m.FILTER_SHUFFLE, m.FILTER_DEFLATE]),
        (512, 512, False, [m.FILTER_DEFLATE]),
    ]
    for n, chunk, dense, filters in cases:
        blob, series, heap_addr = build_file(rng, n, chunk, dense, filters)
        f = m.H5File(blob)
        assert [f.read_int_scalar(f"/labels/{k}") for k in ("machine", "tool", "run", "wear")] == [2, 5, 77, 41]
        for axis, vals in series.items():
            shape, esize, data = f.read_dataset(f"/signals_sensor/force_sensor_{axis}")
            assert shape == (1, n) and esize == 4
            assert data == struct.pack(f"<{n}f", *vals), (n, chunk, dense, axis)
        assert (f.dense_groups > 0) == dense
        if dense:
            bad = bytearray(blob)
            bad[heap_addr + 20] ^= 0x01
            try:
                m.H5File(bytes(bad)).read_dataset("/signals_sensor/force_sensor_x")
            except m.H5Error:
                pass
            else:
                raise AssertionError("corrupted fractal heap header was accepted")
    # truncated file / bad EOF must be rejected
    blob, _series, _h = build_file(rng, 300, 128, False, [m.FILTER_DEFLATE])
    for broken in (blob[:-8], blob[:50]):
        try:
            m.H5File(broken)
        except m.H5Error:
            pass
        else:
            raise AssertionError("truncated file accepted")
    print(f"selftest_mill_h5 ok cases={len(cases)} (compact+dense links, 2-level chunk B-tree, "
          f"deflate and shuffle+deflate, partial edge chunks, lookup3 vectors, corruption rejection)")


if __name__ == "__main__":
    main()
