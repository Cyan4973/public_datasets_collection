#!/usr/bin/env python3
"""Minimal, strict, standard-library reader for CoreNEURON SONATA spike reports (spikes.h5).

Adapted from the accepted dandi_000021_allen_npx_unit_spike_times_f64 recipe's
reader (nwb_hdf5.py): same superblock-v0 / v1-object-header / symbol-table
group walk, with the chunked-dataset code removed (chunked or filtered
timestamps are rejected, never decoded) and decoding of enum attributes added
(SONATA's ``sorting`` attribute is an H5T_ENUM {none, by_id, by_time} over u8).

Scope, anything else raises ``ValueError``: superblock version 0 with 8-byte
offsets/lengths, version-1 object headers (continuations allowed), symbol-table
groups (v1 group B-trees, SNOD nodes, local heaps), simple dataspaces,
attributes of class fixed-point, float, fixed/variable-length string and enum,
and datasets with contiguous (or empty) layout.
"""

from __future__ import annotations

import struct

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEFINED_ADDRESS = 0xFFFFFFFFFFFFFFFF

MSG_DATASPACE = 0x01
MSG_LINK_INFO = 0x02
MSG_DATATYPE = 0x03
MSG_LINK = 0x06
MSG_LAYOUT = 0x08
MSG_FILTER = 0x0B
MSG_ATTRIBUTE = 0x0C
MSG_CONTINUATION = 0x10
MSG_SYMBOL_TABLE = 0x11

# H5T_IEEE_F64LE datatype message (class 1 v1, LE, sign bit 63, size 8,
# precision 64, exponent at bit 52 size 11, mantissa 52 bits, bias 1023).
H5T_IEEE_F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
# H5T_STD_U64LE datatype message (class 0 v1, LE, unsigned, size 8, precision 64).
H5T_STD_U64LE = bytes.fromhex("10000000080000000000400000000000")

SONATA_SORTING = ("none", "by_id", "by_time")


def u16(raw, offset: int) -> int:
    return struct.unpack("<H", raw[offset : offset + 2])[0]


def u32(raw, offset: int) -> int:
    return struct.unpack("<I", raw[offset : offset + 4])[0]


def u64(raw, offset: int) -> int:
    return struct.unpack("<Q", raw[offset : offset + 8])[0]


def pad8(value: int) -> int:
    return (value + 7) & ~7


class H5File:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.size = len(raw)
        head = raw[0:96]
        if len(head) < 96 or head[:8] != HDF5_SIGNATURE:
            raise ValueError("missing HDF5 signature")
        if head[8] != 0:
            raise ValueError(f"unsupported superblock version {head[8]}")
        if head[13] != 8 or head[14] != 8:
            raise ValueError("expected 8-byte offsets and lengths")
        if u64(head, 24) != 0:
            raise ValueError("nonzero HDF5 base address")
        eof = u64(head, 40)
        if eof != self.size:
            raise ValueError(f"HDF5 end-of-file address {eof} != file size {self.size}")
        self.root_header = u64(head, 64)
        self.root_btree = u64(head, 80)
        self.root_heap = u64(head, 88)

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise ValueError(f"read out of range: offset={offset} length={length} size={self.size}")
        return bytes(self.raw[offset : offset + length])

    # ------------------------------------------------------- object header
    def messages(self, address: int) -> list[tuple[int, int, bytes]]:
        prefix = self.read(address, 16)
        if prefix[:4] == b"OHDR":
            raise ValueError(f"version-2 object header at {address} is out of scope")
        if prefix[0] != 1:
            raise ValueError(f"unsupported object header version {prefix[0]} at {address}")
        total = u16(prefix, 2)
        blocks = [(address + 16, u32(prefix, 8))]
        found: list[tuple[int, int, bytes]] = []
        seen: set[int] = set()
        while blocks:
            start, length = blocks.pop(0)
            if start in seen:
                raise ValueError(f"cyclic object-header continuation at {start}")
            seen.add(start)
            block = self.read(start, length)
            cursor = 0
            while cursor + 8 <= length:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, cursor)
                body_end = cursor + 8 + msize
                if body_end > length:
                    raise ValueError(f"object-header message overruns block at {start + cursor}")
                payload = block[cursor + 8 : body_end]
                found.append((mtype, mflags, payload))
                if mtype == MSG_CONTINUATION:
                    blocks.append((u64(payload, 0), u64(payload, 8)))
                cursor = body_end
        if len(found) != total:
            raise ValueError(f"object header at {address}: expected {total} messages, parsed {len(found)}")
        return found

    @staticmethod
    def only(messages, mtype: int) -> tuple[int, bytes]:
        hits = [(flags, payload) for kind, flags, payload in messages if kind == mtype]
        if len(hits) != 1:
            raise ValueError(f"expected exactly one message of type {mtype:#x}, found {len(hits)}")
        return hits[0]

    # --------------------------------------------------------------- groups
    def _heap(self, heap: int) -> tuple[int, int]:
        header = self.read(heap, 32)
        if header[:4] != b"HEAP" or header[4] != 0:
            raise ValueError(f"bad local heap at {heap}")
        return u64(header, 24), u64(header, 8)

    def _heap_name(self, data_address: int, data_size: int, offset: int) -> str:
        if offset >= data_size:
            raise ValueError("link name offset beyond local heap")
        window = self.read(data_address + offset, min(1024, data_size - offset))
        end = window.find(b"\0")
        if end < 0:
            raise ValueError("unterminated link name in local heap")
        return window[:end].decode("utf-8")

    def _group_btree(self, node, heap_data, heap_size, links, visited, expected_level) -> None:
        if node in visited:
            raise ValueError(f"cyclic group B-tree at {node}")
        visited.add(node)
        header = self.read(node, 24)
        if header[:4] != b"TREE" or header[4] != 0:
            raise ValueError(f"bad group B-tree node at {node}")
        level = header[5]
        if expected_level is not None and level != expected_level:
            raise ValueError(f"group B-tree level mismatch at {node}")
        entries = u16(header, 6)
        body = self.read(node + 24, entries * 16 + 8)
        for index in range(entries):
            child = u64(body, index * 16 + 8)
            if level:
                self._group_btree(child, heap_data, heap_size, links, visited, level - 1)
                continue
            snod = self.read(child, 8)
            if snod[:4] != b"SNOD" or snod[4] != 1:
                raise ValueError(f"bad symbol-table node at {child}")
            count = u16(snod, 6)
            table = self.read(child + 8, count * 40)
            for symbol in range(count):
                entry = symbol * 40
                name = self._heap_name(heap_data, heap_size, u64(table, entry))
                if name in links:
                    raise ValueError(f"duplicate link name {name!r}")
                if u32(table, entry + 16) == 2:
                    raise ValueError(f"soft link {name!r} is out of scope")
                links[name] = u64(table, entry + 8)

    def group_links(self, header_address: int) -> dict[str, int]:
        if header_address == self.root_header:
            btree, heap = self.root_btree, self.root_heap
        else:
            msgs = self.messages(header_address)
            if any(kind in (MSG_LINK, MSG_LINK_INFO) for kind, _, _ in msgs):
                raise ValueError("new-style (link-message) groups are out of scope")
            _, payload = self.only(msgs, MSG_SYMBOL_TABLE)
            btree, heap = u64(payload, 0), u64(payload, 8)
        heap_data, heap_size = self._heap(heap)
        links: dict[str, int] = {}
        self._group_btree(btree, heap_data, heap_size, links, set(), None)
        return links

    def is_group(self, header_address: int) -> bool:
        if header_address == self.root_header:
            return True
        return any(kind == MSG_SYMBOL_TABLE for kind, _, _ in self.messages(header_address))

    # ---------------------------------------------------------- dataspace
    @staticmethod
    def dataspace(payload: bytes) -> tuple[int, ...]:
        version, rank, flags = payload[0], payload[1], payload[2]
        if version == 1:
            cursor = 8
        elif version == 2:
            if payload[3] == 2:
                raise ValueError("null dataspace")
            cursor = 4
        else:
            raise ValueError(f"unsupported dataspace version {version}")
        dims = struct.unpack_from("<" + "Q" * rank, payload, cursor)
        if flags & 1:
            maxdims = struct.unpack_from("<" + "Q" * rank, payload, cursor + 8 * rank)
            for dim, maxdim in zip(dims, maxdims):
                if maxdim != UNDEFINED_ADDRESS and maxdim < dim:
                    raise ValueError("dataspace max dimension below current dimension")
        return tuple(dims)

    # ---------------------------------------------------------- attributes
    def _global_heap_object(self, collection: int, index: int) -> bytes:
        header = self.read(collection, 16)
        if header[:4] != b"GCOL" or header[4] != 1:
            raise ValueError(f"bad global heap collection at {collection}")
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
        raise ValueError(f"global heap object {index} not found in {collection}")

    @staticmethod
    def enum_members(dtype: bytes) -> list[tuple[str, int]]:
        """(name, value) members of an H5T_ENUM datatype (version 1 or 2) over a LE fixed-point base."""
        version = dtype[0] >> 4
        if (dtype[0] & 0x0F) != 8 or version not in (1, 2):
            raise ValueError("not a version-1/2 enum datatype")
        count = u16(dtype, 1)
        base = dtype[8:]
        if (base[0] & 0x0F) != 0 or base[1] & 1:
            raise ValueError("enum base type must be little-endian fixed-point")
        base_size = u32(base, 4)
        signed = bool(base[1] & 0x08)
        cursor = 8 + 12  # enum header + fixed-point base (header 8 + properties 4)
        names = []
        for _ in range(count):
            end = dtype.index(b"\0", cursor)
            names.append(dtype[cursor:end].decode("ascii"))
            cursor += pad8(end + 1 - cursor)  # names are NUL-terminated, padded to 8 bytes
        if cursor + base_size * count > len(dtype):
            raise ValueError("enum datatype truncated")
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[base_size]
        code = code if signed else code.upper()
        values = struct.unpack_from("<" + code * count, dtype, cursor)
        return list(zip(names, values))

    def _decode_value(self, dtype: bytes, dims: tuple[int, ...], data: bytes):
        count = 1
        for dim in dims:
            count *= dim
        klass = dtype[0] & 0x0F
        bits0 = dtype[1]
        size = u32(dtype, 4)
        if klass == 0:
            if bits0 & 1:
                raise ValueError("big-endian integer attribute")
            code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
            code = code if bits0 & 0x08 else code.upper()
            values = list(struct.unpack_from("<" + code * count, data, 0))
        elif klass == 1:
            if bits0 & 1:
                raise ValueError("big-endian float attribute")
            values = list(struct.unpack_from("<" + {4: "f", 8: "d"}[size] * count, data, 0))
        elif klass == 3:
            values = [data[i * size : (i + 1) * size].split(b"\0", 1)[0].decode("utf-8") for i in range(count)]
        elif klass == 8:
            members = self.enum_members(dtype)
            lookup = {value: name for name, value in members}
            code = {1: "B", 2: "H", 4: "I", 8: "Q"}[size]
            raw_values = struct.unpack_from("<" + code * count, data, 0)
            values = []
            for value in raw_values:
                if value not in lookup:
                    raise ValueError(f"enum value {value} not among members {members}")
                values.append(("enum", lookup[value], tuple(members)))
        elif klass == 9:
            if (bits0 & 0x0F) != 1:
                raise ValueError("variable-length sequence attribute is out of scope")
            values = []
            for i in range(count):
                length, collection, index = struct.unpack_from("<IQI", data, i * 16)
                values.append("" if length == 0 else self._global_heap_object(collection, index)[:length].decode("utf-8"))
        else:
            return ("unsupported_class", klass)
        return values[0] if not dims else values

    def attributes(self, messages) -> dict[str, object]:
        result: dict[str, object] = {}
        for kind, _flags, payload in messages:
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
                if payload[1] & 0x03:
                    raise ValueError("shared attribute datatype/dataspace is out of scope")
                cursor = 8 if version == 2 else 9
                name = payload[cursor : cursor + name_size]
                cursor += name_size
                dtype = payload[cursor : cursor + dtype_size]
                cursor += dtype_size
                space = payload[cursor : cursor + space_size]
                cursor += space_size
            else:
                raise ValueError(f"unsupported attribute message version {version}")
            key = name.split(b"\0", 1)[0].decode("utf-8")
            if space[0] == 1:
                dims = tuple(struct.unpack_from("<" + "Q" * space[1], space, 8))
            elif space[0] == 2:
                if space[3] == 0:
                    dims = ()
                elif space[3] == 2:
                    result[key] = None
                    continue
                else:
                    dims = tuple(struct.unpack_from("<" + "Q" * space[1], space, 4))
            else:
                raise ValueError(f"unsupported attribute dataspace version {space[0]}")
            if key in result:
                raise ValueError(f"duplicate attribute {key!r}")
            result[key] = self._decode_value(dtype, dims, payload[cursor:])
        return result

    # ------------------------------------------------------------ datasets
    def dataset(self, header_address: int) -> dict[str, object]:
        msgs = self.messages(header_address)
        space_flags, space = self.only(msgs, MSG_DATASPACE)
        dtype_flags, dtype = self.only(msgs, MSG_DATATYPE)
        layout_flags, layout = self.only(msgs, MSG_LAYOUT)
        if (space_flags | dtype_flags | layout_flags) & 0x02:
            raise ValueError("shared dataspace/datatype/layout message is out of scope")
        info: dict[str, object] = {
            "shape": self.dataspace(space),
            "datatype": dtype,
            "filter_messages": sum(1 for kind, _, _ in msgs if kind == MSG_FILTER),
            "attributes": self.attributes(msgs),
        }
        if layout[0] != 3:
            raise ValueError(f"unsupported layout message version {layout[0]}")
        info["layout_class"] = layout[1]
        if layout[1] == 1:
            info["contiguous_address"] = u64(layout, 2)
            info["contiguous_size"] = u64(layout, 10)
        return info


LAYOUT_NAMES = {0: "compact", 1: "contiguous", 2: "chunked"}


class SpikeReportError(ValueError):
    """The file is a valid HDF5 file but not an acceptable SONATA spike report (reason in .kind)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind


def read_spike_report(raw: bytes, population: str = "S1nonbarrel_neurons") -> dict[str, object]:
    """Return the decoded SONATA report of one spikes.h5.

    Fails closed (SpikeReportError with a stable ``kind``) unless the file has
    exactly root/spikes/<population>/{timestamps,node_ids}, sorting == by_time,
    timestamps 'units' == 'ms', timestamps H5T_IEEE_F64LE and node_ids
    H5T_STD_U64LE, both 1-D of equal length, contiguous, no filter pipeline.
    ``timestamps`` is the exact stored byte string (little-endian float64).
    """
    f = H5File(raw)
    root = f.group_links(f.root_header)
    if sorted(root) != ["spikes"]:
        raise SpikeReportError("structure", f"root links {sorted(root)}")
    spikes = f.group_links(root["spikes"])
    if sorted(spikes) != [population]:
        raise SpikeReportError("population", f"populations {sorted(spikes)} (want exactly [{population!r}])")
    pop_header = spikes[population]
    pop_attrs = f.attributes(f.messages(pop_header))
    sorting = pop_attrs.get("sorting")
    if not (isinstance(sorting, tuple) and sorting[0] == "enum"):
        raise SpikeReportError("sorting", f"sorting attribute missing or not an enum: {sorting!r}")
    if tuple(name for name, _ in sorting[2]) != SONATA_SORTING or tuple(v for _, v in sorting[2]) != (0, 1, 2):
        raise SpikeReportError("sorting", f"unexpected sorting enum members {sorting[2]}")
    if sorting[1] != "by_time":
        raise SpikeReportError("sorting", f"sorting is {sorting[1]!r}, not 'by_time'")
    members = f.group_links(pop_header)
    if sorted(members) != ["node_ids", "timestamps"]:
        raise SpikeReportError("structure", f"population members {sorted(members)}")
    ts = f.dataset(members["timestamps"])
    ids = f.dataset(members["node_ids"])
    for label, info, want in (("timestamps", ts, H5T_IEEE_F64LE), ("node_ids", ids, H5T_STD_U64LE)):
        dtype = bytes(info["datatype"])
        if dtype[: len(want)] != want or any(dtype[len(want):]):
            raise SpikeReportError("datatype", f"{label} datatype {dtype.hex()}")
        if info["filter_messages"]:
            raise SpikeReportError("filtered", f"{label} has a filter pipeline message")
        if len(info["shape"]) != 1:
            raise SpikeReportError("structure", f"{label} shape {info['shape']}")
    n = int(ts["shape"][0])
    if int(ids["shape"][0]) != n:
        raise SpikeReportError("length_mismatch", f"timestamps {n} != node_ids {ids['shape'][0]}")
    if ts["attributes"].get("units") != "ms":
        raise SpikeReportError("units", f"timestamps units {ts['attributes'].get('units')!r}")
    if n == 0:
        return {"population": population, "sorting": "by_time", "count": 0, "timestamps": b"",
                "layout": LAYOUT_NAMES.get(int(ts["layout_class"]), "unknown")}
    for label, info in (("timestamps", ts), ("node_ids", ids)):
        if info["layout_class"] != 1:
            raise SpikeReportError("layout", f"{label} layout {LAYOUT_NAMES.get(int(info['layout_class']), info['layout_class'])}")
        if int(info["contiguous_size"]) != 8 * n or int(info["contiguous_address"]) == UNDEFINED_ADDRESS:
            raise SpikeReportError("layout", f"{label} contiguous extent {info['contiguous_address']}+{info['contiguous_size']} for {n} values")
    data = f.read(int(ts["contiguous_address"]), 8 * n)
    f.read(int(ids["contiguous_address"]), 8 * n)  # bounds check only; node ids are not emitted
    return {"population": population, "sorting": "by_time", "count": n, "timestamps": data,
            "layout": "contiguous", "timestamps_address": int(ts["contiguous_address"])}
