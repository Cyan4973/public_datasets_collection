#!/usr/bin/env python3
"""Pure-standard-library reader for the OpenMC FENDL-3.2 neutron HDF5 files.

Supported subset (anything else raises ``H5Error`` instead of guessing):

* superblock version 0, 8-byte offsets/lengths, base address 0,
  end-of-file address equal to the file size
* old-style (symbol-table) groups: symbol-table message 0x0011 pointing at a
  version-1 B-tree of node type 0, SNOD symbol nodes and a local heap; any
  new-style link message (0x0006) or link-info message (0x0002) is rejected
* version-1 object headers including continuation messages (0x0010); shared
  messages are rejected
* simple dataspaces (version 1 or 2), scalar dataspaces for attributes
* datatypes: class 0 fixed-point (little-endian, 1/2/4/8 bytes) and class 1
  IEEE floating point (little-endian, exact binary32/binary64 layout)
* data layout message version 3, contiguous class only, with no filter
  pipeline message. Compact (class 0) and chunked (class 2) layouts raise.
* attribute messages version 1 (8-byte padded name/datatype/dataspace)

``Reader.read_dataset(path)`` returns a ``Dataset`` with the raw
little-endian bytes exactly as stored in the file plus its attributes.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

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

FLOAT_LAYOUTS = {
    4: (32, 23, 8, 0, 23, 127, 31),
    8: (64, 52, 11, 0, 52, 1023, 63),
}
FLOAT_CODES = {4: "f", 8: "d"}
INT_CODES = {(1, False): "B", (1, True): "b", (2, False): "H", (2, True): "h",
             (4, False): "I", (4, True): "i", (8, False): "Q", (8, True): "q"}


class H5Error(ValueError):
    """Raised when a file deviates from the supported HDF5 subset."""


@dataclass
class Message:
    mtype: int
    flags: int
    data: bytes


@dataclass
class DType:
    kind: str  # "float" or "int"
    size: int
    code: str  # struct typecode


@dataclass
class Dataset:
    path: str
    shape: tuple[int, ...]
    dtype: DType
    layout_class: int
    data_address: int
    data_size: int
    raw: bytes
    attrs: dict = field(default_factory=dict)
    continuation_count: int = 0


def _pad8(n: int) -> int:
    return (n + 7) & ~7


def parse_dataspace(body: bytes) -> tuple[int, ...]:
    version, rank, flags = struct.unpack_from("<BBB", body, 0)
    if version == 1:
        pos = 8
        if flags & 0x02:
            raise H5Error("dataspace permutation index is not supported")
    elif version == 2:
        pos = 4
        if body[3] == 0:  # scalar
            return ()
        if body[3] != 1:
            raise H5Error(f"dataspace type {body[3]} is not simple/scalar")
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", body, pos)) if rank else ()


def parse_datatype(body: bytes) -> DType:
    dclass = body[0] & 0x0F
    version = body[0] >> 4
    if version not in (1, 2, 3):
        raise H5Error(f"unsupported datatype version {version}")
    bits0, bits1 = body[1], body[2]
    (size,) = struct.unpack_from("<I", body, 4)
    if dclass == 0:
        if bits0 & 0x01:
            raise H5Error("fixed-point datatype is not little-endian")
        if bits0 & 0x06:
            raise H5Error("fixed-point datatype has non-zero padding bits")
        signed = bool(bits0 & 0x08)
        bit_offset, precision = struct.unpack_from("<HH", body, 8)
        if bit_offset != 0 or precision != size * 8 or (size, signed) not in INT_CODES:
            raise H5Error(f"unsupported fixed-point layout size={size} offset={bit_offset} prec={precision}")
        return DType("int", size, INT_CODES[(size, signed)])
    if dclass == 1:
        if size not in FLOAT_LAYOUTS:
            raise H5Error(f"unsupported floating-point size {size}")
        if bits0 & 0x01 or bits0 & 0x40:
            raise H5Error("floating-point datatype is not little-endian")
        if bits0 & 0x0E:
            raise H5Error("floating-point datatype has non-zero padding bits")
        if (bits0 >> 4) & 0x03 != 2:
            raise H5Error("floating-point mantissa normalization is not 'implied MSB'")
        bit_offset, precision, exp_loc, exp_size, mant_loc, mant_size, bias = struct.unpack_from("<HHBBBBI", body, 8)
        got = (precision, exp_loc, exp_size, mant_loc, mant_size, bias, bits1)
        if bit_offset != 0 or got != FLOAT_LAYOUTS[size]:
            raise H5Error(f"floating-point field layout {got} is not IEEE binary{size * 8}")
        return DType("float", size, FLOAT_CODES[size])
    raise H5Error(f"unsupported datatype class {dclass}")


def parse_layout(body: bytes) -> tuple[int, int, int]:
    version = body[0]
    if version != 3:
        raise H5Error(f"unsupported data layout version {version}")
    layout_class = body[1]
    if layout_class == 0:
        raise H5Error("compact data layout is not supported (refusing to guess)")
    if layout_class == 2:
        raise H5Error("chunked data layout is not supported (refusing to guess)")
    if layout_class != 1:
        raise H5Error(f"unsupported data layout class {layout_class}")
    address, size = struct.unpack_from("<QQ", body, 2)
    return layout_class, address, size


class Reader:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.size = len(buf)
        self.root_oh = self._superblock()

    def read(self, address: int, length: int) -> bytes:
        if address < 0 or length < 0 or address + length > self.size:
            raise H5Error(f"read [{address}, {address + length}) outside file of {self.size} bytes")
        return self.buf[address: address + length]

    def _superblock(self) -> int:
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
        _name_off, root_oh, _cache_type, _res = struct.unpack_from("<QQII", head, 56)
        return root_oh

    def object_header(self, address: int) -> tuple[list[Message], int]:
        prefix = self.read(address, 16)
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"object header at {address} has version {version}, expected 1")
        blocks = [(address + 16, hsize)]
        seen: set[tuple[int, int]] = set()
        messages: list[Message] = []
        continuations = 0
        while blocks and len(messages) < nmsgs:
            start, size = blocks.pop(0)
            if (start, size) in seen:
                raise H5Error("object header continuation loop")
            seen.add((start, size))
            block = self.read(start, size)
            pos = 0
            while pos + 8 <= size and len(messages) < nmsgs:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
                body = block[pos + 8: pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message {mtype:#06x} in object header at {address}")
                if mflags & 0x02:
                    raise H5Error(f"shared message {mtype:#06x} at {address} is not supported")
                messages.append(Message(mtype, mflags, body))
                if mtype == MSG_CONTINUATION:
                    cont_addr, cont_len = struct.unpack_from("<QQ", body, 0)
                    blocks.append((cont_addr, cont_len))
                    continuations += 1
                pos += 8 + msize
        if len(messages) != nmsgs:
            raise H5Error(f"object header at {address}: found {len(messages)} of {nmsgs} messages")
        return messages, continuations

    def attributes(self, messages: list[Message]) -> dict:
        out: dict = {}
        for msg in messages:
            if msg.mtype != MSG_ATTRIBUTE:
                continue
            body = msg.data
            version = body[0]
            if version != 1:
                raise H5Error(f"unsupported attribute message version {version}")
            name_sz, dt_sz, ds_sz = struct.unpack_from("<HHH", body, 2)
            pos = 8
            name = body[pos: pos + name_sz].split(b"\x00", 1)[0].decode("ascii")
            pos += _pad8(name_sz)
            dt_body = body[pos: pos + dt_sz]
            pos += _pad8(dt_sz)
            ds_body = body[pos: pos + ds_sz]
            pos += _pad8(ds_sz)
            if dt_body and (dt_body[0] & 0x0F) == 3:  # fixed-length string
                (ssize,) = struct.unpack_from("<I", dt_body, 4)
                if parse_dataspace(ds_body) == ():
                    out[name] = body[pos: pos + ssize].split(b"\x00", 1)[0].decode("ascii", "replace")
                else:
                    out[name] = None
                continue
            try:
                dtype = parse_datatype(dt_body)
            except H5Error:
                out[name] = None  # non-numeric attribute (e.g. string); not interpreted
                continue
            shape = parse_dataspace(ds_body)
            count = 1
            for d in shape:
                count *= d
            data = body[pos: pos + count * dtype.size]
            if len(data) != count * dtype.size:
                raise H5Error(f"attribute {name!r} payload truncated")
            vals = struct.unpack(f"<{count}{dtype.code}", data)
            out[name] = vals[0] if shape == () else list(vals)
        return out

    def group_links(self, oh_addr: int) -> dict[str, int]:
        messages, _ = self.object_header(oh_addr)
        for m in messages:
            if m.mtype in (MSG_LINK, MSG_LINK_INFO):
                raise H5Error(f"new-style group (message {m.mtype:#06x}) at {oh_addr} is not supported")
        stab = [m for m in messages if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {oh_addr} is not an old-style group")
        btree, heap = struct.unpack_from("<QQ", stab[0].data, 0)
        hdr = self.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error("local heap signature/version mismatch")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.read(data_addr, data_size)

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated link name in local heap")
            return heap_data[offset:end].decode("ascii")

        links: dict[str, int] = {}
        seen_nodes: set[int] = set()

        def walk(node: int, depth: int) -> None:
            if depth > 16 or node in seen_nodes:
                raise H5Error("group B-tree loop or excessive depth")
            seen_nodes.add(node)
            head = self.read(node, 24)
            if head[:4] != b"TREE":
                raise H5Error(f"missing TREE signature at {node}")
            node_type, level, used = struct.unpack_from("<BBH", head, 4)
            if node_type != 0:
                raise H5Error(f"group B-tree node type {node_type} != 0")
            body = self.read(node + 24, (2 * used + 1) * 8)
            for i in range(used):
                (child,) = struct.unpack_from("<Q", body, 8 + 16 * i)
                if level > 0:
                    walk(child, depth + 1)
                    continue
                snod = self.read(child, 8)
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"missing SNOD v1 at {child}")
                (nsym,) = struct.unpack_from("<H", snod, 6)
                table = self.read(child + 8, nsym * 40)
                for k in range(nsym):
                    name_off, oh, cache_type, _r = struct.unpack_from("<QQII", table, 40 * k)
                    if cache_type == 2:
                        raise H5Error("soft links are not supported")
                    name = name_at(name_off)
                    if name in links:
                        raise H5Error(f"duplicate link {name!r}")
                    links[name] = oh

        walk(btree, 0)
        return links

    def resolve(self, path: str) -> int:
        addr = self.root_oh
        for part in [p for p in path.split("/") if p]:
            links = self.group_links(addr)
            if part not in links:
                raise KeyError(path)
            addr = links[part]
        return addr

    def has(self, path: str) -> bool:
        try:
            self.resolve(path)
            return True
        except KeyError:
            return False

    def object_attrs(self, path: str) -> dict:
        messages, _ = self.object_header(self.resolve(path))
        return self.attributes(messages)

    def read_dataset(self, path: str) -> Dataset:
        messages, continuations = self.object_header(self.resolve(path))
        shape = dtype = layout = None
        for msg in messages:
            if msg.mtype == MSG_DATASPACE:
                shape = parse_dataspace(msg.data)
            elif msg.mtype == MSG_DATATYPE:
                dtype = parse_datatype(msg.data)
            elif msg.mtype == MSG_LAYOUT:
                layout = parse_layout(msg.data)
            elif msg.mtype == MSG_FILTER:
                raise H5Error(f"dataset {path!r} has a filter pipeline (refusing to guess)")
            elif msg.mtype in (MSG_NIL, MSG_FILL_OLD, MSG_FILL, MSG_CONTINUATION, MSG_MTIME,
                               MSG_MTIME_OLD, MSG_ATTRIBUTE):
                pass
            else:
                raise H5Error(f"unexpected object header message {msg.mtype:#06x} in dataset {path!r}")
        if shape is None or dtype is None or layout is None:
            raise H5Error(f"{path!r} lacks dataspace, datatype or layout message (not a dataset?)")
        layout_class, address, size = layout
        count = 1
        for d in shape:
            count *= d
        if count == 0:
            raw = b""
        else:
            if address == UNDEF:
                raise H5Error(f"dataset {path!r} has unallocated storage")
            if size != count * dtype.size:
                raise H5Error(f"dataset {path!r}: contiguous size {size} != {count} x {dtype.size}")
            raw = self.read(address, size)
        return Dataset(path=path, shape=shape, dtype=dtype, layout_class=layout_class,
                       data_address=address, data_size=size, raw=raw,
                       attrs=self.attributes(messages), continuation_count=continuations)
