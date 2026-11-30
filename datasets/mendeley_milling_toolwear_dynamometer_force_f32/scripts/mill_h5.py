#!/usr/bin/env python3
"""Pure-standard-library HDF5 reader for the Mendeley zpxs87bjt8 milling files.

Derived from ``datasets/icon_ivm_a_l27_ion_drift_velocity_f64/scripts/h5lite.py``
(fractal heap, version-2 B-tree and link decoding, lookup3 checksums) and
``datasets/bosch_cnc_milling_ciss_vibration_i16/scripts/cnc_h5.py`` (version-1
object headers), narrowed to what the milling run files use and extended to
version-1 object headers that carry *new-style* group messages.

Scope:

* superblock version 0 (8-byte offsets/lengths, base address 0, EOF == size)
* version-1 object headers (8-byte aligned messages, continuation 0x10) and
  version-2 ``OHDR``/``OCHK`` headers (lookup3-checked) for robustness
* groups stored as compact Link messages (0x06), as dense links (Link Info
  0x02 pointing at a fractal heap ``FRHP`` indexed by a v2 B-tree ``BTHD``
  name index), or as old-style symbol tables (0x11: v1 B-tree type 0 +
  local heap + ``SNOD``)
* Dataspace v1/v2, Datatype class 1 (IEEE float, little-endian, 4 or 8 bytes)
* Data Layout v3 contiguous or chunked with a v1 B-tree (type 1) chunk index
* filter pipeline v1/v2 with deflate (1) and shuffle (2) only

Anything outside this scope raises ``H5Error`` instead of guessing.
"""
from __future__ import annotations

import struct
import zlib

UNDEF = 0xFFFFFFFFFFFFFFFF
_M32 = 0xFFFFFFFF
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"

MSG_DATASPACE = 0x01
MSG_LINK_INFO = 0x02
MSG_DATATYPE = 0x03
MSG_LINK = 0x06
MSG_LAYOUT = 0x08
MSG_FILTERS = 0x0B
MSG_CONTINUATION = 0x10
MSG_SYMBOL_TABLE = 0x11

BTREE2_LINK_NAME = 5
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2

# (precision, mantissa loc, mantissa size, exponent loc, exponent size, bias, sign loc)
IEEE_LAYOUTS = {4: (32, 0, 23, 23, 8, 127, 31), 8: (64, 0, 52, 52, 11, 1023, 63)}


class H5Error(ValueError):
    """Raised for malformed or out-of-scope HDF5 structures."""


def _rot(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & _M32


def lookup3(data: bytes, initval: int = 0) -> int:
    """Bob Jenkins' lookup3 ``hashlittle`` (HDF5 ``H5_checksum_lookup3``)."""
    length = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & _M32
    if length == 0:
        return c
    pos = 0
    while length - pos > 12:
        x, y, z = struct.unpack_from("<3I", data, pos)
        a = (a + x) & _M32
        b = (b + y) & _M32
        c = (c + z) & _M32
        a = (a - c) & _M32; a ^= _rot(c, 4); c = (c + b) & _M32
        b = (b - a) & _M32; b ^= _rot(a, 6); a = (a + c) & _M32
        c = (c - b) & _M32; c ^= _rot(b, 8); b = (b + a) & _M32
        a = (a - c) & _M32; a ^= _rot(c, 16); c = (c + b) & _M32
        b = (b - a) & _M32; b ^= _rot(a, 19); a = (a + c) & _M32
        c = (c - b) & _M32; c ^= _rot(b, 4); b = (b + a) & _M32
        pos += 12
    tail = bytes(data[pos:]) + b"\x00" * (12 - (length - pos))
    x, y, z = struct.unpack("<3I", tail)
    a = (a + x) & _M32
    b = (b + y) & _M32
    c = (c + z) & _M32
    c ^= b; c = (c - _rot(b, 14)) & _M32
    a ^= c; a = (a - _rot(c, 11)) & _M32
    b ^= a; b = (b - _rot(a, 25)) & _M32
    c ^= b; c = (c - _rot(b, 16)) & _M32
    a ^= c; a = (a - _rot(c, 4)) & _M32
    b ^= a; b = (b - _rot(a, 14)) & _M32
    c ^= b; c = (c - _rot(b, 24)) & _M32
    return c


def limit_enc_size(value: int) -> int:
    """``H5VM_limit_enc_size``: bytes needed to encode ``value``."""
    return (max(value, 1).bit_length() - 1) // 8 + 1


def _uint(buf, pos: int, size: int) -> int:
    if pos < 0 or pos + size > len(buf):
        raise H5Error("integer field exceeds buffer")
    return int.from_bytes(buf[pos:pos + size], "little")


class H5File:
    """Read-only view over one complete in-memory HDF5 file."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.checked_blocks = 0
        self.dense_groups = 0
        if raw[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature")
        if len(raw) < 96 or raw[8] != 0:
            raise H5Error(f"unsupported superblock version {raw[8] if len(raw) > 8 else None}")
        fs_ver, root_ver, _r1, sh_ver, so, sl, _r2 = struct.unpack_from("<7B", raw, 9)
        if (fs_ver, root_ver, sh_ver, so, sl) != (0, 0, 0, 8, 8):
            raise H5Error("unexpected superblock v0 field values")
        base, _free, eof, _driver = struct.unpack_from("<4Q", raw, 24)
        _name_offset, self.root_addr = struct.unpack_from("<QQ", raw, 56)
        if base != 0:
            raise H5Error("nonzero HDF5 base address")
        if eof != len(raw):
            raise H5Error(f"superblock end-of-file {eof} != file size {len(raw)}")

    # ------------------------------------------------------------------ utils
    def _span(self, addr: int, length: int, what: str) -> bytes:
        if addr == UNDEF or addr < 0 or length < 0 or addr + length > len(self.raw):
            raise H5Error(f"{what} at {addr} (+{length}) exceeds file")
        return self.raw[addr:addr + length]

    def _checksum(self, start: int, end: int, what: str) -> None:
        if end + 4 > len(self.raw) or start < 0 or end < start:
            raise H5Error(f"{what} extent exceeds file")
        stored = struct.unpack_from("<I", self.raw, end)[0]
        actual = lookup3(self.raw[start:end])
        if stored != actual:
            raise H5Error(f"{what} checksum mismatch at {start}: stored={stored:08x} actual={actual:08x}")
        self.checked_blocks += 1

    def _signature(self, addr: int, signature: bytes) -> None:
        if self._span(addr, 4, repr(signature)) != signature:
            raise H5Error(f"expected {signature!r} at {addr}")

    # --------------------------------------------------------- object headers
    def messages(self, addr: int) -> list[tuple[int, int, bytes]]:
        """(type, flags, payload) of every non-null message of an object header."""
        if self._span(addr, 4, "object header") == b"OHDR":
            return self._messages_v2(addr)
        return self._messages_v1(addr)

    def _messages_v1(self, addr: int) -> list[tuple[int, int, bytes]]:
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", self._span(addr, 16, "v1 header"))
        if version != 1:
            raise H5Error(f"object header at {addr} has version {version}")
        pending = [(addr + 16, hsize)]
        seen = {addr + 16}
        count = 0
        out: list[tuple[int, int, bytes]] = []
        while pending:
            start, size = pending.pop(0)
            block = self._span(start, size, "object header block")
            pos = 0
            while pos + 8 <= size:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
                if msize % 8:
                    raise H5Error(f"v1 message size {msize} not 8-byte aligned at {start + pos}")
                body = block[pos + 8:pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message {mtype:#x} in header at {addr}")
                count += 1
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", body, 0)
                    if caddr in seen:
                        raise H5Error("object header continuation loop")
                    seen.add(caddr)
                    pending.append((caddr, clen))
                elif mtype != 0:
                    out.append((mtype, mflags, body))
                pos += 8 + msize
            if pos != size:
                raise H5Error(f"v1 header block at {start} has {size - pos} trailing bytes")
        if count != nmsgs:
            raise H5Error(f"object header at {addr}: found {count} of {nmsgs} messages")
        return out

    def _messages_v2(self, addr: int) -> list[tuple[int, int, bytes]]:
        raw = self.raw
        if raw[addr + 4] != 2:
            raise H5Error(f"unsupported OHDR version {raw[addr + 4]} at {addr}")
        flags = raw[addr + 5]
        if flags & 0xC0:
            raise H5Error("reserved object header flag bits set")
        pos = addr + 6 + (16 if flags & 0x20 else 0) + (4 if flags & 0x10 else 0)
        size_len = 1 << (flags & 0x03)
        chunk_size = _uint(raw, pos, size_len)
        pos += size_len
        header_len = 6 if flags & 0x04 else 4
        pending = [(pos, pos + chunk_size, addr)]
        seen = {addr}
        out: list[tuple[int, int, bytes]] = []
        while pending:
            start, end, block_start = pending.pop(0)
            self._checksum(block_start, end, "object header chunk")
            chunk = raw[start:end]
            cursor = 0
            while cursor + header_len <= len(chunk):
                mtype = chunk[cursor]
                msize = struct.unpack_from("<H", chunk, cursor + 1)[0]
                mflags = chunk[cursor + 3]
                payload = chunk[cursor + header_len:cursor + header_len + msize]
                if len(payload) != msize:
                    raise H5Error("object header message exceeds its chunk")
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    if caddr in seen:
                        raise H5Error("object header continuation loop")
                    seen.add(caddr)
                    self._signature(caddr, b"OCHK")
                    pending.append((caddr + 4, caddr + clen - 4, caddr))
                elif mtype != 0:
                    out.append((mtype, mflags, payload))
                cursor += header_len + msize
        return out

    @staticmethod
    def single(messages: list[tuple[int, int, bytes]], mtype: int) -> bytes:
        found = [(flags, payload) for kind, flags, payload in messages if kind == mtype]
        if len(found) != 1:
            raise H5Error(f"expected one message of type {mtype:#x}, found {len(found)}")
        flags, payload = found[0]
        if flags & 0x02:
            raise H5Error(f"shared message of type {mtype:#x} is out of scope")
        return payload

    # ----------------------------------------------------------- fractal heap
    def fractal_heap(self, addr: int) -> dict:
        raw = self.raw
        self._signature(addr, b"FRHP")
        if raw[addr + 4] != 0:
            raise H5Error("unsupported fractal heap version")
        pos = addr + 5
        id_len, filter_len = struct.unpack_from("<HH", raw, pos)
        pos += 4
        heap_flags = raw[pos]
        pos += 1
        max_managed = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        fields = struct.unpack_from("<12Q", raw, pos)
        pos += 96
        n_managed, huge_size, n_huge = fields[7], fields[8], fields[9]
        width = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        start_block, max_direct = struct.unpack_from("<QQ", raw, pos)
        pos += 16
        max_heap_bits, _start_rows = struct.unpack_from("<HH", raw, pos)
        pos += 4
        root = struct.unpack_from("<Q", raw, pos)[0]
        pos += 8
        current_rows = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        if filter_len:
            raise H5Error("filtered fractal heaps are out of scope")
        self._checksum(addr, pos, "fractal heap header")
        if n_huge or huge_size:
            raise H5Error("fractal heap holds huge objects (out of scope)")
        for value, label in ((width, "width"), (start_block, "start block"), (max_direct, "max direct block")):
            if value <= 0 or value & (value - 1):
                raise H5Error(f"fractal heap {label} is not a power of two")
        heap = {
            "addr": addr,
            "id_len": id_len,
            "flags": heap_flags,
            "width": width,
            "start_block": start_block,
            "off_size": (max_heap_bits + 7) // 8,
            "len_size": min(((max_direct.bit_length() - 1) + 7) // 8, limit_enc_size(max_managed)),
            "max_direct_rows": (max_direct.bit_length() - 1) - (start_block.bit_length() - 1) + 2,
            "n_managed": n_managed,
            "blocks": [],
        }
        if root != UNDEF:
            if current_rows == 0:
                heap["blocks"].append(self._direct_block(heap, root, 0, start_block))
            else:
                self._root_indirect_block(heap, root, current_rows)
        return heap

    @staticmethod
    def _row_block_size(heap: dict, row: int) -> int:
        return heap["start_block"] if row == 0 else heap["start_block"] << (row - 1)

    def _direct_block(self, heap: dict, addr: int, expected_offset: int, size: int) -> tuple[int, int, int]:
        raw = self.raw
        self._signature(addr, b"FHDB")
        if raw[addr + 4] != 0:
            raise H5Error("unsupported fractal heap direct block version")
        if struct.unpack_from("<Q", raw, addr + 5)[0] != heap["addr"]:
            raise H5Error("direct block belongs to a different heap")
        block_offset = _uint(raw, addr + 13, heap["off_size"])
        if block_offset != expected_offset:
            raise H5Error(f"direct block offset {block_offset} != expected {expected_offset}")
        if addr + size > len(raw):
            raise H5Error("direct block exceeds file")
        if heap["flags"] & 0x02:
            checksum_pos = 13 + heap["off_size"]
            block = bytearray(raw[addr:addr + size])
            stored = struct.unpack_from("<I", block, checksum_pos)[0]
            block[checksum_pos:checksum_pos + 4] = b"\x00\x00\x00\x00"
            if lookup3(bytes(block)) != stored:
                raise H5Error(f"direct block checksum mismatch at {addr}")
            self.checked_blocks += 1
        return (block_offset, size, addr)

    def _root_indirect_block(self, heap: dict, addr: int, rows: int) -> None:
        raw = self.raw
        self._signature(addr, b"FHIB")
        if raw[addr + 4] != 0:
            raise H5Error("unsupported fractal heap indirect block version")
        if struct.unpack_from("<Q", raw, addr + 5)[0] != heap["addr"]:
            raise H5Error("indirect block belongs to a different heap")
        if _uint(raw, addr + 13, heap["off_size"]) != 0:
            raise H5Error("root indirect block offset is not zero")
        if rows > heap["max_direct_rows"]:
            raise H5Error("nested fractal heap indirect blocks are out of scope")
        pos = addr + 13 + heap["off_size"]
        children = []
        offset = 0
        for row in range(rows):
            size = self._row_block_size(heap, row)
            for _column in range(heap["width"]):
                children.append((struct.unpack_from("<Q", raw, pos)[0], offset, size))
                pos += 8
                offset += size
        self._checksum(addr, pos, "fractal heap indirect block")
        for child, child_offset, size in children:
            if child != UNDEF:
                heap["blocks"].append(self._direct_block(heap, child, child_offset, size))

    def heap_object(self, heap: dict, heap_id: bytes) -> bytes:
        if len(heap_id) != heap["id_len"]:
            raise H5Error("heap ID length mismatch")
        first = heap_id[0]
        if first >> 6:
            raise H5Error("unsupported heap ID version")
        kind = (first >> 4) & 0x03
        if kind == 2:
            if heap["id_len"] > 18:
                raise H5Error("extended tiny heap IDs are out of scope")
            length = (first & 0x0F) + 1
            return bytes(heap_id[1:1 + length])
        if kind != 0:
            raise H5Error(f"heap object kind {kind} is out of scope")
        offset = _uint(heap_id, 1, heap["off_size"])
        length = _uint(heap_id, 1 + heap["off_size"], heap["len_size"])
        for block_offset, size, block_addr in heap["blocks"]:
            if block_offset <= offset < block_offset + size:
                if offset + length > block_offset + size:
                    raise H5Error("heap object crosses its direct block")
                start = block_addr + offset - block_offset
                return self.raw[start:start + length]
        raise H5Error(f"heap offset {offset} is not inside any direct block")

    # -------------------------------------------------------------- v2 B-tree
    def btree2_records(self, addr: int, expected_type: int, expected_record_size: int) -> list[bytes]:
        raw = self.raw
        self._signature(addr, b"BTHD")
        if raw[addr + 4] != 0 or raw[addr + 5] != expected_type:
            raise H5Error(f"v2 B-tree version/type mismatch (want type {expected_type})")
        node_size = struct.unpack_from("<I", raw, addr + 6)[0]
        record_size, depth = struct.unpack_from("<HH", raw, addr + 10)
        root = struct.unpack_from("<Q", raw, addr + 16)[0]
        root_records = struct.unpack_from("<H", raw, addr + 24)[0]
        total = struct.unpack_from("<Q", raw, addr + 26)[0]
        self._checksum(addr, addr + 34, "v2 B-tree header")
        if record_size != expected_record_size:
            raise H5Error(f"v2 B-tree record size {record_size} != {expected_record_size}")
        if root == UNDEF:
            if total:
                raise H5Error("empty v2 B-tree claims records")
            return []
        leaf_max = (node_size - 10) // record_size
        max_nrec_size = limit_enc_size(leaf_max)
        cumulative = [leaf_max]
        cumulative_size = [0]
        for level in range(1, depth + 1):
            pointer = 8 + max_nrec_size + (cumulative_size[level - 1] if level > 1 else 0)
            level_max = (node_size - (10 + pointer)) // (record_size + pointer)
            cumulative.append((level_max + 1) * cumulative[level - 1] + level_max)
            cumulative_size.append(limit_enc_size(cumulative[level]))
        records: list[bytes] = []

        def visit(node: int, count: int, level: int) -> None:
            self._signature(node, b"BTLF" if level == 0 else b"BTIN")
            if raw[node + 4] != 0 or raw[node + 5] != expected_type:
                raise H5Error("v2 B-tree node version/type mismatch")
            pos = node + 6
            for _ in range(count):
                records.append(raw[pos:pos + record_size])
                pos += record_size
            children = []
            if level:
                for _ in range(count + 1):
                    child = struct.unpack_from("<Q", raw, pos)[0]
                    pos += 8
                    child_count = _uint(raw, pos, max_nrec_size)
                    pos += max_nrec_size
                    if level > 1:
                        pos += cumulative_size[level - 1]
                    children.append((child, child_count))
            self._checksum(node, pos, "v2 B-tree node")
            for child, child_count in children:
                visit(child, child_count, level - 1)

        visit(root, root_records, depth)
        if len(records) != total:
            raise H5Error(f"v2 B-tree holds {len(records)} records, header says {total}")
        return records

    # ------------------------------------------------------------------ links
    def links(self, addr: int) -> dict[str, int]:
        """Hard links of a group (compact, dense, or symbol-table storage)."""
        messages = self.messages(addr)
        payloads = [payload for kind, _flags, payload in messages if kind == MSG_LINK]
        infos = [payload for kind, _flags, payload in messages if kind == MSG_LINK_INFO]
        stabs = [payload for kind, _flags, payload in messages if kind == MSG_SYMBOL_TABLE]
        if stabs:
            if payloads or infos or len(stabs) != 1:
                raise H5Error("group mixes symbol-table and link storage")
            btree, heap = struct.unpack_from("<QQ", stabs[0], 0)
            return self._symbol_table_links(btree, heap)
        if len(infos) > 1:
            raise H5Error("multiple Link Info messages")
        if infos:
            info = infos[0]
            if info[0] != 0:
                raise H5Error("unsupported Link Info version")
            pos = 2 + (8 if info[1] & 0x01 else 0)
            heap_addr, name_btree = struct.unpack_from("<QQ", info, pos)
            if heap_addr != UNDEF:
                if payloads:
                    raise H5Error("group mixes compact and dense link storage")
                heap = self.fractal_heap(heap_addr)
                records = self.btree2_records(name_btree, BTREE2_LINK_NAME, 4 + heap["id_len"])
                payloads = [self.heap_object(heap, record[4:]) for record in records]
                if len(payloads) != heap["n_managed"]:
                    raise H5Error("link index and fractal heap object counts disagree")
                self.dense_groups += 1
        out: dict[str, int] = {}
        for payload in payloads:
            name, target = decode_link(payload)
            if name in out:
                raise H5Error(f"duplicate link name {name!r}")
            out[name] = target
        return out

    def _symbol_table_links(self, btree: int, heap: int) -> dict[str, int]:
        hdr = self._span(heap, 32, "local heap")
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error("bad local heap")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self._span(data_addr, data_size, "local heap data")

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated local heap string")
            return heap_data[offset:end].decode("utf-8")

        out: dict[str, int] = {}

        def visit(node: int) -> None:
            head = self._span(node, 24, "v1 B-tree node")
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error(f"expected group B-tree node at {node}")
            level = head[5]
            used = struct.unpack_from("<H", head, 6)[0]
            body = self._span(node + 24, 8 + used * 16, "group B-tree body")
            for i in range(used):
                child = struct.unpack_from("<Q", body, 8 + 16 * i)[0]
                if level:
                    visit(child)
                    continue
                snod = self._span(child, 8, "SNOD")
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"bad SNOD at {child}")
                count = struct.unpack_from("<H", snod, 6)[0]
                entries = self._span(child + 8, 40 * count, "SNOD entries")
                for j in range(count):
                    name_off, obj = struct.unpack_from("<QQ", entries, 40 * j)
                    out[name_at(name_off)] = obj

        visit(btree)
        return out

    def resolve(self, path: str) -> int:
        addr = self.root_addr
        for part in [p for p in path.split("/") if p]:
            links = self.links(addr)
            if part not in links:
                raise H5Error(f"link {part!r} not found in {path!r} (have {sorted(links)})")
            addr = links[part]
        return addr

    # --------------------------------------------------------------- datasets
    def dataset(self, addr: int) -> dict:
        messages = self.messages(addr)
        layout = self.single(messages, MSG_LAYOUT)
        info = {
            "shape": decode_dataspace(self.single(messages, MSG_DATASPACE)),
            "element_size": decode_float_datatype(self.single(messages, MSG_DATATYPE)),
            "filters": [],
        }
        filters = [payload for kind, _flags, payload in messages if kind == MSG_FILTERS]
        if len(filters) > 1:
            raise H5Error("multiple filter pipeline messages")
        if filters:
            info["filters"] = decode_filters(self.single(messages, MSG_FILTERS))
        for filter_id, _flags, _values in info["filters"]:
            if filter_id not in (FILTER_DEFLATE, FILTER_SHUFFLE):
                raise H5Error(f"filter {filter_id} is out of scope")
        if layout[0] != 3:
            raise H5Error(f"data layout version {layout[0]} is out of scope")
        info["layout_class"] = layout[1]
        if layout[1] == 1:
            info["data_addr"], info["data_size"] = struct.unpack_from("<QQ", layout, 2)
            if info["filters"]:
                raise H5Error("filtered contiguous dataset")
        elif layout[1] == 2:
            rank = layout[2]
            info["chunk_btree"] = struct.unpack_from("<Q", layout, 3)[0]
            dims = struct.unpack_from(f"<{rank}I", layout, 11)
            if dims[-1] != info["element_size"] or rank - 1 != len(info["shape"]):
                raise H5Error(f"chunk dims {dims} inconsistent with shape {info['shape']}")
            info["chunk_dims"] = dims[:-1]
        else:
            raise H5Error(f"layout class {layout[1]} is out of scope")
        return info

    def chunk_index(self, addr: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
        """Leaf entries (stored size, filter mask, offsets, address) of a v1 chunk B-tree."""
        raw = self.raw
        out: list[tuple[int, int, tuple[int, ...], int]] = []
        key_size = 8 + 8 * rank

        def visit(node: int, expected_level: int | None) -> None:
            self._signature(node, b"TREE")
            if raw[node + 4] != 1:
                raise H5Error("v1 B-tree is not a raw-data chunk index")
            level = raw[node + 5]
            if expected_level is not None and level != expected_level:
                raise H5Error("v1 B-tree level mismatch")
            used = struct.unpack_from("<H", raw, node + 6)[0]
            body = self._span(node + 24, used * (key_size + 8) + key_size, "chunk B-tree body")
            pos = 0
            for _ in range(used):
                size, mask = struct.unpack_from("<II", body, pos)
                offsets = struct.unpack_from(f"<{rank}Q", body, pos + 8)
                child = struct.unpack_from("<Q", body, pos + key_size)[0]
                pos += key_size + 8
                if level == 0:
                    out.append((size, mask, offsets, child))
                else:
                    visit(child, level - 1)

        visit(addr, None)
        return out

    def read_int_scalar(self, path: str) -> int:
        """Value of a one-element contiguous little-endian signed/unsigned integer dataset."""
        messages = self.messages(self.resolve(path))
        shape = decode_dataspace(self.single(messages, MSG_DATASPACE))
        count = 1
        for dim in shape:
            count *= dim
        if count != 1:
            raise H5Error(f"{path} is not a single value (shape {shape})")
        dtype = self.single(messages, MSG_DATATYPE)
        klass, bits = dtype[0] & 0x0F, dtype[1]
        size = struct.unpack_from("<I", dtype, 4)[0]
        if klass != 0 or bits & 0x01 or size not in (1, 2, 4, 8):
            raise H5Error(f"{path} is not a little-endian integer")
        layout = self.single(messages, MSG_LAYOUT)
        if layout[0] != 3 or layout[1] != 1:
            raise H5Error(f"{path} is not contiguous")
        addr, length = struct.unpack_from("<QQ", layout, 2)
        if length != size:
            raise H5Error(f"{path} data size {length} != {size}")
        return int.from_bytes(self._span(addr, size, "label"), "little", signed=bool(bits & 0x08))

    def read_dataset(self, path: str) -> tuple[tuple[int, ...], int, bytes]:
        """(shape, element size, row-major little-endian bytes) of a float dataset."""
        info = self.dataset(self.resolve(path))
        shape, esize = info["shape"], info["element_size"]
        total = 1
        for dim in shape:
            total *= dim
        if total == 0:
            raise H5Error(f"{path} is empty")
        if info["layout_class"] == 1:
            if info["data_size"] != total * esize:
                raise H5Error("contiguous data size mismatch")
            return shape, esize, self._span(info["data_addr"], info["data_size"], "contiguous data")
        cdims = info["chunk_dims"]
        rank = len(shape)
        out = bytearray(total * esize)
        filled = 0
        chunk_elems = 1
        for dim in cdims:
            chunk_elems *= dim
        seen = set()
        for size, mask, offsets, caddr in self.chunk_index(info["chunk_btree"], rank + 1):
            if offsets[-1] != 0:
                raise H5Error("nonzero element-offset key in chunk index")
            offsets = offsets[:-1]
            if offsets in seen:
                raise H5Error(f"duplicate chunk {offsets}")
            seen.add(offsets)
            for off, dim, cdim in zip(offsets, shape, cdims):
                if off % cdim or off >= dim:
                    raise H5Error(f"bad chunk offset {offsets}")
            data = decode_chunk(self._span(caddr, size, "chunk"), info["filters"], mask,
                                esize, chunk_elems * esize)
            filled += _scatter(out, data, shape, cdims, offsets, esize)
        if filled != total:
            raise H5Error(f"{path}: chunks cover {filled} of {total} elements")
        return shape, esize, bytes(out)


def _scatter(out: bytearray, data: bytes, shape, cdims, offsets, esize: int) -> int:
    """Copy one chunk (row-major, full chunk extent) into the row-major output."""
    rank = len(shape)
    inner = min(cdims[-1], shape[-1] - offsets[-1])
    copied = 0
    # iterate over all index tuples of the leading chunk dims
    lead = [range(min(c, s - o)) for c, s, o in zip(cdims[:-1], shape[:-1], offsets[:-1])]
    idx_lists = [[]]
    for r in lead:
        idx_lists = [prev + [i] for prev in idx_lists for i in r]
    for idx in idx_lists:
        src = 0
        dst = 0
        for k in range(rank - 1):
            src = src * cdims[k] + idx[k]
            dst = dst * shape[k] + offsets[k] + idx[k]
        src = src * cdims[-1]
        dst = dst * shape[-1] + offsets[-1]
        out[dst * esize:(dst + inner) * esize] = data[src * esize:(src + inner) * esize]
        copied += inner
    return copied


def unshuffle(data: bytes, element_size: int) -> bytes:
    if element_size <= 1:
        return bytes(data)
    count = len(data) // element_size
    body = count * element_size
    out = bytearray(len(data))
    for byte in range(element_size):
        out[byte:body:element_size] = data[byte * count:(byte + 1) * count]
    out[body:] = data[body:]
    return bytes(out)


def shuffle(data: bytes, element_size: int) -> bytes:
    """Forward HDF5 byte-shuffle (self-test only)."""
    if element_size <= 1:
        return bytes(data)
    count = len(data) // element_size
    body = count * element_size
    out = bytearray()
    for byte in range(element_size):
        out += data[byte:body:element_size]
    out += data[body:]
    return bytes(out)


def decode_chunk(stored: bytes, filters, mask: int, element_size: int, expected_size: int) -> bytes:
    if mask:
        raise H5Error(f"chunk filter mask {mask:#x} (skipped filters) is out of scope")
    data = bytes(stored)
    for filter_id, _flags, values in reversed(filters):
        if filter_id == FILTER_DEFLATE:
            inflater = zlib.decompressobj()
            data = inflater.decompress(data)
            if not inflater.eof or inflater.unused_data:
                raise H5Error("deflate stream incomplete or followed by extra bytes")
        elif filter_id == FILTER_SHUFFLE:
            if values and values[0] != element_size:
                raise H5Error(f"shuffle element size {values[0]} != {element_size}")
            data = unshuffle(data, element_size)
        else:
            raise H5Error(f"filter {filter_id} is out of scope")
    if len(data) != expected_size:
        raise H5Error(f"decoded chunk has {len(data)} bytes, expected {expected_size}")
    return data


def decode_link(payload: bytes) -> tuple[str, int]:
    """Decode a Link message; v1 object headers pad payloads to 8 bytes."""
    if payload[0] != 1:
        raise H5Error("unsupported link message version")
    flags = payload[1]
    if flags & 0xE0:
        raise H5Error("reserved link flag bits set")
    pos = 2
    link_type = 0
    if flags & 0x08:
        link_type = payload[pos]
        pos += 1
    if flags & 0x04:
        pos += 8
    if flags & 0x10:
        if payload[pos] not in (0, 1):
            raise H5Error("unknown link name charset")
        pos += 1
    length_size = 1 << (flags & 0x03)
    name_length = _uint(payload, pos, length_size)
    pos += length_size
    name = payload[pos:pos + name_length].decode("utf-8")
    if len(name.encode("utf-8")) != name_length or not name:
        raise H5Error("truncated link name")
    pos += name_length
    if link_type != 0:
        raise H5Error(f"link {name!r} is not a hard link")
    if pos + 8 > len(payload) or any(payload[pos + 8:]):
        raise H5Error(f"unexpected link message length for {name!r}")
    return name, struct.unpack_from("<Q", payload, pos)[0]


def decode_dataspace(payload: bytes) -> tuple[int, ...]:
    version, rank, flags = payload[0], payload[1], payload[2]
    if version == 1:
        pos = 8
    elif version == 2:
        if payload[3] != 1:
            raise H5Error("non-simple dataspace")
        pos = 4
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    dims = tuple(struct.unpack_from(f"<{rank}Q", payload, pos))
    if flags & 0x01:
        maxdims = struct.unpack_from(f"<{rank}Q", payload, pos + 8 * rank)
        for dim, mdim in zip(dims, maxdims):
            if mdim != UNDEF and mdim < dim:
                raise H5Error("dataspace max dim below current dim")
    return dims


def decode_float_datatype(payload: bytes) -> int:
    """Validate an IEEE little-endian float datatype; return element size."""
    klass = payload[0] & 0x0F
    version = payload[0] >> 4
    if klass != 1 or version not in (1, 2):
        raise H5Error(f"datatype class {klass} v{version} is not a float")
    bits = payload[1] | (payload[2] << 8) | (payload[3] << 16)
    size = struct.unpack_from("<I", payload, 4)[0]
    if bits & 0x41:
        raise H5Error("big-endian or VAX float is out of scope")
    if size not in IEEE_LAYOUTS:
        raise H5Error(f"float size {size} unsupported")
    offset, precision = struct.unpack_from("<HH", payload, 8)
    eloc, esize, mloc, msize = payload[12], payload[13], payload[14], payload[15]
    bias = struct.unpack_from("<I", payload, 16)[0]
    sign = (bits >> 8) & 0xFF
    want = IEEE_LAYOUTS[size]
    got = (precision, mloc, msize, eloc, esize, bias, sign)
    if offset != 0 or got != want:
        raise H5Error(f"non-IEEE float layout {got}")
    return size


def decode_filters(payload: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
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
