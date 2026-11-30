#!/usr/bin/env python3
"""Pure-standard-library reader for DDACS simulation ``<index>.h5`` files.

Adapted from ``datasets/apple_hypersim_normal_cam_f16/scripts/hypersim_h5.py``
(itself from the bosch_cnc_milling recipe; same superblock-v0 / symbol-table /
version-1 object header vocabulary).  Changes for this recipe:

* nested group paths (``/OP10/blank/element_shell_stress``) are resolved by
  walking one symbol-table group per path component;
* group object headers may carry attribute messages (the DDACS root group
  stores the process parameters as scalar attributes); they are skipped;
* chunk assembly copies whole strided runs with ``array`` extended slices
  (64-bit unsigned lanes, so every IEEE bit pattern is preserved), instead of
  per-byte slices, which is needed for 288 chunks x 96 files in pure Python;
* only little-endian IEEE binary64 datasets are accepted.

Supported subset (anything else raises ``H5Error`` instead of guessing):

* superblock version 0, 8-byte offsets and lengths, base address 0, and an
  end-of-file address equal to the buffer size
* symbol-table groups (version-1 B-tree node type 0, local heap, SNOD v1)
* version-1 object headers, including continuation messages (0x0010)
* dataspace message version 1 or 2 (simple)
* datatype class 1 (IEEE floating point), little-endian, 8 bytes, exact
  binary64 field layout
* filter pipeline message version 1 or 2 with only deflate (id 1) and/or
  shuffle (id 2); filters are undone in reverse pipeline order (shuffle is
  applied before deflate at write time, so inflate first, then unshuffle)
* data layout message version 3, chunked (class 2) with a version-1 B-tree
  (node type 1) chunk index; every chunk of the chunk grid must be present
  exactly once.  Edge chunks are stored at full chunk size; the part outside
  the dataspace is discarded.

``decode_path`` returns the dataset as raw little-endian bytes in C order,
exactly as ``h5py``'s ``f[path][:]`` would materialise them.
"""
from __future__ import annotations

import struct
import sys
import zlib
from array import array
from dataclasses import dataclass, field

SIGNATURE = b"\x89HDF\r\n\x1a\n"

MSG_NIL = 0x0000
MSG_DATASPACE = 0x0001
MSG_DATATYPE = 0x0003
MSG_FILL_OLD = 0x0004
MSG_FILL = 0x0005
MSG_LAYOUT = 0x0008
MSG_FILTER = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_MTIME_OLD = 0x000E
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011
MSG_MTIME = 0x0012

FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
SUPPORTED_FILTERS = {FILTER_DEFLATE: "deflate", FILTER_SHUFFLE: "shuffle"}
BINARY64_LAYOUT = (64, 52, 11, 0, 52, 1023, 63)

if array("Q").itemsize != 8 or sys.byteorder != "little":
    raise SystemExit("this reader needs a little-endian host with 8-byte array('Q')")


class H5Error(ValueError):
    """Raised when a file deviates from the supported HDF5 subset."""


@dataclass
class Message:
    mtype: int
    flags: int
    data: bytes


@dataclass
class Dataset:
    path: str
    shape: tuple[int, ...]
    element_size: int
    chunk_shape: tuple[int, ...]
    btree_address: int
    filters: list[tuple[int, int, tuple[int, ...]]] = field(default_factory=list)


class Reader:
    def __init__(self, buf):
        self.buf = buf
        self.size = len(buf)

    def read(self, address: int, length: int) -> bytes:
        if address < 0 or length < 0 or address + length > self.size:
            raise H5Error(f"read [{address}, {address + length}) outside file of {self.size} bytes")
        return bytes(self.buf[address : address + length])

    def superblock(self) -> tuple[int, int, int]:
        head = self.read(0, 96)
        if head[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        sb_v, fs_v, root_v, _r, shared_v, osize, lsize = struct.unpack_from("<7B", head, 8)
        if sb_v not in (0, 1) or fs_v != 0 or root_v != 0 or shared_v != 0:
            raise H5Error(f"unsupported superblock versions {sb_v}/{fs_v}/{root_v}/{shared_v}")
        if sb_v == 1:
            raise H5Error("superblock v1 (indexed storage K field) not used by DDACS files")
        if osize != 8 or lsize != 8:
            raise H5Error(f"unsupported offset/length sizes {osize}/{lsize}")
        base, _free, eof, _driver = struct.unpack_from("<4Q", head, 24)
        if base != 0:
            raise H5Error(f"nonzero base address {base}")
        if eof != self.size:
            raise H5Error(f"superblock end-of-file address {eof} != file size {self.size}")
        _name_off, root_oh, cache_type, _res = struct.unpack_from("<QQII", head, 56)
        if cache_type != 1:
            raise H5Error(f"root symbol-table entry cache type {cache_type} != 1")
        btree, heap = struct.unpack_from("<QQ", head, 80)
        return root_oh, btree, heap

    def object_header(self, address: int) -> list[Message]:
        prefix = self.read(address, 16)
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"object header at {address} has version {version}, expected 1")
        blocks = [(address + 16, hsize)]
        seen: set[tuple[int, int]] = set()
        messages: list[Message] = []
        while blocks and len(messages) < nmsgs:
            start, size = blocks.pop(0)
            if (start, size) in seen:
                raise H5Error("object header continuation loop")
            seen.add((start, size))
            block = self.read(start, size)
            pos = 0
            while pos + 8 <= size and len(messages) < nmsgs:
                mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
                body = block[pos + 8 : pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message {mtype:#06x} in object header at {address}")
                messages.append(Message(mtype, mflags, body))
                if mtype == MSG_CONTINUATION:
                    blocks.append(struct.unpack_from("<QQ", body, 0))
                pos += 8 + msize
        if len(messages) != nmsgs:
            raise H5Error(f"object header at {address}: found {len(messages)} of {nmsgs} messages")
        return messages

    def group_links(self, btree: int, heap: int) -> dict[str, int]:
        hdr = self.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error(f"local heap signature/version mismatch at {heap}")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.read(data_addr, data_size)

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated link name in local heap")
            return heap_data[offset:end].decode("ascii")

        links: dict[str, int] = {}
        seen_nodes: set[int] = set()

        def walk(node: int, depth: int) -> None:
            if depth > 16 or node in seen_nodes:
                raise H5Error("group B-tree loop or excessive depth")
            seen_nodes.add(node)
            head = self.read(node, 24)
            if head[:4] != b"TREE":
                raise H5Error(f"missing TREE signature at {node}")
            node_type, level, used = struct.unpack_from("<BBH", head, 4)
            if node_type != 0:
                raise H5Error(f"group B-tree node type {node_type} != 0")
            body = self.read(node + 24, (2 * used + 1) * 8)
            for i in range(used):
                (child,) = struct.unpack_from("<Q", body, 8 + 16 * i)
                if level > 0:
                    walk(child, depth + 1)
                    continue
                snod = self.read(child, 8)
                if snod[:4] != b"SNOD" or snod[4] != 1:
                    raise H5Error(f"missing SNOD v1 at {child}")
                (nsym,) = struct.unpack_from("<H", snod, 6)
                table = self.read(child + 8, nsym * 40)
                for k in range(nsym):
                    name_off, oh_addr, _cache, _r = struct.unpack_from("<QQII", table, 40 * k)
                    name = name_at(name_off)
                    if name in links:
                        raise H5Error(f"duplicate link {name!r}")
                    links[name] = oh_addr

        walk(btree, 0)
        return links

    def group_of(self, oh_address: int) -> dict[str, int]:
        msgs = self.object_header(oh_address)
        stab = [m for m in msgs if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {oh_address} is not a symbol-table group")
        btree, heap = struct.unpack_from("<QQ", stab[0].data, 0)
        return self.group_links(btree, heap)

    def resolve(self, path: str) -> int:
        root_oh, btree, heap = self.superblock()
        msgs = self.object_header(root_oh)
        stab = [m for m in msgs if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1 or struct.unpack_from("<QQ", stab[0].data, 0) != (btree, heap):
            raise H5Error("root symbol-table message missing or disagrees with superblock")
        parts = [p for p in path.split("/") if p]
        address = root_oh
        links = self.group_links(btree, heap)
        for i, part in enumerate(parts):
            if part not in links:
                raise H5Error(f"{'/' + '/'.join(parts[:i])!r} lacks {part!r}; links={sorted(links)}")
            address = links[part]
            if i + 1 < len(parts):
                links = self.group_of(address)
        return address

    def dataset(self, path: str) -> Dataset:
        messages = self.object_header(self.resolve(path))
        shape = element_size = layout = None
        filters: list[tuple[int, int, tuple[int, ...]]] = []
        have_filter_msg = False
        for msg in messages:
            if msg.flags & 0x02:
                raise H5Error(f"shared object header message {msg.mtype:#06x} is not supported")
            if msg.mtype == MSG_DATASPACE:
                shape = parse_dataspace(msg.data)
            elif msg.mtype == MSG_DATATYPE:
                element_size = parse_datatype(msg.data)
            elif msg.mtype == MSG_LAYOUT:
                layout = parse_layout(msg.data)
            elif msg.mtype == MSG_FILTER:
                if have_filter_msg:
                    raise H5Error("multiple filter pipeline messages")
                have_filter_msg = True
                filters = parse_filter_pipeline(msg.data)
            elif msg.mtype in (MSG_NIL, MSG_FILL_OLD, MSG_FILL, MSG_CONTINUATION, MSG_MTIME,
                               MSG_MTIME_OLD, MSG_ATTRIBUTE):
                pass
            else:
                raise H5Error(f"unexpected object header message type {msg.mtype:#06x} in {path!r}")
        if shape is None or element_size is None or layout is None:
            raise H5Error(f"dataset {path!r} lacks dataspace, datatype or layout message")
        chunk_shape, btree = layout
        if len(chunk_shape) != len(shape) + 1 or chunk_shape[-1] != element_size:
            raise H5Error(f"chunk shape {chunk_shape} inconsistent with shape {shape}")
        if any(c <= 0 for c in chunk_shape):
            raise H5Error(f"invalid chunk shape {chunk_shape}")
        for filter_id, _flags, _values in filters:
            if filter_id not in SUPPORTED_FILTERS:
                raise H5Error(f"unsupported HDF5 filter id {filter_id}")
        return Dataset(path, shape, element_size, chunk_shape, btree, filters)

    def chunk_entries(self, btree: int, ndims: int) -> list[tuple[int, int, tuple[int, ...], int]]:
        """Return (stored_size, filter_mask, offsets, address) for every chunk."""
        key_size = 8 + 8 * ndims
        out: list[tuple[int, int, tuple[int, ...], int]] = []
        seen_nodes: set[int] = set()

        def walk(node: int, expect_level: int | None, depth: int) -> None:
            if depth > 32 or node in seen_nodes:
                raise H5Error("chunk B-tree loop or excessive depth")
            seen_nodes.add(node)
            head = self.read(node, 24)
            if head[:4] != b"TREE":
                raise H5Error(f"missing TREE signature at chunk node {node}")
            node_type, level, used = struct.unpack_from("<BBH", head, 4)
            if node_type != 1:
                raise H5Error(f"chunk B-tree node type {node_type} != 1")
            if expect_level is not None and level != expect_level:
                raise H5Error(f"chunk B-tree level {level} != expected {expect_level}")
            body = self.read(node + 24, used * (key_size + 8) + key_size)
            pos = 0
            for _ in range(used):
                stored, mask = struct.unpack_from("<II", body, pos)
                offsets = struct.unpack_from(f"<{ndims}Q", body, pos + 8)
                (child,) = struct.unpack_from("<Q", body, pos + key_size)
                pos += key_size + 8
                if level > 0:
                    walk(child, level - 1, depth + 1)
                else:
                    out.append((stored, mask, tuple(offsets), child))

        walk(btree, None, 0)
        return out


def parse_dataspace(body: bytes) -> tuple[int, ...]:
    version, rank, flags = struct.unpack_from("<BBB", body, 0)
    if version == 1:
        pos = 8
        if flags & 0x02:
            raise H5Error("dataspace permutation index is not supported")
    elif version == 2:
        pos = 4
        if body[3] != 1:
            raise H5Error(f"dataspace type {body[3]} is not simple")
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", body, pos)) if rank else ()


def parse_datatype(body: bytes) -> int:
    class_version = body[0]
    dclass = class_version & 0x0F
    version = class_version >> 4
    if version not in (1, 2, 3):
        raise H5Error(f"unsupported datatype version {version}")
    if dclass != 1:
        raise H5Error(f"datatype class {dclass} is not IEEE floating point")
    bits0, bits1 = body[1], body[2]
    (size,) = struct.unpack_from("<I", body, 4)
    if size != 8:
        raise H5Error(f"floating-point size {size} is not 8 (binary64)")
    if bits0 & 0x01 or bits0 & 0x40:
        raise H5Error("floating-point datatype is not little-endian")
    if bits0 & 0x0E:
        raise H5Error("floating-point datatype has non-zero padding bits")
    if (bits0 >> 4) & 0x03 != 2:
        raise H5Error("floating-point mantissa normalization is not 'implied MSB'")
    bit_offset, precision, exp_loc, exp_size, mant_loc, mant_size, bias = struct.unpack_from(
        "<HHBBBBI", body, 8)
    got = (precision, exp_loc, exp_size, mant_loc, mant_size, bias, bits1)
    if bit_offset != 0 or got != BINARY64_LAYOUT:
        raise H5Error(f"floating-point field layout {got} (offset {bit_offset}) is not IEEE binary64")
    return size


def parse_layout(body: bytes) -> tuple[tuple[int, ...], int]:
    if body[0] != 3:
        raise H5Error(f"unsupported data layout version {body[0]}")
    if body[1] != 2:
        raise H5Error(f"data layout class {body[1]} is not chunked")
    ndims = body[2]
    (btree,) = struct.unpack_from("<Q", body, 3)
    return tuple(struct.unpack_from(f"<{ndims}I", body, 11)), btree


def parse_filter_pipeline(body: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
    version, nfilters = body[0], body[1]
    filters: list[tuple[int, int, tuple[int, ...]]] = []
    if version == 1:
        pos = 8
        for _ in range(nfilters):
            filter_id, name_len, flags, nvalues = struct.unpack_from("<HHHH", body, pos)
            pos += 8 + name_len
            values = struct.unpack_from(f"<{nvalues}I", body, pos)
            pos += 4 * nvalues + (4 if nvalues % 2 else 0)
            filters.append((filter_id, flags, tuple(values)))
    elif version == 2:
        pos = 2
        for _ in range(nfilters):
            (filter_id,) = struct.unpack_from("<H", body, pos)
            pos += 2
            name_len = 0
            if filter_id >= 256:
                (name_len,) = struct.unpack_from("<H", body, pos)
                pos += 2
            flags, nvalues = struct.unpack_from("<HH", body, pos)
            pos += 4 + name_len
            values = struct.unpack_from(f"<{nvalues}I", body, pos)
            pos += 4 * nvalues
            filters.append((filter_id, flags, tuple(values)))
    else:
        raise H5Error(f"unsupported filter pipeline version {version}")
    return filters


def unshuffle(data: bytes, element_size: int) -> bytes:
    count = len(data) // element_size
    out = bytearray(len(data))
    for b in range(element_size):
        out[b : count * element_size : element_size] = data[b * count : (b + 1) * count]
    out[count * element_size :] = data[count * element_size :]
    return bytes(out)


def apply_filters(data: bytes, filters, mask: int, element_size: int, expected: int) -> bytes:
    if mask >> len(filters):
        raise H5Error(f"chunk filter mask {mask:#x} references undefined filters")
    for index in range(len(filters) - 1, -1, -1):
        if mask & (1 << index):
            continue
        filter_id = filters[index][0]
        if filter_id == FILTER_DEFLATE:
            dec = zlib.decompressobj()
            data = dec.decompress(data, expected + 1)
            if dec.unconsumed_tail or not dec.eof or dec.unused_data:
                raise H5Error("deflate chunk does not end exactly at its stream end")
        elif filter_id == FILTER_SHUFFLE:
            data = unshuffle(data, element_size)
        else:  # pragma: no cover - rejected earlier
            raise H5Error(f"unsupported filter id {filter_id}")
    return data


def _prod(values) -> int:
    out = 1
    for v in values:
        out *= v
    return out


def decode_dataset(reader: Reader, ds: Dataset) -> tuple[bytes, int]:
    shape = ds.shape
    rank = len(shape)
    if rank < 1:
        raise H5Error("scalar dataset is not supported")
    cshape = ds.chunk_shape[:rank]
    chunk_values = _prod(cshape)
    chunk_bytes = chunk_values * ds.element_size
    entries = reader.chunk_entries(ds.btree_address, len(ds.chunk_shape))
    grid = [()]
    for dim, c in zip(shape, cshape):
        grid = [g + (o,) for g in grid for o in range(0, dim, c)]
    got = [tuple(o[:rank]) for _s, _m, o, _a in entries]
    if len(got) != len(set(got)) or set(got) != set(grid):
        raise H5Error(f"chunk grid mismatch: expected {len(grid)} chunks, index has {len(got)} "
                      f"({len(set(got) & set(grid))} matching)")
    out = array("Q", bytes(_prod(shape) * 8))
    dstride = [1] * rank
    cstride = [1] * rank
    for k in range(rank - 2, -1, -1):
        dstride[k] = dstride[k + 1] * shape[k + 1]
        cstride[k] = cstride[k + 1] * cshape[k + 1]
    for stored, mask, offsets, address in entries:
        if offsets[rank] != 0:
            raise H5Error(f"nonzero element-dimension chunk offset {offsets}")
        raw = reader.read(address, stored)
        payload = apply_filters(raw, ds.filters, mask, ds.element_size, chunk_bytes) if ds.filters else raw
        if len(payload) != chunk_bytes:
            raise H5Error(f"decoded chunk size {len(payload)} != {chunk_bytes} at offsets {offsets}")
        chunk = array("Q")
        chunk.frombytes(payload)
        origin = offsets[:rank]
        extent = [min(c, d - o) for c, d, o in zip(cshape, shape, origin)]
        # Copy along the axis with the longest in-bounds run; iterate the rest.
        ax = max(range(rank), key=lambda k: extent[k])
        n = extent[ax]
        sstep, dstep = cstride[ax], dstride[ax]
        others = [k for k in range(rank) if k != ax]
        combos = [()]
        for k in others:
            combos = [c + (i,) for c in combos for i in range(extent[k])]
        for combo in combos:
            src = 0
            dst = 0
            for k, i in zip(others, combo):
                src += i * cstride[k]
                dst += (origin[k] + i) * dstride[k]
            dst += origin[ax] * dstep
            out[dst : dst + (n - 1) * dstep + 1 : dstep] = chunk[src : src + (n - 1) * sstep + 1 : sstep]
    return out.tobytes(), len(entries)


def decode_path(buf, path: str) -> tuple[Dataset, bytes, int]:
    reader = Reader(buf)
    ds = reader.dataset(path)
    raw, nchunks = decode_dataset(reader, ds)
    return ds, raw, nchunks
