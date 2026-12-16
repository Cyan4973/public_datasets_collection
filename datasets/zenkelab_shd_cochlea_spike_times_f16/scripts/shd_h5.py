#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for the Spiking Heidelberg Digits files.

Scope (everything else is rejected loudly):
  * superblock version 0, 8-byte offsets and lengths, base address 0
  * old-style groups (symbol table message, v1 group B-tree, SNOD, local heap)
  * version-1 object headers with continuation messages
  * simple dataspaces (version 1), rank 1
  * chunked layout (layout message version 3, class 2) indexed by a v1
    raw-data-chunk B-tree
  * filter pipeline version 1 with any combination of shuffle (id 2) and
    deflate (id 1); per-chunk filter masks are honoured
  * fixed-size element datasets (labels, speaker) and variable-length
    sequence datasets (PyTables VLArray: 16-byte on-disk hvl_t = u32 sequence
    length + u64 global-heap collection address + u32 object index), with the
    sequence payload read out of GCOL global-heap collections

The source files are opened read-only through mmap; no third-party packages.
"""
from __future__ import annotations

import mmap
import struct
import zlib
from pathlib import Path

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEFINED_ADDRESS = 0xFFFFFFFFFFFFFFFF

# Exact on-disk datatype messages (message type 0x0003) of the SHD datasets.
# spikes/times: class 9 (variable-length sequence) of size 16 whose base type
# is class 1 (floating point), size 2, little-endian (byte-order bit 0 = 0),
# bit offset 0, precision 16, exponent at bit 10 with 5 bits, mantissa at
# bit 0 with 10 bits, exponent bias 15 -> IEEE 754 binary16.
DTYPE_VLEN_F16LE = bytes.fromhex(
    "19000000" "10000000" "11200f00" "02000000" "00001000" "0a05000a" "0f000000"
)
# spikes/units: variable-length sequence of class 0 (fixed point), size 2,
# little-endian, unsigned, precision 16 -> uint16.
DTYPE_VLEN_U16LE = bytes.fromhex(
    "19000000" "10000000" "10000000" "02000000" "00001000"
)
# labels, extra/speaker: fixed point, size 2, little-endian, unsigned.
DTYPE_U16LE = bytes.fromhex("10000000" "02000000" "00001000")


class H5Error(ValueError):
    pass


def _u16(raw, off):
    return struct.unpack_from("<H", raw, off)[0]


def _u32(raw, off):
    return struct.unpack_from("<I", raw, off)[0]


def _u64(raw, off):
    return struct.unpack_from("<Q", raw, off)[0]


def unshuffle(data: bytes, element_size: int) -> bytes:
    """Inverse of the HDF5 shuffle filter (byte planes -> interleaved)."""
    if element_size <= 1:
        return bytes(data)
    count = len(data) // element_size
    if count <= 1:
        return bytes(data)
    out = bytearray(len(data))
    body = count * element_size
    for plane in range(element_size):
        out[plane:body:element_size] = data[plane * count:(plane + 1) * count]
    out[body:] = data[body:]
    return bytes(out)


def shuffle(data: bytes, element_size: int) -> bytes:
    """Forward HDF5 shuffle (used only by the synthetic self-test)."""
    if element_size <= 1:
        return bytes(data)
    count = len(data) // element_size
    if count <= 1:
        return bytes(data)
    body = count * element_size
    planes = [bytes(data[plane:body:element_size]) for plane in range(element_size)]
    return b"".join(planes) + bytes(data[body:])


class Dataset:
    def __init__(self, name, shape, dtype_raw, element_size, filters, chunk_dims, btree):
        self.name = name
        self.shape = shape
        self.dtype_raw = dtype_raw
        self.element_size = element_size
        self.filters = filters  # list of (filter_id, client_values) in write order
        self.chunk_dims = chunk_dims  # (rows, element_size)
        self.btree = btree


class H5File:
    def __init__(self, source):
        """`source` is a path (opened via mmap) or any bytes-like buffer."""
        self._handle = None
        if isinstance(source, (str, Path)):
            self._handle = open(source, "rb")
            self.raw = mmap.mmap(self._handle.fileno(), 0, access=mmap.ACCESS_READ)
        else:
            self.raw = source
        self.size = len(self.raw)
        self._gcol_cache: dict[int, dict[int, tuple[int, int]]] = {}
        self._parse_superblock()

    def close(self):
        if self._handle is not None:
            self.raw.close()
            self._handle.close()
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- low-level helpers -------------------------------------------------
    def _bytes(self, off: int, length: int) -> bytes:
        if off < 0 or length < 0 or off + length > self.size:
            raise H5Error(f"read {off}+{length} beyond file size {self.size}")
        return bytes(self.raw[off:off + length])

    def _parse_superblock(self):
        head = self._bytes(0, 96)
        if head[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        if head[8] != 0:
            raise H5Error(f"unsupported superblock version {head[8]}")
        if head[13] != 8 or head[14] != 8:
            raise H5Error("unsupported offset/length sizes")
        if _u64(head, 24) != 0:
            raise H5Error("nonzero base address")
        self.eof_address = _u64(head, 40)
        # Root group symbol table entry starts at byte 56.
        self.root_header = _u64(head, 64)
        if _u32(head, 72) != 1:
            raise H5Error("root symbol-table entry has no cached B-tree/heap")
        self.root_btree = _u64(head, 80)
        self.root_heap = _u64(head, 88)

    def object_messages(self, off: int) -> list[tuple[int, bytes]]:
        head = self._bytes(off, 16)
        if head[0] != 1:
            raise H5Error(f"unsupported object header version {head[0]} at {off}")
        count = _u16(head, 2)
        blocks = [(off + 16, _u32(head, 8))]
        messages: list[tuple[int, bytes]] = []
        while blocks and len(messages) < count:
            cursor, length = blocks.pop(0)
            block = self._bytes(cursor, length)
            pos = 0
            while pos + 8 <= length and len(messages) < count:
                mtype = _u16(block, pos)
                msize = _u16(block, pos + 2)
                if pos + 8 + msize > length:
                    raise H5Error(f"object header message overruns block at {off}")
                payload = block[pos + 8:pos + 8 + msize]
                if mtype == 0x0010:
                    blocks.append((_u64(payload, 0), _u64(payload, 8)))
                messages.append((mtype, payload))
                pos += 8 + msize
        if len(messages) != count:
            raise H5Error(f"object header at {off}: {len(messages)} of {count} messages")
        return messages

    def _group_links(self, btree: int, heap: int) -> dict[str, tuple[int, bytes]]:
        hhead = self._bytes(heap, 32)
        if hhead[:4] != b"HEAP" or hhead[4] != 0:
            raise H5Error(f"bad local heap at {heap}")
        heap_size = _u64(hhead, 8)
        heap_data = _u64(hhead, 24)
        names = self._bytes(heap_data, heap_size)
        links: dict[str, tuple[int, bytes]] = {}
        visited: set[int] = set()

        def walk(addr: int, expect_level: int | None):
            if addr in visited:
                raise H5Error(f"cyclic group B-tree at {addr}")
            visited.add(addr)
            node = self._bytes(addr, 24)
            if node[:4] != b"TREE" or node[4] != 0:
                raise H5Error(f"bad group B-tree node at {addr}")
            level = node[5]
            if expect_level is not None and level != expect_level:
                raise H5Error("group B-tree level mismatch")
            entries = _u16(node, 6)
            body = self._bytes(addr + 24, entries * 16 + 8)
            for i in range(entries):
                child = _u64(body, 8 + i * 16)
                if level:
                    walk(child, level - 1)
                    continue
                snod = self._bytes(child, 8)
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"bad symbol table node at {child}")
                symbols = _u16(snod, 6)
                table = self._bytes(child + 8, symbols * 40)
                for j in range(symbols):
                    entry = table[j * 40:(j + 1) * 40]
                    name_off = _u64(entry, 0)
                    end = names.find(b"\0", name_off)
                    if end < 0:
                        raise H5Error("unterminated link name")
                    name = names[name_off:end].decode("ascii")
                    if name in links:
                        raise H5Error(f"duplicate link {name}")
                    links[name] = (_u64(entry, 8), entry)

        walk(btree, None)
        return links

    def resolve(self, path: str) -> int:
        btree, heap = self.root_btree, self.root_heap
        header = self.root_header
        parts = [p for p in path.split("/") if p]
        for depth, part in enumerate(parts):
            links = self._group_links(btree, heap)
            if part not in links:
                raise H5Error(f"link {part!r} not found (have {sorted(links)})")
            header, entry = links[part]
            if depth + 1 < len(parts):
                stab = [p for t, p in self.object_messages(header) if t == 0x0011]
                if len(stab) != 1:
                    raise H5Error(f"{part!r} is not an old-style group")
                btree, heap = _u64(stab[0], 0), _u64(stab[0], 8)
        return header

    def dataset(self, path: str) -> Dataset:
        messages = self.object_messages(self.resolve(path))
        by_type: dict[int, list[bytes]] = {}
        for mtype, payload in messages:
            by_type.setdefault(mtype, []).append(payload)
        for needed in (0x0001, 0x0003, 0x0008):
            if len(by_type.get(needed, [])) != 1:
                raise H5Error(f"{path}: expected exactly one message 0x{needed:04x}")
        space = by_type[0x0001][0]
        if space[0] != 1:
            raise H5Error(f"{path}: unsupported dataspace version {space[0]}")
        rank = space[1]
        if rank != 1:
            raise H5Error(f"{path}: expected rank 1, got {rank}")
        shape = (_u64(space, 8),)
        dtype_raw = by_type[0x0003][0]
        element_size = _u32(dtype_raw, 4)
        filters: list[tuple[int, tuple[int, ...]]] = []
        for payload in by_type.get(0x000B, []):
            filters.extend(self._filters(path, payload))
        layout = by_type[0x0008][0]
        if layout[0] != 3 or layout[1] != 2:
            raise H5Error(f"{path}: expected layout v3 chunked, got {layout[:2].hex()}")
        dims = layout[2]
        if dims != rank + 1:
            raise H5Error(f"{path}: chunk dimensionality {dims} != rank+1")
        btree = _u64(layout, 3)
        chunk_dims = struct.unpack_from("<" + "I" * dims, layout, 11)
        if chunk_dims[-1] != element_size:
            raise H5Error(f"{path}: chunk element size {chunk_dims[-1]} != {element_size}")
        return Dataset(path, shape, dtype_raw, element_size, filters, chunk_dims, btree)

    @staticmethod
    def _filters(path: str, payload: bytes) -> list[tuple[int, tuple[int, ...]]]:
        if payload[0] != 1:
            raise H5Error(f"{path}: unsupported filter pipeline version {payload[0]}")
        count = payload[1]
        pos = 8
        result = []
        for _ in range(count):
            fid, name_len, _flags, nvals = struct.unpack_from("<HHHH", payload, pos)
            pos += 8 + name_len
            values = struct.unpack_from("<" + "I" * nvals, payload, pos)
            pos += 4 * nvals
            if nvals % 2:
                pos += 4
            if fid not in (1, 2):
                raise H5Error(f"{path}: unsupported filter id {fid}")
            result.append((fid, tuple(values)))
        return result

    # -- chunked data ------------------------------------------------------
    def chunk_index(self, ds: Dataset) -> list[tuple[int, int, int, int]]:
        """Return sorted (row_offset, address, stored_size, filter_mask)."""
        found = []
        visited: set[int] = set()
        key_size = 8 + 8 * len(ds.chunk_dims)

        def walk(addr: int, expect_level: int | None):
            if addr in visited:
                raise H5Error(f"cyclic chunk B-tree at {addr}")
            visited.add(addr)
            node = self._bytes(addr, 24)
            if node[:4] != b"TREE" or node[4] != 1:
                raise H5Error(f"bad chunk B-tree node at {addr}")
            level = node[5]
            if expect_level is not None and level != expect_level:
                raise H5Error("chunk B-tree level mismatch")
            entries = _u16(node, 6)
            body = self._bytes(addr + 24, entries * (key_size + 8) + key_size)
            for i in range(entries):
                k = i * (key_size + 8)
                size, mask = struct.unpack_from("<II", body, k)
                offsets = struct.unpack_from("<" + "Q" * len(ds.chunk_dims), body, k + 8)
                child = _u64(body, k + key_size)
                if level:
                    walk(child, level - 1)
                else:
                    if any(offsets[1:]):
                        raise H5Error(f"{ds.name}: unexpected chunk offsets {offsets}")
                    found.append((offsets[0], child, size, mask))

        walk(ds.btree, None)
        found.sort()
        rows_per_chunk = ds.chunk_dims[0]
        expected = list(range(0, ds.shape[0], rows_per_chunk))
        if [c[0] for c in found] != expected:
            raise H5Error(f"{ds.name}: incomplete or irregular chunk grid")
        return found

    def _decode_chunk(self, ds: Dataset, addr: int, size: int, mask: int) -> bytes:
        data = self._bytes(addr, size)
        for position in range(len(ds.filters) - 1, -1, -1):
            if mask & (1 << position):
                continue
            fid, values = ds.filters[position]
            if fid == 1:
                try:
                    data = zlib.decompress(data)
                except zlib.error as exc:
                    raise H5Error(f"{ds.name}: deflate failure at {addr}: {exc}") from exc
            elif fid == 2:
                elem = values[0] if values else ds.element_size
                data = unshuffle(data, elem)
        expected = ds.chunk_dims[0] * ds.element_size
        if len(data) != expected:
            raise H5Error(f"{ds.name}: chunk at {addr} decoded to {len(data)} != {expected}")
        return data

    def read_elements(self, ds: Dataset) -> bytes:
        """Concatenated raw element bytes of a rank-1 chunked dataset."""
        rows = ds.shape[0]
        out = bytearray()
        for row_off, addr, size, mask in self.chunk_index(ds):
            chunk = self._decode_chunk(ds, addr, size, mask)
            keep = min(ds.chunk_dims[0], rows - row_off)
            out += chunk[:keep * ds.element_size]
        if len(out) != rows * ds.element_size:
            raise H5Error(f"{ds.name}: element byte count mismatch")
        return bytes(out)

    # -- global heap -------------------------------------------------------
    def _collection(self, addr: int) -> dict[int, tuple[int, int]]:
        cached = self._gcol_cache.get(addr)
        if cached is not None:
            return cached
        head = self._bytes(addr, 16)
        if head[:4] != b"GCOL" or head[4] != 1:
            raise H5Error(f"bad global heap collection at {addr}")
        total = _u64(head, 8)
        if total < 16 or addr + total > self.size:
            raise H5Error(f"global heap collection at {addr} has bad size {total}")
        objects: dict[int, tuple[int, int]] = {}
        pos = addr + 16
        end = addr + total
        while pos + 16 <= end:
            index, _refs = struct.unpack_from("<HH", self.raw, pos)
            osize = _u64(self.raw, pos + 8)
            if index == 0:
                break  # free-space object terminates the collection
            data_off = pos + 16
            if data_off + osize > end:
                raise H5Error(f"global heap object {index} at {addr} overruns collection")
            if index in objects:
                raise H5Error(f"duplicate global heap object {index} at {addr}")
            objects[index] = (data_off, osize)
            pos = data_off + ((osize + 7) & ~7)
        self._gcol_cache[addr] = objects
        return objects

    def heap_object(self, addr: int, index: int) -> bytes:
        objects = self._collection(addr)
        if index not in objects:
            raise H5Error(f"global heap object {index} missing in collection {addr}")
        off, size = objects[index]
        return self._bytes(off, size)

    def iter_vlen(self, ds: Dataset, base_size: int):
        """Yield (row, raw_payload_bytes) for a VLArray dataset."""
        if ds.element_size != 16:
            raise H5Error(f"{ds.name}: expected 16-byte hvl_t elements")
        refs = self.read_elements(ds)
        for row in range(ds.shape[0]):
            length, coll, index = struct.unpack_from("<IQI", refs, row * 16)
            if length == 0:
                yield row, b""
                continue
            payload = self.heap_object(coll, index)
            if len(payload) != length * base_size:
                raise H5Error(
                    f"{ds.name}[{row}]: heap object holds {len(payload)} bytes, "
                    f"expected {length} x {base_size}"
                )
            yield row, payload
