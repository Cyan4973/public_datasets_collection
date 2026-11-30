#!/usr/bin/env python3
"""Minimal standard-library HDF5 reader for the ExoMolOP TauREx files.

Scope (deliberately narrow, everything else is rejected):
- superblock version 0 with 8-byte offsets and lengths, base address 0
- old-style root group: symbol-table message -> v1 group B-tree (any depth)
  -> SNOD symbol nodes, names from the group's local heap
- version 1 object headers, including continuation messages
- dataspace messages v1/v2 (simple or scalar)
- datatype messages: fixed-point (class 0), IEEE float (class 1), fixed
  string (class 3) and variable-length string (class 9, via global heap)
- data layout messages v1/v2/v3, contiguous (class 1) or compact (class 0)
- filter pipeline messages are detected and reported, never decoded

Every read is bounds checked; reading past the supplied buffer raises
Truncated so the same code can inspect a short HTTP-range prefix.
"""

from __future__ import annotations

import math
import struct

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEFINED = 0xFFFFFFFFFFFFFFFF

MSG_NIL = 0x0000
MSG_DATASPACE = 0x0001
MSG_DATATYPE = 0x0003
MSG_FILL_OLD = 0x0004
MSG_FILL = 0x0005
MSG_LAYOUT = 0x0008
MSG_FILTER = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011
MSG_MTIME = 0x0012


class Truncated(ValueError):
    """A structure lies beyond the end of the supplied buffer."""


class Unsupported(ValueError):
    """A structure uses an HDF5 feature outside the supported subset."""


class H5:
    def __init__(self, raw, file_size: int | None = None) -> None:
        self.raw = raw
        self.n = len(raw)
        self.file_size = file_size if file_size is not None else self.n
        self._superblock()

    # ------------------------------------------------------------------ io
    def take(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0:
            raise ValueError(f"negative read offset={offset} size={size}")
        if offset + size > self.file_size:
            raise ValueError(f"read beyond declared file size offset={offset} size={size}")
        if offset + size > self.n:
            raise Truncated(f"read beyond buffer offset={offset} size={size} buffer={self.n}")
        return bytes(self.raw[offset : offset + size])

    def u8(self, o: int) -> int:
        return self.take(o, 1)[0]

    def u16(self, o: int) -> int:
        return struct.unpack("<H", self.take(o, 2))[0]

    def u32(self, o: int) -> int:
        return struct.unpack("<I", self.take(o, 4))[0]

    def u64(self, o: int) -> int:
        return struct.unpack("<Q", self.take(o, 8))[0]

    # ----------------------------------------------------------- superblock
    def _superblock(self) -> None:
        if self.take(0, 8) != HDF5_SIGNATURE:
            raise Unsupported("missing HDF5 signature at offset 0")
        version = self.u8(8)
        if version != 0:
            raise Unsupported(f"superblock version {version} (only 0 supported)")
        if self.u8(13) != 8 or self.u8(14) != 8:
            raise Unsupported("offset/length sizes are not 8 bytes")
        self.leaf_k = self.u16(16)
        self.internal_k = self.u16(18)
        self.base_address = self.u64(24)
        if self.base_address != 0:
            raise Unsupported(f"nonzero base address {self.base_address}")
        self.eof_address = self.u64(40)
        if self.eof_address != self.file_size:
            raise ValueError(
                f"superblock end-of-file address {self.eof_address} != file size {self.file_size}"
            )
        # root group symbol table entry at 56
        self.root_header = self.u64(56 + 8)
        cache_type = self.u32(56 + 16)
        self.root_cache = (self.u64(56 + 24), self.u64(56 + 32)) if cache_type == 1 else None

    # -------------------------------------------------------- object header
    def messages(self, address: int) -> list[tuple[int, int, bytes]]:
        """Return (type, flags, payload) for every message of a v1 object header."""
        version = self.u8(address)
        if version != 1:
            raise Unsupported(f"object header version {version} at {address}")
        count = self.u16(address + 2)
        size = self.u32(address + 8)
        blocks = [(address + 16, size)]
        out: list[tuple[int, int, bytes]] = []
        seen_blocks: set[int] = set()
        while blocks:
            start, length = blocks.pop(0)
            if start in seen_blocks:
                raise ValueError(f"cyclic continuation block at {start}")
            seen_blocks.add(start)
            cursor = start
            end = start + length
            while cursor + 8 <= end:
                mtype = self.u16(cursor)
                msize = self.u16(cursor + 2)
                mflags = self.u8(cursor + 4)
                payload_start = cursor + 8
                if payload_start + msize > end:
                    raise ValueError(f"message at {cursor} overruns its header block")
                payload = self.take(payload_start, msize)
                if mtype == MSG_CONTINUATION:
                    blocks.append((struct.unpack_from("<Q", payload, 0)[0], struct.unpack_from("<Q", payload, 8)[0]))
                out.append((mtype, mflags, payload))
                cursor = payload_start + msize
        if len(out) != count:
            raise ValueError(f"object header at {address}: {len(out)} messages, header says {count}")
        return out

    # ---------------------------------------------------------------- group
    def heap_name(self, heap_data: int, offset: int) -> str:
        start = heap_data + offset
        chunk = b""
        cursor = start
        while True:
            piece = self.take(cursor, min(256, self.n - cursor) or 1)
            stop = piece.find(b"\0")
            if stop >= 0:
                chunk += piece[:stop]
                break
            chunk += piece
            cursor += len(piece)
            if len(chunk) > 4096:
                raise ValueError("unterminated link name")
        return chunk.decode("ascii")

    def group_links(self, header_address: int) -> dict[str, int]:
        msgs = self.messages(header_address)
        tables = [p for t, _, p in msgs if t == MSG_SYMBOL_TABLE]
        if len(tables) != 1:
            raise Unsupported("group lacks exactly one symbol-table message")
        btree, heap = struct.unpack_from("<QQ", tables[0], 0)
        if self.take(heap, 4) != b"HEAP" or self.u8(heap + 4) != 0:
            raise ValueError(f"bad local heap at {heap}")
        heap_data = self.u64(heap + 24)
        links: dict[str, int] = {}
        visited: set[int] = set()

        def visit(node: int, expected_level: int | None) -> None:
            if node in visited:
                raise ValueError(f"cyclic group B-tree node {node}")
            visited.add(node)
            if self.take(node, 4) != b"TREE" or self.u8(node + 4) != 0:
                raise ValueError(f"bad group B-tree node at {node}")
            level = self.u8(node + 5)
            if expected_level is not None and level != expected_level:
                raise ValueError(f"group B-tree level mismatch at {node}")
            entries = self.u16(node + 6)
            cursor = node + 24
            for i in range(entries):
                child = self.u64(cursor + 8 + 16 * i)
                if level:
                    visit(child, level - 1)
                else:
                    snod(child)

        def snod(node: int) -> None:
            if self.take(node, 4) != b"SNOD" or self.u8(node + 4) != 1:
                raise ValueError(f"bad symbol-table node at {node}")
            for i in range(self.u16(node + 6)):
                entry = node + 8 + 40 * i
                name = self.heap_name(heap_data, self.u64(entry))
                if name in links:
                    raise ValueError(f"duplicate link name {name!r}")
                links[name] = self.u64(entry + 8)

        visit(btree, None)
        return links

    # -------------------------------------------------------------- dataset
    @staticmethod
    def parse_dataspace(p: bytes) -> tuple[int, ...]:
        version = p[0]
        rank = p[1]
        if version == 1:
            dims_at = 8
        elif version == 2:
            if p[3] == 0:  # scalar
                return ()
            if p[3] != 1:
                raise Unsupported(f"dataspace type {p[3]}")
            dims_at = 4
        else:
            raise Unsupported(f"dataspace version {version}")
        return tuple(struct.unpack_from("<" + "Q" * rank, p, dims_at))

    @staticmethod
    def parse_datatype(p: bytes) -> dict:
        cls = p[0] & 0x0F
        version = p[0] >> 4
        bits = p[1] | (p[2] << 8) | (p[3] << 16)
        size = struct.unpack_from("<I", p, 4)[0]
        out = {"class": cls, "version": version, "bits": bits, "size": size}
        if cls == 1:
            off, prec, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", p, 8)
            out.update(
                byte_order="little" if (bits & 0x41) == 0 else "big_or_vax",
                sign_location=(bits >> 8) & 0xFF,
                mantissa_norm=(bits >> 4) & 0x3,
                pad_bits=(bits >> 1) & 0x7,
                bit_offset=off, precision=prec, exp_location=eloc, exp_size=esize,
                mant_location=mloc, mant_size=msize, exp_bias=bias,
            )
        elif cls == 0:
            off, prec = struct.unpack_from("<HH", p, 8)
            out.update(
                byte_order="little" if (bits & 1) == 0 else "big",
                signed=bool(bits & 0x8), bit_offset=off, precision=prec,
            )
        elif cls == 3:
            out.update(padding=bits & 0xF, charset=(bits >> 4) & 0xF)
        elif cls == 9:
            out.update(vlen_type=bits & 0xF, padding=(bits >> 4) & 0xF, charset=(bits >> 8) & 0xF)
        return out

    @staticmethod
    def parse_layout(p: bytes) -> dict:
        version = p[0]
        if version == 3:
            cls = p[1]
            if cls == 1:
                address, size = struct.unpack_from("<QQ", p, 2)
                return {"version": 3, "class": 1, "address": address, "size": size}
            if cls == 0:
                size = struct.unpack_from("<H", p, 2)[0]
                return {"version": 3, "class": 0, "size": size, "data": p[4 : 4 + size]}
            return {"version": 3, "class": cls}
        if version in (1, 2):
            rank = p[1]
            cls = p[2]
            if cls == 1:
                address = struct.unpack_from("<Q", p, 8)[0]
                dims = struct.unpack_from("<" + "I" * rank, p, 16)
                return {"version": version, "class": 1, "address": address, "size": math.prod(dims)}
            return {"version": version, "class": cls}
        raise Unsupported(f"layout version {version}")

    def dataset(self, header_address: int) -> dict:
        msgs = self.messages(header_address)

        def one(kind: int) -> bytes:
            found = [p for t, _, p in msgs if t == kind]
            if len(found) != 1:
                raise ValueError(f"expected one message type {kind:#x}, found {len(found)}")
            return found[0]

        ds = {
            "header_address": header_address,
            "shape": self.parse_dataspace(one(MSG_DATASPACE)),
            "datatype": self.parse_datatype(one(MSG_DATATYPE)),
            "layout": self.parse_layout(one(MSG_LAYOUT)),
            "filtered": any(t == MSG_FILTER for t, _, _ in msgs),
            "message_types": sorted({t for t, _, _ in msgs}),
            "attributes": {},
        }
        for t, _, p in msgs:
            if t == MSG_ATTRIBUTE:
                try:
                    name, value = self.parse_attribute(p)
                    ds["attributes"][name] = value
                except (Unsupported, Truncated) as exc:  # attributes are informational
                    ds["attributes"][f"<unparsed:{len(ds['attributes'])}>"] = str(exc)
        return ds

    def parse_attribute(self, p: bytes):
        version = p[0]
        if version != 1:
            raise Unsupported(f"attribute message version {version}")
        name_size, type_size, space_size = struct.unpack_from("<HHH", p, 2)
        pad8 = lambda n: (n + 7) & ~7  # noqa: E731
        cursor = 8
        name = p[cursor : cursor + name_size].rstrip(b"\0").decode("ascii")
        cursor += pad8(name_size)
        dtype = self.parse_datatype(p[cursor : cursor + type_size])
        cursor += pad8(type_size)
        shape = self.parse_dataspace(p[cursor : cursor + space_size])
        cursor += pad8(space_size)
        count = math.prod(shape) if shape else 1
        data = p[cursor:]
        return name, self.decode_values(dtype, data, count)

    # --------------------------------------------------------------- values
    def global_heap_object(self, collection: int, index: int) -> bytes:
        if self.take(collection, 4) != b"GCOL":
            raise ValueError(f"bad global heap collection at {collection}")
        size = self.u64(collection + 8)
        cursor = collection + 16
        end = collection + size
        while cursor + 16 <= end:
            obj_index = self.u16(cursor)
            obj_size = self.u64(cursor + 8)
            if obj_index == 0:
                break
            if obj_index == index:
                return self.take(cursor + 16, obj_size)
            cursor += 16 + ((obj_size + 7) & ~7)
        raise ValueError(f"global heap object {index} not found in {collection}")

    def decode_values(self, dtype: dict, data: bytes, count: int):
        cls = dtype["class"]
        size = dtype["size"]
        if cls == 1:
            if dtype["byte_order"] != "little" or size not in (4, 8):
                raise Unsupported(f"float datatype {dtype}")
            return list(struct.unpack_from("<" + ("d" if size == 8 else "f") * count, data, 0))
        if cls == 0:
            code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
            if not dtype["signed"]:
                code = code.upper()
            return list(struct.unpack_from("<" + code * count, data, 0))
        if cls == 3:
            return [data[i * size : (i + 1) * size].split(b"\0")[0].decode("utf-8", "replace") for i in range(count)]
        if cls == 9 and dtype.get("vlen_type") == 1:
            out = []
            for i in range(count):
                length, collection, index = struct.unpack_from("<IQI", data, i * 16)
                blob = self.global_heap_object(collection, index)[:length]
                out.append(blob.decode("utf-8", "replace"))
            return out
        raise Unsupported(f"datatype class {cls}")

    def read_dataset(self, ds: dict):
        if ds["filtered"]:
            raise Unsupported("filtered dataset")
        shape = ds["shape"]
        count = math.prod(shape) if shape else 1
        layout = ds["layout"]
        if layout["class"] == 1:
            if layout["address"] == UNDEFINED:
                raise ValueError("contiguous dataset has no allocated storage")
            data = self.take(layout["address"], layout["size"])
        elif layout["class"] == 0:
            data = layout["data"]
        else:
            raise Unsupported(f"layout class {layout['class']}")
        return self.decode_values(ds["datatype"], data, count)


def is_ieee_f64_le(dtype: dict) -> bool:
    """True only for the standard H5T_IEEE_F64LE description."""
    return (
        dtype.get("class") == 1
        and dtype.get("size") == 8
        and dtype.get("byte_order") == "little"
        and dtype.get("bits") == 0x3F20
        and dtype.get("bit_offset") == 0
        and dtype.get("precision") == 64
        and dtype.get("exp_location") == 52
        and dtype.get("exp_size") == 11
        and dtype.get("mant_location") == 0
        and dtype.get("mant_size") == 52
        and dtype.get("exp_bias") == 1023
    )
