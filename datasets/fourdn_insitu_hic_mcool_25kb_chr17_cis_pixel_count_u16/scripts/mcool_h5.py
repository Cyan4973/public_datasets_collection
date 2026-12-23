#!/usr/bin/env python3
"""Minimal, strict, standard-library HDF5 reader for 4DN cooler/mcool files.

Copied unchanged from the accepted recipe
``datasets/fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32/scripts/mcool_h5.py``
(only this paragraph was added).  That copy came from ``datasets/cellxgene_kuppe_mi_visium_lognorm_expression_f32/
scripts/h5ad_reader.py`` (itself derived from the DANDI NWB reader and the
ICON ``h5lite.py`` BlockStore).  Additions for this recipe, at the end of the
file: ``chunks_in_range`` (descend a v1 chunk B-tree only into the children
whose key range overlaps a requested element span, so a remote reader touches
a handful of B-tree nodes instead of all of them), ``read_range_1d`` (decode
an element span of a rank-1 chunked dataset through those chunks) and
``read_small_1d`` (whole small datasets, including fixed-length strings such
as ``chroms/name``).  Inherited behaviour:

* superblock version 0 or 1 (version 1 shifts later fields by 4 bytes);
* ``raw`` may be an ``mmap``/``bytes`` of a complete local file or a
  ``BlockStore``: a read-only view of a remote file backed by locally cached,
  aligned byte blocks.  Touching a block that was not fetched raises
  ``MissingBlock`` so that ``download.sh`` can fetch exactly the blocks the
  parser needs with curl; the parser never touches the network;
* ``read_1d`` decodes a rank-1 chunked dataset (little-endian IEEE float32,
  or little-endian signed/unsigned 32/64-bit integers) through a filter
  pipeline of deflate (id 1) optionally preceded by shuffle (id 2).
  Fletcher32 (id 3), szip, nbit, scaleoffset and third-party filters are
  rejected, never skipped.

Scope: 8-byte offsets and lengths, version-1 object headers with
continuation blocks, old-style symbol-table groups (v1 group B-tree, SNOD
nodes, local heap), simple dataspaces, attributes (numeric, fixed-length and
variable-length strings via the global heap), Data Layout v3 (compact,
contiguous, chunked with a v1 chunk B-tree).  Anything else raises
``H5Error`` instead of guessing.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEFINED_ADDRESS = 0xFFFFFFFFFFFFFFFF

MSG_NIL = 0x00
MSG_DATASPACE = 0x01
MSG_LINK_INFO = 0x02
MSG_DATATYPE = 0x03
MSG_FILL_OLD = 0x04
MSG_FILL = 0x05
MSG_LINK = 0x06
MSG_LAYOUT = 0x08
MSG_GROUP_INFO = 0x0A
MSG_FILTER = 0x0B
MSG_ATTRIBUTE = 0x0C
MSG_CONTINUATION = 0x10
MSG_SYMBOL_TABLE = 0x11

FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2

# H5T_IEEE_F32LE datatype message: class 1 (float) version 1, little-endian,
# IEEE normalization, sign bit 31, size 4, offset 0, precision 32, exponent at
# bit 23 size 8, mantissa at bit 0 size 23, bias 127.
H5T_IEEE_F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")


class H5Error(ValueError):
    """Malformed or out-of-scope HDF5 structure."""


class MissingBlock(Exception):
    """A block of the remote file has not been fetched yet."""

    def __init__(self, index: int) -> None:
        super().__init__(f"missing block {index}")
        self.index = index


class BlockStore:
    """Read-only view of a remote file backed by locally cached aligned blocks.

    Block ``i`` covers bytes ``[i * block_size, min(size, (i + 1) * block_size))``
    and lives at ``<directory>/blk_<i:06d>.bin``.  Supports ``len()`` and
    contiguous slicing, which is all ``H5File`` needs.  ``used`` records every
    block index the parser touched.
    """

    def __init__(self, directory, size: int, block_size: int) -> None:
        self.directory = Path(directory)
        self.size = int(size)
        self.block_size = int(block_size)
        self.cache: dict[int, bytes] = {}
        self.used: set[int] = set()

    def __len__(self) -> int:
        return self.size

    def block_span(self, index: int) -> tuple[int, int]:
        start = index * self.block_size
        if index < 0 or start >= self.size:
            raise H5Error(f"block {index} outside file of {self.size} bytes")
        return start, min(self.size, start + self.block_size)

    def block_path(self, index: int) -> Path:
        return self.directory / f"blk_{index:06d}.bin"

    def block(self, index: int) -> bytes:
        data = self.cache.get(index)
        if data is None:
            path = self.block_path(index)
            if not path.is_file():
                raise MissingBlock(index)
            data = path.read_bytes()
            start, end = self.block_span(index)
            if len(data) != end - start:
                raise H5Error(f"cached block {path} has {len(data)} bytes, expected {end - start}")
            self.cache[index] = data
        self.used.add(index)
        return data

    def blocks_for(self, offset: int, length: int) -> range:
        if length <= 0:
            return range(0)
        return range(offset // self.block_size, (offset + length - 1) // self.block_size + 1)

    def __getitem__(self, item):
        if not isinstance(item, slice) or item.step not in (None, 1):
            raise TypeError("BlockStore supports contiguous slices only")
        start = 0 if item.start is None else int(item.start)
        stop = self.size if item.stop is None else min(int(item.stop), self.size)
        if start < 0:
            raise H5Error(f"bad slice {start}:{stop}")
        out = bytearray()
        position = start
        while position < stop:
            index = position // self.block_size
            data = self.block(index)
            offset = position - index * self.block_size
            take = min(stop - position, len(data) - offset)
            out += data[offset:offset + take]
            position += take
        return bytes(out)


def u8(raw, offset: int) -> int:
    return raw[offset : offset + 1][0]


def u16(raw, offset: int) -> int:
    return struct.unpack("<H", raw[offset : offset + 2])[0]


def u32(raw, offset: int) -> int:
    return struct.unpack("<I", raw[offset : offset + 4])[0]


def u64(raw, offset: int) -> int:
    return struct.unpack("<Q", raw[offset : offset + 8])[0]


def pad8(value: int) -> int:
    return (value + 7) & ~7


class H5File:
    def __init__(self, raw, expected_size: int | None = None) -> None:
        self.raw = raw
        self.size = len(raw)
        if expected_size is not None and self.size != expected_size:
            raise H5Error(f"file size {self.size} != expected {expected_size}")
        head = raw[0:100]
        if len(head) < 100 or head[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature")
        if head[8] not in (0, 1):
            raise H5Error(f"unsupported superblock version {head[8]}")
        if head[13] != 8 or head[14] != 8:
            raise H5Error("expected 8-byte offsets and lengths")
        # Version 1 inserts the indexed-storage K (2 bytes) + 2 reserved bytes
        # after the consistency flags; every later field moves by 4.
        shift = 4 if head[8] == 1 else 0
        self.superblock_version = head[8]
        if u64(head, 24 + shift) != 0:
            raise H5Error("nonzero HDF5 base address")
        eof = u64(head, 40 + shift)
        if eof != self.size:
            raise H5Error(f"HDF5 end-of-file address {eof} != file size {self.size}")
        self.root_header = u64(head, 64 + shift)
        self.root_btree = u64(head, 80 + shift)
        self.root_heap = u64(head, 88 + shift)
        self.metadata_reads = 0

    # ------------------------------------------------------------------ io
    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise H5Error(f"read out of range: offset={offset} length={length} size={self.size}")
        data = self.raw[offset : offset + length]
        if len(data) != length:
            raise H5Error(f"short read at {offset}")
        self.metadata_reads += 1
        return bytes(data)

    # ------------------------------------------------------- object header
    def messages(self, address: int) -> list[tuple[int, int, bytes]]:
        """Return (type, flags, payload) for every message of a v1 object header."""
        prefix = self.read(address, 16)
        if prefix[:4] == b"OHDR":
            raise H5Error(f"version-2 object header at {address} is out of scope")
        if prefix[0] != 1:
            raise H5Error(f"unsupported object header version {prefix[0]} at {address}")
        total = u16(prefix, 2)
        blocks = [(address + 16, u32(prefix, 8))]
        found: list[tuple[int, int, bytes]] = []
        seen_blocks: set[int] = set()
        while blocks:
            start, length = blocks.pop(0)
            if start in seen_blocks:
                raise H5Error(f"cyclic object-header continuation at {start}")
            seen_blocks.add(start)
            block = self.read(start, length)
            cursor = 0
            while cursor + 8 <= length:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, cursor)
                body_start = cursor + 8
                body_end = body_start + msize
                if body_end > length:
                    raise H5Error(f"object-header message overruns block at {start + cursor}")
                payload = block[body_start:body_end]
                found.append((mtype, mflags, payload))
                if mtype == MSG_CONTINUATION:
                    blocks.append((u64(payload, 0), u64(payload, 8)))
                cursor = body_end
        if len(found) != total:
            raise H5Error(f"object header at {address}: expected {total} messages, parsed {len(found)}")
        return found

    @staticmethod
    def only(messages: list[tuple[int, int, bytes]], mtype: int) -> tuple[int, bytes]:
        hits = [(flags, payload) for kind, flags, payload in messages if kind == mtype]
        if len(hits) != 1:
            raise H5Error(f"expected exactly one message of type {mtype:#x}, found {len(hits)}")
        return hits[0]

    # --------------------------------------------------------------- groups
    def _heap_data(self, heap: int) -> tuple[int, int]:
        header = self.read(heap, 32)
        if header[:4] != b"HEAP" or header[4] != 0:
            raise H5Error(f"bad local heap at {heap}")
        return u64(header, 24), u64(header, 8)

    def _heap_name(self, data_address: int, data_size: int, offset: int) -> str:
        if offset >= data_size:
            raise H5Error("link name offset beyond local heap")
        window = self.read(data_address + offset, min(1024, data_size - offset))
        end = window.find(b"\0")
        if end < 0:
            raise H5Error("unterminated link name in local heap")
        return window[:end].decode("utf-8")

    def _group_btree(self, node: int, heap_data: int, heap_size: int, links: dict[str, int],
                     visited: set[int], expected_level: int | None) -> None:
        if node in visited:
            raise H5Error(f"cyclic group B-tree at {node}")
        visited.add(node)
        header = self.read(node, 24)
        if header[:4] != b"TREE" or header[4] != 0:
            raise H5Error(f"bad group B-tree node at {node}")
        level = header[5]
        if expected_level is not None and level != expected_level:
            raise H5Error(f"group B-tree level mismatch at {node}")
        entries = u16(header, 6)
        body = self.read(node + 24, entries * 16 + 8)
        for index in range(entries):
            child = u64(body, index * 16 + 8)
            if level:
                self._group_btree(child, heap_data, heap_size, links, visited, level - 1)
                continue
            snod = self.read(child, 8)
            if snod[:4] != b"SNOD" or snod[4] != 1:
                raise H5Error(f"bad symbol-table node at {child}")
            count = u16(snod, 6)
            table = self.read(child + 8, count * 40)
            for symbol in range(count):
                entry = symbol * 40
                name = self._heap_name(heap_data, heap_size, u64(table, entry))
                if name in links:
                    raise H5Error(f"duplicate link name {name!r}")
                cache_type = u32(table, entry + 16)
                if cache_type == 2:
                    links[name] = None  # soft link; never followed by this reader
                else:
                    links[name] = u64(table, entry + 8)

    def group_links(self, header_address: int) -> dict[str, int]:
        if header_address == self.root_header:
            btree, heap = self.root_btree, self.root_heap
        else:
            messages = self.messages(header_address)
            if any(kind in (MSG_LINK, MSG_LINK_INFO) for kind, _, _ in messages):
                raise H5Error("new-style (link-message) groups are out of scope")
            _, payload = self.only(messages, MSG_SYMBOL_TABLE)
            btree, heap = u64(payload, 0), u64(payload, 8)
        heap_data, heap_size = self._heap_data(heap)
        links: dict[str, int] = {}
        self._group_btree(btree, heap_data, heap_size, links, set(), None)
        return links

    def resolve(self, path: str) -> int:
        address = self.root_header
        for part in [piece for piece in path.split("/") if piece]:
            links = self.group_links(address)
            if part not in links:
                raise H5Error(f"missing HDF5 link {part!r} in path {path!r}; have {sorted(links)}")
            if links[part] is None:
                raise H5Error(f"HDF5 link {part!r} in path {path!r} is a soft link")
            address = links[part]
        return address

    def is_group(self, header_address: int) -> bool:
        if header_address == self.root_header:
            return True
        return any(kind == MSG_SYMBOL_TABLE for kind, _, _ in self.messages(header_address))

    def scalar_string(self, header_address: int) -> str:
        """Value of a scalar variable-length or fixed-length string dataset."""
        info = self.dataset(header_address)
        dtype = info["datatype"]
        if info["shape"] != ():
            raise H5Error("string dataset is not scalar")
        if info["layout_class"] == 1:
            data = self.read(int(info["contiguous_address"]), int(info["contiguous_size"]))
        elif info["layout_class"] == 0:
            data = bytes(info["compact_data"])
        else:
            raise H5Error("chunked string dataset is out of scope")
        value = self._decode_attribute_value(dtype, (), data)
        if not isinstance(value, str):
            raise H5Error("dataset is not a string")
        return value

    # ---------------------------------------------------------- dataspace
    @staticmethod
    def dataspace(payload: bytes) -> tuple[int, ...]:
        version, rank, flags = payload[0], payload[1], payload[2]
        if version == 1:
            cursor = 8
        elif version == 2:
            if payload[3] == 2:
                raise H5Error("null dataspace")
            cursor = 4
        else:
            raise H5Error(f"unsupported dataspace version {version}")
        dims = struct.unpack_from("<" + "Q" * rank, payload, cursor)
        if flags & 1:
            maxdims = struct.unpack_from("<" + "Q" * rank, payload, cursor + 8 * rank)
            for dim, maxdim in zip(dims, maxdims):
                if maxdim != UNDEFINED_ADDRESS and maxdim < dim:
                    raise H5Error("dataspace max dimension below current dimension")
        return tuple(dims)

    # ---------------------------------------------------------- attributes
    def _global_heap_object(self, collection: int, index: int) -> bytes:
        header = self.read(collection, 16)
        if header[:4] != b"GCOL" or header[4] != 1:
            raise H5Error(f"bad global heap collection at {collection}")
        size = u64(header, 8)
        body = self.read(collection, size)
        cursor = 16
        while cursor + 16 <= size:
            obj_index = u16(body, cursor)
            obj_size = u64(body, cursor + 8)
            if obj_index == 0:
                break
            if obj_index == index:
                return body[cursor + 16 : cursor + 16 + obj_size]
            cursor += 16 + pad8(obj_size)
        raise H5Error(f"global heap object {index} not found in {collection}")

    def _decode_attribute_value(self, dtype: bytes, dims: tuple[int, ...], data: bytes):
        count = 1
        for dim in dims:
            count *= dim
        klass = dtype[0] & 0x0F
        bits0 = dtype[1]
        size = u32(dtype, 4)
        if klass == 0:  # fixed-point
            if bits0 & 1:
                raise H5Error("big-endian integer attribute")
            signed = bool(bits0 & 0x08)
            code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
            code = code if signed else code.upper()
            values = list(struct.unpack_from("<" + code * count, data, 0))
        elif klass == 1:  # floating point
            if bits0 & 1:
                raise H5Error("big-endian float attribute")
            code = {4: "f", 8: "d"}[size]
            values = list(struct.unpack_from("<" + code * count, data, 0))
        elif klass == 3:  # fixed-length string
            values = [
                data[i * size : (i + 1) * size].split(b"\0", 1)[0].decode("utf-8")
                for i in range(count)
            ]
        elif klass == 9:  # variable-length
            if (bits0 & 0x0F) != 1:
                raise H5Error("variable-length sequence attribute is out of scope")
            values = []
            for i in range(count):
                length, collection, index = struct.unpack_from("<IQI", data, i * 16)
                if length == 0:
                    values.append("")
                    continue
                blob = self._global_heap_object(collection, index)
                values.append(blob[:length].decode("utf-8"))
        else:
            return None
        return values[0] if not dims else values

    def attributes(self, messages: list[tuple[int, int, bytes]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for kind, flags, payload in messages:
            if kind != MSG_ATTRIBUTE:
                continue
            version = payload[0]
            name_size, dtype_size, space_size = struct.unpack_from("<HHH", payload, 2)
            if version == 1:
                cursor = 8
                name = payload[cursor : cursor + name_size]
                cursor += pad8(name_size)
                dtype = payload[cursor : cursor + dtype_size]
                cursor += pad8(dtype_size)
                space = payload[cursor : cursor + space_size]
                cursor += pad8(space_size)
            elif version in (2, 3):
                cursor = 8 if version == 2 else 9
                if payload[1] & 0x03:
                    continue  # shared datatype/dataspace: not needed here
                name = payload[cursor : cursor + name_size]
                cursor += name_size
                dtype = payload[cursor : cursor + dtype_size]
                cursor += dtype_size
                space = payload[cursor : cursor + space_size]
                cursor += space_size
            else:
                raise H5Error(f"unsupported attribute message version {version}")
            key = name.split(b"\0", 1)[0].decode("utf-8")
            if space[0] == 1:
                rank = space[1]
                dims = tuple(struct.unpack_from("<" + "Q" * rank, space, 8))
            elif space[0] == 2:
                if space[3] == 0:
                    dims = ()
                elif space[3] == 2:
                    result[key] = None
                    continue
                else:
                    rank = space[1]
                    dims = tuple(struct.unpack_from("<" + "Q" * rank, space, 4))
            else:
                raise H5Error(f"unsupported attribute dataspace version {space[0]}")
            result[key] = self._decode_attribute_value(dtype, dims, payload[cursor:])
        return result

    # ------------------------------------------------------------ datasets
    def dataset(self, header_address: int) -> dict[str, object]:
        messages = self.messages(header_address)
        space_flags, space = self.only(messages, MSG_DATASPACE)
        dtype_flags, dtype = self.only(messages, MSG_DATATYPE)
        layout_flags, layout = self.only(messages, MSG_LAYOUT)
        if (space_flags | dtype_flags | layout_flags) & 0x02:
            raise H5Error("shared dataspace/datatype/layout message is out of scope")
        shape = self.dataspace(space)
        filters: list[tuple[int, int, tuple[int, ...]]] = []
        filter_messages = [payload for kind, _, payload in messages if kind == MSG_FILTER]
        if len(filter_messages) > 1:
            raise H5Error("multiple filter pipeline messages")
        if filter_messages:
            filters = self.filter_pipeline(filter_messages[0])
        info: dict[str, object] = {
            "shape": shape,
            "datatype": dtype,
            "filters": filters,
            "attributes": self.attributes(messages),
        }
        version = layout[0]
        if version != 3:
            raise H5Error(f"unsupported layout message version {version}")
        layout_class = layout[1]
        info["layout_class"] = layout_class
        if layout_class == 2:
            dimensionality = layout[2]
            info["chunk_btree"] = u64(layout, 3)
            sizes = struct.unpack_from("<" + "I" * dimensionality, layout, 11)
            info["chunk_shape"] = tuple(sizes[:-1])
            info["element_size"] = sizes[-1]
            if dimensionality != len(shape) + 1:
                raise H5Error("chunk dimensionality does not match dataspace rank")
        elif layout_class == 1:
            info["contiguous_address"] = u64(layout, 2)
            info["contiguous_size"] = u64(layout, 10)
        elif layout_class == 0:
            size = u16(layout, 2)
            info["compact_data"] = layout[4 : 4 + size]
        else:
            raise H5Error(f"unknown layout class {layout_class}")
        return info

    @staticmethod
    def filter_pipeline(payload: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
        version, count = payload[0], payload[1]
        filters = []
        if version == 1:
            cursor = 8
        elif version == 2:
            cursor = 2
        else:
            raise H5Error(f"unsupported filter pipeline version {version}")
        for _ in range(count):
            filter_id = u16(payload, cursor)
            cursor += 2
            name_length = 0
            if version == 1 or filter_id >= 256:
                name_length = u16(payload, cursor)
                cursor += 2
            flags, nvalues = struct.unpack_from("<HH", payload, cursor)
            cursor += 4
            cursor += pad8(name_length) if version == 1 else name_length
            values = struct.unpack_from("<" + "I" * nvalues, payload, cursor)
            cursor += 4 * nvalues
            if version == 1 and nvalues % 2:
                cursor += 4
            filters.append((filter_id, flags, tuple(values)))
        return filters

    def chunks(self, btree: int, rank: int) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        visited: set[int] = set()
        key_size = 8 + 8 * (rank + 1)

        def visit(node: int, expected_level: int | None) -> None:
            if node in visited:
                raise H5Error(f"cyclic chunk B-tree at {node}")
            visited.add(node)
            header = self.read(node, 24)
            if header[:4] != b"TREE" or header[4] != 1:
                raise H5Error(f"bad raw-data chunk B-tree node at {node}")
            level = header[5]
            if expected_level is not None and level != expected_level:
                raise H5Error(f"chunk B-tree level mismatch at {node}")
            entries = u16(header, 6)
            body = self.read(node + 24, entries * (key_size + 8) + key_size)
            for index in range(entries):
                base = index * (key_size + 8)
                stored, mask = struct.unpack_from("<II", body, base)
                offsets = struct.unpack_from("<" + "Q" * (rank + 1), body, base + 8)
                child = u64(body, base + key_size)
                if level:
                    visit(child, level - 1)
                else:
                    out.append({"offsets": tuple(offsets), "address": child,
                                "stored_bytes": stored, "filter_mask": mask})

        visit(btree, None)
        return out


# ---------------------------------------------------------------- 1-D data
_INT_CODES = {(4, True): "i", (4, False): "I", (8, True): "q", (8, False): "Q"}


def element_format(dtype: bytes) -> str:
    """struct code of a little-endian float32 or 32/64-bit integer datatype."""
    dtype = bytes(dtype)
    klass, version = dtype[0] & 0x0F, dtype[0] >> 4
    if version != 1:
        raise H5Error(f"unsupported datatype message version {version}")
    size = u32(dtype, 4)
    if klass == 1:
        if dtype[: len(H5T_IEEE_F32LE)] != H5T_IEEE_F32LE or any(dtype[len(H5T_IEEE_F32LE):]):
            raise H5Error(f"float dataset is not H5T_IEEE_F32LE: {dtype.hex()}")
        return "f"
    if klass == 0:
        bits = dtype[1]
        if bits & 0x01:
            raise H5Error("big-endian integer dataset")
        offset, precision = struct.unpack_from("<HH", dtype, 8)
        if offset != 0 or precision != 8 * size:
            raise H5Error(f"integer dataset with bit offset {offset} precision {precision}")
        code = _INT_CODES.get((size, bool(bits & 0x08)))
        if code is None:
            raise H5Error(f"unsupported integer size {size}")
        return code
    raise H5Error(f"unsupported datatype class {klass}")


def validate_filters(filters) -> bool:
    """Accept [deflate] or [shuffle, deflate]; return whether shuffle is on."""
    ids = [fid for fid, _, _ in filters]
    if ids == [FILTER_DEFLATE]:
        shuffle = False
    elif ids == [FILTER_SHUFFLE, FILTER_DEFLATE]:
        shuffle = True
    else:
        raise H5Error(f"filter pipeline {filters} is out of scope (need deflate, optionally after shuffle)")
    for fid, flags, values in filters:
        if fid == FILTER_DEFLATE and (len(values) != 1 or not 0 <= values[0] <= 9):
            raise H5Error(f"bad deflate parameters {values}")
    return shuffle


def unshuffle(data: bytes, element: int) -> bytes:
    """Invert the HDF5 byte-shuffle filter (whole elements only; HDF5 leaves
    a trailing partial element unshuffled)."""
    if element <= 1:
        return data
    count = len(data) // element
    body = count * element
    out = bytearray(len(data))
    for lane in range(element):
        out[lane:body:element] = data[lane * count:(lane + 1) * count]
    out[body:] = data[body:]
    return bytes(out)


def chunk_plan(h5: H5File, info: dict) -> list[dict]:
    """Validated, offset-sorted chunk list of a rank-1 chunked dataset."""
    shape = tuple(info["shape"])
    if len(shape) != 1:
        raise H5Error(f"expected a rank-1 dataspace, got {shape}")
    if info.get("layout_class") != 2:
        raise H5Error("dataset is not chunked")
    (chunk,) = tuple(info["chunk_shape"])
    if chunk <= 0:
        raise H5Error("zero chunk size")
    chunks = h5.chunks(int(info["chunk_btree"]), 1)
    expected = [(o, 0) for o in range(0, shape[0], chunk)]
    got = sorted(tuple(item["offsets"]) for item in chunks)
    if got != expected:
        raise H5Error(f"chunk grid mismatch: {len(got)} chunks vs {len(expected)} expected")
    for item in chunks:
        if int(item["filter_mask"]) != 0:
            raise H5Error("chunk skipped a filter (nonzero filter mask)")
        if int(item["stored_bytes"]) <= 0:
            raise H5Error("empty stored chunk")
    return sorted(chunks, key=lambda entry: entry["offsets"])


def read_1d(h5: H5File, info: dict) -> tuple[str, bytes]:
    """Return (struct code, logical little-endian bytes) of a rank-1 dataset."""
    code = element_format(info["datatype"])
    element = struct.calcsize(code)
    if int(info["element_size"]) != element:
        raise H5Error(f"chunk element size {info['element_size']} != datatype size {element}")
    shuffle = validate_filters(info["filters"])
    (count,) = tuple(info["shape"])
    (chunk,) = tuple(info["chunk_shape"])
    out = bytearray()
    for item in chunk_plan(h5, info):
        data = inflate_exact(h5.read(int(item["address"]), int(item["stored_bytes"])), chunk * element)
        if shuffle:
            data = unshuffle(data, element)
        out += data
    del out[count * element:]
    return code, bytes(out)


def inflate_exact(payload: bytes, expected_length: int) -> bytes:
    """zlib-decompress one deflate-filtered chunk and require exact framing."""
    decompressor = zlib.decompressobj()
    try:
        data = decompressor.decompress(payload)
        data += decompressor.flush()
    except zlib.error as exc:
        raise H5Error(f"corrupt deflate chunk: {exc}") from exc
    if not decompressor.eof:
        raise H5Error("deflate stream did not terminate")
    if decompressor.unused_data.strip(b"\0"):
        raise H5Error("unexpected trailing bytes after deflate stream")
    if len(data) != expected_length:
        raise H5Error(f"inflated length {len(data)} != expected {expected_length}")
    return data


# ------------------------------------------------- cooler-specific additions
def chunks_in_range(h5: H5File, info: dict, first: int, stop: int) -> list[dict]:
    """Chunks of a rank-1 chunked dataset that hold elements [first, stop).

    Walks the v1 raw-data chunk B-tree from the root and descends into child
    ``i`` only when its key range ``[key_i, key_{i+1})`` can overlap the
    requested chunk offsets (the last child of a node is bounded by its
    parent).  The result must be exactly the contiguous chunk grid covering
    the span, with no filter mask and a positive stored size, else H5Error.
    """
    shape = tuple(info["shape"])
    if len(shape) != 1 or info.get("layout_class") != 2:
        raise H5Error("expected a rank-1 chunked dataset")
    (count,) = shape
    (chunk,) = tuple(info["chunk_shape"])
    if not 0 <= first < stop <= count or chunk <= 0:
        raise H5Error(f"bad element span [{first}, {stop}) of {count} (chunk {chunk})")
    lo = (first // chunk) * chunk
    hi = ((stop - 1) // chunk) * chunk  # offset of the last needed chunk
    key_size = 8 + 8 * 2
    out: list[dict] = []
    visited: set[int] = set()

    def visit(node: int, expected_level: int | None) -> None:
        if node in visited:
            raise H5Error(f"cyclic chunk B-tree at {node}")
        visited.add(node)
        header = h5.read(node, 24)
        if header[:4] != b"TREE" or header[4] != 1:
            raise H5Error(f"bad raw-data chunk B-tree node at {node}")
        level = header[5]
        if expected_level is not None and level != expected_level:
            raise H5Error(f"chunk B-tree level mismatch at {node}")
        entries = u16(header, 6)
        if entries == 0:
            raise H5Error(f"empty chunk B-tree node at {node}")
        body = h5.read(node + 24, entries * (key_size + 8) + key_size)
        keys = []
        for index in range(entries):
            base = index * (key_size + 8)
            stored, mask, off0, off1 = struct.unpack_from("<IIQQ", body, base)
            child = u64(body, base + key_size)
            keys.append((stored, mask, off0, off1, child))
        for index, (stored, mask, off0, off1, child) in enumerate(keys):
            if index and off0 <= keys[index - 1][2]:
                raise H5Error(f"chunk B-tree keys not increasing at {node}")
            if level:
                upper = keys[index + 1][2] if index + 1 < entries else None
                if off0 <= hi and (upper is None or upper > lo):
                    visit(child, level - 1)
            elif lo <= off0 <= hi:
                if off1 != 0:
                    raise H5Error("nonzero element-dimension chunk key")
                out.append({"offsets": (off0, off1), "address": child,
                            "stored_bytes": stored, "filter_mask": mask})

    visit(int(info["chunk_btree"]), None)
    out.sort(key=lambda entry: entry["offsets"])
    got = [entry["offsets"][0] for entry in out]
    if got != list(range(lo, hi + 1, chunk)):
        raise H5Error(f"chunk span [{lo}, {hi}] incomplete: {len(got)} chunks found")
    for item in out:
        if int(item["filter_mask"]) != 0:
            raise H5Error("chunk skipped a filter (nonzero filter mask)")
        if int(item["stored_bytes"]) <= 0:
            raise H5Error("empty stored chunk")
    return out


def decode_chunk(h5: H5File, info: dict, item: dict) -> bytes:
    element = int(info["element_size"])
    (chunk,) = tuple(info["chunk_shape"])
    shuffle = validate_filters(info["filters"])
    data = inflate_exact(h5.read(int(item["address"]), int(item["stored_bytes"])), chunk * element)
    return unshuffle(data, element) if shuffle else data


def read_range_1d(h5: H5File, info: dict, first: int, stop: int) -> tuple[str, bytes]:
    """(struct code, little-endian bytes) of elements [first, stop) of a
    rank-1 chunked integer/float dataset, decoded only from the covering chunks."""
    code = element_format(info["datatype"])
    element = struct.calcsize(code)
    if int(info["element_size"]) != element:
        raise H5Error(f"chunk element size {info['element_size']} != datatype size {element}")
    (chunk,) = tuple(info["chunk_shape"])
    items = chunks_in_range(h5, info, first, stop)
    base = int(items[0]["offsets"][0])
    out = bytearray()
    for item in items:
        out += decode_chunk(h5, info, item)
    (count,) = tuple(info["shape"])
    begin = (first - base) * element
    return code, bytes(out[begin:begin + (stop - first) * element])


def read_small_1d(h5: H5File, info: dict):
    """Whole rank-1 chunked dataset as a list: integers/floats via
    ``element_format``, fixed-length strings (class 3, NUL-padded) as str."""
    dtype = bytes(info["datatype"])
    (count,) = tuple(info["shape"])
    element = int(info["element_size"])
    out = bytearray()
    for item in chunk_plan(h5, info):
        out += decode_chunk(h5, info, item)
    del out[count * element:]
    if dtype[0] & 0x0F == 3:
        if u32(dtype, 4) != element:
            raise H5Error("fixed-length string size mismatch")
        return [bytes(out[i * element:(i + 1) * element]).split(b"\0", 1)[0].decode("ascii") for i in range(count)]
    code = element_format(dtype)
    if struct.calcsize(code) != element:
        raise H5Error("element size mismatch")
    return list(struct.unpack("<" + code * count, bytes(out)))
