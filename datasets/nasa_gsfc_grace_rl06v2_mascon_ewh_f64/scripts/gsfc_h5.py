#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the HDF5 subset used by the NASA GSFC
RL06 v2.0 global mascon file (MATLAB-written HDF5).

The file mixes old and new group styles: a version-0 superblock and version-1
object headers, but groups that keep their members as compact *link messages*
(type 0x06, with a Link Info message 0x02 whose fractal heap address is
undefined) next to an empty old-style symbol table. Object-header blocks are
scattered through the file through continuation messages (e.g. the root
group's links continue after the 85 MB `/solution/cmwe` block).

Supported (everything else is rejected loudly with H5Error):
- superblock version 0 at offset 0, 8-byte offsets/lengths, base address 0
- version-1 object headers with continuation messages
- groups: compact link messages (hard links only) and/or old-style symbol
  tables (v1 group B-tree + SNOD + local heap); dense link storage is rejected
- dataspace v1/v2, datatype class 0 (fixed-point) and 1 (IEEE float)
- data layout v3: compact (class 0) and contiguous (class 1) storage are
  readable; chunked (class 2) datasets are described but not read
- any filter pipeline makes a dataset unreadable (none is expected)

The reader works over a `read(offset, length) -> bytes` source so the same
code runs on a local mmap (build/verify) or on any other byte source.
"""
from __future__ import annotations

import mmap
import struct

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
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
MSG_FILTERS = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011


class H5Error(ValueError):
    pass


class MmapSource:
    """Read-only byte source over a local file."""

    def __init__(self, path):
        self._fh = open(path, "rb")
        self.mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        self.size = len(self.mm)

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise H5Error(f"read [{offset}, {offset + length}) outside file of {self.size} bytes")
        return self.mm[offset:offset + length]

    def close(self) -> None:
        self.mm.close()
        self._fh.close()


class BytesSource:
    """Byte source over an in-memory buffer (used by the self-test)."""

    def __init__(self, data: bytes):
        self.data = bytes(data)
        self.size = len(self.data)

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise H5Error(f"read [{offset}, {offset + length}) outside buffer of {self.size} bytes")
        return self.data[offset:offset + length]


class H5File:
    def __init__(self, source, require_eof_match: bool = True):
        self.src = source
        head = source.read(0, 96)
        if head[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        if head[8] != 0:
            raise H5Error(f"unsupported superblock version {head[8]}")
        fs_ver, root_ver, _r1, sh_ver, so, sl, _r2 = struct.unpack_from("<7B", head, 9)
        if (fs_ver, root_ver, sh_ver, so, sl) != (0, 0, 0, 8, 8):
            raise H5Error("unexpected superblock v0 field values")
        base, _free, eof, _driver = struct.unpack_from("<4Q", head, 24)
        if base != 0:
            raise H5Error(f"base address {base} != 0")
        self.eof = eof
        if require_eof_match and eof != source.size:
            raise H5Error(f"superblock end-of-file {eof} != file size {source.size}")
        _name_off, self.root_header, _cache_type, _res = struct.unpack_from("<QQII", head, 56)

    # ----------------------------------------------------------------- basics
    def read(self, address: int, length: int) -> bytes:
        if address == UNDEF:
            raise H5Error("undefined address dereferenced")
        if address + length > self.eof:
            raise H5Error(f"address range [{address}, {address + length}) beyond end-of-file {self.eof}")
        return self.src.read(address, length)

    def messages(self, header: int) -> list[tuple[int, int, bytes]]:
        """(type, flags, payload) of every non-nil message of a v1 object header."""
        prefix = self.read(header, 16)
        version, _res, count, _refs, size = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"unsupported object header version {version} at {header}")
        pending = [(header + 16, size)]
        visited = {header + 16}
        out: list[tuple[int, int, bytes]] = []
        seen = 0
        while pending:
            start, length = pending.pop(0)
            block = self.read(start, length)
            cursor = 0
            while cursor + 8 <= length:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, cursor)
                pstart = cursor + 8
                pend = pstart + msize
                if pend > length:
                    raise H5Error(f"object header message exceeds its block at {start + cursor}")
                payload = block[pstart:pend]
                seen += 1
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    if caddr in visited:
                        raise H5Error("object header continuation loop")
                    visited.add(caddr)
                    pending.append((caddr, clen))
                elif mtype != MSG_NIL:
                    out.append((mtype, mflags, payload))
                cursor = pend
        if seen != count:
            raise H5Error(f"object header {header}: message count {seen} != declared {count}")
        return out

    @staticmethod
    def single(messages, mtype: int) -> bytes:
        found = [payload for kind, _flags, payload in messages if kind == mtype]
        if len(found) != 1:
            raise H5Error(f"expected one message of type {mtype:#06x}, found {len(found)}")
        return found[0]

    # ------------------------------------------------------------------ groups
    def is_group(self, messages) -> bool:
        kinds = {kind for kind, _f, _p in messages}
        return bool(kinds & {MSG_SYMBOL_TABLE, MSG_LINK, MSG_LINK_INFO, MSG_GROUP_INFO}) and MSG_LAYOUT not in kinds

    def group_links(self, header: int) -> dict[str, int]:
        """Name -> object header address for a group (compact links and/or symbol table)."""
        messages = self.messages(header)
        out: dict[str, int] = {}

        def add(name: str, address: int) -> None:
            if name in out and out[name] != address:
                raise H5Error(f"conflicting group member {name!r}")
            out[name] = address

        for kind, _flags, payload in messages:
            if kind == MSG_LINK_INFO:
                heap_addr = decode_link_info(payload)
                if heap_addr != UNDEF:
                    raise H5Error("dense (fractal-heap) link storage is out of scope")
            elif kind == MSG_LINK:
                name, address = decode_link(payload)
                add(name, address)
            elif kind == MSG_SYMBOL_TABLE:
                btree, heap = struct.unpack_from("<QQ", payload, 0)
                for name, address in self._symbol_table(btree, heap):
                    add(name, address)
        return out

    def _symbol_table(self, btree: int, heap: int):
        h = self.read(heap, 32)
        if h[:4] != b"HEAP" or h[4] != 0:
            raise H5Error(f"bad local heap at {heap}")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", h, 8)
        heap_data = self.read(data_addr, data_size)
        entries: list[tuple[str, int]] = []

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated local heap name")
            return heap_data[offset:end].decode("utf-8")

        def visit(node: int, expected_level):
            head = self.read(node, 24)
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error(f"bad group B-tree node at {node}")
            level = head[5]
            if expected_level is not None and level != expected_level:
                raise H5Error("group B-tree level mismatch")
            used = struct.unpack_from("<H", head, 6)[0]
            body = self.read(node + 24, 8 + 16 * used)
            for i in range(used):
                child = struct.unpack_from("<Q", body, 8 + 16 * i)[0]
                if level == 0:
                    snod = self.read(child, 8)
                    if snod[:4] != b"SNOD" or snod[4] != 1:
                        raise H5Error(f"bad SNOD at {child}")
                    nsym = struct.unpack_from("<H", snod, 6)[0]
                    table = self.read(child + 8, 40 * nsym)
                    for k in range(nsym):
                        name_off, obj = struct.unpack_from("<QQ", table, 40 * k)
                        entries.append((name_at(name_off), obj))
                else:
                    visit(child, level - 1)

        if btree != UNDEF:
            visit(btree, None)
        return entries

    def resolve(self, path: str) -> int:
        header = self.root_header
        for part in [p for p in path.split("/") if p]:
            links = self.group_links(header)
            if part not in links:
                raise H5Error(f"missing HDF5 path component {part!r} in {path!r}")
            header = links[part]
        return header

    # ---------------------------------------------------------------- datasets
    def dataset_info(self, header: int, messages=None) -> dict:
        if messages is None:
            messages = self.messages(header)
        info: dict = {
            "header": header,
            "shape": decode_dataspace(self.single(messages, MSG_DATASPACE)),
            "dtype": decode_datatype(self.single(messages, MSG_DATATYPE)),
            "filters": [],
            "attributes": {},
        }
        filters = [payload for kind, _f, payload in messages if kind == MSG_FILTERS]
        if len(filters) > 1:
            raise H5Error("multiple filter pipeline messages")
        if filters:
            info["filters"] = decode_filter_ids(filters[0])
        for kind, _f, payload in messages:
            if kind == MSG_ATTRIBUTE:
                try:
                    name, value = decode_attribute(payload)
                    info["attributes"][name] = value
                except (H5Error, struct.error, UnicodeDecodeError):
                    pass
        layout = self.single(messages, MSG_LAYOUT)
        if layout[0] != 3:
            raise H5Error(f"data layout version {layout[0]} is out of scope")
        info["layout_class"] = {0: "compact", 1: "contiguous", 2: "chunked"}.get(layout[1], f"class{layout[1]}")
        if layout[1] == 0:
            size = struct.unpack_from("<H", layout, 2)[0]
            info["compact_data"] = layout[4:4 + size]
            info["data_size"] = size
        elif layout[1] == 1:
            info["data_addr"], info["data_size"] = struct.unpack_from("<QQ", layout, 2)
        elif layout[1] == 2:
            info["chunk_btree"] = struct.unpack_from("<Q", layout, 3)[0]
        return info

    def dataset(self, path: str) -> dict:
        info = self.dataset_info(self.resolve(path))
        info["path"] = path
        return info

    def read_raw(self, info: dict) -> bytes:
        """Stored bytes of an unfiltered compact or contiguous dataset."""
        if info["filters"]:
            raise H5Error(f"{info.get('path')}: filter pipeline {info['filters']} is out of scope")
        count = 1
        for dim in info["shape"]:
            count *= dim
        expected = count * info["dtype"]["size"]
        if info["layout_class"] == "compact":
            data = info["compact_data"]
        elif info["layout_class"] == "contiguous":
            if info["data_addr"] == UNDEF:
                raise H5Error(f"{info.get('path')}: storage not allocated")
            data = self.read(info["data_addr"], info["data_size"])
        else:
            raise H5Error(f"{info.get('path')}: layout {info['layout_class']} is out of scope")
        if len(data) != expected or info["data_size"] != expected:
            raise H5Error(f"{info.get('path')}: stored size {info['data_size']} != {expected}")
        return data

    def walk(self, header=None, path: str = "/", depth: int = 0, out=None) -> list[dict]:
        """Flat listing of every reachable object (for logs and discovery)."""
        if out is None:
            out = []
        if header is None:
            header = self.root_header
        if depth > 16:
            raise H5Error("group nesting too deep")
        messages = self.messages(header)
        if self.is_group(messages):
            attributes = {}
            for kind, _f, payload in messages:
                if kind == MSG_ATTRIBUTE:
                    try:
                        name, value = decode_attribute(payload)
                        attributes[name] = value
                    except (H5Error, struct.error, UnicodeDecodeError):
                        pass
            try:
                links = self.group_links(header)
            except H5Error as exc:
                if "dense" not in str(exc):
                    raise
                out.append({"path": path, "kind": "group", "attributes": attributes,
                            "note": "dense link storage; members not listed (not needed)"})
                return out
            out.append({"path": path, "kind": "group", "attributes": attributes})
            for name, child in sorted(links.items()):
                self.walk(child, path.rstrip("/") + "/" + name, depth + 1, out)
        else:
            info = self.dataset_info(header, messages)
            entry = {
                "path": path,
                "kind": "dataset",
                "shape": list(info["shape"]),
                "dtype": info["dtype"],
                "layout": info["layout_class"],
                "filters": info["filters"],
                "attributes": info["attributes"],
            }
            if "data_addr" in info:
                entry["data_addr"] = info["data_addr"]
            if "data_size" in info:
                entry["data_size"] = info["data_size"]
            out.append(entry)
        return out


# --------------------------------------------------------------- decoders
def decode_link_info(payload: bytes) -> int:
    version, flags = payload[0], payload[1]
    if version != 0:
        raise H5Error(f"unsupported link info version {version}")
    pos = 2 + (8 if flags & 1 else 0)
    return struct.unpack_from("<Q", payload, pos)[0]


def decode_link(payload: bytes) -> tuple[str, int]:
    version, flags = payload[0], payload[1]
    if version != 1:
        raise H5Error(f"unsupported link message version {version}")
    pos = 2
    link_type = 0
    if flags & 0x08:
        link_type = payload[pos]
        pos += 1
    if flags & 0x04:
        pos += 8
    if flags & 0x10:
        pos += 1
    width = 1 << (flags & 0x03)
    name_len = int.from_bytes(payload[pos:pos + width], "little")
    pos += width
    name = payload[pos:pos + name_len].decode("utf-8")
    pos += name_len
    if link_type != 0:
        raise H5Error(f"link {name!r}: only hard links are supported (type {link_type})")
    return name, struct.unpack_from("<Q", payload, pos)[0]


def decode_dataspace(payload: bytes) -> tuple[int, ...]:
    version, rank = payload[0], payload[1]
    if version == 1:
        pos = 8
    elif version == 2:
        if payload[3] == 0:
            return ()
        pos = 4
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", payload, pos))


def decode_datatype(payload: bytes) -> dict:
    cls = payload[0] & 0x0F
    bits0 = payload[1]
    size = struct.unpack_from("<I", payload, 4)[0]
    order = "big" if bits0 & 0x01 else "little"
    out = {"class": cls, "size": size, "order": order}
    if cls == 1:
        out["kind"] = "float"
        offset, precision, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", payload, 8)
        out["ieee"] = (offset, precision, eloc, esize, mloc, msize, bias)
    elif cls == 0:
        out["kind"] = "int" if bits0 & 0x08 else "uint"
    elif cls == 3:
        out["kind"] = "string"
    else:
        out["kind"] = f"class{cls}"
    return out


IEEE_F64_LE = {"class": 1, "size": 8, "order": "little", "kind": "float", "ieee": (0, 64, 52, 11, 0, 52, 1023)}


def decode_filter_ids(payload: bytes) -> list[int]:
    version, count = payload[0], payload[1]
    ids = []
    if version == 1:
        pos = 8
        for _ in range(count):
            fid, name_len, _flags, nvals = struct.unpack_from("<4H", payload, pos)
            pos += 8 + ((name_len + 7) & ~7) + 4 * nvals + (4 if nvals % 2 else 0)
            ids.append(fid)
    elif version == 2:
        pos = 2
        for _ in range(count):
            fid = struct.unpack_from("<H", payload, pos)[0]
            pos += 2
            name_len = 0
            if fid >= 256:
                name_len = struct.unpack_from("<H", payload, pos)[0]
                pos += 2
            _flags, nvals = struct.unpack_from("<HH", payload, pos)
            pos += 4 + name_len + 4 * nvals
            ids.append(fid)
    else:
        raise H5Error(f"unsupported filter pipeline version {version}")
    return ids


def decode_attribute(payload: bytes):
    """(name, value) for v1 attributes holding strings or small numeric arrays."""
    version = payload[0]
    if version != 1:
        raise H5Error(f"attribute version {version} not decoded")
    name_size, type_size, space_size = struct.unpack_from("<HHH", payload, 2)
    pos = 8
    name = payload[pos:pos + name_size].split(b"\x00")[0].decode("utf-8")
    pos += (name_size + 7) & ~7
    dtype = decode_datatype(payload[pos:pos + type_size])
    pos += (type_size + 7) & ~7
    shape = decode_dataspace(payload[pos:pos + space_size])
    pos += (space_size + 7) & ~7
    count = 1
    for dim in shape:
        count *= dim
    data = payload[pos:pos + count * dtype["size"]]
    if dtype["kind"] == "string":
        return name, data.split(b"\x00")[0].decode("utf-8", "replace").strip()
    if dtype["kind"] == "float" and dtype["size"] in (4, 8):
        fmt = ("<" if dtype["order"] == "little" else ">") + ("f" if dtype["size"] == 4 else "d") * count
        return name, list(struct.unpack(fmt, data))
    if dtype["kind"] in ("int", "uint") and dtype["size"] in (1, 2, 4, 8):
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[dtype["size"]]
        if dtype["kind"] == "uint":
            code = code.upper()
        fmt = ("<" if dtype["order"] == "little" else ">") + code * count
        return name, list(struct.unpack(fmt, data))
    return name, f"<{dtype['kind']} x{count}>"
