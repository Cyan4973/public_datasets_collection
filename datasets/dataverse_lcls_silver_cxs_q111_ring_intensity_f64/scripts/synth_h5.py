#!/usr/bin/env python3
"""Write a tiny synthetic HDF5 file with the exact structure of the DVN/23244
q111 files, for parser self-tests (no h5py available).

Structure: superblock v0 (8-byte offsets/lengths), root group as an old-style
symbol-table group (v1 B-tree node type 0, one SNOD, local heap), and one
dataset "/data" whose v1 object header holds a v1 dataspace (rank 2, with
max dims), an IEEE little-endian binary64 datatype, a v2 fill-value message,
a v3 contiguous layout message, a modification-time message and a NIL pad.
"""
from __future__ import annotations

import struct

UNDEF = 0xFFFFFFFFFFFFFFFF


def _msg(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = body + b"\x00" * ((-len(body)) % 8)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def _object_header(messages: list[bytes]) -> bytes:
    body = b"".join(messages)
    return struct.pack("<BBHII", 1, 0, len(messages), 1, len(body)) + b"\x00" * 4 + body


def make_file(rows: int, cols: int, payload: bytes, *, extra_link: bool = False,
              chunked: bool = False, big_endian: bool = False, data_gap: int = 0) -> bytes:
    if len(payload) != rows * cols * 8:
        raise ValueError("payload size mismatch")
    sb_size = 96
    root_oh = sb_size
    root_oh_bytes = _object_header([_msg(0x0011, struct.pack("<QQ", 0, 0))])  # patched below
    btree = root_oh + len(root_oh_bytes)
    btree_size = 24 + 8 * 3
    heap = btree + btree_size
    names = [b"data"] + ([b"extra"] if extra_link else [])
    heap_data = b"\x00" * 8
    offsets = []
    for name in names:
        offsets.append(len(heap_data))
        entry = name + b"\x00"
        heap_data += entry + b"\x00" * ((-len(entry)) % 8)
    heap_data_addr = heap + 32
    snod = heap_data_addr + len(heap_data)
    snod_size = 8 + 40 * len(names)
    ds_oh = snod + snod_size

    dataspace = struct.pack("<BBBB4x", 1, 2, 1, 0) + struct.pack("<4Q", rows, cols, rows, cols)
    order = 0x01 if big_endian else 0x00
    datatype = bytes([0x11, 0x20 | order, 0x3F, 0x00]) + struct.pack("<I", 8) + struct.pack(
        "<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
    fill = bytes([2, 2, 2, 1]) + struct.pack("<I", 0)
    mtime = struct.pack("<B3xI", 1, 1391000000)
    ds_messages_wo_layout = [_msg(0x0001, dataspace), _msg(0x0003, datatype), _msg(0x0005, fill)]
    layout_len = len(_msg(0x0008, b"\x00" * 18))
    ds_oh_len = 16 + sum(len(m) for m in ds_messages_wo_layout) + layout_len + len(_msg(0x0012, mtime)) + len(_msg(0x0000, b"\x00" * 16))
    data_addr = ds_oh + ds_oh_len + data_gap
    if chunked:
        layout = bytes([3, 2]) + struct.pack("<QQ", data_addr, len(payload))
    else:
        layout = bytes([3, 1]) + struct.pack("<QQ", data_addr, len(payload))
    ds_oh_bytes = _object_header(ds_messages_wo_layout + [_msg(0x0008, layout), _msg(0x0012, mtime), _msg(0x0000, b"\x00" * 16)])
    assert len(ds_oh_bytes) == ds_oh_len
    eof = data_addr + len(payload)

    root_oh_bytes = _object_header([_msg(0x0011, struct.pack("<QQ", btree, heap))])
    tree = b"TREE" + struct.pack("<BBHQQ", 0, 0, 1, UNDEF, UNDEF) + struct.pack("<QQQ", 0, snod, offsets[-1])
    heap_hdr = b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr)
    snod_bytes = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(names))
    for off in offsets:
        snod_bytes += struct.pack("<QQII16x", off, ds_oh, 0, 0)

    sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", btree, heap)
    assert len(sb) == sb_size
    out = bytearray(sb + root_oh_bytes)
    assert len(out) == btree
    out += tree
    assert len(out) == heap
    out += heap_hdr + heap_data
    assert len(out) == snod
    out += snod_bytes
    assert len(out) == ds_oh
    out += ds_oh_bytes + b"\x00" * data_gap
    assert len(out) == data_addr
    out += payload
    return bytes(out)
