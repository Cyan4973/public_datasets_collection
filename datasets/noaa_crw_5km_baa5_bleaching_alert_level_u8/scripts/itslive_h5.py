#!/usr/bin/env python3
"""ITS_LIVE v02 image-pair granule reader built on h5lite.py (pure stdlib).

ITS_LIVE v02 Landsat image-pair granules exist in two HDF5 flavours:

* newer re-writes (h5netcdf 1.6.x, HDF5 1.14): version-2 object headers and
  dense/compact link storage, handled by h5lite.H5File unchanged;
* older originals (h5netcdf 1.0.x, HDF5 1.10): version-1 object headers and an
  "old-style" symbol-table root group (v1 B-tree node type 0, SNOD symbol
  nodes, local heap for link names).

``ItsLiveH5`` adds the second flavour on top of h5lite (v1 object header
messages with continuation blocks, Symbol Table message 0x11, Fill Value
messages 0x04/0x05).  ``read_int16_grid`` then assembles one
(rows, cols) or (1, rows, cols) int16 variable stored as shuffle(2)+deflate chunks indexed by
a version-1 B-tree, returning the stored little-endian int16 bytes.

Two independent unshuffle routines are provided: the build path uses strided
slice assignment, the verify path uses an explicit per-element interleave.
Anything outside this narrow scope raises ``H5Error``.
"""
from __future__ import annotations

import struct
import zlib

import h5lite
from h5lite import H5Error, UNDEF

MSG_FILL_OLD = 0x04
MSG_FILL = 0x05
MSG_SYMBOL_TABLE = 0x11
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2


class ItsLiveH5(h5lite.H5File):
    """h5lite.H5File plus version-1 object headers and symbol-table groups."""

    # ------------------------------------------------------- object headers
    def messages(self, addr: int) -> list[tuple[int, int, bytes]]:
        if addr == UNDEF or addr < 0 or addr + 16 > len(self.raw):
            raise H5Error(f"invalid object header address {addr}")
        if self.raw[addr:addr + 4] == b"OHDR":
            return super().messages(addr)
        return self._messages_v1(addr)

    def _messages_v1(self, addr: int) -> list[tuple[int, int, bytes]]:
        raw = self.raw
        if raw[addr] != 1 or raw[addr + 1] != 0:
            raise H5Error(f"unsupported object header at {addr} (not v1 nor OHDR)")
        n_messages = struct.unpack_from("<H", raw, addr + 2)[0]
        header_size = struct.unpack_from("<I", raw, addr + 8)[0]
        blocks = [(addr + 16, addr + 16 + header_size)]
        seen = {addr}
        out: list[tuple[int, int, bytes]] = []
        count = 0
        while blocks:
            start, end = blocks.pop(0)
            if end > len(raw):
                raise H5Error("v1 object header block exceeds file")
            cursor = start
            while cursor + 8 <= end:
                mtype, msize, mflags = struct.unpack_from("<HHB", raw, cursor)
                payload_start = cursor + 8
                payload_end = payload_start + msize
                if payload_end > end:
                    raise H5Error("v1 object header message exceeds its block")
                payload = raw[payload_start:payload_end]
                if mtype == h5lite.MSG_LAYOUT and payload[:2] == b"\x03\x02":
                    # v1 headers pad every message to 8 bytes; h5lite expects
                    # the exact chunked-layout length 11 + 4 * rank.
                    exact = 11 + 4 * payload[2]
                    if any(payload[exact:]):
                        raise H5Error("nonzero padding after v1 chunked layout message")
                    payload = payload[:exact]
                count += 1
                if mtype == h5lite.MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    if caddr in seen:
                        raise H5Error("v1 object header continuation loop")
                    seen.add(caddr)
                    blocks.append((caddr, caddr + clen))
                elif mtype != 0:
                    out.append((mtype, mflags, payload))
                cursor = payload_end
        if count != n_messages:
            raise H5Error(f"v1 object header message count {count} != declared {n_messages}")
        return out

    # ------------------------------------------------------- symbol tables
    def _local_heap(self, addr: int) -> tuple[int, int]:
        self._signature(addr, b"HEAP")
        if self.raw[addr + 4] != 0:
            raise H5Error("unsupported local heap version")
        size, _free, data_addr = struct.unpack_from("<QQQ", self.raw, addr + 8)
        if data_addr + size > len(self.raw):
            raise H5Error("local heap data segment exceeds file")
        return data_addr, size

    def _heap_name(self, heap: tuple[int, int], offset: int) -> str:
        data_addr, size = heap
        if offset >= size:
            raise H5Error("link name offset outside local heap")
        end = self.raw.index(b"\x00", data_addr + offset, data_addr + size)
        return self.raw[data_addr + offset:end].decode("utf-8")

    def _symbol_table_links(self, payload: bytes) -> dict[str, int]:
        raw = self.raw
        btree, heap_addr = struct.unpack_from("<QQ", payload, 0)
        heap = self._local_heap(heap_addr)
        out: dict[str, int] = {}

        def visit(node: int, expected_level: int | None) -> None:
            self._signature(node, b"TREE")
            if raw[node + 4] != 0:
                raise H5Error("v1 B-tree is not a group node")
            level = raw[node + 5]
            if expected_level is not None and level != expected_level:
                raise H5Error("group v1 B-tree level mismatch")
            used = struct.unpack_from("<H", raw, node + 6)[0]
            pos = node + 24 + 8  # skip key 0 (heap offset, 8 bytes)
            for _ in range(used):
                child = struct.unpack_from("<Q", raw, pos)[0]
                pos += 16  # child address + following key
                if level == 0:
                    snod(child)
                else:
                    visit(child, level - 1)

        def snod(addr: int) -> None:
            self._signature(addr, b"SNOD")
            if raw[addr + 4] != 1:
                raise H5Error("unsupported symbol table node version")
            n_symbols = struct.unpack_from("<H", raw, addr + 6)[0]
            for i in range(n_symbols):
                entry = addr + 8 + 40 * i
                name_offset, header = struct.unpack_from("<QQ", raw, entry)
                name = self._heap_name(heap, name_offset)
                if name in out:
                    raise H5Error(f"duplicate symbol {name!r}")
                out[name] = header

        visit(btree, None)
        return out

    def links(self, addr: int, index: str = "name") -> dict[str, int]:
        messages = self.messages(addr)
        tables = [payload for kind, _f, payload in messages if kind == MSG_SYMBOL_TABLE]
        if tables:
            if len(tables) != 1 or any(k in (h5lite.MSG_LINK, h5lite.MSG_LINK_INFO) for k, _f, _p in messages):
                raise H5Error("group mixes symbol table and link messages")
            return self._symbol_table_links(tables[0])
        return super().links(addr, index)

    # ----------------------------------------------------------- fill value
    def fill_value_bytes(self, addr: int) -> bytes | None:
        """Raw dataset fill value from the Fill Value message, or None if undefined."""
        messages = self.messages(addr)
        for kind, _flags, payload in messages:
            if kind == MSG_FILL:
                version = payload[0]
                if version in (1, 2):
                    defined = payload[3]
                    if not defined:
                        return None
                    size = struct.unpack_from("<I", payload, 4)[0]
                    return payload[8:8 + size]
                if version == 3:
                    flags = payload[1]
                    if not flags & 0x20:
                        return None
                    size = struct.unpack_from("<I", payload, 2)[0]
                    return payload[6:6 + size]
                raise H5Error(f"unsupported fill value message version {version}")
        for kind, _flags, payload in messages:
            if kind == MSG_FILL_OLD:
                size = struct.unpack_from("<I", payload, 0)[0]
                return payload[4:4 + size]
        return None


def is_le_int16(datatype: bytes) -> bool:
    klass = datatype[0] & 0x0F
    bits = datatype[1]
    size = struct.unpack_from("<I", datatype, 4)[0]
    offset, precision = struct.unpack_from("<HH", datatype, 8)
    return klass == 0 and bits & 0x01 == 0 and bits & 0x08 and size == 2 and offset == 0 and precision == 16


def unshuffle2_slices(data: bytes, n: int) -> bytes:
    out = bytearray(2 * n)
    out[0::2] = data[:n]
    out[1::2] = data[n:]
    return bytes(out)


def unshuffle2_interleave(data: bytes, n: int) -> bytes:
    low = data[:n]
    high = data[n:]
    return bytes(b for pair in zip(low, high) for b in pair)


def read_int16_grid(f: ItsLiveH5, addr: int, unshuffle=unshuffle2_slices) -> tuple[int, int, bytes, dict]:
    """Return (rows, cols, little-endian int16 bytes, report) for a (rows, cols) or (1, rows, cols) variable."""
    info = f.dataset(addr)
    if not is_le_int16(info["datatype"]):
        raise H5Error(f"variable is not little-endian int16: {info['datatype'][:12].hex()}")
    shape = tuple(info["shape"])
    # Older granules store (y, x); newer re-writes store (time=1, y, x).
    lead = shape[:-2]
    if len(shape) not in (2, 3) or any(d != 1 for d in lead) or shape[-2] <= 0 or shape[-1] <= 0:
        raise H5Error(f"unexpected dataspace {shape}")
    rows, cols = shape[-2], shape[-1]
    filters = info["filters"]
    ids = [fid for fid, _flags, _values in filters]
    if ids != [FILTER_SHUFFLE, FILTER_DEFLATE] or tuple(filters[0][2]) != (2,):
        raise H5Error(f"unexpected filter pipeline {filters}")
    if info["layout_class"] != 2:
        raise H5Error("variable is not chunked")
    cdims = tuple(info["chunk_dims"])
    if len(cdims) != len(shape) + 1 or any(d != 1 for d in cdims[:len(lead)]) or cdims[-1] != 2:
        raise H5Error(f"unexpected chunk dims {cdims} for shape {shape}")
    crows, ccols = cdims[-3], cdims[-2]
    n = crows * ccols
    entries, _final = f.chunk_index(info["chunk_btree"], len(cdims))
    fill = f.fill_value_bytes(addr)
    if fill is not None and len(fill) != 2:
        raise H5Error("fill value is not 2 bytes")
    grid = bytearray((fill or b"\x00\x00") * (rows * cols))
    expected = {(r, c) for r in range(0, rows, crows) for c in range(0, cols, ccols)}
    seen: set[tuple[int, int]] = set()
    raw = f.raw
    for size, mask, offsets, chunk_addr in entries:
        if mask != 0:
            raise H5Error("chunk with skipped filters")
        if any(offsets[:len(lead)]) or offsets[-1] != 0:
            raise H5Error(f"unexpected chunk offsets {offsets}")
        key = (offsets[-3], offsets[-2])
        if key not in expected or key in seen:
            raise H5Error(f"unexpected or duplicate chunk {offsets}")
        seen.add(key)
        if chunk_addr + size > len(raw):
            raise H5Error("chunk exceeds file")
        data = zlib.decompress(raw[chunk_addr:chunk_addr + size])
        if len(data) != 2 * n:
            raise H5Error(f"chunk inflated to {len(data)} bytes, expected {2 * n}")
        plain = unshuffle(data, n)
        r0, c0 = key
        width = min(ccols, cols - c0)
        for r in range(min(crows, rows - r0)):
            src = r * ccols * 2
            dst = ((r0 + r) * cols + c0) * 2
            grid[dst:dst + 2 * width] = plain[src:src + 2 * width]
    missing = len(expected) - len(seen)
    if missing and fill is None:
        raise H5Error("missing chunks without a defined fill value")
    report = {
        "rank": len(shape),
        "chunk_rows": crows,
        "chunk_cols": ccols,
        "chunks_stored": len(seen),
        "chunks_missing": missing,
        "hdf5_fill": struct.unpack("<h", fill)[0] if fill is not None else None,
    }
    return rows, cols, bytes(grid), report
