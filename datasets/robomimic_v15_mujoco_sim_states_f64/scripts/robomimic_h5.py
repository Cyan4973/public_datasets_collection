#!/usr/bin/env python3
"""Pure-standard-library HDF5 walker for the robomimic v1.5 ``demo_v15.hdf5`` files.

Scope is deliberately narrow: the "earliest" HDF5 layout that h5py writes by
default, which the robomimic files use:

* superblock version 0 (8-byte offsets and lengths, base address 0)
* version-1 object headers, with continuation messages (0x0010)
* old-style symbol-table groups (symbol-table message 0x0011, version-1 B-tree
  node type 0, local heap ``HEAP``, symbol nodes ``SNOD``), walked recursively
* dataspace message version 1 or 2 (scalar or simple)
* datatypes: IEEE binary32/binary64 little-endian, little-endian fixed point,
  fixed-length strings, and variable-length strings (resolved through global
  heap collections ``GCOL``)
* attribute messages version 1, 2 or 3 (no shared datatypes or dataspaces)
* data layout message version 3: contiguous (class 1), compact (class 0) and
  chunked (class 2) are *recognized* so that callers can reject anything that
  is not contiguous; filter pipeline messages are parsed for the same reason.

Anything outside this scope raises ``H5Error`` instead of guessing.  The
reader is built on a ``read(address, length) -> bytes`` callable so that the
same code can walk a local file (mmap) or, during probes, an HTTP range
reader.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Callable

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

MSG_NIL = 0x0000
MSG_DATASPACE = 0x0001
MSG_LINK_INFO = 0x0002
MSG_DATATYPE = 0x0003
MSG_FILL_OLD = 0x0004
MSG_FILL = 0x0005
MSG_LINK = 0x0006
MSG_LAYOUT = 0x0008
MSG_GROUP_INFO = 0x000A
MSG_FILTER = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_MTIME_OLD = 0x000E
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011
MSG_MTIME = 0x0012
MSG_ATTR_INFO = 0x0015

KNOWN_DATASET_MESSAGES = {
    MSG_NIL, MSG_DATASPACE, MSG_DATATYPE, MSG_FILL_OLD, MSG_FILL, MSG_LAYOUT,
    MSG_FILTER, MSG_ATTRIBUTE, MSG_MTIME_OLD, MSG_CONTINUATION, MSG_MTIME,
}
KNOWN_GROUP_MESSAGES = {
    MSG_NIL, MSG_ATTRIBUTE, MSG_MTIME_OLD, MSG_CONTINUATION, MSG_SYMBOL_TABLE, MSG_MTIME,
}

# (precision, exponent location, exponent size, mantissa location, mantissa
#  size, exponent bias, sign location)
IEEE_LAYOUTS = {
    4: (32, 23, 8, 0, 23, 127, 31),
    8: (64, 52, 11, 0, 52, 1023, 63),
}


class H5Error(ValueError):
    """Raised when a file deviates from the supported HDF5 subset."""


@dataclass
class Message:
    mtype: int
    flags: int
    data: bytes


@dataclass
class Datatype:
    dclass: int        # 0 fixed point, 1 float, 3 string, 9 vlen
    size: int
    kind: str          # 'f8', 'f4', 'i8', 'u1', ..., 'str', 'vlen_str'
    raw: bytes


@dataclass
class Dataset:
    path: str
    shape: tuple[int, ...]
    dtype: Datatype
    layout_class: int          # 0 compact, 1 contiguous, 2 chunked
    data_address: int | None
    data_size: int | None
    has_filter_message: bool
    filters: list[tuple[int, int, tuple[int, ...]]] = field(default_factory=list)
    message_types: list[int] = field(default_factory=list)


def _pad8(n: int) -> int:
    return (n + 7) & ~7


def parse_datatype(body: bytes) -> Datatype:
    class_version = body[0]
    dclass = class_version & 0x0F
    version = class_version >> 4
    if version not in (1, 2, 3):
        raise H5Error(f"unsupported datatype version {version}")
    b0, b1, b2 = body[1], body[2], body[3]
    (size,) = struct.unpack_from("<I", body, 4)
    if dclass == 0:
        if b0 & 0x01:
            raise H5Error("fixed-point datatype is big-endian")
        if b0 & 0x06 or b1 or b2:
            raise H5Error("fixed-point datatype has padding or unexpected bit fields")
        bit_offset, precision = struct.unpack_from("<HH", body, 8)
        if bit_offset != 0 or precision != 8 * size or size not in (1, 2, 4, 8):
            raise H5Error(f"fixed-point offset/precision {bit_offset}/{precision} size {size}")
        return Datatype(0, size, ("i" if b0 & 0x08 else "u") + str(size), bytes(body[:12]))
    if dclass == 1:
        if size not in IEEE_LAYOUTS:
            raise H5Error(f"unsupported floating-point size {size}")
        if b0 & 0x01 or b0 & 0x40:
            raise H5Error("floating-point datatype is not little-endian")
        if b0 & 0x0E:
            raise H5Error("floating-point datatype has non-zero padding bits")
        if (b0 >> 4) & 0x03 != 2:
            raise H5Error("floating-point mantissa normalization is not 'implied MSB'")
        bit_offset, precision, exp_loc, exp_size, mant_loc, mant_size, bias = struct.unpack_from(
            "<HHBBBBI", body, 8)
        got = (precision, exp_loc, exp_size, mant_loc, mant_size, bias, b1)
        if bit_offset != 0 or got != IEEE_LAYOUTS[size]:
            raise H5Error(f"floating-point layout {got} offset {bit_offset} is not IEEE binary{8 * size}")
        return Datatype(1, size, "f" + str(size), bytes(body[:20]))
    if dclass == 3:
        return Datatype(3, size, "str", bytes(body[:8]))
    if dclass == 9:
        vtype = b0 & 0x0F
        if vtype != 1:
            raise H5Error("variable-length sequence (non-string) datatype is out of scope")
        return Datatype(9, size, "vlen_str", bytes(body[:8]))
    if dclass in (6, 8):
        # compound / enum (h5py stores numpy bool as an enum): recognized so
        # sibling datasets can be listed; their values are never decoded.
        return Datatype(dclass, size, "compound" if dclass == 6 else "enum", bytes(body[:8]))
    raise H5Error(f"unsupported datatype class {dclass}")


def parse_dataspace(body: bytes) -> tuple[int, ...]:
    version, rank, flags = body[0], body[1], body[2]
    if version == 1:
        pos = 8
        if flags & 0x02:
            raise H5Error("dataspace permutation index is not supported")
    elif version == 2:
        pos = 4
        if body[3] == 0:
            return ()
        if body[3] == 2:
            raise H5Error("null dataspace is out of scope")
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", body, pos)) if rank else ()


def parse_filter_pipeline(body: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
    version, nfilters = body[0], body[1]
    out: list[tuple[int, int, tuple[int, ...]]] = []
    if version == 1:
        pos = 8
        for _ in range(nfilters):
            fid, name_len, flags, nvalues = struct.unpack_from("<HHHH", body, pos)
            pos += 8 + name_len
            values = struct.unpack_from(f"<{nvalues}I", body, pos)
            pos += 4 * nvalues + (4 if nvalues % 2 else 0)
            out.append((fid, flags, tuple(values)))
    elif version == 2:
        pos = 2
        for _ in range(nfilters):
            (fid,) = struct.unpack_from("<H", body, pos)
            pos += 2
            name_len = 0
            if fid >= 256:
                (name_len,) = struct.unpack_from("<H", body, pos)
                pos += 2
            flags, nvalues = struct.unpack_from("<HH", body, pos)
            pos += 4 + name_len
            values = struct.unpack_from(f"<{nvalues}I", body, pos)
            pos += 4 * nvalues
            out.append((fid, flags, tuple(values)))
    else:
        raise H5Error(f"unsupported filter pipeline version {version}")
    return out


def numel(shape: tuple[int, ...]) -> int:
    n = 1
    for d in shape:
        n *= d
    return n


class Reader:
    def __init__(self, read: Callable[[int, int], bytes], size: int):
        self._read = read
        self.size = size

    def read(self, address: int, length: int) -> bytes:
        if address < 0 or length < 0 or address + length > self.size:
            raise H5Error(f"read [{address}, {address + length}) outside file of {self.size} bytes")
        data = self._read(address, length)
        if len(data) != length:
            raise H5Error(f"short read at {address}: {len(data)} of {length}")
        return data

    # ------------------------------------------------------------ superblock
    def superblock(self) -> int:
        head = self.read(0, 96)
        if head[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        sb_v, fs_v, root_v, _r, shared_v, osize, lsize = struct.unpack_from("<7B", head, 8)
        if sb_v != 0 or fs_v != 0 or root_v != 0 or shared_v != 0:
            raise H5Error(f"unsupported superblock versions {sb_v}/{fs_v}/{root_v}/{shared_v}")
        if osize != 8 or lsize != 8:
            raise H5Error(f"unsupported offset/length sizes {osize}/{lsize}")
        base, _free, eof, _driver = struct.unpack_from("<4Q", head, 24)
        if base != 0:
            raise H5Error(f"nonzero base address {base}")
        if eof != self.size:
            raise H5Error(f"superblock end-of-file address {eof} != file size {self.size}")
        _name_off, root_oh, cache_type, _res = struct.unpack_from("<QQII", head, 56)
        if cache_type not in (0, 1):
            raise H5Error(f"root symbol-table entry cache type {cache_type}")
        return root_oh

    # --------------------------------------------------------- object header
    def object_header(self, address: int) -> list[Message]:
        prefix = self.read(address, 16)
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"object header at {address} has version {version}, expected 1")
        blocks = [(address + 16, hsize)]
        seen: set[int] = set()
        messages: list[Message] = []
        while blocks:
            start, size = blocks.pop(0)
            if start in seen:
                raise H5Error("object header continuation loop")
            seen.add(start)
            block = self.read(start, size)
            pos = 0
            while pos + 8 <= size:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
                body = block[pos + 8: pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message {mtype:#06x} in object header at {address}")
                if mflags & 0x02:
                    raise H5Error(f"shared message {mtype:#06x} at {address} is out of scope")
                messages.append(Message(mtype, mflags, body))
                if mtype == MSG_CONTINUATION:
                    cont_addr, cont_len = struct.unpack_from("<QQ", body, 0)
                    blocks.append((cont_addr, cont_len))
                pos += 8 + msize
        real = [m for m in messages if m.mtype != MSG_NIL]
        if len(messages) != nmsgs and len(real) > nmsgs:
            raise H5Error(f"object header at {address}: {len(messages)} messages, header says {nmsgs}")
        return real

    # ---------------------------------------------------------------- groups
    def group_links(self, address: int, messages: list[Message] | None = None) -> dict[str, int]:
        msgs = messages if messages is not None else self.object_header(address)
        types = {m.mtype for m in msgs}
        if MSG_LINK_INFO in types or MSG_LINK in types or MSG_ATTR_INFO in types:
            raise H5Error(f"new-style (link-message) group at {address} is out of scope")
        stab = [m for m in msgs if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {address} is not a symbol-table group")
        unknown = types - KNOWN_GROUP_MESSAGES
        if unknown:
            raise H5Error(f"group at {address} has unexpected messages {sorted(unknown)}")
        btree, heap = struct.unpack_from("<QQ", stab[0].data, 0)
        hdr = self.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error(f"local heap signature/version mismatch at {heap}")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.read(data_addr, data_size)

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated link name in local heap")
            return heap_data[offset:end].decode("utf-8")

        links: dict[str, int] = {}
        seen_nodes: set[int] = set()

        def walk(node: int, expect_level: int | None, depth: int) -> None:
            if depth > 32 or node in seen_nodes:
                raise H5Error("group B-tree loop or excessive depth")
            seen_nodes.add(node)
            head = self.read(node, 24)
            if head[:4] != b"TREE":
                raise H5Error(f"missing TREE signature at {node}")
            node_type, level, used = struct.unpack_from("<BBH", head, 4)
            if node_type != 0:
                raise H5Error(f"group B-tree node type {node_type} != 0")
            if expect_level is not None and level != expect_level:
                raise H5Error(f"group B-tree level {level} != expected {expect_level}")
            body = self.read(node + 24, (2 * used + 1) * 8)
            for i in range(used):
                (child,) = struct.unpack_from("<Q", body, 8 + 16 * i)
                if level > 0:
                    walk(child, level - 1, depth + 1)
                    continue
                snod = self.read(child, 8)
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"missing SNOD v1 at {child}")
                (nsym,) = struct.unpack_from("<H", snod, 6)
                table = self.read(child + 8, nsym * 40)
                for k in range(nsym):
                    name_off, oh_addr, _cache, _r = struct.unpack_from("<QQII", table, 40 * k)
                    name = name_at(name_off)
                    if name in links:
                        raise H5Error(f"duplicate link {name!r}")
                    links[name] = oh_addr

        walk(btree, None, 0)
        return links

    def is_group(self, address: int) -> bool:
        return any(m.mtype == MSG_SYMBOL_TABLE for m in self.object_header(address))

    # ------------------------------------------------------------ attributes
    def _gcol_object(self, collection: int, index: int) -> bytes:
        head = self.read(collection, 16)
        if head[:4] != b"GCOL" or head[4] != 1:
            raise H5Error(f"missing GCOL v1 at {collection}")
        (csize,) = struct.unpack_from("<Q", head, 8)
        raw = self.read(collection, csize)
        pos = 16
        while pos + 16 <= csize:
            idx, _refs, _r, osize = struct.unpack_from("<HHIQ", raw, pos)
            if idx == 0:
                break
            if idx == index:
                return raw[pos + 16: pos + 16 + osize]
            pos += 16 + _pad8(osize)
        raise H5Error(f"global heap object {index} not found in collection {collection}")

    def decode_values(self, dtype: Datatype, shape: tuple[int, ...], data: bytes):
        n = numel(shape)
        if dtype.dclass in (6, 8):
            raise H5Error(f"decoding {dtype.kind} values is out of scope")
        if dtype.dclass in (0, 1):
            code = {"f4": "f", "f8": "d", "i1": "b", "i2": "h", "i4": "i", "i8": "q",
                    "u1": "B", "u2": "H", "u4": "I", "u8": "Q"}[dtype.kind]
            vals = list(struct.unpack_from(f"<{n}{code}", data, 0))
        elif dtype.dclass == 3:
            vals = [data[i * dtype.size:(i + 1) * dtype.size].split(b"\x00", 1)[0].decode("utf-8")
                    for i in range(n)]
        else:
            vals = []
            for i in range(n):
                length, coll, idx = struct.unpack_from("<IQI", data, 16 * i)
                obj = self._gcol_object(coll, idx) if length else b""
                vals.append(obj[:length].decode("utf-8"))
        return vals[0] if shape == () else vals

    def attributes(self, address: int, messages: list[Message] | None = None) -> dict[str, object]:
        msgs = messages if messages is not None else self.object_header(address)
        out: dict[str, object] = {}
        for m in msgs:
            if m.mtype != MSG_ATTRIBUTE:
                continue
            p = m.data
            version = p[0]
            if version not in (1, 2, 3):
                raise H5Error(f"unsupported attribute message version {version}")
            if version > 1 and p[1] & 0x03:
                raise H5Error("shared attribute datatype/dataspace is out of scope")
            name_len, dt_len, ds_len = struct.unpack_from("<HHH", p, 2)
            pos = 8 + (1 if version == 3 else 0)

            def take(n: int) -> bytes:
                nonlocal pos
                chunk = p[pos: pos + n]
                pos += _pad8(n) if version == 1 else n
                return chunk

            name = take(name_len).split(b"\x00", 1)[0].decode("utf-8")
            dtype = parse_datatype(take(dt_len))
            shape = parse_dataspace(take(ds_len))
            out[name] = self.decode_values(dtype, shape, p[pos:])
        return out

    # -------------------------------------------------------------- datasets
    def dataset(self, path: str, address: int) -> Dataset:
        msgs = self.object_header(address)
        shape = None
        dtype = None
        layout = None
        filters: list[tuple[int, int, tuple[int, ...]]] = []
        have_filter = False
        for m in msgs:
            if m.mtype not in KNOWN_DATASET_MESSAGES:
                raise H5Error(f"unexpected message {m.mtype:#06x} in dataset {path!r}")
            if m.mtype == MSG_DATASPACE:
                shape = parse_dataspace(m.data)
            elif m.mtype == MSG_DATATYPE:
                dtype = parse_datatype(m.data)
            elif m.mtype == MSG_LAYOUT:
                if layout is not None:
                    raise H5Error(f"multiple layout messages in {path!r}")
                layout = m.data
            elif m.mtype == MSG_FILTER:
                if have_filter:
                    raise H5Error(f"multiple filter pipeline messages in {path!r}")
                have_filter = True
                filters = parse_filter_pipeline(m.data)
        if shape is None or dtype is None or layout is None:
            raise H5Error(f"dataset {path!r} lacks dataspace, datatype or layout")
        if layout[0] != 3:
            raise H5Error(f"data layout version {layout[0]} in {path!r} is out of scope")
        lclass = layout[1]
        addr = size = None
        if lclass == 1:
            addr, size = struct.unpack_from("<QQ", layout, 2)
        elif lclass == 0:
            (size,) = struct.unpack_from("<H", layout, 2)
        elif lclass != 2:
            raise H5Error(f"unknown layout class {lclass} in {path!r}")
        return Dataset(path, shape, dtype, lclass, addr, size, have_filter, filters,
                       [m.mtype for m in msgs])

    def contiguous_bytes(self, ds: Dataset) -> bytes:
        """Raw stored bytes of a contiguous, unfiltered dataset; anything else is fatal."""
        if ds.layout_class != 1:
            raise H5Error(f"{ds.path}: layout class {ds.layout_class} is not contiguous")
        if ds.has_filter_message or ds.filters:
            raise H5Error(f"{ds.path}: dataset carries a filter pipeline")
        expected = numel(ds.shape) * ds.dtype.size
        if ds.data_size != expected:
            raise H5Error(f"{ds.path}: contiguous size {ds.data_size} != {expected}")
        if expected and (ds.data_address is None or ds.data_address == UNDEF):
            raise H5Error(f"{ds.path}: contiguous storage was never allocated")
        return self.read(ds.data_address, expected) if expected else b""
