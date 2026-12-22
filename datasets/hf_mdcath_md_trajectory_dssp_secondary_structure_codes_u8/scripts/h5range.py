#!/usr/bin/env python3
"""Pure-standard-library HDF5 metadata reader over a sparse byte view.

Ported from datasets/noaa_cdr_seaice_conc_nh_daily_u8/scripts/h5lite.py, but
every read goes through ``SparseFile.read(addr, n)`` instead of slicing a
complete in-memory file.  That lets the recipe walk the metadata of multi-GB
mdCATH files from a handful of small HTTP byte ranges:

* at authoring time (discover) ``SparseFile`` is given a fetch callback and
  records every byte range the walk touched;
* in download/build/verify it is built from the locally stored ranges only
  and any read outside them raises ``H5Error``.

Scope is deliberately narrow (exactly what the mdCATH h5py writer produced):

* superblock version 2/3 with 8-byte offsets and lengths, no extension
* version-2 object headers (``OHDR``) with ``OCHK`` continuation chunks
* compact Link messages and dense link storage (Link Info message ->
  fractal heap ``FRHP`` with a root direct block or one root indirect block of
  direct blocks, indexed by a version-2 B-tree ``BTHD``/``BTIN``/``BTLF``)
* compact Attribute messages and dense attribute storage
* Dataspace (v1/v2), Datatype, Filter Pipeline and Data Layout v3/v4 messages
  (contiguous class is the one used for payload extents)
* variable-length string attributes held in a global heap (``GCOL``)

Every checksummed metadata block (superblock v2/3, OHDR/OCHK chunks, fractal
heap header, indirect and direct blocks, v2 B-tree header and nodes) is
verified with the Jenkins lookup3 hash HDF5 uses.  Anything outside this scope
raises ``H5Error`` instead of guessing.
"""
from __future__ import annotations

import bisect
import struct
from typing import Callable

UNDEF = 0xFFFFFFFFFFFFFFFF
_M32 = 0xFFFFFFFF
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"

MSG_DATASPACE = 0x01
MSG_LINK_INFO = 0x02
MSG_DATATYPE = 0x03
MSG_LINK = 0x06
MSG_LAYOUT = 0x08
MSG_FILTERS = 0x0B
MSG_ATTRIBUTE = 0x0C
MSG_CONTINUATION = 0x10
MSG_ATTRIBUTE_INFO = 0x15

BTREE2_LINK_NAME = 5
BTREE2_LINK_ORDER = 6
BTREE2_ATTR_NAME = 8

# H5T_IEEE_F32LE datatype message body (class 1 version 1, LE, IEEE layout).
F32LE_DATATYPE = bytes.fromhex("11201f000400000000002000170800177f000000")


class H5Error(ValueError):
    """Raised for malformed, out-of-scope or unavailable HDF5 structures."""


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


def _uint(buf: bytes, pos: int, size: int) -> int:
    if pos < 0 or pos + size > len(buf):
        raise H5Error("integer field exceeds buffer")
    return int.from_bytes(buf[pos:pos + size], "little")


def merge_ranges(ranges: list[tuple[int, int]], gap: int = 0) -> list[tuple[int, int]]:
    """Merge half-open [start, end) ranges whose gap is <= ``gap`` bytes."""
    out: list[list[int]] = []
    for start, end in sorted(ranges):
        if end <= start:
            continue
        if out and start <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(start, end) for start, end in out]


class SparseFile:
    """Byte view of a file of known size backed by non-overlapping segments.

    ``fetch(start, end)`` (optional) must return exactly ``end - start`` bytes
    of the file; it is only used at authoring time.  Every successful read is
    logged in ``reads`` as a half-open range so the exact metadata footprint
    can be pinned.
    """

    def __init__(self, size: int, segments: dict[int, bytes] | None = None,
                 fetch: Callable[[int, int], bytes] | None = None, fetch_block: int = 16384):
        self.size = size
        self.fetch = fetch
        self.fetch_block = fetch_block
        self.starts: list[int] = []
        self.data: dict[int, bytes] = {}
        self.reads: list[tuple[int, int]] = []
        for start, blob in sorted((segments or {}).items()):
            self.add(start, blob)

    def add(self, start: int, blob: bytes) -> None:
        end = start + len(blob)
        if start < 0 or end > self.size:
            raise H5Error(f"segment {start}-{end} outside file of {self.size} bytes")
        index = bisect.bisect_left(self.starts, start)
        if index > 0:
            prev = self.starts[index - 1]
            if prev + len(self.data[prev]) > start:
                raise H5Error(f"overlapping segment at {start}")
        if index < len(self.starts) and self.starts[index] < end:
            raise H5Error(f"overlapping segment at {start}")
        self.starts.insert(index, start)
        self.data[start] = bytes(blob)

    def _covered(self, addr: int, n: int) -> bytes | None:
        index = bisect.bisect_right(self.starts, addr) - 1
        if index < 0:
            return None
        start = self.starts[index]
        blob = self.data[start]
        if addr + n <= start + len(blob):
            return blob[addr - start:addr - start + n]
        return None

    def read(self, addr: int, n: int) -> bytes:
        if addr < 0 or n < 0 or addr + n > self.size or addr == UNDEF:
            raise H5Error(f"read {addr}+{n} outside file of {self.size} bytes")
        got = self._covered(addr, n)
        if got is None and self.fetch is not None:
            self._fill(addr, addr + n)
            got = self._covered(addr, n)
        if got is None:
            raise H5Error(f"bytes {addr}-{addr + n} are not available locally")
        self.reads.append((addr, addr + n))
        return got

    def _fill(self, start: int, end: int) -> None:
        """Fetch the aligned block(s) covering [start, end) and coalesce."""
        block = self.fetch_block
        lo = start // block * block
        hi = min(self.size, -(-end // block) * block)
        # Collect the existing segments touching [lo, hi) and refetch the union.
        touching = [s for s in self.starts if s < hi and s + len(self.data[s]) > lo]
        if touching:
            lo = min(lo, touching[0])
            hi = max(hi, max(s + len(self.data[s]) for s in touching))
        blob = self.fetch(lo, hi)
        if len(blob) != hi - lo:
            raise H5Error(f"fetch {lo}-{hi} returned {len(blob)} bytes")
        for s in touching:
            self.starts.remove(s)
            del self.data[s]
        self.add(lo, blob)


class H5Reader:
    """Read-only HDF5 metadata walker over a ``SparseFile``."""

    def __init__(self, src: SparseFile):
        self.src = src
        self.checked_blocks = 0
        head = src.read(0, 48)
        if head[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature")
        self.superblock_version = head[8]
        if head[8] not in (2, 3):
            raise H5Error(f"unsupported superblock version {head[8]}")
        self._checksum(0, 44, "superblock")
        if (head[9], head[10]) != (8, 8):
            raise H5Error("unexpected superblock offset/length sizes")
        base, extension, eof, self.root_addr = struct.unpack_from("<4Q", head, 12)
        if extension != UNDEF:
            raise H5Error("superblock extension present (out of scope)")
        if base != 0:
            raise H5Error("nonzero HDF5 base address")
        if eof != src.size:
            raise H5Error(f"superblock end-of-file {eof} != file size {src.size}")

    # ------------------------------------------------------------------ utils
    def read(self, addr: int, n: int) -> bytes:
        return self.src.read(addr, n)

    def _checksum(self, start: int, end: int, what: str) -> None:
        if start < 0 or end < start:
            raise H5Error(f"{what} extent is invalid")
        blob = self.read(start, end - start + 4)
        stored = struct.unpack_from("<I", blob, end - start)[0]
        actual = lookup3(blob[:end - start])
        if stored != actual:
            raise H5Error(f"{what} checksum mismatch at {start}: stored={stored:08x} actual={actual:08x}")
        self.checked_blocks += 1

    def _signature(self, addr: int, signature: bytes) -> None:
        if addr == UNDEF or addr < 0:
            raise H5Error(f"invalid address {addr} for {signature!r}")
        if self.read(addr, 4) != signature:
            raise H5Error(f"expected {signature!r} at {addr}")

    # --------------------------------------------------------- object headers
    def messages(self, addr: int) -> list[tuple[int, int, bytes]]:
        """(type, flags, payload) of every non-null message in a v2 header."""
        self._signature(addr, b"OHDR")
        prefix = self.read(addr, 6)
        if prefix[4] != 2:
            raise H5Error(f"unsupported object header version {prefix[4]} at {addr}")
        flags = prefix[5]
        if flags & 0xC0:
            raise H5Error("reserved object header flag bits set")
        pos = addr + 6
        if flags & 0x20:
            pos += 16
        if flags & 0x10:
            pos += 4
        size_len = 1 << (flags & 0x03)
        chunk_size = _uint(self.read(pos, size_len), 0, size_len)
        pos += size_len
        header_len = 6 if flags & 0x04 else 4
        pending = [(pos, pos + chunk_size, addr)]
        seen: set[int] = {addr}
        out: list[tuple[int, int, bytes]] = []
        while pending:
            start, end, block_start = pending.pop(0)
            self._checksum(block_start, end, "object header chunk")
            chunk = self.read(start, end - start)
            cursor = 0
            while cursor + header_len <= len(chunk):
                mtype = chunk[cursor]
                msize = struct.unpack_from("<H", chunk, cursor + 1)[0]
                mflags = chunk[cursor + 3]
                payload_start = cursor + header_len
                payload_end = payload_start + msize
                if payload_end > len(chunk):
                    raise H5Error("object header message exceeds its chunk")
                payload = chunk[payload_start:payload_end]
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    if caddr in seen:
                        raise H5Error("object header continuation loop")
                    seen.add(caddr)
                    self._signature(caddr, b"OCHK")
                    if clen < 8:
                        raise H5Error("continuation chunk too short")
                    pending.append((caddr + 4, caddr + clen - 4, caddr))
                elif mtype != 0:
                    out.append((mtype, mflags, payload))
                cursor = payload_end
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
        self._signature(addr, b"FRHP")
        hdr = self.read(addr, 142)
        if hdr[4] != 0:
            raise H5Error("unsupported fractal heap version")
        pos = 5
        id_len, filter_len = struct.unpack_from("<HH", hdr, pos)
        pos += 4
        heap_flags = hdr[pos]
        pos += 1
        max_managed = struct.unpack_from("<I", hdr, pos)[0]
        pos += 4
        fields = struct.unpack_from("<12Q", hdr, pos)
        pos += 96
        n_managed, huge_size, n_huge = fields[7], fields[8], fields[9]
        width = struct.unpack_from("<H", hdr, pos)[0]
        pos += 2
        start_block, max_direct = struct.unpack_from("<QQ", hdr, pos)
        pos += 16
        max_heap_bits, _start_rows = struct.unpack_from("<HH", hdr, pos)
        pos += 4
        root = struct.unpack_from("<Q", hdr, pos)[0]
        pos += 8
        current_rows = struct.unpack_from("<H", hdr, pos)[0]
        pos += 2
        if filter_len:
            raise H5Error("filtered fractal heaps are out of scope")
        self._checksum(addr, addr + pos, "fractal heap header")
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
            # H5HF: MIN(H5HF_SIZEOF_OFFSET_LEN(max_direct), limit_enc_size(max_managed))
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
        self._signature(addr, b"FHDB")
        block = bytearray(self.read(addr, size))
        if block[4] != 0:
            raise H5Error("unsupported fractal heap direct block version")
        if struct.unpack_from("<Q", block, 5)[0] != heap["addr"]:
            raise H5Error("direct block belongs to a different heap")
        block_offset = _uint(block, 13, heap["off_size"])
        if block_offset != expected_offset:
            raise H5Error(f"direct block offset {block_offset} != expected {expected_offset}")
        if heap["flags"] & 0x02:
            checksum_pos = 13 + heap["off_size"]
            stored = struct.unpack_from("<I", block, checksum_pos)[0]
            block[checksum_pos:checksum_pos + 4] = b"\x00\x00\x00\x00"
            if lookup3(bytes(block)) != stored:
                raise H5Error(f"direct block checksum mismatch at {addr}")
            self.checked_blocks += 1
        return (block_offset, size, addr)

    def _root_indirect_block(self, heap: dict, addr: int, rows: int) -> None:
        self._signature(addr, b"FHIB")
        if rows > heap["max_direct_rows"]:
            raise H5Error("nested fractal heap indirect blocks are out of scope")
        n_children = rows * heap["width"]
        head_len = 13 + heap["off_size"]
        blob = self.read(addr, head_len + 8 * n_children)
        if blob[4] != 0:
            raise H5Error("unsupported fractal heap indirect block version")
        if struct.unpack_from("<Q", blob, 5)[0] != heap["addr"]:
            raise H5Error("indirect block belongs to a different heap")
        if _uint(blob, 13, heap["off_size"]) != 0:
            raise H5Error("root indirect block offset is not zero")
        pos = head_len
        children = []
        offset = 0
        for row in range(rows):
            size = self._row_block_size(heap, row)
            for _column in range(heap["width"]):
                children.append((struct.unpack_from("<Q", blob, pos)[0], offset, size))
                pos += 8
                offset += size
        self._checksum(addr, addr + pos, "fractal heap indirect block")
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
                return self.read(block_addr + offset - block_offset, length)
        raise H5Error(f"heap offset {offset} is not inside any direct block")

    # -------------------------------------------------------------- v2 B-tree
    def btree2_records(self, addr: int, expected_type: int, expected_record_size: int) -> list[bytes]:
        self._signature(addr, b"BTHD")
        hdr = self.read(addr, 34)
        if hdr[4] != 0 or hdr[5] != expected_type:
            raise H5Error(f"v2 B-tree version/type mismatch (want type {expected_type})")
        node_size = struct.unpack_from("<I", hdr, 6)[0]
        record_size, depth = struct.unpack_from("<HH", hdr, 10)
        root = struct.unpack_from("<Q", hdr, 16)[0]
        root_records = struct.unpack_from("<H", hdr, 24)[0]
        total = struct.unpack_from("<Q", hdr, 26)[0]
        self._checksum(addr, addr + 34, "v2 B-tree header")
        if record_size != expected_record_size:
            raise H5Error(f"v2 B-tree record size {record_size} != {expected_record_size}")
        if root == UNDEF:
            if total:
                raise H5Error("empty v2 B-tree claims records")
            return []
        # Node geometry as computed by H5B2__hdr_init.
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
            pointer = 0
            if level:
                pointer = 8 + max_nrec_size + (cumulative_size[level - 1] if level > 1 else 0)
            used = 6 + count * record_size + ((count + 1) * pointer if level else 0)
            blob = self.read(node, used)
            if blob[4] != 0 or blob[5] != expected_type:
                raise H5Error("v2 B-tree node version/type mismatch")
            pos = 6
            for _ in range(count):
                records.append(blob[pos:pos + record_size])
                pos += record_size
            children = []
            if level:
                for _ in range(count + 1):
                    child = struct.unpack_from("<Q", blob, pos)[0]
                    pos += 8
                    child_count = _uint(blob, pos, max_nrec_size)
                    pos += max_nrec_size
                    if level > 1:
                        pos += cumulative_size[level - 1]
                    children.append((child, child_count))
            self._checksum(node, node + pos, "v2 B-tree node")
            for child, child_count in children:
                visit(child, child_count, level - 1)

        visit(root, root_records, depth)
        if len(records) != total:
            raise H5Error(f"v2 B-tree holds {len(records)} records, header says {total}")
        return records

    # ------------------------------------------------------------------ links
    def links(self, addr: int, messages: list | None = None) -> dict[str, int]:
        """Hard links of a group (compact or dense, name index)."""
        messages = self.messages(addr) if messages is None else messages
        payloads = [payload for kind, _flags, payload in messages if kind == MSG_LINK]
        infos = [payload for kind, _flags, payload in messages if kind == MSG_LINK_INFO]
        if len(infos) > 1:
            raise H5Error("multiple Link Info messages")
        if infos:
            info = infos[0]
            if info[0] != 0:
                raise H5Error("unsupported Link Info version")
            link_flags = info[1]
            pos = 2 + (8 if link_flags & 0x01 else 0)
            heap_addr, name_btree = struct.unpack_from("<QQ", info, pos)
            if heap_addr != UNDEF:
                if payloads:
                    raise H5Error("group mixes compact and dense link storage")
                heap = self.fractal_heap(heap_addr)
                records = self.btree2_records(name_btree, BTREE2_LINK_NAME, 4 + heap["id_len"])
                payloads = [self.heap_object(heap, record[4:]) for record in records]
                if len(payloads) != heap["n_managed"]:
                    raise H5Error("link index and fractal heap object counts disagree")
        out: dict[str, int] = {}
        for payload in payloads:
            name, target = decode_link(payload)
            if name in out:
                raise H5Error(f"duplicate link name {name!r}")
            out[name] = target
        return out

    # ------------------------------------------------------------- attributes
    def attributes(self, addr: int, messages: list | None = None, wanted: set[str] | None = None) -> dict[str, object]:
        """Attributes of an object; ``wanted`` limits which values are decoded."""
        messages = self.messages(addr) if messages is None else messages
        payloads = [payload for kind, _flags, payload in messages if kind == MSG_ATTRIBUTE]
        infos = [payload for kind, _flags, payload in messages if kind == MSG_ATTRIBUTE_INFO]
        if len(infos) > 1:
            raise H5Error("multiple Attribute Info messages")
        if infos:
            info = infos[0]
            if info[0] != 0:
                raise H5Error("unsupported Attribute Info version")
            pos = 2 + (2 if info[1] & 0x01 else 0)
            heap_addr, name_btree = struct.unpack_from("<QQ", info, pos)
            if heap_addr != UNDEF:
                heap = self.fractal_heap(heap_addr)
                if heap["id_len"] != 8:
                    raise H5Error("attribute heap ID length is not 8")
                for record in self.btree2_records(name_btree, BTREE2_ATTR_NAME, 17):
                    if record[8] & 0x02:
                        raise H5Error("shared attribute message is out of scope")
                    payloads.append(self.heap_object(heap, record[:8]))
        out: dict[str, object] = {}
        for payload in payloads:
            name, value = self.decode_attribute(payload, wanted)
            if name in out:
                raise H5Error(f"duplicate attribute {name!r}")
            out[name] = value
        return out

    def decode_attribute(self, payload: bytes, wanted: set[str] | None = None) -> tuple[str, object]:
        version = payload[0]
        if version not in (1, 2, 3):
            raise H5Error(f"unsupported attribute message version {version}")
        if version > 1 and payload[1] & 0x03:
            raise H5Error("attribute with shared datatype/dataspace is out of scope")
        name_size, type_size, space_size = struct.unpack_from("<HHH", payload, 2)
        pos = 8 + (1 if version == 3 else 0)

        def take(size: int) -> bytes:
            nonlocal pos
            chunk = payload[pos:pos + size]
            pos += ((size + 7) & ~7) if version == 1 else size
            return chunk

        name = take(name_size).split(b"\x00", 1)[0].decode("utf-8")
        datatype = take(type_size)
        dims = decode_dataspace(take(space_size))
        if wanted is not None and name not in wanted:
            return name, None
        count = 1
        for dim in dims:
            count *= dim
        return name, self.decode_values(datatype, payload[pos:], count)

    def decode_values(self, datatype: bytes, data: bytes, count: int) -> object:
        klass = datatype[0] & 0x0F
        bits = datatype[1] | (datatype[2] << 8) | (datatype[3] << 16)
        size = struct.unpack_from("<I", datatype, 4)[0]
        if klass in (0, 1):
            if bits & 0x01:
                raise H5Error("big-endian numeric attribute is out of scope")
            if klass == 0:
                code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
                code = code if bits & 0x08 else code.upper()
            else:
                code = {4: "f", 8: "d"}[size]
            return list(struct.unpack_from(f"<{count}{code}", data, 0))
        if klass == 3:
            return data[:size * count].split(b"\x00", 1)[0].decode("utf-8")
        if klass == 9 and bits & 0x0F == 1:
            strings = []
            for item in range(count):
                length, heap_addr, heap_index = struct.unpack_from("<IQI", data, item * 16)
                strings.append(self.global_heap_object(heap_addr, heap_index)[:length].decode("utf-8"))
            return strings[0] if count == 1 else strings
        return {"undecoded_datatype_class": klass, "count": count}

    def global_heap_object(self, addr: int, index: int) -> bytes:
        self._signature(addr, b"GCOL")
        head = self.read(addr, 16)
        if head[4] != 1:
            raise H5Error("unsupported global heap version")
        collection_size = struct.unpack_from("<Q", head, 8)[0]
        if collection_size < 16:
            raise H5Error("global heap collection too small")
        blob = self.read(addr, collection_size)
        pos = 16
        while pos + 16 <= collection_size:
            object_index = struct.unpack_from("<H", blob, pos)[0]
            object_size = struct.unpack_from("<Q", blob, pos + 8)[0]
            if object_index == 0:
                break
            if object_index == index:
                if pos + 16 + object_size > collection_size:
                    raise H5Error("global heap object exceeds its collection")
                return blob[pos + 16:pos + 16 + object_size]
            pos += 16 + ((object_size + 7) & ~7)
        raise H5Error(f"global heap object {index} not found")

    # --------------------------------------------------------------- datasets
    def dataset(self, addr: int, messages: list | None = None) -> dict:
        messages = self.messages(addr) if messages is None else messages
        layout = self.single(messages, MSG_LAYOUT)
        info = {
            "shape": decode_dataspace(self.single(messages, MSG_DATASPACE)),
            "datatype": self.single(messages, MSG_DATATYPE),
            "layout_version": layout[0],
            "layout_class": layout[1],
            "filters": [],
        }
        filters = [payload for kind, _flags, payload in messages if kind == MSG_FILTERS]
        if len(filters) > 1:
            raise H5Error("multiple filter pipeline messages")
        if filters:
            info["filters"] = decode_filters(filters[0])
        if layout[0] not in (3, 4):
            raise H5Error(f"data layout version {layout[0]} is out of scope")
        if layout[1] == 1:
            # Contiguous: Address (size of offsets) + Size (size of lengths), same in v3 and v4.
            if len(layout) < 18:
                raise H5Error("truncated contiguous layout message")
            info["address"], info["storage_size"] = struct.unpack_from("<QQ", layout, 2)
        return info


def decode_link(payload: bytes) -> tuple[str, int]:
    if payload[0] != 1:
        raise H5Error("unsupported link message version")
    flags = payload[1]
    pos = 2
    link_type = 0
    if flags & 0x08:
        link_type = payload[pos]
        pos += 1
    if flags & 0x04:
        pos += 8
    if flags & 0x10:
        pos += 1
    length_size = 1 << (flags & 0x03)
    name_length = _uint(payload, pos, length_size)
    pos += length_size
    name = payload[pos:pos + name_length].decode("utf-8")
    pos += name_length
    if link_type != 0:
        raise H5Error(f"link {name!r} is not a hard link")
    if pos + 8 != len(payload):
        raise H5Error(f"unexpected link message length for {name!r}")
    return name, struct.unpack_from("<Q", payload, pos)[0]


def decode_dataspace(payload: bytes) -> tuple[int, ...]:
    version, rank = payload[0], payload[1]
    if version == 1:
        pos = 8
    elif version == 2:
        if payload[3] == 0:
            return ()
        if payload[3] == 2:
            return (0,)
        pos = 4
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", payload, pos))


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
