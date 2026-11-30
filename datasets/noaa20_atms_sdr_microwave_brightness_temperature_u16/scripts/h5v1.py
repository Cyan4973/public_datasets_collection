#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the HDF5 subset used by JPSS IDPS SDR files
(adapted from the accepted noaa20_cris_fsr_sdr_radiance_spectra_f32 recipe,
generalized from float32 to any fixed-size element).

Scope (everything else is rejected loudly):
- superblock version 0 behind an optional user block (signature searched at
  0, 512, 1024, 2048, ...); all file addresses are relative to the base address
- version-1 object headers with continuation messages
- old-style symbol-table groups (v1 group B-tree + SNOD nodes + local heap)
- dataspace v1/v2, datatype class 0 (fixed-point) and 1 (IEEE float),
  layout v3 (contiguous or chunked with a v1 raw-data chunk B-tree),
  filter pipeline v1/v2
- filters: deflate (id 1) and shuffle (id 2) only
"""
from __future__ import annotations

import struct
import zlib

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

MSG_DATASPACE = 0x0001
MSG_DATATYPE = 0x0003
MSG_LAYOUT = 0x0008
MSG_FILTERS = 0x000B
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011

FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2


class H5Error(ValueError):
    pass


class H5File:
    """Read-only view over one complete in-memory HDF5 file (bytes or mmap)."""

    def __init__(self, raw):
        self.raw = raw
        self.sb = self._find_superblock()
        sb = self.sb
        if raw[sb + 8] != 0:
            raise H5Error(f"unsupported superblock version {raw[sb + 8]}")
        fs_ver, root_ver, _r1, sh_ver, so, sl, _r2 = struct.unpack_from("<7B", raw, sb + 9)
        if (fs_ver, root_ver, sh_ver, so, sl) != (0, 0, 0, 8, 8):
            raise H5Error("unexpected superblock v0 field values")
        self.leaf_k, self.internal_k = struct.unpack_from("<HH", raw, sb + 16)
        base, _free, eof, _driver = struct.unpack_from("<4Q", raw, sb + 24)
        if base != sb:
            raise H5Error(f"base address {base} != superblock offset {sb}")
        self.base = base
        if eof not in (len(raw), len(raw) - base):
            raise H5Error(f"superblock end-of-file {eof} inconsistent with file size {len(raw)}")
        _name_off, self.root_header, cache_type, _res = struct.unpack_from("<QQII", raw, sb + 56)
        self.root_btree = self.root_heap = None
        if cache_type == 1:
            self.root_btree, self.root_heap = struct.unpack_from("<QQ", raw, sb + 80)

    def _find_superblock(self) -> int:
        offset = 0
        while offset + 8 <= len(self.raw):
            if self.raw[offset:offset + 8] == HDF5_SIGNATURE:
                return offset
            offset = 512 if offset == 0 else offset * 2
        raise H5Error("missing HDF5 signature")

    def addr(self, relative: int) -> int:
        if relative == UNDEF:
            raise H5Error("undefined address dereferenced")
        absolute = self.base + relative
        if absolute < 0 or absolute >= len(self.raw):
            raise H5Error(f"address {relative} outside file")
        return absolute

    def _sig(self, absolute: int, signature: bytes) -> None:
        if self.raw[absolute:absolute + len(signature)] != signature:
            raise H5Error(f"expected {signature!r} at {absolute}")

    # --------------------------------------------------------- object headers
    def messages(self, header: int) -> list[tuple[int, int, bytes]]:
        """(type, flags, payload) of every non-null message in a v1 object header."""
        raw = self.raw
        a = self.addr(header)
        version, _res, count, _refs, size = struct.unpack_from("<BBHII", raw, a)
        if version != 1:
            raise H5Error(f"unsupported object header version {version} at {header}")
        pending = [(a + 16, a + 16 + size)]
        out: list[tuple[int, int, bytes]] = []
        seen = 0
        visited = {a}
        while pending:
            start, end = pending.pop(0)
            if end > len(raw):
                raise H5Error("object header block exceeds file")
            cursor = start
            while cursor + 8 <= end:
                mtype, msize, mflags = struct.unpack_from("<HHB", raw, cursor)
                payload_start = cursor + 8
                payload_end = payload_start + msize
                if payload_end > end:
                    raise H5Error("object header message exceeds its block")
                payload = bytes(raw[payload_start:payload_end])
                seen += 1
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    cabs = self.addr(caddr)
                    if cabs in visited:
                        raise H5Error("object header continuation loop")
                    visited.add(cabs)
                    pending.append((cabs, cabs + clen))
                elif mtype != 0:
                    out.append((mtype, mflags, payload))
                cursor = payload_end
        if seen != count:
            raise H5Error(f"object header message count {seen} != declared {count}")
        return out

    @staticmethod
    def single(messages: list[tuple[int, int, bytes]], mtype: int) -> bytes:
        found = [payload for kind, _flags, payload in messages if kind == mtype]
        if len(found) != 1:
            raise H5Error(f"expected one message of type {mtype:#x}, found {len(found)}")
        return found[0]

    # ------------------------------------------------------------------ groups
    def _heap_name(self, heap_data: int, offset: int) -> str:
        start = heap_data + offset
        end = self.raw.find(b"\x00", start) if hasattr(self.raw, "find") else -1
        if end < 0:
            raise H5Error("unterminated local heap name")
        return bytes(self.raw[start:end]).decode("ascii")

    def group_links(self, header: int) -> dict[str, int]:
        """Name -> object header address for an old-style symbol-table group."""
        raw = self.raw
        table = self.single(self.messages(header), MSG_SYMBOL_TABLE)
        btree, heap = struct.unpack_from("<QQ", table, 0)
        h = self.addr(heap)
        self._sig(h, b"HEAP")
        if raw[h + 4] != 0:
            raise H5Error("unsupported local heap version")
        _dsize, _free, data_addr = struct.unpack_from("<QQQ", raw, h + 8)
        heap_data = self.addr(data_addr)
        out: dict[str, int] = {}

        def visit(node_rel: int, expected_level: int | None) -> None:
            node = self.addr(node_rel)
            self._sig(node, b"TREE")
            if raw[node + 4] != 0:
                raise H5Error("group B-tree node has wrong type")
            level = raw[node + 5]
            if expected_level is not None and level != expected_level:
                raise H5Error("group B-tree level mismatch")
            used = struct.unpack_from("<H", raw, node + 6)[0]
            pos = node + 24 + 8  # skip key 0
            for _ in range(used):
                child = struct.unpack_from("<Q", raw, pos)[0]
                pos += 16  # child + next key
                if level == 0:
                    snod = self.addr(child)
                    self._sig(snod, b"SNOD")
                    if raw[snod + 4] != 1:
                        raise H5Error("unsupported SNOD version")
                    nsym = struct.unpack_from("<H", raw, snod + 6)[0]
                    for i in range(nsym):
                        e = snod + 8 + 40 * i
                        name_off, obj = struct.unpack_from("<QQ", raw, e)
                        name = self._heap_name(heap_data, name_off)
                        if name in out:
                            raise H5Error(f"duplicate group member {name!r}")
                        out[name] = obj
                else:
                    visit(child, level - 1)

        visit(btree, None)
        return out

    def resolve(self, path: str) -> int:
        header = self.root_header
        for part in [p for p in path.split("/") if p]:
            links = self.group_links(header)
            if part not in links:
                raise H5Error(f"missing HDF5 path component {part!r} in {path!r}")
            header = links[part]
        return header

    # ---------------------------------------------------------------- datasets
    def dataset(self, header: int) -> dict:
        messages = self.messages(header)
        info: dict = {
            "shape": decode_dataspace(self.single(messages, MSG_DATASPACE)),
            "dtype": decode_datatype(self.single(messages, MSG_DATATYPE)),
            "filters": [],
        }
        filters = [payload for kind, _f, payload in messages if kind == MSG_FILTERS]
        if len(filters) > 1:
            raise H5Error("multiple filter pipeline messages")
        if filters:
            info["filters"] = decode_filters(filters[0])
        layout = self.single(messages, MSG_LAYOUT)
        if layout[0] != 3:
            raise H5Error(f"data layout version {layout[0]} is out of scope")
        info["layout_class"] = layout[1]
        if layout[1] == 1:
            info["data_addr"], info["data_size"] = struct.unpack_from("<QQ", layout, 2)
        elif layout[1] == 2:
            rank = layout[2]
            info["chunk_btree"] = struct.unpack_from("<Q", layout, 3)[0]
            info["chunk_dims"] = struct.unpack_from(f"<{rank}I", layout, 11)
        else:
            raise H5Error(f"unsupported layout class {layout[1]}")
        return info

    def chunks(self, btree: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
        """Leaf entries (stored size, filter mask, offsets, absolute address)."""
        raw = self.raw
        key_size = 8 + 8 * rank
        out: list[tuple[int, int, tuple[int, ...], int]] = []

        def visit(node_rel: int, expected_level: int | None) -> None:
            node = self.addr(node_rel)
            self._sig(node, b"TREE")
            if raw[node + 4] != 1:
                raise H5Error("v1 B-tree is not a raw-data chunk index")
            level = raw[node + 5]
            if expected_level is not None and level != expected_level:
                raise H5Error("chunk B-tree level mismatch")
            used = struct.unpack_from("<H", raw, node + 6)[0]
            pos = node + 24
            for _ in range(used):
                size, mask = struct.unpack_from("<II", raw, pos)
                offsets = struct.unpack_from(f"<{rank}Q", raw, pos + 8)
                child = struct.unpack_from("<Q", raw, pos + key_size)[0]
                pos += key_size + 8
                if level == 0:
                    out.append((size, mask, offsets, self.addr(child)))
                else:
                    visit(child, level - 1)

        visit(btree, None)
        return out

    def read_single_chunk(self, path: str, expected_shape: tuple[int, ...],
                          dtype: tuple[str, int, str], deflate_level: int = 5) -> bytes:
        """Return the decoded stored bytes of a dataset kept as exactly one
        chunk covering the whole dataspace, with pipeline shuffle(element
        size) then deflate(level) in write order, as IDPS writes SDR arrays.
        The datatype must equal `dtype` exactly (kind, size, byte order)."""
        info = self.dataset(self.resolve(path))
        element = dtype[1]
        if tuple(info["shape"]) != tuple(expected_shape):
            raise H5Error(f"{path}: shape {info['shape']} != expected {expected_shape}")
        if info["dtype"] != dtype:
            raise H5Error(f"{path}: datatype {info['dtype']} != expected {dtype}")
        if info["layout_class"] != 2:
            raise H5Error(f"{path}: not chunked")
        if tuple(info["chunk_dims"]) != tuple(expected_shape) + (element,):
            raise H5Error(f"{path}: chunk dims {info['chunk_dims']} do not cover the dataspace")
        pipeline = [(fid, cd) for fid, _flags, cd in info["filters"]]
        if pipeline != [(FILTER_SHUFFLE, (element,)), (FILTER_DEFLATE, (deflate_level,))]:
            raise H5Error(f"{path}: filter pipeline {info['filters']} is not "
                          f"shuffle({element})+deflate({deflate_level})")
        entries = self.chunks(info["chunk_btree"], len(expected_shape) + 1)
        if len(entries) != 1:
            raise H5Error(f"{path}: expected exactly one chunk, found {len(entries)}")
        size, mask, offsets, absolute = entries[0]
        if mask != 0 or any(offsets):
            raise H5Error(f"{path}: unexpected chunk mask/offsets {mask} {offsets}")
        if absolute + size > len(self.raw):
            raise H5Error(f"{path}: chunk exceeds file")
        expected_bytes = element
        for dim in expected_shape:
            expected_bytes *= dim
        dec = zlib.decompressobj()
        shuffled = dec.decompress(bytes(self.raw[absolute:absolute + size]))
        shuffled += dec.flush()
        if not dec.eof or dec.unused_data:
            raise H5Error(f"{path}: deflate stream does not end at the chunk boundary")
        if len(shuffled) != expected_bytes:
            raise H5Error(f"{path}: decompressed {len(shuffled)} bytes != expected {expected_bytes}")
        return unshuffle(shuffled, element)


def unshuffle(data: bytes, element_size: int) -> bytes:
    n = len(data) // element_size
    if n * element_size != len(data):
        raise H5Error("shuffled payload is not a whole number of elements")
    out = bytearray(len(data))
    for lane in range(element_size):
        out[lane::element_size] = data[lane * n:(lane + 1) * n]
    return bytes(out)


def shuffle(data: bytes, element_size: int) -> bytes:
    """Inverse of unshuffle (used by the synthetic self-test)."""
    return b"".join(data[lane::element_size] for lane in range(element_size))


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


def decode_datatype(payload: bytes) -> tuple[str, int, str]:
    cls = payload[0] & 0x0F
    bits = payload[1]
    size = struct.unpack_from("<I", payload, 4)[0]
    order = "big" if bits & 0x01 else "little"
    if cls == 1:
        return ("float", size, order)
    if cls == 0:
        return ("int" if bits & 0x08 else "uint", size, order)
    return (f"class{cls}", size, order)


def decode_filters(payload: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
    """(filter id, flags, client data) for each pipeline entry in write order."""
    version, count = payload[0], payload[1]
    out = []
    if version == 1:
        pos = 8
        for _ in range(count):
            filter_id, name_length, flags, n_values = struct.unpack_from("<4H", payload, pos)
            pos += 8 + ((name_length + 7) & ~7)
            values = struct.unpack_from(f"<{n_values}I", payload, pos)
            pos += 4 * n_values + (4 if n_values % 2 else 0)
            out.append((filter_id, flags, values))
    elif version == 2:
        pos = 2
        for _ in range(count):
            filter_id = struct.unpack_from("<H", payload, pos)[0]
            pos += 2
            name_length = 0
            if filter_id >= 256:
                name_length = struct.unpack_from("<H", payload, pos)[0]
                pos += 2
            flags, n_values = struct.unpack_from("<HH", payload, pos)
            pos += 4 + name_length
            values = struct.unpack_from(f"<{n_values}I", payload, pos)
            pos += 4 * n_values
            out.append((filter_id, flags, values))
    else:
        raise H5Error(f"unsupported filter pipeline version {version}")
    if pos > len(payload):
        raise H5Error("filter pipeline message is truncated")
    return out
