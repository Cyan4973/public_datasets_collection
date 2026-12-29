#!/usr/bin/env python3
"""Fail-closed pure-stdlib HDF5 reader for the FS3D presNNNN.hdf files of DaRUS-5363.

Each file (33,559,536 bytes) holds one cell-centred pressure field of the FS3D
conjugate-heat-transfer DNS of an FC-72 droplet on a heated CaF2 substrate.
download.sh fetches the selected files whole (MD5-pinned); this module walks
their metadata and reassembles the chunked /funs dataset into C order.

Supported subset (anything else is rejected):

* superblock version 0, 8-byte offsets and lengths, base address 0, no driver
  block;
* root group as a v1 symbol-table group (one leaf v1 B-tree node, one local
  heap, one SNOD) whose object header continues into one continuation block;
* root-group attributes ``info`` (fixed string), ``nr_cycle`` (int32), ``t``
  (float64) and ``gridsize`` (int32[3]), version-1 attribute messages;
* exactly one link, ``funs``, to a version-1 dataset object header with a
  simple rank-3 dataspace, an IEEE binary64 little-endian datatype, no filter
  pipeline and a chunked (version 3, class 2) layout indexed by a single leaf
  v1 chunk B-tree whose chunks are unfiltered (mask 0, full stored size) and
  tile the dataspace exactly once;
* no metadata structure read by the walk may overlap chunk storage.

``read_header(segments, file_size)`` takes a list of ``(file_offset, bytes)``
segments (here: the whole file as one segment) and returns a description of
/funs.  ``c_order_field`` reassembles the chunks; ``check_split`` asserts the
solid/fluid structure of the field.  No third-party packages.
"""
from __future__ import annotations

import array
import math
import struct
import sys

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

# Pinned structure of every FS3D pressure file of DaRUS-5363 (probed 2026-12-29).
EXPECTED_DIMS = (256, 128, 128)          # (z wall-normal, y, x); gridsize attribute = [128, 128, 256] (x, y, z)
EXPECTED_FILE_SIZE = 33559536
EXPECTED_DATA_SIZE = 256 * 128 * 128 * 8
EXPECTED_CHUNK_SHAPE = (64, 64, 128)
EXPECTED_DATA_START = 4776
PLANE_VALUES = 128 * 128
SOLID_LAYERS = 80                        # z cells 0..79 = CaF2 substrate (z < 0.075 cm): pressure stored as +0.0
P_ABS_MAX = 5.0e4                        # sanity envelope |p| in g/(cm s^2) (observed |p| < 700)
FLUID_ZERO_SHARE_MAX = 0.01              # exact zeros allowed in the fluid block (observed: none)

# Datatype message body of IEEE binary64 little-endian as HDF5 writes it.
F64LE_DATATYPE = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<IHHBBBBI", 8, 0, 64, 52, 11, 0, 52, 1023)

ALLOWED_DATASET_MESSAGES = {0x0000, 0x0001, 0x0003, 0x0005, 0x0008, 0x000C, 0x0010, 0x0012}
ALLOWED_GROUP_MESSAGES = {0x0000, 0x000C, 0x0010, 0x0011, 0x0012}


class H5Error(ValueError):
    pass


def _need(cond: bool, msg: str) -> None:
    if not cond:
        raise H5Error(msg)


class _Sparse:
    """Byte ranges of one file; records every metadata range that is read."""

    def __init__(self, segments: list[tuple[int, bytes]], file_size: int):
        self.segs = sorted(segments)
        self.size = file_size
        self.reads: list[tuple[int, int]] = []

    def take(self, off: int, n: int) -> bytes:
        _need(0 <= off and off + n <= self.size, f"read {n} bytes at {off} outside file of {self.size} bytes")
        for start, blob in self.segs:
            if start <= off and off + n <= start + len(blob):
                self.reads.append((off, off + n))
                return blob[off - start:off - start + n]
        raise H5Error(f"read {n} bytes at {off} is not covered by the fetched header/tail ranges")

    def u(self, fmt: str, off: int):
        return struct.unpack_from("<" + fmt, self.take(off, struct.calcsize("<" + fmt)))


def _superblock(f: _Sparse) -> dict:
    _need(f.take(0, 8) == SIGNATURE, "missing HDF5 signature at offset 0")
    sb_ver, fs_ver, root_ver, _r1, shared_ver, so, sl, _r2 = f.u("8B", 8)
    _need((sb_ver, fs_ver, root_ver, shared_ver) == (0, 0, 0, 0), f"unsupported superblock versions {(sb_ver, fs_ver, root_ver, shared_ver)}")
    _need((so, sl) == (8, 8), f"unsupported offset/length sizes {(so, sl)}")
    leaf_k, internal_k, flags = f.u("HHI", 16)
    base, freespace, eof, driver = f.u("4Q", 24)
    _need(base == 0, f"base address {base} != 0")
    _need(driver == UNDEF, "driver information block not supported")
    _link_off, ohdr, cache_type, _res, btree, heap = f.u("QQIIQQ", 56)
    _need(cache_type == 1, f"root symbol table entry cache type {cache_type} != 1")
    return {"eof": eof, "root_ohdr": ohdr, "root_btree": btree, "root_heap": heap}


def _messages(f: _Sparse, addr: int, allowed: set[int]) -> list[tuple[int, int, bytes]]:
    version, _res, nmsg, _refc, hsize = f.u("BBHII", addr)
    _need(version == 1, f"object header at {addr}: version {version} != 1")
    f.take(addr, 16)
    blocks = [(addr + 16, hsize)]
    out: list[tuple[int, int, bytes]] = []
    seen = 0
    while blocks:
        start, size = blocks.pop(0)
        seen += 1
        _need(seen <= 16, "too many object header continuation blocks")
        pos, end = start, start + size
        while pos < end:
            _need(end - pos >= 8, f"truncated message header at {pos}")
            mtype, msize, mflags = f.u("HHB", pos)
            _need(msize % 8 == 0, f"message at {pos} has unaligned size {msize}")
            _need(pos + 8 + msize <= end, f"message at {pos} overruns its block")
            body = f.take(pos + 8, msize)
            _need(mtype in allowed, f"unsupported object header message type 0x{mtype:04x} at {pos}")
            if mtype == 0x0010:
                blocks.append(struct.unpack_from("<QQ", body))
            out.append((mtype, mflags, body))
            pos += 8 + msize
    _need(len(out) == nmsg, f"object header at {addr}: found {len(out)} messages, header declares {nmsg}")
    return out


def _dataspace(body: bytes):
    version, rank, flags = body[0], body[1], body[2]
    _need(version == 1, f"dataspace version {version} != 1")
    _need(not (flags & 0x02), "dataspace permutation indices not supported")
    dims = struct.unpack_from(f"<{rank}Q", body, 8)
    maxdims = struct.unpack_from(f"<{rank}Q", body, 8 + 8 * rank) if flags & 0x01 else None
    return dims, maxdims


def _attribute(body: bytes):
    _need(body[0] == 1, f"attribute message version {body[0]} != 1")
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
    if cls == 0:
        _need(size == 4 and (dt[1] & 0x01) == 0, f"attribute {name}: only little-endian 32-bit integers supported")
        value = list(struct.unpack(f"<{count}{'i' if dt[1] & 0x08 else 'I'}", raw))
    elif cls == 1:
        _need(dt[:dt_size] == F64LE_DATATYPE[:dt_size] and size == 8, f"attribute {name}: only float64 LE supported")
        value = list(struct.unpack(f"<{count}d", raw))
    elif cls == 3:
        value = raw.decode("ascii").rstrip("\0 ")
    else:
        raise H5Error(f"attribute {name}: unsupported datatype class {cls}")
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return name, value


def _group_links(f: _Sparse, btree: int, heap: int) -> dict[str, int]:
    _need(f.take(heap, 4) == b"HEAP", f"no local heap at {heap}")
    _need(f.take(heap + 4, 1)[0] == 0, "local heap version != 0")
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
            name_off, ohdr, _cache, _res = f.u("QQII", child + 8 + 40 * k)
            _need(name_off < seg_size, "link name offset outside heap")
            name = seg[name_off:].split(b"\0", 1)[0].decode("ascii")
            _need(name not in links, f"duplicate link {name}")
            links[name] = ohdr
    return links


def read_header(segments: list[tuple[int, bytes]], file_size: int) -> dict:
    """Walk the metadata found in ``segments`` and describe /funs (fail closed)."""
    f = _Sparse(segments, file_size)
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
    for mtype, _flags, body in _messages(f, links["funs"], ALLOWED_DATASET_MESSAGES | {0x000B}):
        if mtype == 0x0001:
            dims, maxdims = _dataspace(body)
        elif mtype == 0x0003:
            dtype = body[:len(F64LE_DATATYPE)]
        elif mtype == 0x0008:
            _need(body[0] == 3, f"layout message version {body[0]} != 3")
            _need(body[1] == 2, f"layout class {body[1]} != 2 (chunked)")
            ndim = body[2]
            btree_addr = struct.unpack_from("<Q", body, 3)[0]
            cdims = struct.unpack_from(f"<{ndim}I", body, 11)
            layout = (btree_addr, cdims)
        elif mtype == 0x000B:
            has_filter = True
    _need(not has_filter, "filter pipeline present")
    _need(dims is not None and dtype is not None and layout is not None, "dataset lacks dataspace, datatype or layout")
    _need(dtype == F64LE_DATATYPE, f"datatype {dtype.hex()} is not IEEE binary64 little-endian")
    btree_addr, cdims = layout
    rank = len(dims)
    _need(len(cdims) == rank + 1 and cdims[-1] == 8, f"chunk dims {cdims} do not end with element size 8")
    chunk_shape = tuple(cdims[:rank])
    for d, c in zip(dims, chunk_shape):
        _need(c > 0 and d % c == 0, f"chunk shape {chunk_shape} does not tile dims {dims}")
    chunk_values = 1
    for c in chunk_shape:
        chunk_values *= c
    chunk_bytes = chunk_values * 8
    chunks = _chunk_btree(f, btree_addr, rank, chunk_bytes)
    expected = set()

    def _grid(level: int, prefix: tuple) -> None:
        if level == rank:
            expected.add(prefix)
            return
        for o in range(0, dims[level], chunk_shape[level]):
            _grid(level + 1, prefix + (o,))
    _grid(0, ())
    _need(set(chunks) == expected and len(chunks) == len(expected), "chunk offsets do not tile the dataset exactly once")
    spans = sorted((addr, addr + chunk_bytes) for addr in chunks.values())
    for (a0, a1), (b0, _b1) in zip(spans, spans[1:]):
        _need(a1 <= b0, "chunks overlap in the file")
    _need(spans[0][0] > 0 and spans[-1][1] <= file_size, "chunk storage outside file")
    for lo, hi in f.reads:
        for a0, a1 in spans:
            _need(hi <= a0 or lo >= a1, f"metadata range [{lo},{hi}) overlaps chunk [{a0},{a1})")
    return {"dims": tuple(dims), "maxdims": tuple(maxdims) if maxdims else None,
            "chunk_shape": chunk_shape, "chunk_bytes": chunk_bytes,
            "chunks": {",".join(map(str, k)): v for k, v in sorted(chunks.items())},
            "data_start": spans[0][0], "data_end": spans[-1][1],
            "file_size": file_size, "root_attrs": root_attrs,
            "metadata_ranges": sorted(set(f.reads))}


def _chunk_btree(f: _Sparse, addr: int, rank: int, chunk_bytes: int) -> dict[tuple, int]:
    """Single leaf v1 B-tree node of raw-data chunks (node type 1), unfiltered chunks only."""
    _need(f.take(addr, 4) == b"TREE", f"no v1 B-tree node at {addr}")
    ntype, level, used = f.u("BBH", addr + 4)
    _need(ntype == 1, f"chunk B-tree node type {ntype} != 1")
    _need(level == 0, f"chunk B-tree level {level}: only a single leaf node is supported")
    left, right = f.u("QQ", addr + 8)
    _need(left == UNDEF and right == UNDEF, "chunk B-tree siblings not supported")
    key_size = 8 + 8 * (rank + 1)
    pos = addr + 24
    out: dict[tuple, int] = {}
    for _ in range(used):
        size, mask = f.u("II", pos)
        offs = f.u(f"{rank + 1}Q", pos + 8)
        child = f.u("Q", pos + key_size)[0]
        _need(size == chunk_bytes, f"chunk at {child} stored size {size} != {chunk_bytes} (filtered or partial)")
        _need(mask == 0, f"chunk at {child} has filter mask {mask}")
        _need(offs[-1] == 0, "chunk key element offset != 0")
        _need(offs[:rank] not in out, f"duplicate chunk offset {offs[:rank]}")
        out[offs[:rank]] = child
        pos += key_size + 8
    f.take(pos, key_size)  # final key must be present
    return out



def check_expected(info: dict) -> None:
    """Assert the exact FS3D pressure layout pinned in the recipe."""
    attrs = info["root_attrs"]
    words = str(attrs.get("info", "")).split()
    _need(words[:3] == ["pressure", "[g/cm", "s^2]"], f"root attribute info={attrs.get('info')!r} is not 'pressure [g/cm s^2] ...'")
    _need(info["dims"] == EXPECTED_DIMS, f"dims {info['dims']} != {EXPECTED_DIMS}")
    _need(info["chunk_shape"] == EXPECTED_CHUNK_SHAPE, f"chunk shape {info['chunk_shape']} != {EXPECTED_CHUNK_SHAPE}")
    _need(info["file_size"] == EXPECTED_FILE_SIZE, f"file size {info['file_size']} != {EXPECTED_FILE_SIZE}")
    _need(info["data_start"] == EXPECTED_DATA_START, f"chunk data starts at {info['data_start']} != {EXPECTED_DATA_START}")
    _need(info["data_end"] - info["data_start"] == EXPECTED_DATA_SIZE, "chunks are not stored back to back")
    _need(attrs.get("gridsize") == [128, 128, 256], f"root attribute gridsize={attrs.get('gridsize')!r}")
    _need(isinstance(attrs.get("t"), float), "root attribute t missing")
    _need(isinstance(attrs.get("nr_cycle"), int), "root attribute nr_cycle missing")


def c_order_field(info: dict, blob: bytes) -> bytes:
    """Reassemble every chunk of /funs into one C-order (d0, d1, d2) little-endian float64 array.

    Chunk (i0, j0, k0) of shape (c0, c1, c2) is itself C-ordered; its row
    (il, jl) of c2 values goes to output position ((i0+il)*d1 + j0+jl)*d2 + k0.
    """
    d0, d1, d2 = info["dims"]
    c0, c1, c2 = info["chunk_shape"]
    out = bytearray(d0 * d1 * d2 * 8)
    run = c2 * 8
    for key, addr in info["chunks"].items():
        i0, j0, k0 = map(int, key.split(","))
        _need(addr + info["chunk_bytes"] <= len(blob), f"chunk {key} beyond the supplied bytes")
        for il in range(c0):
            for jl in range(c1):
                src = addr + (il * c1 + jl) * run
                dst = (((i0 + il) * d1 + j0 + jl) * d2 + k0) * 8
                out[dst:dst + run] = blob[src:src + run]
    return bytes(out)


def check_split(field: bytes, dims=EXPECTED_DIMS, solid: int = SOLID_LAYERS) -> dict:
    """Solid layers [0, solid) must be bitwise +0.0; every fluid value finite, |p| <= P_ABS_MAX,
    at most FLUID_ZERO_SHARE_MAX exact zeros, the first fluid plane free of zeros, no constant plane."""
    plane = dims[1] * dims[2] * 8
    _need(len(field) == dims[0] * plane, "field size mismatch")
    _need(field[:solid * plane] == bytes(solid * plane), f"solid layers 0..{solid - 1} are not all +0.0")
    v = array.array("d")
    v.frombytes(field[solid * plane:])
    if sys.byteorder != "little":
        v.byteswap()
    n = len(v)
    _need(all(math.isfinite(x) and abs(x) <= P_ABS_MAX for x in v), f"non-finite or |p| > {P_ABS_MAX} in the fluid block")
    zeros = v.count(0.0)
    _need(zeros <= FLUID_ZERO_SHARE_MAX * n, f"fluid block has {zeros} exact zeros (> {FLUID_ZERO_SHARE_MAX:.0%})")
    pv = dims[1] * dims[2]
    _need(v[:pv].count(0.0) == 0, f"first fluid plane (z cell {solid}) contains exact zeros: solid boundary misplaced")
    for p in range(dims[0] - solid):
        seg = v[p * pv:(p + 1) * pv]
        _need(min(seg) != max(seg), f"fluid plane z={solid + p} is constant")
    return {"min": min(v), "max": max(v), "fluid_zero_count": zeros}


def read_file(path: str) -> tuple[dict, bytes]:
    blob = open(path, "rb").read()
    _need(len(blob) == EXPECTED_FILE_SIZE, f"{path}: {len(blob)} bytes != {EXPECTED_FILE_SIZE}")
    info = read_header([(0, blob)], len(blob))
    check_expected(info)
    return info, blob


def times_agree(t_attr: float, t_xdmf: float) -> bool:
    """fs3d.xmf prints the time with 16 significant digits."""
    return abs(t_attr - t_xdmf) <= max(1e-12 * abs(t_xdmf), 1e-18)


if __name__ == "__main__":
    # check FILE XDMF_TIME  (download.sh): structure, time, solid/fluid split
    if len(sys.argv) == 4 and sys.argv[1] == "check":
        try:
            info, blob = read_file(sys.argv[2])
            t = info["root_attrs"]["t"]
            _need(times_agree(t, float(sys.argv[3])), f"root attribute t={t!r} disagrees with fs3d.xmf time {sys.argv[3]}")
            st = check_split(c_order_field(info, blob))
        except (H5Error, OSError, ValueError) as exc:
            raise SystemExit(f"FATAL: {sys.argv[2]}: {exc}")
        print(f"t={t:.6e} nr_cycle={info['root_attrs']['nr_cycle']} fluid_min={st['min']:.6g} fluid_max={st['max']:.6g} "
              f"fluid_zeros={st['fluid_zero_count']}")
    else:
        raise SystemExit("usage: fs3d_h5.py check FILE XDMF_TIME")
