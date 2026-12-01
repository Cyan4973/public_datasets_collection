#!/usr/bin/env python3
"""Self-test for mdf_h5.py on a synthetic HDF5 file written byte by byte.

The synthetic file uses a superblock v0, a root group with compact link
messages, a sub-group stored old-style (symbol table, v1 B-tree, SNOD, local
heap), a contiguous int16 4-D dataset, a compact float64 dataset and a
contiguous int8 dataset.  It is split into two local byte ranges with a gap
to check that the sparse reader serves both ranges and refuses the gap.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mdf_h5 import H5Error, MDFReader, SparseFile  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def msg(mtype: int, body: bytes) -> bytes:
    body = body + b"\x00" * ((-len(body)) % 8)
    return struct.pack("<HHB3x", mtype, len(body), 0) + body


def object_header(messages: list[bytes]) -> bytes:
    payload = b"".join(messages)
    return struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(payload)) + payload


def dataspace(dims: tuple[int, ...]) -> bytes:
    return struct.pack("<BBBB4x", 1, len(dims), 0, 0) + struct.pack(f"<{len(dims)}Q", *dims)


def int_type(size: int, signed: bool) -> bytes:
    return struct.pack("<BBBBIHH", 0x10, 0x08 if signed else 0, 0, 0, size, 0, 8 * size)


def float64_type() -> bytes:
    return struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 63, 0, 8, 0, 64, 52, 11, 0, 52, 1023)


def contiguous(address: int, size: int) -> bytes:
    return struct.pack("<BBQQ", 3, 1, address, size)


def compact(raw: bytes) -> bytes:
    return struct.pack("<BBH", 3, 0, len(raw)) + raw


def link(name: str, address: int) -> bytes:
    encoded = name.encode()
    return struct.pack("<BBB", 1, 0, len(encoded)) + encoded + struct.pack("<Q", address)


def build_file() -> tuple[bytes, dict]:
    layout: dict[str, int] = {}
    buf = bytearray(b"\x00" * 96)
    data_values = array("h", [((i * 7919) % 6000) - 3000 for i in range(2 * 1 * 3 * 4)])
    bool_values = array("b", [0, 1])
    float_values = array("d", [1.0, 0.0, 2.5, -1.0, 1.0, 0.0])

    def place(blob: bytes) -> int:
        while len(buf) % 8:
            buf.append(0)
        addr = len(buf)
        buf.extend(blob)
        return addr

    data_addr = place(data_values.tobytes())
    layout["data_addr"] = data_addr
    bool_addr = place(bool_values.tobytes())
    ds_data = place(object_header([
        msg(0x0001, dataspace((2, 1, 3, 4))),
        msg(0x0003, int_type(2, True)),
        msg(0x0008, contiguous(data_addr, len(data_values) * 2)),
    ]))
    ds_bool = place(object_header([
        msg(0x0001, dataspace((2,))),
        msg(0x0003, int_type(1, True)),
        msg(0x0008, contiguous(bool_addr, 2)),
    ]))
    ds_float = place(object_header([
        msg(0x0001, dataspace((3, 2))),
        msg(0x0003, float64_type()),
        msg(0x0008, compact(float_values.tobytes())),
    ]))
    # old-style group holding "factor" (compact float64) and "flags" (int8)
    heap_data = b"\x00" * 8 + b"factor\x00\x00" + b"flags\x00\x00\x00"
    heap_data_addr = place(heap_data)
    heap_addr = place(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    snod_entries = struct.pack("<QQII16x", 8, ds_float, 0, 0) + struct.pack("<QQII16x", 16, ds_bool, 0, 0)
    snod_addr = place(b"SNOD" + bytes([1, 0]) + struct.pack("<H", 2) + snod_entries)
    tree_addr = place(b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF) + struct.pack("<QQQ", 0, snod_addr, 16))
    group_addr = place(object_header([msg(0x0011, struct.pack("<QQ", tree_addr, heap_addr))]))
    meas_addr = place(object_header([msg(0x0006, link("data", ds_data))]))
    root_addr = place(object_header([
        msg(0x0006, link("receiver", group_addr)),
        msg(0x0006, link("measurement", meas_addr)),
    ]))
    layout["root"] = root_addr
    eof = len(buf)
    sb = bytearray(b"\x89HDF\r\n\x1a\n")
    sb += bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQII16x", 0, root_addr, 0, 0)
    assert len(sb) == 96
    buf[:96] = sb
    layout.update(data=data_values, bools=bool_values, floats=float_values)
    return bytes(buf), layout


def main() -> int:
    blob, layout = build_file()
    data_addr = layout["data_addr"]
    data_len = len(layout["data"]) * 2
    with tempfile.TemporaryDirectory() as tmp:
        full = os.path.join(tmp, "full.bin")
        with open(full, "wb") as handle:
            handle.write(blob)
        reader = MDFReader(SparseFile([(0, full)], len(blob)))
        ds, values = reader.read_values("/measurement/data")
        assert ds.shape == (2, 1, 3, 4), ds.shape
        assert ds.dtype.type_class == 0 and ds.dtype.size == 2 and ds.dtype.signed and ds.dtype.little_endian
        assert ds.layout_class == 1 and ds.data_address == data_addr and ds.data_size == data_len
        assert list(values) == list(layout["data"])
        _, floats = reader.read_values("/receiver/factor")
        assert list(floats) == list(layout["floats"])
        _, bools = reader.read_values("/receiver/flags")
        assert list(bools) == list(layout["bools"])
        assert sorted(reader.group_links(reader.root_address)) == ["measurement", "receiver"]
        try:
            reader.resolve("/receiver/missing")
        except H5Error:
            pass
        else:
            raise AssertionError("missing link not rejected")

        # sparse split: drop the int16 payload bytes, keep everything else
        head = os.path.join(tmp, "head.bin")
        tail = os.path.join(tmp, "tail.bin")
        with open(head, "wb") as handle:
            handle.write(blob[:data_addr])
        with open(tail, "wb") as handle:
            handle.write(blob[data_addr + data_len :])
        sparse = SparseFile([(0, head), (data_addr + data_len, tail)], len(blob))
        reader2 = MDFReader(sparse)
        ds2 = reader2.dataset("/measurement/data")
        assert (ds2.data_address, ds2.data_size, ds2.shape) == (data_addr, data_len, (2, 1, 3, 4))
        try:
            reader2.read_values("/measurement/data")
        except H5Error:
            pass
        else:
            raise AssertionError("read across a missing byte range not rejected")
        sparse.close()

        # corrupt the signature
        bad = os.path.join(tmp, "bad.bin")
        with open(bad, "wb") as handle:
            handle.write(b"\x00" + blob[1:])
        try:
            MDFReader(SparseFile([(0, bad)], len(blob)))
        except H5Error:
            pass
        else:
            raise AssertionError("bad signature not rejected")
    print("selftest_mdf_h5=ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
