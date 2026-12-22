#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for the Jeon et al. phase-field files.

Supported subset (anything else fails loudly):
  * superblock version 0 (8-byte offsets and lengths)
  * old-style groups: v1 group B-trees ('TREE' type 0), symbol nodes ('SNOD'),
    local heaps ('HEAP')
  * version-1 object headers with continuation messages
  * dataspace (msg 0x1), datatype (msg 0x3), layout v3 (msg 0x8),
    filter pipeline v1/v2 (msg 0xB)
  * chunked datasets indexed by v1 chunk B-trees ('TREE' type 1)
  * deflate (filter id 1) as the only allowed filter

The reader works on any object exposing ``read(offset, length) -> bytes`` so
that the same code can run against a local mmap (build/verify) or a lazy
HTTP range reader (probe only).
"""
from __future__ import annotations

import struct
import zlib

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF


class H5Error(ValueError):
    pass


class BytesSource:
    """Adapter for bytes / mmap objects."""

    def __init__(self, buf) -> None:
        self.buf = buf

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or offset + length > len(self.buf):
            raise H5Error(f"read beyond end of file: offset={offset} length={length}")
        return bytes(self.buf[offset : offset + length])

    def size(self) -> int:
        return len(self.buf)


class H5File:
    def __init__(self, source) -> None:
        self.src = source
        sb = self.src.read(0, 96)
        if sb[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        version = sb[8]
        if version != 0:
            raise H5Error(f"unsupported superblock version {version}")
        size_offsets, size_lengths = sb[13], sb[14]
        if size_offsets != 8 or size_lengths != 8:
            raise H5Error(f"unsupported offset/length sizes {size_offsets}/{size_lengths}")
        self.leaf_k, self.internal_k = struct.unpack_from("<HH", sb, 16)
        base, _freespace, eof, _driver = struct.unpack_from("<4Q", sb, 24)
        if base != 0:
            raise H5Error(f"unsupported base address {base}")
        self.eof = eof
        self.root_entry = self._symbol_entry(sb, 56)
        self.superblock_version = version

    # ------------------------------------------------------------------ groups
    @staticmethod
    def _symbol_entry(buf: bytes, pos: int) -> dict:
        name_off, header, cache_type, _res = struct.unpack_from("<QQII", buf, pos)
        entry = {"name_offset": name_off, "header": header, "cache_type": cache_type}
        if cache_type == 1:
            btree, heap = struct.unpack_from("<QQ", buf, pos + 24)
            entry["btree"] = btree
            entry["heap"] = heap
        return entry

    def _local_heap(self, address: int) -> bytes:
        hdr = self.src.read(address, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error(f"bad local heap at {address}")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        return self.src.read(data_addr, data_size)

    @staticmethod
    def _heap_name(heap: bytes, offset: int) -> str:
        end = heap.index(b"\x00", offset)
        return heap[offset:end].decode("ascii")

    def _group_table(self, entry: dict) -> tuple[int, int]:
        if entry.get("cache_type") == 1:
            return entry["btree"], entry["heap"]
        # Fall back to the symbol-table message (0x11) in the object header.
        for mtype, data in self.object_messages(entry["header"]):
            if mtype == 0x11:
                return struct.unpack_from("<QQ", data, 0)
        raise H5Error(f"object at {entry['header']} is not an old-style group")

    def list_group(self, entry: dict) -> dict[str, dict]:
        btree, heap_addr = self._group_table(entry)
        heap = self._local_heap(heap_addr)
        out: dict[str, dict] = {}
        self._walk_group_btree(btree, heap, out)
        return out

    def _walk_group_btree(self, address: int, heap: bytes, out: dict) -> None:
        hdr = self.src.read(address, 24)
        if hdr[:4] != b"TREE":
            raise H5Error(f"bad group B-tree node at {address}")
        node_type, level, used = hdr[4], hdr[5], struct.unpack_from("<H", hdr, 6)[0]
        if node_type != 0:
            raise H5Error(f"expected group B-tree (type 0) at {address}, got {node_type}")
        body = self.src.read(address + 24, (2 * used + 1) * 8)
        children = [struct.unpack_from("<Q", body, 8 + 16 * i)[0] for i in range(used)]
        for child in children:
            if level > 0:
                self._walk_group_btree(child, heap, out)
            else:
                self._read_snod(child, heap, out)

    def _read_snod(self, address: int, heap: bytes, out: dict) -> None:
        hdr = self.src.read(address, 8)
        if hdr[:4] != b"SNOD" or hdr[4] != 1:
            raise H5Error(f"bad symbol node at {address}")
        count = struct.unpack_from("<H", hdr, 6)[0]
        body = self.src.read(address + 8, 40 * count)
        for i in range(count):
            entry = self._symbol_entry(body, 40 * i)
            name = self._heap_name(heap, entry["name_offset"])
            if name in out:
                raise H5Error(f"duplicate link name {name!r}")
            out[name] = entry

    def resolve(self, path: str) -> dict:
        entry = self.root_entry
        for part in [p for p in path.split("/") if p]:
            children = self.list_group(entry)
            if part not in children:
                raise H5Error(f"missing link {part!r} in {path!r}")
            entry = children[part]
        return entry

    # ---------------------------------------------------------- object header
    def object_messages(self, address: int) -> list[tuple[int, bytes]]:
        hdr = self.src.read(address, 16)
        if hdr[:4] == b"OHDR":
            raise H5Error(f"unsupported version-2 object header at {address}")
        version, _res, nmsgs, _refcount, size = struct.unpack_from("<BBHII", hdr, 0)
        if version != 1:
            raise H5Error(f"unsupported object header version {version} at {address}")
        blocks = [(address + 16, size)]
        messages: list[tuple[int, bytes]] = []
        while blocks:
            start, length = blocks.pop(0)
            buf = self.src.read(start, length)
            pos = 0
            while pos + 8 <= length:
                mtype, msize, _flags = struct.unpack_from("<HHB", buf, pos)
                data = buf[pos + 8 : pos + 8 + msize]
                if len(data) != msize:
                    raise H5Error(f"truncated header message at {start + pos}")
                if mtype == 0x10:
                    cont_off, cont_len = struct.unpack_from("<QQ", data, 0)
                    blocks.append((cont_off, cont_len))
                elif mtype != 0:
                    messages.append((mtype, data))
                pos += 8 + msize
        if len(messages) > nmsgs:
            raise H5Error(f"object header at {address} has more messages than declared")
        return messages

    def dataset_info(self, entry_or_address) -> dict:
        address = entry_or_address["header"] if isinstance(entry_or_address, dict) else entry_or_address
        info: dict = {"header": address, "filters": []}
        seen = set()
        for mtype, data in self.object_messages(address):
            seen.add(mtype)
            if mtype == 0x1:
                info["shape"] = self._parse_dataspace(data)
            elif mtype == 0x3:
                info["dtype"] = self._parse_datatype(data)
            elif mtype == 0x8:
                info["layout"] = self._parse_layout(data)
            elif mtype == 0xB:
                info["filters"] = self._parse_filters(data)
        for need, name in ((0x1, "dataspace"), (0x3, "datatype"), (0x8, "layout")):
            if need not in seen:
                raise H5Error(f"object at {address} lacks a {name} message")
        return info

    @staticmethod
    def _parse_dataspace(data: bytes) -> tuple[int, ...]:
        version, rank, flags = data[0], data[1], data[2]
        if version == 1:
            pos = 8
        elif version == 2:
            if data[3] != 1:
                raise H5Error(f"unsupported dataspace type {data[3]}")
            pos = 4
        else:
            raise H5Error(f"unsupported dataspace version {version}")
        dims = struct.unpack_from(f"<{rank}Q", data, pos)
        return tuple(dims)

    @staticmethod
    def _parse_datatype(data: bytes) -> dict:
        cls = data[0] & 0x0F
        version = data[0] >> 4
        bits0 = data[1]
        size = struct.unpack_from("<I", data, 4)[0]
        dtype = {"class": cls, "version": version, "size": size, "bits0": bits0}
        if cls == 1:
            dtype["byte_order"] = "big" if bits0 & 0x01 else "little"
            if bits0 & 0x40:
                dtype["byte_order"] = "vax"
            off, prec, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", data, 8)
            dtype.update(
                bit_offset=off,
                precision=prec,
                exp_loc=eloc,
                exp_size=esize,
                mant_loc=mloc,
                mant_size=msize,
                exp_bias=bias,
            )
        return dtype

    @staticmethod
    def _parse_layout(data: bytes) -> dict:
        version = data[0]
        if version != 3:
            raise H5Error(f"unsupported layout message version {version}")
        cls = data[1]
        if cls != 2:
            raise H5Error(f"unsupported layout class {cls} (only chunked supported)")
        ndims = data[2]
        btree = struct.unpack_from("<Q", data, 3)[0]
        dims = struct.unpack_from(f"<{ndims}I", data, 11)
        return {"version": version, "class": cls, "btree": btree, "chunk_dims": tuple(dims)}

    @staticmethod
    def _parse_filters(data: bytes) -> list[dict]:
        version, nfilters = data[0], data[1]
        filters = []
        if version == 1:
            pos = 8
        elif version == 2:
            pos = 2
        else:
            raise H5Error(f"unsupported filter pipeline version {version}")
        for _ in range(nfilters):
            fid = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            name_len = 0
            if version == 1 or fid >= 256:
                name_len = struct.unpack_from("<H", data, pos)[0]
                pos += 2
            flags, nvals = struct.unpack_from("<HH", data, pos)
            pos += 4
            if version == 1 and name_len:
                name_len = (name_len + 7) // 8 * 8
            pos += name_len
            vals = list(struct.unpack_from(f"<{nvals}I", data, pos))
            pos += 4 * nvals
            if version == 1 and nvals % 2:
                pos += 4
            filters.append({"id": fid, "flags": flags, "client_data": vals})
        return filters

    # ------------------------------------------------------------------ chunks
    def chunk_records(self, btree: int, ndims: int) -> list[dict]:
        """Return [{'offsets', 'size', 'filter_mask', 'address'}] for every chunk."""
        out: list[dict] = []
        self._walk_chunk_btree(btree, ndims, out, set())
        return out

    def _walk_chunk_btree(self, address: int, ndims: int, out: list, seen: set) -> None:
        if address in seen:
            raise H5Error(f"cycle in chunk B-tree at {address}")
        seen.add(address)
        hdr = self.src.read(address, 24)
        if hdr[:4] != b"TREE":
            raise H5Error(f"bad chunk B-tree node at {address}")
        node_type, level, used = hdr[4], hdr[5], struct.unpack_from("<H", hdr, 6)[0]
        if node_type != 1:
            raise H5Error(f"expected chunk B-tree (type 1) at {address}, got {node_type}")
        key_size = 8 + 8 * ndims
        body = self.src.read(address + 24, (used + 1) * key_size + used * 8)
        pos = 0
        for _ in range(used):
            size, mask = struct.unpack_from("<II", body, pos)
            offsets = struct.unpack_from(f"<{ndims}Q", body, pos + 8)
            child = struct.unpack_from("<Q", body, pos + key_size)[0]
            pos += key_size + 8
            if level > 0:
                self._walk_chunk_btree(child, ndims, out, seen)
            else:
                out.append({"offsets": offsets, "size": size, "filter_mask": mask, "address": child})


IEEE_F64_LE = {
    "class": 1,
    "size": 8,
    "byte_order": "little",
    "bit_offset": 0,
    "precision": 64,
    "exp_loc": 52,
    "exp_size": 11,
    "mant_loc": 0,
    "mant_size": 52,
    "exp_bias": 1023,
}


def check_f64_deflate_1d(info: dict, length: int) -> None:
    """Fail loudly unless the dataset is 1-D LE IEEE f64, chunked, deflate-only."""
    if info.get("shape") != (length,):
        raise H5Error(f"dataset shape {info.get('shape')} != ({length},)")
    dtype = info["dtype"]
    for key, want in IEEE_F64_LE.items():
        if dtype.get(key) != want:
            raise H5Error(f"datatype field {key}={dtype.get(key)!r} != {want!r}")
    layout = info["layout"]
    if len(layout["chunk_dims"]) != 2 or layout["chunk_dims"][1] != 8:
        raise H5Error(f"unexpected chunk dims {layout['chunk_dims']}")
    filters = info["filters"]
    if [f["id"] for f in filters] != [1]:
        raise H5Error(f"filter pipeline must be exactly [deflate], got {filters}")


def read_f64_1d(h5: H5File, info: dict, length: int) -> bytes:
    """Decode a checked 1-D deflate-chunked f64 dataset to raw LE bytes."""
    check_f64_deflate_1d(info, length)
    chunk_len = info["layout"]["chunk_dims"][0]
    records = h5.chunk_records(info["layout"]["btree"], 2)
    expected = list(range(0, length, chunk_len))
    starts = sorted(r["offsets"][0] for r in records)
    if starts != expected:
        raise H5Error(f"chunk grid mismatch: {len(starts)} chunks, expected {len(expected)}")
    out = bytearray(length * 8)
    for rec in records:
        if rec["filter_mask"] != 0:
            raise H5Error(f"chunk with non-zero filter mask {rec['filter_mask']}")
        if rec["offsets"][1] != 0:
            raise H5Error(f"unexpected element-axis chunk offset {rec['offsets']}")
        raw = zlib.decompress(h5.src.read(rec["address"], rec["size"]))
        if len(raw) != chunk_len * 8:
            raise H5Error(f"decompressed chunk is {len(raw)} bytes, expected {chunk_len * 8}")
        start = rec["offsets"][0]
        keep = min(chunk_len, length - start)
        out[start * 8 : (start + keep) * 8] = raw[: keep * 8]
    return bytes(out)
