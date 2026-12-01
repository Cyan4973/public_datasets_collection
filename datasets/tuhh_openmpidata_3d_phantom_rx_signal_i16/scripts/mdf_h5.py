#!/usr/bin/env python3
"""Pure-standard-library reader for the OpenMPIData MDF (HDF5) measurement files.

Scope is deliberately narrow: exactly the HDF5 structures written by
MPIFiles.jl / HDF5.jl for the OpenMPIData ``data/measurements/*/3.mdf`` files.

* superblock version 0, 8-byte offsets and lengths, base address 0
* version-1 object headers (8-byte aligned messages) with continuation
  messages (0x0010)
* groups stored either old-style (symbol-table message 0x0011: version-1
  B-tree node type 0, SNOD nodes, local heap) or new-style (link messages
  0x0006 and/or a link-info message 0x0002 whose dense storage is a fractal
  heap with a single root direct block indexed by a version-2 B-tree of
  type-5 "link name" records)
* dataspace message version 1 or 2 (simple or scalar)
* datatype classes 0 (fixed point), 1 (IEEE float), 3 (fixed string),
  4 (bitfield); anything else is reported as unsupported for value decoding
* data layout message version 3: compact (class 0) or contiguous (class 1);
  chunked layouts and any filter pipeline are rejected for value decoding

Reads go through a ``SparseFile`` that maps absolute file offsets onto a set
of locally downloaded byte ranges of the upstream file and raises when a read
touches bytes that were not downloaded.  Anything outside the scope above
raises ``H5Error`` rather than guessing.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

MSG_DATASPACE = 0x0001
MSG_LINK_INFO = 0x0002
MSG_DATATYPE = 0x0003
MSG_LINK = 0x0006
MSG_LAYOUT = 0x0008
MSG_FILTER = 0x000B
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011


class H5Error(ValueError):
    """Raised when a file deviates from the supported HDF5 subset."""


class SparseFile:
    """Random access over a set of (file_offset, local_path) byte ranges."""

    def __init__(self, segments: list[tuple[int, str]], logical_size: int):
        self.segments: list[tuple[int, int, object]] = []
        for start, path in segments:
            handle = open(path, "rb")
            handle.seek(0, 2)
            length = handle.tell()
            self.segments.append((start, start + length, handle))
        self.segments.sort(key=lambda item: item[0])
        self.size = logical_size
        for (s0, e0, _), (s1, _e1, _) in zip(self.segments, self.segments[1:]):
            if s1 < e0:
                raise H5Error("overlapping local byte ranges")
        if self.segments and self.segments[-1][1] > logical_size:
            raise H5Error("local byte range extends past the logical file size")

    def read(self, address: int, length: int) -> bytes:
        if address < 0 or length < 0 or address + length > self.size:
            raise H5Error(f"read [{address}, {address + length}) outside file of {self.size} bytes")
        for start, end, handle in self.segments:
            if start <= address and address + length <= end:
                handle.seek(address - start)
                data = handle.read(length)
                if len(data) != length:
                    raise H5Error("short local read")
                return data
        raise H5Error(f"read [{address}, {address + length}) touches bytes that were not downloaded")

    def close(self) -> None:
        for _s, _e, handle in self.segments:
            handle.close()


@dataclass
class Datatype:
    type_class: int
    size: int
    signed: bool = False
    little_endian: bool = True
    bit_offset: int = 0
    precision: int = 0

    def typecode(self) -> str:
        if not self.little_endian:
            raise H5Error("big-endian datatype unsupported")
        if self.type_class in (0, 4):
            if self.bit_offset != 0 or self.precision != 8 * self.size:
                raise H5Error("fixed-point datatype with padding bits unsupported")
            table = {1: "b", 2: "h", 4: "i", 8: "q"} if (self.signed and self.type_class == 0) else {1: "B", 2: "H", 4: "I", 8: "Q"}
            return table[self.size]
        if self.type_class == 1:
            return {4: "f", 8: "d"}[self.size]
        raise H5Error(f"datatype class {self.type_class} has no array typecode")


@dataclass
class Dataset:
    path: str
    header_address: int
    shape: tuple[int, ...]
    max_shape: tuple[int, ...] | None
    dtype: Datatype | None
    layout_class: int | None
    data_address: int | None = None
    data_size: int | None = None
    compact_data: bytes | None = None
    has_filters: bool = False
    message_types: list[int] = field(default_factory=list)

    @property
    def element_count(self) -> int:
        count = 1
        for dim in self.shape:
            count *= dim
        return count


class MDFReader:
    def __init__(self, sparse: SparseFile):
        self.f = sparse
        self.root_address = self._superblock()

    # ------------------------------------------------------------------ superblock
    def _superblock(self) -> int:
        head = self.f.read(0, 96)
        if head[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        sb_v, fs_v, root_v, _r, shared_v, osize, lsize = struct.unpack_from("<7B", head, 8)
        if (sb_v, fs_v, root_v, shared_v) != (0, 0, 0, 0):
            raise H5Error(f"unsupported superblock versions {sb_v}/{fs_v}/{root_v}/{shared_v}")
        if osize != 8 or lsize != 8:
            raise H5Error(f"unsupported offset/length sizes {osize}/{lsize}")
        base, _free, eof, _driver = struct.unpack_from("<4Q", head, 24)
        if base != 0:
            raise H5Error(f"nonzero base address {base}")
        if eof != self.f.size:
            raise H5Error(f"superblock end-of-file address {eof} != logical file size {self.f.size}")
        _name_off, root_oh = struct.unpack_from("<QQ", head, 56)
        return root_oh

    # --------------------------------------------------------------- object header
    def object_header(self, address: int) -> list[tuple[int, int, bytes]]:
        prefix = self.f.read(address, 16)
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"object header at {address} has version {version}, expected 1")
        blocks = [(address + 16, hsize)]
        seen: set[int] = set()
        messages: list[tuple[int, int, bytes]] = []
        while blocks and len(messages) < nmsgs:
            start, size = blocks.pop(0)
            if start in seen:
                raise H5Error("object header continuation loop")
            seen.add(start)
            block = self.f.read(start, size)
            pos = 0
            while pos + 8 <= size and len(messages) < nmsgs:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
                body = block[pos + 8 : pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message {mtype:#06x} in object header at {address}")
                messages.append((mtype, mflags, body))
                if mtype == MSG_CONTINUATION:
                    cont_addr, cont_len = struct.unpack_from("<QQ", body, 0)
                    blocks.append((cont_addr, cont_len))
                pos += 8 + msize
        if len(messages) != nmsgs:
            raise H5Error(f"object header at {address}: found {len(messages)} of {nmsgs} messages")
        return messages

    # ---------------------------------------------------------------- group links
    def _symbol_table_links(self, btree: int, heap: int) -> dict[str, int]:
        hdr = self.f.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error(f"local heap signature/version mismatch at {heap}")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.f.read(data_addr, data_size)

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated link name in local heap")
            return heap_data[offset:end].decode("utf-8")

        links: dict[str, int] = {}

        def walk(node: int, depth: int) -> None:
            if depth > 16:
                raise H5Error("group B-tree too deep")
            head = self.f.read(node, 24)
            if head[:4] != b"TREE":
                raise H5Error(f"missing TREE signature at {node}")
            node_type, level, used = struct.unpack_from("<BBH", head, 4)
            if node_type != 0:
                raise H5Error(f"group B-tree node type {node_type} != 0")
            body = self.f.read(node + 24, (2 * used + 1) * 8)
            for i in range(used):
                (child,) = struct.unpack_from("<Q", body, 8 + 16 * i)
                if level > 0:
                    walk(child, depth + 1)
                    continue
                snod = self.f.read(child, 8)
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"missing SNOD v1 at {child}")
                (nsym,) = struct.unpack_from("<H", snod, 6)
                table = self.f.read(child + 8, nsym * 40)
                for k in range(nsym):
                    name_off, oh_addr = struct.unpack_from("<QQ", table, 40 * k)
                    name = name_at(name_off)
                    if name in links:
                        raise H5Error(f"duplicate link {name!r}")
                    links[name] = oh_addr

        walk(btree, 0)
        return links

    @staticmethod
    def _parse_link_message(body: bytes) -> tuple[str, int | None]:
        version, flags = body[0], body[1]
        if version != 1:
            raise H5Error(f"link message version {version}")
        pos = 2
        link_type = 0
        if flags & 0x08:
            link_type = body[pos]
            pos += 1
        if flags & 0x04:
            pos += 8
        if flags & 0x10:
            pos += 1
        size_len = 1 << (flags & 0x03)
        name_len = int.from_bytes(body[pos : pos + size_len], "little")
        pos += size_len
        name = body[pos : pos + name_len].decode("utf-8")
        pos += name_len
        if link_type == 0:
            (addr,) = struct.unpack_from("<Q", body, pos)
            return name, addr
        return name, None

    def _dense_links(self, heap_addr: int, btree_addr: int) -> dict[str, int]:
        hh = self.f.read(heap_addr, 150)
        if hh[:4] != b"FRHP" or hh[4] != 0:
            raise H5Error(f"fractal heap signature/version mismatch at {heap_addr}")
        heap_id_len, filter_len, hflags, _max_managed = struct.unpack_from("<HHBI", hh, 5)
        if filter_len != 0:
            raise H5Error("filtered fractal heap unsupported")
        pos = 5 + 2 + 2 + 1 + 4 + 8 + 8 + 8 + 8 + 8 + 8 + 8 + 8 + 8 + 8 + 8 + 8
        table_width, start_block, max_direct = struct.unpack_from("<HQQ", hh, pos)
        pos += 18
        max_heap_bits, _start_rows, root_block, cur_rows = struct.unpack_from("<HHQH", hh, pos)
        if cur_rows != 0:
            raise H5Error("fractal heap with indirect root block unsupported")
        offset_bytes = (max_heap_bits + 7) // 8
        length_bytes = min((max_direct - 1).bit_length(), (_max_managed).bit_length())
        length_bytes = (length_bytes + 7) // 8
        db = self.f.read(root_block, 5 + 8 + offset_bytes)
        if db[:4] != b"FHDB" or db[4] != 0:
            raise H5Error(f"fractal heap direct block signature mismatch at {root_block}")
        (owner,) = struct.unpack_from("<Q", db, 5)
        if owner != heap_addr:
            raise H5Error("direct block owner mismatch")
        block = self.f.read(root_block, start_block)

        bh = self.f.read(btree_addr, 38)
        if bh[:4] != b"BTHD" or bh[4] != 0:
            raise H5Error(f"v2 B-tree header mismatch at {btree_addr}")
        btype, _node_size, rec_size, depth = struct.unpack_from("<BIHH", bh, 5)
        if btype != 5:
            raise H5Error(f"v2 B-tree type {btype} != 5 (link name index)")
        if depth != 0:
            raise H5Error("v2 B-tree with internal nodes unsupported")
        root_node, root_records, total_records = struct.unpack_from("<QHQ", bh, 16)
        if root_records != total_records:
            raise H5Error("v2 B-tree record count mismatch")
        leaf = self.f.read(root_node, 6 + root_records * rec_size)
        if leaf[:4] != b"BTLF" or leaf[4] != 0 or leaf[5] != 5:
            raise H5Error(f"v2 B-tree leaf mismatch at {root_node}")
        links: dict[str, int] = {}
        for i in range(root_records):
            rec = leaf[6 + i * rec_size : 6 + (i + 1) * rec_size]
            heap_id = rec[4 : 4 + heap_id_len]
            if (heap_id[0] >> 4) & 0x3 != 0:
                raise H5Error("non-managed fractal heap object unsupported")
            off = int.from_bytes(heap_id[1 : 1 + offset_bytes], "little")
            length = int.from_bytes(heap_id[1 + offset_bytes : 1 + offset_bytes + length_bytes], "little")
            if off + length > len(block):
                raise H5Error("heap object outside root direct block")
            name, addr = self._parse_link_message(block[off : off + length])
            if addr is not None:
                if name in links:
                    raise H5Error(f"duplicate link {name!r}")
                links[name] = addr
        return links

    def group_links(self, address: int) -> dict[str, int]:
        links: dict[str, int] = {}
        found = False
        for mtype, _flags, body in self.object_header(address):
            if mtype == MSG_SYMBOL_TABLE:
                btree, heap = struct.unpack_from("<QQ", body, 0)
                links.update(self._symbol_table_links(btree, heap))
                found = True
            elif mtype == MSG_LINK:
                name, addr = self._parse_link_message(body)
                if addr is not None:
                    links[name] = addr
                found = True
            elif mtype == MSG_LINK_INFO:
                version, flags = body[0], body[1]
                if version != 0:
                    raise H5Error("link info version")
                pos = 2 + (8 if flags & 1 else 0)
                heap_addr, btree_addr = struct.unpack_from("<QQ", body, pos)
                if heap_addr != UNDEF:
                    links.update(self._dense_links(heap_addr, btree_addr))
                found = True
        if not found:
            raise H5Error(f"object at {address} is not a group")
        return links

    def resolve(self, path: str) -> int:
        address = self.root_address
        for part in [p for p in path.split("/") if p]:
            links = self.group_links(address)
            if part not in links:
                raise H5Error(f"link {part!r} not found while resolving {path!r}")
            address = links[part]
        return address

    # -------------------------------------------------------------------- datasets
    @staticmethod
    def _parse_dataspace(body: bytes) -> tuple[tuple[int, ...], tuple[int, ...] | None]:
        version, rank, flags = body[0], body[1], body[2]
        if version == 1:
            pos = 8
        elif version == 2:
            if body[3] == 2:
                raise H5Error("null dataspace")
            pos = 4
        else:
            raise H5Error(f"dataspace version {version}")
        dims = struct.unpack_from(f"<{rank}Q", body, pos)
        pos += 8 * rank
        maxdims = struct.unpack_from(f"<{rank}Q", body, pos) if flags & 1 else None
        return tuple(dims), (tuple(maxdims) if maxdims is not None else None)

    @staticmethod
    def _parse_datatype(body: bytes) -> Datatype:
        cv = body[0]
        type_class, version = cv & 0x0F, cv >> 4
        if version not in (1, 2, 3):
            raise H5Error(f"datatype version {version}")
        bits0 = body[1]
        (size,) = struct.unpack_from("<I", body, 4)
        dt = Datatype(type_class=type_class, size=size, little_endian=not (bits0 & 1))
        if type_class in (0, 4):
            dt.signed = bool(bits0 & 0x08) if type_class == 0 else False
            dt.bit_offset, dt.precision = struct.unpack_from("<HH", body, 8)
        elif type_class == 1:
            dt.bit_offset, dt.precision = struct.unpack_from("<HH", body, 8)
        return dt

    def dataset(self, path: str) -> Dataset:
        address = self.resolve(path)
        shape: tuple[int, ...] | None = None
        maxshape = None
        dtype = None
        layout_class = None
        ds = Dataset(path, address, (), None, None, None)
        for mtype, _flags, body in self.object_header(address):
            ds.message_types.append(mtype)
            if mtype == MSG_DATASPACE:
                shape, maxshape = self._parse_dataspace(body)
            elif mtype == MSG_DATATYPE:
                try:
                    dtype = self._parse_datatype(body)
                except (H5Error, struct.error):
                    dtype = None
            elif mtype == MSG_FILTER:
                ds.has_filters = True
            elif mtype == MSG_LAYOUT:
                if body[0] != 3:
                    raise H5Error(f"layout message version {body[0]} != 3 at {path}")
                layout_class = body[1]
                if layout_class == 0:
                    (csize,) = struct.unpack_from("<H", body, 2)
                    ds.compact_data = body[4 : 4 + csize]
                    ds.data_size = csize
                elif layout_class == 1:
                    ds.data_address, ds.data_size = struct.unpack_from("<QQ", body, 2)
        if shape is None or layout_class is None:
            raise H5Error(f"{path} is not a dataset (missing dataspace or layout)")
        ds.shape, ds.max_shape, ds.dtype, ds.layout_class = shape, maxshape, dtype, layout_class
        return ds

    def read_values(self, path: str):
        from array import array

        ds = self.dataset(path)
        if ds.dtype is None or ds.has_filters:
            raise H5Error(f"{path}: unsupported datatype or filtered storage")
        code = ds.dtype.typecode()
        nbytes = ds.element_count * ds.dtype.size
        if ds.layout_class == 0:
            raw = ds.compact_data or b""
        elif ds.layout_class == 1:
            if ds.data_address == UNDEF:
                raw = b"\x00" * nbytes
            else:
                raw = self.f.read(ds.data_address, ds.data_size)
        else:
            raise H5Error(f"{path}: layout class {ds.layout_class} unsupported")
        if len(raw) != nbytes:
            raise H5Error(f"{path}: storage size {len(raw)} != {nbytes}")
        values = array(code)
        values.frombytes(raw)
        return ds, values

    def read_string(self, path: str) -> str | None:
        ds = self.dataset(path)
        if ds.dtype is None or ds.dtype.type_class != 3:
            return None
        if ds.layout_class == 0:
            raw = ds.compact_data or b""
        elif ds.layout_class == 1:
            raw = self.f.read(ds.data_address, ds.data_size)
        else:
            return None
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
