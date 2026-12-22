#!/usr/bin/env python3
"""Self-test of fs3d_h5 on synthetic HDF5 files written with the FS3D layout.

A tiny writer below emits the same structure as the FS3D funsNNNN.hdf files
(v0 superblock, root object header continued into a second block holding the
symbol-table message and the info/nr_cycle/t/gridsize attributes, one leaf
B-tree node, local heap, SNOD, v1 dataset object header, contiguous float64
payload).  The test checks a valid small file, a valid full-size file and a
list of mutations that must all be rejected.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fs3d_h5  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 8)


def _msg(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = _pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def _dataspace(dims, with_max=True) -> bytes:
    flags = 1 if with_max else 0
    b = struct.pack("<BBBB4x", 1, len(dims), flags, 0) + struct.pack(f"<{len(dims)}Q", *dims)
    if with_max:
        b += struct.pack(f"<{len(dims)}Q", *dims)
    return b


I32_DT = bytes([0x10, 0x08, 0x00, 0x00]) + struct.pack("<IHH", 4, 0, 32)


def _str_dt(n: int) -> bytes:
    return bytes([0x13, 0x02, 0x00, 0x00]) + struct.pack("<I", n)


def _attr(name: str, dt: bytes, dims, raw: bytes) -> bytes:
    nm = name.encode() + b"\0"
    ds = _dataspace(dims)
    body = struct.pack("<BBHHH", 1, 0, len(nm), len(dt), len(ds)) + _pad8(nm) + _pad8(dt) + _pad8(ds) + raw
    return _msg(0x000C, body)


def build_file(dims=(1, 4, 4), values=None, data_address=None, mut: str = "") -> bytes:
    count = 1
    for d in dims:
        count *= d
    if values is None:
        values = [((i * 37) % 11) / 10.0 if i % 3 else float(i % 2) for i in range(count)]
    data = struct.pack(f"<{count}d", *values)

    root_ohdr = 96
    btree = root_ohdr + 16 + 24
    heap = btree + 24 + 24
    heap_seg = heap + 32
    names = b"\0" * 8 + b"funs\0\0\0\0"
    if mut == "extra_link":
        names += b"velv\0\0\0\0"
    cont = heap_seg + len(names)

    attrs = (_attr("info", _str_dt(4), [3], b"velocity-fun" if mut == "bad_info" else b"vof-function")
             + _attr("nr_cycle", I32_DT, [1], struct.pack("<i", 42))
             + _attr("t", fs3d_h5.F64LE_DATATYPE, [1], struct.pack("<d", 1.25e-4))
             + _attr("gridsize", I32_DT, [3], struct.pack("<3i", 1024, 1024, 1)))
    cont_block_len = 24 + len(attrs)
    dset = cont + cont_block_len

    dt = fs3d_h5.F64LE_DATATYPE
    if mut == "big_endian":
        dt = bytes([dt[0], dt[1] | 0x01]) + dt[2:]
    if mut == "f32":
        dt = bytes([0x11, 0x20, 0x1F, 0x00]) + struct.pack("<IHHBBBBI", 4, 0, 32, 23, 8, 0, 23, 127)
    layout_cls = 2 if mut == "chunked" else 1
    dset_msgs = [_msg(0x0001, _dataspace(dims)), _msg(0x0003, dt, 1), _msg(0x0005, bytes([2, 2, 2, 1, 0, 0, 0, 0]), 1)]
    if mut == "filter":
        dset_msgs.append(_msg(0x000B, bytes([1, 1, 0, 0, 0, 0, 0, 0]) + struct.pack("<HHHH", 1, 0, 0, 0)))
    layout_index = len(dset_msgs)
    dset_msgs.append(None)  # layout placeholder
    dset_msgs.append(_msg(0x0012, struct.pack("<B3xI", 1, 1654272777)))
    dset_len = 16 + sum(len(m) for m in dset_msgs if m) + 32 + 8 + 24  # + layout (8+24) + NIL (8+24)
    snod = dset + dset_len
    nsym = 2 if mut == "extra_link" else 1
    snod_len = 8 + 40 * nsym
    meta_end = snod + snod_len
    if data_address is None:
        data_address = (meta_end + 7) & ~7
    assert data_address >= meta_end
    data_size = len(data)
    if mut == "short_layout":
        data_size -= 8
    dset_msgs[layout_index] = _msg(0x0008, struct.pack("<BBQQ", 3, layout_cls, data_address, data_size))
    file_size = data_address + len(data)
    eof = file_size + (8 if mut == "bad_eof" else 0)

    out = bytearray(file_size)
    sig = b"\x89HDF\r\n\x1a\x0b" if mut == "bad_sig" else fs3d_h5.SIGNATURE
    sb = sig + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<4Q", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQII", 0, root_ohdr, 1, 0) + struct.pack("<QQ", btree, heap)
    out[0:len(sb)] = sb

    root_msgs = _msg(0x0010, struct.pack("<QQ", cont, cont_block_len))
    out[root_ohdr:root_ohdr + 16] = struct.pack("<BBHII4x", 1, 0, 6, 1, len(root_msgs))
    out[root_ohdr + 16:root_ohdr + 16 + len(root_msgs)] = root_msgs

    tree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    tree += struct.pack("<QQQ", 0, snod, 8)
    out[btree:btree + len(tree)] = tree

    out[heap:heap + 32] = b"HEAP" + struct.pack("<B3xQQQ", 0, len(names), UNDEF, heap_seg)
    out[heap_seg:heap_seg + len(names)] = names

    cblock = _msg(0x0011, struct.pack("<QQ", btree, heap)) + attrs
    assert len(cblock) == cont_block_len
    out[cont:cont + len(cblock)] = cblock

    body = b"".join(dset_msgs) + _msg(0x0000, b"\0" * 24)
    nmsg = len(dset_msgs) + 1
    out[dset:dset + 16] = struct.pack("<BBHII4x", 1, 0, nmsg, 1, len(body))
    out[dset + 16:dset + 16 + len(body)] = body

    sn = b"SNOD" + struct.pack("<BBH", 1, 0, nsym) + struct.pack("<QQII16x", 8, dset, 0, 0)
    if nsym == 2:
        sn += struct.pack("<QQII16x", 16, dset, 0, 0)
    out[snod:snod + len(sn)] = sn
    out[data_address:data_address + len(data)] = data
    if mut == "truncated":
        return bytes(out[:-16])
    return bytes(out)


def main() -> int:
    # 1. valid small file
    vals = [0.0, 1.0, 0.25, 0.123456789012345] * 4
    blob = build_file((1, 4, 4), vals)
    info = fs3d_h5.read_funs("<mem>", data=blob)
    assert info["dims"] == (1, 4, 4), info
    assert info["root_attrs"] == {"info": "vof-function", "nr_cycle": 42, "t": 1.25e-4, "gridsize": [1024, 1024, 1]}, info
    got = blob[info["data_address"]:info["data_address"] + info["data_size"]]
    assert list(struct.unpack("<16d", got)) == vals
    try:
        fs3d_h5.check_expected(info)
        raise AssertionError("small file passed check_expected")
    except fs3d_h5.H5Error:
        pass

    # 2. valid full-size file at the pinned layout, through the file path API
    count = 1024 * 1024
    full = build_file((1, 1024, 1024), [float(i % 7 == 0) if i % 5 else 0.5 + i / (4 * count) for i in range(count)], data_address=2048)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "funs_synth.hdf")
        with open(p, "wb") as fh:
            fh.write(full)
        info, raw = fs3d_h5.payload(p)
        assert raw == full[2048:], "payload mismatch"
        assert info["root_attrs"]["t"] == 1.25e-4
        # truncated on disk must fail (EOF mismatch)
        with open(p, "wb") as fh:
            fh.write(full[:-8])
        try:
            fs3d_h5.payload(p)
            raise AssertionError("truncated full file accepted")
        except fs3d_h5.H5Error:
            pass

    # 3. mutations that must be rejected
    for mut in ["big_endian", "f32", "chunked", "filter", "extra_link", "bad_eof", "bad_sig", "truncated", "short_layout"]:
        blob = build_file((1, 4, 4), mut=mut)
        try:
            fs3d_h5.read_funs("<mem>", data=blob)
        except fs3d_h5.H5Error as exc:
            print(f"selftest reject {mut}: {exc}")
            continue
        raise AssertionError(f"mutation {mut} was accepted")
    blob = build_file((1, 1024, 1024), [0.0] * count, data_address=2048, mut="bad_info")
    try:
        fs3d_h5.check_expected(fs3d_h5.read_funs("<mem>", data=blob))
        raise AssertionError("bad info accepted")
    except fs3d_h5.H5Error as exc:
        print(f"selftest reject bad_info: {exc}")
    full_bad = build_file((1, 1024, 1023), [0.0] * (1024 * 1023), data_address=2048)
    try:
        fs3d_h5.check_expected(fs3d_h5.read_funs("<mem>", data=full_bad))
        raise AssertionError("wrong dims accepted")
    except fs3d_h5.H5Error as exc:
        print(f"selftest reject wrong_dims: {exc}")
    print("fs3d_h5 selftest ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
