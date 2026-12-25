#!/usr/bin/env python3
"""Self-test of fs3d_h5 (build reader) and fs3d_verify (independent reader).

A tiny writer emits the structure of the FS3D tempNNNN.hdf files of
DaRUS-6475: v0 superblock, root object header continued into a block holding
the symbol-table message and the info/nr_cycle/t/gridsize attributes, group
B-tree + local heap in the head, a v1 dataset object header with a chunked
(v3, class 2) layout, one leaf chunk B-tree, unfiltered chunks stored back to
back, and the root group's SNOD *after* the raw data (as FS3D writes it).

Checks: both readers parse a valid file from head + tail segments only, both
reassemble an axis-0 window into C order exactly (including a file whose
chunks are stored out of key order), and a list of mutations is rejected.
"""
from __future__ import annotations

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fs3d_h5  # noqa: E402
import fs3d_verify  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 8)


def _msg(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = _pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def _dataspace(dims) -> bytes:
    return struct.pack("<BBBB4x", 1, len(dims), 1, 0) + struct.pack(f"<{len(dims)}Q", *dims) * 2


I32_DT = bytes([0x10, 0x08, 0x00, 0x00]) + struct.pack("<IHH", 4, 0, 32)


def _str_dt(n: int) -> bytes:
    return bytes([0x13, 0x00, 0x00, 0x00]) + struct.pack("<I", n)


def _attr(name: str, dt: bytes, dims, raw: bytes) -> bytes:
    nm = name.encode() + b"\0"
    ds = _dataspace(dims)
    body = struct.pack("<BBHHH", 1, 0, len(nm), len(dt), len(ds)) + _pad8(nm) + _pad8(dt) + _pad8(ds) + raw
    return _msg(0x000C, body)


def values_for(dims) -> list[float]:
    n = dims[0] * dims[1] * dims[2]
    return [293.15 + 40.0 * ((i * 2654435761) % 1000003) / 1000003.0 for i in range(n)]


def build_file(dims=(6, 4, 4), chunk=(6, 2, 2), mut: str = "", reverse_storage: bool = False):
    """Return (file_bytes, values in C order)."""
    vals = values_for(dims)
    rank = 3
    keys = [(0, j, k) for j in range(0, dims[1], chunk[1]) for k in range(0, dims[2], chunk[2])]
    if mut == "missing_chunk":
        keys = keys[:-1]
    cvals = chunk[0] * chunk[1] * chunk[2]
    cbytes = cvals * 8

    root_ohdr = 96
    btree = root_ohdr + 16 + 24
    heap = btree + 24 + 24
    heap_seg = heap + 32
    names = b"\0" * 8 + b"funs\0\0\0\0"
    if mut == "extra_link":
        names += b"velv\0\0\0\0"
    cont = heap_seg + len(names)
    info = b"temperature  [K]  parallel" if mut != "bad_info" else b"pressure  [g/cm s^2]  par "
    attrs = (_attr("info", _str_dt(len(info)), [1], info)
             + _attr("nr_cycle", I32_DT, [1], struct.pack("<i", 3356))
             + _attr("t", fs3d_h5.F64LE_DATATYPE, [1], struct.pack("<d", 2.5e-3))
             + _attr("gridsize", I32_DT, [3], struct.pack("<3i", *dims[::-1])))
    cont_block_len = 24 + len(attrs)
    dset = cont + cont_block_len

    dt = fs3d_h5.F64LE_DATATYPE
    if mut == "big_endian":
        dt = bytes([dt[0], dt[1] | 0x01]) + dt[2:]
    if mut == "f32":
        dt = bytes([0x11, 0x20, 0x1F, 0x00]) + struct.pack("<IHHBBBBI", 4, 0, 32, 23, 8, 0, 23, 127)
    dset_msgs = [_msg(0x0001, _dataspace(dims)), _msg(0x0003, dt, 1), _msg(0x0005, bytes([2, 1, 2, 1, 0, 0, 0, 0]), 1)]
    if mut == "filter":
        dset_msgs.append(_msg(0x000B, bytes([1, 1, 0, 0, 0, 0, 0, 0]) + struct.pack("<HHHH", 1, 0, 0, 0)))
    layout_len = 8 + len(_pad8(bytes(11 + 4 * (rank + 1))))
    dset_len = 16 + sum(len(m) for m in dset_msgs) + layout_len + 8 + 8 + 8 + 24
    cbtree = dset + dset_len
    key_size = 8 + 8 * (rank + 1)
    cbtree_len = 24 + len(keys) * (key_size + 8) + key_size
    data_start = (cbtree + cbtree_len + 7) & ~7
    order = list(range(len(keys)))
    if reverse_storage:
        order = order[::-1]
    addr = {keys[o]: data_start + n * cbytes for n, o in enumerate(order)}
    if mut == "overlap_meta":
        addr[keys[0]] = cbtree
    data_end = data_start + len(keys) * cbytes
    snod = data_end
    nsym = 2 if mut == "extra_link" else 1
    file_size = snod + 8 + 40 * nsym
    eof = file_size + (8 if mut == "bad_eof" else 0)

    layout_cls = 1 if mut == "contiguous" else 2
    lay = struct.pack("<BBBQ", 3, layout_cls, rank + 1, cbtree) + struct.pack(f"<{rank + 1}I", *chunk, 8)
    dset_msgs.append(_msg(0x0008, lay, 1))
    dset_msgs.append(_msg(0x0012, struct.pack("<B3xI", 1, 1777353689)))

    out = bytearray(file_size)
    sig = b"\x89HDF\r\n\x1a\x0b" if mut == "bad_sig" else fs3d_h5.SIGNATURE
    sb = sig + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<4Q", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQII", 0, root_ohdr, 1, 0) + struct.pack("<QQ", btree, heap)
    out[0:len(sb)] = sb

    root_msgs = _msg(0x0010, struct.pack("<QQ", cont, cont_block_len))
    out[root_ohdr:root_ohdr + 16] = struct.pack("<BBHII4x", 1, 0, 6, 1, len(root_msgs))
    out[root_ohdr + 16:root_ohdr + 16 + len(root_msgs)] = root_msgs
    tree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF) + struct.pack("<QQQ", 0, snod, 8)
    out[btree:btree + len(tree)] = tree
    out[heap:heap + 32] = b"HEAP" + struct.pack("<B3xQQQ", 0, len(names), UNDEF, heap_seg)
    out[heap_seg:heap_seg + len(names)] = names
    cblock = _msg(0x0011, struct.pack("<QQ", btree, heap)) + attrs
    assert len(cblock) == cont_block_len
    out[cont:cont + len(cblock)] = cblock

    body = b"".join(dset_msgs) + _msg(0x0000, b"\0" * 24)
    assert 16 + len(body) == dset_len, (16 + len(body), dset_len)
    out[dset:dset + 16] = struct.pack("<BBHII4x", 1, 0, len(dset_msgs) + 1, 1, len(body))
    out[dset + 16:dset + 16 + len(body)] = body

    level = 1 if mut == "btree_level" else 0
    ct = b"TREE" + struct.pack("<BBH", 1, level, len(keys)) + struct.pack("<QQ", UNDEF, UNDEF)
    for n, key in enumerate(keys):
        size = cbytes - (8 if mut == "chunk_size" else 0)
        mask = 1 if (mut == "filter_mask" and n == 1) else 0
        ct += struct.pack("<II", size, mask) + struct.pack(f"<{rank + 1}Q", *key, 0) + struct.pack("<Q", addr[key])
    ct += struct.pack("<II", 0, 0) + struct.pack(f"<{rank + 1}Q", dims[0], dims[1], dims[2], 8)
    out[cbtree:cbtree + len(ct)] = ct

    for key in keys:
        if mut == "overlap_meta" and key == keys[0]:
            continue
        _, j0, k0 = key
        cv = []
        for i in range(chunk[0]):
            for jl in range(chunk[1]):
                for kl in range(chunk[2]):
                    cv.append(vals[(i * dims[1] + j0 + jl) * dims[2] + k0 + kl])
        out[addr[key]:addr[key] + cbytes] = struct.pack(f"<{cvals}d", *cv)

    sn = b"SNOD" + struct.pack("<BBH", 1, 0, nsym) + struct.pack("<QQII16x", 8, dset, 0, 0)
    if nsym == 2:
        sn += struct.pack("<QQII16x", 16, dset, 0, 0)
    out[snod:snod + len(sn)] = sn
    return bytes(out), vals, data_start, data_end


def segments(blob: bytes, data_start: int, data_end: int):
    return [(0, blob[:data_start]), (data_end, blob[data_end:])]


def window_expected(vals, dims, lo, hi) -> bytes:
    n = dims[1] * dims[2]
    return struct.pack(f"<{(hi - lo) * n}d", *vals[lo * n:hi * n])


def main() -> int:
    for rev in (False, True):
        dims, chunk = (6, 4, 4), (6, 2, 2)
        blob, vals, ds, de = build_file(dims, chunk, reverse_storage=rev)
        segs = segments(blob, ds, de)
        info = fs3d_h5.read_header(segs, len(blob))
        assert info["dims"] == dims and info["chunk_shape"] == chunk, info
        assert info["root_attrs"]["info"].split()[:2] == ["temperature", "[K]"], info
        assert info["root_attrs"]["t"] == 2.5e-3 and info["root_attrs"]["nr_cycle"] == 3356
        assert (info["data_start"], info["data_end"]) == (ds, de)
        lo, hi = 2, 5
        rng = fs3d_h5.window_ranges(info, lo, hi)
        pieces = [blob[s:s + n] for _k, s, n in rng]
        got = fs3d_h5.assemble(info, lo, hi, pieces)
        assert got == window_expected(vals, dims, lo, hi), "build assemble mismatch"
        # independent reader
        vinfo = fs3d_verify.locate(segs, len(blob))
        assert vinfo["dims"] == dims and vinfo["chunk_shape"] == chunk
        vrng = fs3d_verify.window_pieces(vinfo, lo, hi)
        assert [(s, n) for _k, s, n in vrng] == [(s, n) for _k, s, n in rng], "readers disagree on ranges"
        vgot = fs3d_verify.reassemble(vinfo, lo, hi, {s: blob[s:s + n] for _k, s, n in vrng})
        assert vgot == got, "verify reassemble mismatch"
        try:
            fs3d_h5.check_expected(info)
            raise AssertionError("small file passed check_expected")
        except fs3d_h5.H5Error:
            pass
        # head-only (no tail) must fail: the SNOD lives after the data
        try:
            fs3d_h5.read_header(segs[:1], len(blob))
            raise AssertionError("head-only segments accepted")
        except fs3d_h5.H5Error:
            pass

    muts = ["big_endian", "f32", "contiguous", "filter", "filter_mask", "chunk_size", "missing_chunk",
            "overlap_meta", "btree_level", "extra_link", "bad_eof", "bad_sig"]
    for mut in muts:
        blob, _vals, ds, de = build_file(mut=mut)
        segs = segments(blob, ds, de)
        for name, fn in (("fs3d_h5", fs3d_h5.read_header), ("fs3d_verify", fs3d_verify.locate)):
            try:
                fn(segs, len(blob))
            except (fs3d_h5.H5Error, fs3d_verify.VerifyError) as exc:
                print(f"selftest reject {mut} ({name}): {exc}")
                continue
            raise AssertionError(f"mutation {mut} accepted by {name}")
    blob, _vals, ds, de = build_file(mut="bad_info")
    info = fs3d_h5.read_header(segments(blob, ds, de), len(blob))
    try:
        fs3d_h5.check_expected(info)
        raise AssertionError("bad info accepted")
    except fs3d_h5.H5Error as exc:
        print(f"selftest reject bad_info: {exc}")
    print("fs3d selftest ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
