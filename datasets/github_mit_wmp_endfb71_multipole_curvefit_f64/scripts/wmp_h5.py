#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for the MIT CRPG WMP library files.

Scope (exactly what the WMP v1.1 files use; anything else fails loudly):
- superblock version 0 with 8-byte offsets and lengths, base address 0
- old-style (symbol-table) groups: v1 group B-tree ("TREE", node type 0),
  symbol-table nodes ("SNOD") and local heaps ("HEAP")
- version-1 object headers, including continuation messages
- dataspace messages version 1 and 2 (simple or scalar)
- datatype classes 0 (fixed-point integer), 1 (IEEE float) and 6 (compound,
  parsed only far enough to report member names)
- data layout message version 3, contiguous (class 1) or compact (class 0)

Chunked layouts, filter pipelines, external storage, virtual datasets and
any other feature outside that list raise H5Error. Nothing is skipped.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

MSG_NIL = 0x0000
MSG_DATASPACE = 0x0001
MSG_DATATYPE = 0x0003
MSG_FILL_OLD = 0x0004
MSG_FILL = 0x0005
MSG_LAYOUT = 0x0008
MSG_EXTERNAL = 0x0007
MSG_FILTER = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_MTIME_OLD = 0x000E
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011
MSG_MTIME = 0x0012
MSG_NAME_COMMENT = 0x000D

# Messages that may appear and carry nothing the reader needs.
IGNORABLE = {MSG_NIL, MSG_FILL_OLD, MSG_FILL, MSG_ATTRIBUTE, MSG_MTIME_OLD, MSG_MTIME, MSG_NAME_COMMENT}


class H5Error(ValueError):
    pass


@dataclass
class Datatype:
    type_class: int
    size: int
    little_endian: bool
    signed: bool = False
    members: list[str] = field(default_factory=list)

    def describe(self) -> str:
        if self.type_class == 1:
            return f"float{self.size * 8}{'le' if self.little_endian else 'be'}"
        if self.type_class == 0:
            return f"{'int' if self.signed else 'uint'}{self.size * 8}{'le' if self.little_endian else 'be'}"
        if self.type_class == 6:
            return f"compound{self.size}[{','.join(self.members)}]"
        return f"class{self.type_class}/{self.size}"


@dataclass
class Dataset:
    name: str
    shape: tuple[int, ...]
    dtype: Datatype
    layout_class: int
    address: int
    nbytes: int
    compact: bytes | None = None

    @property
    def count(self) -> int:
        n = 1
        for d in self.shape:
            n *= d
        return n


class H5File:
    def __init__(self, data: bytes) -> None:
        self.data = data
        if data[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        sb_version = data[8]
        if sb_version != 0:
            raise H5Error(f"unsupported superblock version {sb_version}")
        size_off, size_len = data[13], data[14]
        if size_off != 8 or size_len != 8:
            raise H5Error(f"unsupported offset/length sizes {size_off}/{size_len}")
        base, _free, eof, _drv = struct.unpack_from("<4Q", data, 24)
        if base != 0:
            raise H5Error(f"unsupported base address {base}")
        if eof != len(data):
            raise H5Error(f"end-of-file address {eof} != file size {len(data)}")
        # root group symbol table entry at offset 56
        _name_off, root_header = struct.unpack_from("<2Q", data, 56)
        self.root_header = root_header

    # ---- low-level helpers -------------------------------------------------
    def _check(self, address: int, length: int) -> None:
        if address == UNDEF or address < 0 or address + length > len(self.data):
            raise H5Error(f"address range {address}+{length} outside file of {len(self.data)} bytes")

    def messages(self, address: int) -> list[tuple[int, int, bytes]]:
        self._check(address, 16)
        version, _res, nmsgs, _refc, hsize = struct.unpack_from("<BBHII", self.data, address)
        if version != 1:
            raise H5Error(f"object header at {address}: unsupported version {version}")
        blocks = [(address + 16, hsize)]
        out: list[tuple[int, int, bytes]] = []
        while blocks:
            start, length = blocks.pop(0)
            self._check(start, length)
            pos, end = start, start + length
            while pos + 8 <= end:
                mtype, msize, mflags = struct.unpack_from("<HHB", self.data, pos)
                body = self.data[pos + 8 : pos + 8 + msize]
                if pos + 8 + msize > end:
                    raise H5Error(f"object header at {address}: message overruns block")
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<2Q", body, 0)
                    blocks.append((caddr, clen))
                out.append((mtype, mflags, body))
                pos += 8 + msize
        if len(out) != nmsgs:
            raise H5Error(f"object header at {address}: expected {nmsgs} messages, parsed {len(out)}")
        return out

    def _heap_name(self, heap_addr: int, offset: int) -> str:
        self._check(heap_addr, 32)
        if self.data[heap_addr : heap_addr + 4] != b"HEAP" or self.data[heap_addr + 4] != 0:
            raise H5Error(f"bad local heap at {heap_addr}")
        seg_size, _free, seg_addr = struct.unpack_from("<3Q", self.data, heap_addr + 8)
        if offset >= seg_size:
            raise H5Error(f"heap offset {offset} beyond segment size {seg_size}")
        self._check(seg_addr, seg_size)
        start = seg_addr + offset
        end = self.data.index(b"\x00", start, seg_addr + seg_size)
        return self.data[start:end].decode("ascii")

    def _btree_snods(self, node_addr: int, depth: int = 0) -> list[int]:
        if depth > 32:
            raise H5Error("group B-tree too deep")
        self._check(node_addr, 24)
        if self.data[node_addr : node_addr + 4] != b"TREE":
            raise H5Error(f"bad B-tree node signature at {node_addr}")
        node_type, level, used = struct.unpack_from("<BBH", self.data, node_addr + 4)
        if node_type != 0:
            raise H5Error(f"B-tree at {node_addr} is type {node_type}, expected group node 0")
        pos = node_addr + 24 + 8  # skip key 0
        children = []
        for _ in range(used):
            child = struct.unpack_from("<Q", self.data, pos)[0]
            children.append(child)
            pos += 16  # child + next key
        if level == 0:
            return children
        out: list[int] = []
        for child in children:
            out.extend(self._btree_snods(child, depth + 1))
        return out

    def group_entries(self, header_addr: int) -> dict[str, int]:
        stab = [body for mtype, _f, body in self.messages(header_addr) if mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {header_addr} is not an old-style group")
        btree, heap = struct.unpack_from("<2Q", stab[0], 0)
        entries: dict[str, int] = {}
        for snod in self._btree_snods(btree):
            self._check(snod, 8)
            if self.data[snod : snod + 4] != b"SNOD" or self.data[snod + 4] != 1:
                raise H5Error(f"bad symbol-table node at {snod}")
            nsym = struct.unpack_from("<H", self.data, snod + 6)[0]
            for i in range(nsym):
                e = snod + 8 + 40 * i
                self._check(e, 40)
                name_off, obj = struct.unpack_from("<2Q", self.data, e)
                name = self._heap_name(heap, name_off)
                if name in entries:
                    raise H5Error(f"duplicate group entry {name!r}")
                entries[name] = obj
        return entries

    def is_group(self, header_addr: int) -> bool:
        return any(mtype == MSG_SYMBOL_TABLE for mtype, _f, _b in self.messages(header_addr))

    # ---- message decoders --------------------------------------------------
    @staticmethod
    def _dataspace(body: bytes) -> tuple[int, ...]:
        version, rank, flags = body[0], body[1], body[2]
        if version == 1:
            pos = 8
        elif version == 2:
            dtype = body[3]
            if dtype == 2:
                raise H5Error("null dataspace")
            pos = 4
        else:
            raise H5Error(f"unsupported dataspace version {version}")
        dims = struct.unpack_from(f"<{rank}Q", body, pos)
        return tuple(int(d) for d in dims)

    @staticmethod
    def _datatype(body: bytes) -> Datatype:
        cv = body[0]
        tclass, version = cv & 0x0F, cv >> 4
        b0, b1, b2 = body[1], body[2], body[3]
        size = struct.unpack_from("<I", body, 4)[0]
        if tclass == 1:
            if b0 & 0x01 or b0 & 0x40:
                raise H5Error("big-endian or VAX float not supported")
            offset, precision, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", body, 8)
            sign = b1
            if size == 8:
                expect = (0, 64, 52, 11, 0, 52, 1023, 63)
            elif size == 4:
                expect = (0, 32, 23, 8, 0, 23, 127, 31)
            else:
                raise H5Error(f"unsupported float size {size}")
            if (offset, precision, eloc, esize, mloc, msize, bias, sign) != expect:
                raise H5Error("float datatype is not standard IEEE-754")
            if (b0 >> 4) & 0x03 != 0x02 or b0 & 0x0E:
                # mantissa normalization must be 'implied' (2) and no padding bits
                raise H5Error(f"unexpected float bit field 0x{b0:02x}")
            return Datatype(1, size, True)
        if tclass == 0:
            if b0 & 0x01:
                raise H5Error("big-endian integer not supported")
            offset, precision = struct.unpack_from("<HH", body, 8)
            if offset != 0 or precision != size * 8:
                raise H5Error("integer datatype with padding not supported")
            return Datatype(0, size, True, signed=bool(b0 & 0x08))
        if tclass == 6:
            # Compound (the auxiliary complex pole/residue table). Never read
            # by this recipe; only its total size is recorded.
            return Datatype(6, size, True, members=[f"nmembers={b0 | (b1 << 8)}"])
        raise H5Error(f"unsupported datatype class {tclass}")

    def dataset(self, header_addr: int, name: str = "") -> Dataset:
        shape = None
        dtype = None
        layout = None
        for mtype, _flags, body in self.messages(header_addr):
            if mtype == MSG_DATASPACE:
                shape = self._dataspace(body)
            elif mtype == MSG_DATATYPE:
                dtype = self._datatype(body)
            elif mtype == MSG_LAYOUT:
                layout = body
            elif mtype in (MSG_FILTER, MSG_EXTERNAL):
                raise H5Error(f"dataset {name!r}: filter pipeline / external storage not supported")
            elif mtype in IGNORABLE or mtype == MSG_CONTINUATION:
                continue
            else:
                raise H5Error(f"dataset {name!r}: unsupported header message type 0x{mtype:04x}")
        if shape is None or dtype is None or layout is None:
            raise H5Error(f"object {name!r} at {header_addr} is not a dataset")
        if layout[0] != 3:
            raise H5Error(f"dataset {name!r}: unsupported layout message version {layout[0]}")
        lclass = layout[1]
        count = 1
        for d in shape:
            count *= d
        need = count * dtype.size
        if lclass == 1:
            address, size = struct.unpack_from("<2Q", layout, 2)
            if count == 0:
                return Dataset(name, shape, dtype, 1, address, 0)
            if size != need:
                raise H5Error(f"dataset {name!r}: contiguous size {size} != {need}")
            self._check(address, size)
            return Dataset(name, shape, dtype, 1, address, size)
        if lclass == 0:
            csize = struct.unpack_from("<H", layout, 2)[0]
            if csize != need:
                raise H5Error(f"dataset {name!r}: compact size {csize} != {need}")
            return Dataset(name, shape, dtype, 0, 0, csize, bytes(layout[4 : 4 + csize]))
        raise H5Error(f"dataset {name!r}: layout class {lclass} (chunked/virtual) not supported")

    def read_bytes(self, ds: Dataset) -> bytes:
        if ds.compact is not None:
            return ds.compact
        if ds.nbytes == 0:
            return b""
        return self.data[ds.address : ds.address + ds.nbytes]


def open_wmp_group(data: bytes) -> tuple[H5File, str, dict[str, int]]:
    """Return (file, nuclide_group_name, {dataset_name: header_addr})."""
    f = H5File(data)
    root = f.group_entries(f.root_header)
    groups = [name for name, addr in root.items() if f.is_group(addr)]
    if len(groups) != 1 or len(root) != 1:
        raise H5Error(f"expected exactly one nuclide group at root, found {sorted(root)}")
    name = groups[0]
    return f, name, f.group_entries(root[name])


def read_f64_le(f: H5File, ds: Dataset) -> bytes:
    if ds.dtype.type_class != 1 or ds.dtype.size != 8 or not ds.dtype.little_endian:
        raise H5Error(f"dataset {ds.name!r} is {ds.dtype.describe()}, expected float64le")
    return f.read_bytes(ds)
