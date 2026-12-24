#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for Ubicept ``data.ubi.h5`` photon-cube files.

Scope (exactly what the Ubicept ChunkWriteHDF5 writer produces, nothing more):
  * superblock version 0 (classic layout), 8-byte offsets and lengths
  * version-1 object headers, including continuation messages
  * old-style groups: symbol-table message -> v1 B-tree (node type 0) +
    SNOD symbol nodes + local heap for link names
  * dataspace v1/v2, fixed-point / fixed-string datatypes
  * data-layout message v1/v2/v3, contiguous class only (compact/chunked are
    rejected; the camera writes contiguous uncompressed frames)
  * attribute message v1/v2/v3 with fixed-length or variable-length string
    payloads (the latter via a GCOL global heap collection)

All reads go through a ``reader(offset, length) -> bytes`` callable so the same
code walks a local file or a remote file through HTTP range requests (curl).
Lookups descend the B-tree by name (zero-padded chunk ids sort numerically),
so only the nodes on the path to a wanted chunk are read.
"""
from __future__ import annotations

import json
import struct

UNDEF = 0xFFFFFFFFFFFFFFFF
MAGIC = b"\x89HDF\r\n\x1a\n"


class H5Error(Exception):
    pass


class BlockCache:
    """Caches fixed-size aligned blocks fetched through ``fetch(off, n)``."""

    def __init__(self, fetch, block: int = 65536, size_limit: int | None = None):
        self.fetch = fetch
        self.block = block
        self.size_limit = size_limit
        self.blocks: dict[int, bytes] = {}
        self.fetch_count = 0

    def __call__(self, off: int, n: int) -> bytes:
        if n <= 0:
            return b""
        out = bytearray()
        b0 = off // self.block
        b1 = (off + n - 1) // self.block
        # fetch missing contiguous block runs in one request each
        b = b0
        while b <= b1:
            if b in self.blocks:
                b += 1
                continue
            e = b
            while e + 1 <= b1 and (e + 1) not in self.blocks:
                e += 1
            start = b * self.block
            length = (e - b + 1) * self.block
            if self.size_limit is not None:
                length = min(length, self.size_limit - start)
            data = self.fetch(start, length)
            self.fetch_count += 1
            if len(data) != length:
                raise H5Error(f"short read at {start}: {len(data)} != {length}")
            for i in range(b, e + 1):
                self.blocks[i] = data[(i - b) * self.block:(i - b + 1) * self.block]
            b = e + 1
        for b in range(b0, b1 + 1):
            out += self.blocks[b]
        s = off - b0 * self.block
        res = bytes(out[s:s + n])
        if len(res) != n:
            raise H5Error(f"read past end at {off}+{n}")
        return res


class H5File:
    def __init__(self, reader):
        self.r = reader
        sb = reader(0, 96)
        if sb[:8] != MAGIC:
            raise H5Error("missing HDF5 signature at offset 0")
        ver = sb[8]
        if ver != 0:
            raise H5Error(f"unsupported superblock version {ver}")
        self.off_size, self.len_size = sb[13], sb[14]
        if (self.off_size, self.len_size) != (8, 8):
            raise H5Error(f"unsupported offset/length sizes {self.off_size}/{self.len_size}")
        self.leaf_k, self.internal_k = struct.unpack_from("<HH", sb, 16)
        base, _fsi, self.eof, _drv = struct.unpack_from("<QQQQ", sb, 24)
        if base != 0:
            raise H5Error("nonzero base address unsupported")
        # root group symbol table entry at 56
        _name_off, self.root_obj, cache_type, _res = struct.unpack_from("<QQII", sb, 56)
        self.root_cache = struct.unpack_from("<QQ", sb, 80) if cache_type == 1 else None
        self._heaps: dict[int, bytes] = {}

    # ---------------------------------------------------------------- headers
    def object_messages(self, addr: int) -> list[tuple[int, int, bytes]]:
        r = self.r
        pre = r(addr, 16)
        ver, _res, nmsgs, _rc, hsize = struct.unpack_from("<BBHII", pre, 0)
        if ver != 1:
            raise H5Error(f"object header at {addr}: version {ver} unsupported")
        blocks = [(addr + 16, hsize)]
        msgs: list[tuple[int, int, bytes]] = []
        i = 0
        while i < len(blocks) and len(msgs) < nmsgs:
            boff, blen = blocks[i]
            i += 1
            data = r(boff, blen)
            p = 0
            while p + 8 <= blen and len(msgs) < nmsgs:
                mtype, msize, mflags = struct.unpack_from("<HHB", data, p)
                body = data[p + 8:p + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message in object header {addr}")
                if mtype == 0x0010:
                    coff, clen = struct.unpack_from("<QQ", body, 0)
                    blocks.append((coff, clen))
                msgs.append((mtype, mflags, body))
                p += 8 + msize
        return msgs

    # ------------------------------------------------------------------ heaps
    def local_heap(self, addr: int) -> bytes:
        if addr in self._heaps:
            return self._heaps[addr]
        h = self.r(addr, 32)
        if h[:4] != b"HEAP":
            raise H5Error(f"no local heap signature at {addr}")
        seg_size, _free, seg_addr = struct.unpack_from("<QQQ", h, 8)
        data = self.r(seg_addr, seg_size)
        self._heaps[addr] = data
        return data

    @staticmethod
    def heap_name(heap: bytes, off: int) -> str:
        end = heap.find(b"\x00", off)
        if end < 0:
            raise H5Error("unterminated heap string")
        return heap[off:end].decode("ascii")

    # ----------------------------------------------------------------- groups
    def group_tables(self, obj_addr: int) -> tuple[int, int]:
        for mtype, _f, body in self.object_messages(obj_addr):
            if mtype == 0x0011:
                return struct.unpack_from("<QQ", body, 0)
        raise H5Error(f"object {obj_addr} has no symbol-table message")

    def _btree_node(self, addr: int, k: int) -> tuple[int, list[int], list[int]]:
        size = 24 + (2 * k + 1) * 8 + 2 * k * 8
        node = self.r(addr, size)
        if node[:4] != b"TREE":
            raise H5Error(f"no B-tree signature at {addr}")
        ntype, level, used = struct.unpack_from("<BBH", node, 4)
        if ntype != 0:
            raise H5Error(f"B-tree at {addr} is not a group node (type {ntype})")
        keys, children = [], []
        p = 24
        for _ in range(used):
            keys.append(struct.unpack_from("<Q", node, p)[0])
            children.append(struct.unpack_from("<Q", node, p + 8)[0])
            p += 16
        keys.append(struct.unpack_from("<Q", node, p)[0])
        return level, keys, children

    def _snod(self, addr: int) -> list[tuple[int, int, int, bytes]]:
        size = 8 + 2 * self.leaf_k * 40
        d = self.r(addr, size)
        if d[:4] != b"SNOD":
            raise H5Error(f"no SNOD signature at {addr}")
        n = struct.unpack_from("<H", d, 6)[0]
        out = []
        for i in range(n):
            p = 8 + 40 * i
            name_off, obj, ctype, _res = struct.unpack_from("<QQII", d, p)
            out.append((name_off, obj, ctype, d[p + 24:p + 40]))
        return out

    def list_group(self, obj_addr: int) -> list[tuple[str, int, int]]:
        """Full enumeration (used for small groups and self-tests)."""
        bt, hp = self.group_tables(obj_addr)
        heap = self.local_heap(hp)
        out = []

        def walk(addr: int) -> None:
            level, _keys, children = self._btree_node(addr, self.internal_k)
            for c in children:
                if level == 0:
                    for name_off, obj, ctype, _s in self._snod(c):
                        out.append((self.heap_name(heap, name_off), obj, ctype))
                else:
                    walk(c)

        walk(bt)
        return out

    def group_max_name(self, obj_addr: int) -> str:
        bt, hp = self.group_tables(obj_addr)
        heap = self.local_heap(hp)
        _level, keys, _children = self._btree_node(bt, self.internal_k)
        return self.heap_name(heap, keys[-1])

    def lookup(self, obj_addr: int, name: str) -> int | None:
        """Descend the group B-tree by name; return the child object address."""
        bt, hp = self.group_tables(obj_addr)
        heap = self.local_heap(hp)
        addr = bt
        while True:
            level, keys, children = self._btree_node(addr, self.internal_k)
            if not children:
                return None
            # child i holds names in (key[i], key[i+1]]
            idx = None
            for i in range(len(children)):
                if name <= self.heap_name(heap, keys[i + 1]):
                    idx = i
                    break
            if idx is None:
                return None
            if level == 0:
                for name_off, obj, _ct, _s in self._snod(children[idx]):
                    if self.heap_name(heap, name_off) == name:
                        return obj
                return None
            addr = children[idx]

    def resolve(self, path: str) -> int:
        addr = self.root_obj
        for part in [p for p in path.split("/") if p]:
            nxt = self.lookup(addr, part)
            if nxt is None:
                raise H5Error(f"path component {part!r} of {path!r} not found")
            addr = nxt
        return addr

    # --------------------------------------------------------------- datasets
    def _global_heap_object(self, coll_addr: int, index: int) -> bytes:
        h = self.r(coll_addr, 16)
        if h[:4] != b"GCOL":
            raise H5Error(f"no GCOL signature at {coll_addr}")
        csize = struct.unpack_from("<Q", h, 8)[0]
        d = self.r(coll_addr, csize)
        p = 16
        while p + 16 <= csize:
            idx, _rc, _res, osize = struct.unpack_from("<HHIQ", d, p)
            if idx == 0:
                break
            if idx == index:
                return d[p + 16:p + 16 + osize]
            p += 16 + ((osize + 7) & ~7)
        raise H5Error(f"global heap object {index} not found in {coll_addr}")

    @staticmethod
    def _dataspace(body: bytes) -> list[int]:
        ver, ndims, flags = body[0], body[1], body[2]
        p = 8 if ver == 1 else 4
        dims = [struct.unpack_from("<Q", body, p + 8 * i)[0] for i in range(ndims)]
        return dims

    @staticmethod
    def _datatype(body: bytes) -> dict:
        cls = body[0] & 0x0F
        size = struct.unpack_from("<I", body, 4)[0]
        info = {"class": cls, "size": size, "bits0": body[1]}
        if cls == 0:
            info["signed"] = bool(body[1] & 0x08)
            info["big_endian"] = bool(body[1] & 0x01)
            info["precision"] = struct.unpack_from("<H", body, 10)[0]
        elif cls == 9:
            info["vlen_type"] = body[1] & 0x0F  # 1 = string
        return info

    def _attribute(self, body: bytes) -> tuple[str, object]:
        ver = body[0]
        name_size, dt_size, ds_size = struct.unpack_from("<HHH", body, 2)
        if ver == 1:
            pad = lambda x: (x + 7) & ~7  # noqa: E731
            p = 8
            name = body[p:p + name_size].rstrip(b"\x00").decode("utf-8")
            p += pad(name_size)
            dt = self._datatype(body[p:p + dt_size])
            p += pad(dt_size)
            dims = self._dataspace(body[p:p + ds_size]) if ds_size else []
            p += pad(ds_size)
        elif ver in (2, 3):
            p = 8 if ver == 2 else 9
            name = body[p:p + name_size].rstrip(b"\x00").decode("utf-8")
            p += name_size
            dt = self._datatype(body[p:p + dt_size])
            p += dt_size
            dims = self._dataspace(body[p:p + ds_size]) if ds_size else []
            p += ds_size
        else:
            raise H5Error(f"attribute message version {ver} unsupported")
        n = 1
        for d in dims:
            n *= d
        data = body[p:]
        if dt["class"] == 3:  # fixed-length string
            vals = [data[i * dt["size"]:(i + 1) * dt["size"]].split(b"\x00", 1)[0].decode("utf-8")
                    for i in range(n)]
            return name, vals[0] if not dims else vals
        if dt["class"] == 9 and dt.get("vlen_type") == 1:
            vals = []
            for i in range(n):
                ln, coll, idx = struct.unpack_from("<IQI", data, 16 * i)
                vals.append(self._global_heap_object(coll, idx)[:ln].decode("utf-8"))
            return name, vals[0] if not dims else vals
        if dt["class"] == 0:
            fmt = {1: "B", 2: "H", 4: "I", 8: "Q"}[dt["size"]]
            if dt["signed"]:
                fmt = fmt.lower()
            fmt = (">" if dt["big_endian"] else "<") + fmt * n
            vals = list(struct.unpack_from(fmt, data, 0))
            return name, vals[0] if not dims else vals
        return name, None

    def dataset_info(self, obj_addr: int) -> dict:
        info: dict = {"attrs": {}, "filters": False}
        for mtype, _f, body in self.object_messages(obj_addr):
            if mtype == 0x0001:
                info["dims"] = self._dataspace(body)
            elif mtype == 0x0003:
                info["dtype"] = self._datatype(body)
            elif mtype == 0x000B:
                info["filters"] = True
            elif mtype == 0x0008:
                ver = body[0]
                if ver == 3:
                    cls = body[1]
                    if cls != 1:
                        raise H5Error(f"layout class {cls} unsupported (contiguous only)")
                    info["data_addr"], info["data_size"] = struct.unpack_from("<QQ", body, 2)
                elif ver in (1, 2):
                    ndims, cls = body[1], body[2]
                    if cls != 1:
                        raise H5Error(f"layout class {cls} unsupported (contiguous only)")
                    info["data_addr"] = struct.unpack_from("<Q", body, 8)[0]
                    info["data_size"] = None
                else:
                    raise H5Error(f"layout version {ver} unsupported")
            elif mtype == 0x000C:
                k, v = self._attribute(body)
                info["attrs"][k] = v
        return info


def parse_metadata_attr(info: dict) -> dict:
    raw = info["attrs"].get("metadata")
    if not isinstance(raw, str):
        raise H5Error("chunk dataset has no string 'metadata' attribute")
    return json.loads(raw)
