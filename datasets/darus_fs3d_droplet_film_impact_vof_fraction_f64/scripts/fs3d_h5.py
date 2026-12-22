#!/usr/bin/env python3
"""Fail-closed pure-stdlib reader for the FS3D funsNNNN.hdf files of DaRUS-3102.

Supports exactly the HDF5 subset these files use and rejects anything else:

* superblock version 0, 8-byte offsets and lengths, base address 0;
* root group as a v1 symbol-table group (one leaf v1 B-tree node, one local
  heap, one SNOD) whose object header may continue into one or more
  continuation blocks;
* root-group attributes ``info`` (fixed string), ``nr_cycle`` (int32),
  ``t`` (float64) and ``gridsize`` (int32[3]), version-1 attribute messages;
* exactly one link, ``funs``, pointing to a version-1 dataset object header
  with a simple dataspace of rank 3, an IEEE binary64 little-endian datatype,
  no filter pipeline and a contiguous (version 3) layout.

``read_funs(path)`` returns a dict describing the dataset; ``payload(path)``
returns the raw little-endian float64 bytes of /funs after the structural
checks.  No third-party packages.
"""
from __future__ import annotations

import os
import struct

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

# Expected structure of every FS3D funs file (asserted by read_funs callers).
EXPECTED_DIMS = (1, 1024, 1024)
EXPECTED_DATA_ADDRESS = 2048
EXPECTED_DATA_SIZE = 1024 * 1024 * 8
EXPECTED_FILE_SIZE = EXPECTED_DATA_ADDRESS + EXPECTED_DATA_SIZE

# Datatype message body of IEEE binary64 little-endian as HDF5 writes it:
# class 1 (float) version 1, bitfield (LE, implied-msb mantissa norm, sign at
# bit 63), size 8, bit offset 0, precision 64, exponent at 52 (11 bits),
# mantissa at 0 (52 bits), exponent bias 1023.
F64LE_DATATYPE = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<IHHBBBBI", 8, 0, 64, 52, 11, 0, 52, 1023)

ALLOWED_DATASET_MESSAGES = {0x0000, 0x0001, 0x0003, 0x0005, 0x0008, 0x000C, 0x0010, 0x0012}
ALLOWED_GROUP_MESSAGES = {0x0000, 0x000C, 0x0010, 0x0011, 0x0012}


class H5Error(ValueError):
    pass


def _need(cond: bool, msg: str) -> None:
    if not cond:
        raise H5Error(msg)


class _File:
    def __init__(self, data: bytes):
        self.d = data

    def take(self, off: int, n: int) -> bytes:
        _need(0 <= off and off + n <= len(self.d), f"read {n} bytes at {off} outside file of {len(self.d)} bytes")
        return self.d[off:off + n]

    def u(self, fmt: str, off: int):
        return struct.unpack_from("<" + fmt, self.take(off, struct.calcsize("<" + fmt)))


def _superblock(f: _File) -> dict:
    _need(f.take(0, 8) == SIGNATURE, "missing HDF5 signature at offset 0")
    sb_ver, fs_ver, root_ver, _r1, shared_ver, so, sl, _r2 = f.u("8B", 8)
    _need((sb_ver, fs_ver, root_ver, shared_ver) == (0, 0, 0, 0), f"unsupported superblock versions {(sb_ver, fs_ver, root_ver, shared_ver)}")
    _need((so, sl) == (8, 8), f"unsupported offset/length sizes {(so, sl)}")
    leaf_k, internal_k, flags = f.u("HHI", 16)
    base, freespace, eof, driver = f.u("4Q", 24)
    _need(base == 0, f"base address {base} != 0")
    _need(driver == UNDEF, "driver information block not supported")
    link_off, ohdr, cache_type, _res, btree, heap = f.u("QQIIQQ", 56)
    _need(cache_type == 1, f"root symbol table entry cache type {cache_type} != 1")
    return {"leaf_k": leaf_k, "internal_k": internal_k, "flags": flags, "freespace": freespace,
            "eof": eof, "root_ohdr": ohdr, "root_btree": btree, "root_heap": heap}


def _messages(f: _File, addr: int, allowed: set[int]) -> list[tuple[int, int, bytes]]:
    """Return (type, flags, body) for every message of a v1 object header."""
    version, _res, nmsg, _refc, hsize = f.u("BBHII", addr)
    _need(version == 1, f"object header at {addr}: version {version} != 1")
    blocks = [(addr + 16, hsize)]
    out: list[tuple[int, int, bytes]] = []
    seen_blocks = 0
    while blocks:
        start, size = blocks.pop(0)
        seen_blocks += 1
        _need(seen_blocks <= 16, "too many object header continuation blocks")
        pos, end = start, start + size
        while pos < end:
            _need(end - pos >= 8, f"truncated message header at {pos}")
            mtype, msize, mflags = f.u("HHB", pos)
            _need(msize % 8 == 0, f"message at {pos} has unaligned size {msize}")
            body = f.take(pos + 8, msize)
            _need(pos + 8 + msize <= end, f"message at {pos} overruns its block")
            _need(mtype in allowed, f"unsupported object header message type 0x{mtype:04x} at {pos}")
            if mtype == 0x0010:
                c_off, c_len = struct.unpack_from("<QQ", body)
                blocks.append((c_off, c_len))
            out.append((mtype, mflags, body))
            pos += 8 + msize
    _need(len(out) == nmsg, f"object header at {addr}: found {len(out)} messages, header declares {nmsg}")
    return out


def _dataspace(body: bytes) -> tuple[tuple[int, ...], tuple[int, ...] | None]:
    version, rank, flags = body[0], body[1], body[2]
    _need(version == 1, f"dataspace version {version} != 1")
    _need(not (flags & 0x02), "dataspace permutation indices not supported")
    dims = struct.unpack_from(f"<{rank}Q", body, 8)
    maxdims = struct.unpack_from(f"<{rank}Q", body, 8 + 8 * rank) if flags & 0x01 else None
    return dims, maxdims


def _attribute(body: bytes):
    version = body[0]
    _need(version == 1, f"attribute message version {version} != 1")
    name_size, dt_size, ds_size = struct.unpack_from("<HHH", body, 2)
    pad = lambda n: (n + 7) & ~7  # noqa: E731
    pos = 8
    name = body[pos:pos + name_size].split(b"\0", 1)[0].decode("ascii")
    pos += pad(name_size)
    dt = body[pos:pos + dt_size]
    pos += pad(dt_size)
    dims, _ = _dataspace(body[pos:pos + ds_size])
    pos += pad(ds_size)
    count = 1
    for d in dims:
        count *= d
    cls, size = dt[0] & 0x0F, struct.unpack_from("<I", dt, 4)[0]
    raw = body[pos:pos + count * size]
    _need(len(raw) == count * size, f"attribute {name}: truncated data")
    if cls == 0:  # fixed-point
        _need(size == 4 and (dt[1] & 0x01) == 0, f"attribute {name}: only little-endian 32-bit integers supported")
        signed = bool(dt[1] & 0x08)
        value = list(struct.unpack(f"<{count}{'i' if signed else 'I'}", raw))
    elif cls == 1:  # float
        _need(dt[:dt_size] == F64LE_DATATYPE[:dt_size] and size == 8, f"attribute {name}: only float64 LE supported")
        value = list(struct.unpack(f"<{count}d", raw))
    elif cls == 3:  # string
        value = raw.decode("ascii").rstrip("\0 ")
    else:
        raise H5Error(f"attribute {name}: unsupported datatype class {cls}")
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return name, value


def _group_links(f: _File, btree: int, heap: int) -> dict[str, int]:
    _need(f.take(heap, 4) == b"HEAP", f"no local heap at {heap}")
    hver = f.take(heap + 4, 1)[0]
    _need(hver == 0, f"local heap version {hver} != 0")
    seg_size, _free, seg_addr = f.u("QQQ", heap + 8)
    seg = f.take(seg_addr, seg_size)
    _need(f.take(btree, 4) == b"TREE", f"no v1 B-tree node at {btree}")
    ntype, level, used = f.u("BBH", btree + 4)
    _need(ntype == 0, f"B-tree node type {ntype} != 0 (group)")
    _need(level == 0, f"B-tree level {level}: only single leaf-node groups supported")
    left, right = f.u("QQ", btree + 8)
    _need(left == UNDEF and right == UNDEF, "B-tree node siblings not supported")
    links: dict[str, int] = {}
    pos = btree + 24
    for _ in range(used):
        _key, child = f.u("QQ", pos)
        pos += 16
        _need(f.take(child, 4) == b"SNOD", f"no symbol table node at {child}")
        sver, _r, nsym = f.u("BBH", child + 4)
        _need(sver == 1, f"SNOD version {sver} != 1")
        for k in range(nsym):
            name_off, ohdr, cache, _res = f.u("QQII", child + 8 + 40 * k)
            _need(name_off < seg_size, "link name offset outside heap")
            name = seg[name_off:].split(b"\0", 1)[0].decode("ascii")
            _need(name not in links, f"duplicate link {name}")
            links[name] = ohdr
    return links


def read_funs(path: str | os.PathLike, data: bytes | None = None) -> dict:
    """Walk the file structure and return a description of /funs (fail closed)."""
    if data is None:
        with open(path, "rb") as fh:
            data = fh.read(EXPECTED_DATA_ADDRESS)
        file_size = os.path.getsize(path)
    else:
        file_size = len(data)
    f = _File(data)
    sb = _superblock(f)
    _need(sb["eof"] == file_size, f"superblock EOF {sb['eof']} != file size {file_size}")

    root_attrs: dict[str, object] = {}
    symtab = None
    for mtype, _flags, body in _messages(f, sb["root_ohdr"], ALLOWED_GROUP_MESSAGES):
        if mtype == 0x0011:
            symtab = struct.unpack_from("<QQ", body)
        elif mtype == 0x000C:
            name, value = _attribute(body)
            _need(name not in root_attrs, f"duplicate root attribute {name}")
            root_attrs[name] = value
    _need(symtab is not None, "root group has no symbol table message")
    _need(tuple(symtab) == (sb["root_btree"], sb["root_heap"]), "root symbol table message disagrees with superblock cache")
    links = _group_links(f, *symtab)
    _need(list(links) == ["funs"], f"root group links {sorted(links)} != ['funs']")

    dims = maxdims = dtype = layout = None
    has_filter = False
    dset_attrs: dict[str, object] = {}
    for mtype, _flags, body in _messages(f, links["funs"], ALLOWED_DATASET_MESSAGES):
        if mtype == 0x0001:
            dims, maxdims = _dataspace(body)
        elif mtype == 0x0003:
            dtype = body[:len(F64LE_DATATYPE)]
        elif mtype == 0x0008:
            version, cls = body[0], body[1]
            _need(version == 3, f"layout message version {version} != 3")
            _need(cls == 1, f"layout class {cls} != 1 (contiguous)")
            layout = struct.unpack_from("<QQ", body, 2)
        elif mtype == 0x000B:
            has_filter = True
        elif mtype == 0x000C:
            name, value = _attribute(body)
            dset_attrs[name] = value
    _need(not has_filter, "filter pipeline present")
    _need(dims is not None and dtype is not None and layout is not None, "dataset lacks dataspace, datatype or layout")
    _need(dtype == F64LE_DATATYPE, f"datatype {dtype.hex()} is not IEEE binary64 little-endian")
    count = 1
    for dim in dims:
        count *= dim
    addr, size = layout
    _need(size == count * 8, f"contiguous size {size} != {count} x 8")
    _need(addr != UNDEF and addr + size <= file_size, "contiguous storage outside file")
    return {"dims": tuple(dims), "maxdims": tuple(maxdims) if maxdims else None, "data_address": addr,
            "data_size": size, "file_size": file_size, "root_attrs": root_attrs, "dataset_attrs": dset_attrs}


def check_expected(info: dict) -> None:
    """Assert the exact FS3D funs layout pinned in the recipe."""
    _need(info["dims"] == EXPECTED_DIMS, f"dims {info['dims']} != {EXPECTED_DIMS}")
    _need(info["data_address"] == EXPECTED_DATA_ADDRESS, f"data address {info['data_address']} != {EXPECTED_DATA_ADDRESS}")
    _need(info["data_size"] == EXPECTED_DATA_SIZE, f"data size {info['data_size']} != {EXPECTED_DATA_SIZE}")
    _need(info["file_size"] == EXPECTED_FILE_SIZE, f"file size {info['file_size']} != {EXPECTED_FILE_SIZE}")
    attrs = info["root_attrs"]
    _need(attrs.get("info") == "vof-function", f"root attribute info={attrs.get('info')!r} != 'vof-function'")
    _need(attrs.get("gridsize") == [1024, 1024, 1], f"root attribute gridsize={attrs.get('gridsize')!r}")
    _need(isinstance(attrs.get("t"), float), "root attribute t missing")
    _need(isinstance(attrs.get("nr_cycle"), int), "root attribute nr_cycle missing")


def payload(path: str | os.PathLike) -> tuple[dict, bytes]:
    info = read_funs(path)
    check_expected(info)
    with open(path, "rb") as fh:
        fh.seek(info["data_address"])
        raw = fh.read(info["data_size"])
    _need(len(raw) == info["data_size"], "short read of /funs payload")
    return info, raw


def times_agree(t_attr: float, t_xdmf: float) -> bool:
    """fs3d.xmf prints the time with 7 significant digits."""
    return abs(t_attr - t_xdmf) <= max(1e-6 * abs(t_xdmf), 1e-15)


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) == 4 and sys.argv[1] == "check":
        # check FILE XDMF_TIME: structural validation used by download.sh
        try:
            info = read_funs(sys.argv[2])
            check_expected(info)
            _need(times_agree(info["root_attrs"]["t"], float(sys.argv[3])),
                  f"root attribute t={info['root_attrs']['t']!r} disagrees with fs3d.xmf time {sys.argv[3]}")
        except H5Error as exc:
            raise SystemExit(f"FATAL: {sys.argv[2]}: {exc}")
        print(f"hdf5_ok t={info['root_attrs']['t']!r} nr_cycle={info['root_attrs']['nr_cycle']}")
    else:
        for p in sys.argv[1:]:
            print(p, json.dumps(read_funs(p)))
