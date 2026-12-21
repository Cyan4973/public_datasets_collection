#!/usr/bin/env python3
"""Pure-standard-library reader for Oxford Instruments AZtec ``.h5oina`` EBSD
files (NIST mds2-4283).

Copied from ``datasets/nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8/scripts/edx_h5.py``
(itself derived from the hypersim / Bosch CNC readers: superblock v0,
symbol-table groups, version-1 object headers, chunked layout v3 with a
version-1 chunk B-tree).  Probed layout of the AZtec 6.2 files: superblock v0,
nested symbol-table groups (``1/EBSD/Data``, ``1/EBSD/Header``), every dataset
(even the one-element header values) chunked with deflate level 4 and no
shuffle; ``1/EBSD/Data/Bands`` is uint8 rank-1 (X Cells * Y Cells) in
32 chunks of 20,766 elements with a padded last chunk.

Changes relative to edx_h5.py:

* ``parse_datatype`` also accepts little-endian IEEE float32/float64 (class 1)
  so scalar header values such as ``Camera Exposure Time`` can be read for the
  per-map report; integer handling is unchanged;
* ``Dataset`` carries ``kind`` ("uint", "int" or "float"); per-chunk sums are
  computed only for integer datasets;
* ``read_scalar`` returns the single value of a one-element header dataset;
* ``open_file`` wraps a local path in an mmap.

Supported subset (anything else raises ``H5Error`` instead of guessing):

* superblock version 0 with 8-byte offsets and lengths, base address 0, and
  end-of-file address equal to the file size
* symbol-table groups (version-1 B-tree node type 0, local heap, SNOD)
* version-1 object headers, including continuation messages (0x0010)
* dataspace message version 1 or 2 (simple)
* datatype class 0 (fixed point, little-endian, 1/2/4/8 bytes, full
  precision) or class 1 (little-endian IEEE float, 4/8 bytes)
* filter pipeline message version 1 or 2 with only deflate (id 1) and/or
  shuffle (id 2)
* data layout message version 3, chunked (class 2) with a version-1 B-tree
  (node type 1) chunk index, or contiguous (class 1) without filters
* every chunk of the chunk grid must be present exactly once
"""
from __future__ import annotations

import mmap
import struct
import zlib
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
    kind: str  # "uint", "int" or "float"
    layout_class: int
    chunk_shape: tuple[int, ...] | None
    btree_address: int | None
    data_address: int | None
    data_size: int | None
    filters: list[tuple[int, int, tuple[int, ...]]] = field(default_factory=list)
    attribute_count: int = 0

    @property
    def signed(self) -> bool:
        return self.kind == "int"


@dataclass
class Decoded:
    dataset: Dataset
    raw: bytes  # little-endian elements, C order, len == prod(shape) * element_size
    chunk_count: int
    kept_sum: int  # integer datasets: sum over chunks of the cropped (in-bounds) values
    pad_elements: int  # padded (out-of-bounds) elements discarded from edge chunks
    pad_sum: int  # integer datasets: sum of the discarded padding values


def _prod(values) -> int:
    out = 1
    for v in values:
        out *= v
    return out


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
        if sb_v != 0 or fs_v != 0 or root_v != 0 or shared_v != 0:
            raise H5Error(f"unsupported superblock versions {sb_v}/{fs_v}/{root_v}/{shared_v}")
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
                    cont_addr, cont_len = struct.unpack_from("<QQ", body, 0)
                    blocks.append((cont_addr, cont_len))
                pos += 8 + msize
        if len(messages) != nmsgs:
            raise H5Error(f"object header at {address}: found {len(messages)} of {nmsgs} messages")
        return messages

    def group_links(self, btree: int, heap: int) -> dict[str, int]:
        hdr = self.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error("local heap signature/version mismatch")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.read(data_addr, data_size)

        def name_at(offset: int) -> str:
            end = heap_data.find(b"\x00", offset)
            if end < 0:
                raise H5Error("unterminated link name in local heap")
            return heap_data[offset:end].decode("utf-8")

        links: dict[str, int] = {}

        def walk(node: int, depth: int) -> None:
            if depth > 16:
                raise H5Error("group B-tree too deep")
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

    def links_of(self, oh_address: int) -> dict[str, int]:
        msgs = self.object_header(oh_address)
        stab = [m for m in msgs if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {oh_address} is not a symbol-table group")
        btree, heap = struct.unpack_from("<QQ", stab[0].data, 0)
        return self.group_links(btree, heap)

    def resolve(self, path: str) -> int:
        root_oh, btree, heap = self.superblock()
        links = self.group_links(btree, heap)
        parts = path.split("/")
        address = root_oh
        for i, part in enumerate(parts):
            if part not in links:
                raise H5Error(f"link {part!r} not found under /{'/'.join(parts[:i])}; have {sorted(links)}")
            address = links[part]
            if i + 1 < len(parts):
                links = self.links_of(address)
        return address

    def dataset(self, path: str, address: int | None = None) -> Dataset:
        if address is None:
            address = self.resolve(path)
        messages = self.object_header(address)
        shape = None
        dtype = None
        layout = None
        filters: list[tuple[int, int, tuple[int, ...]]] = []
        have_filter_msg = False
        attributes = 0
        for msg in messages:
            if msg.flags & 0x02:
                raise H5Error(f"shared object header message {msg.mtype:#06x} is not supported")
            if msg.mtype == MSG_DATASPACE:
                shape = parse_dataspace(msg.data)
            elif msg.mtype == MSG_DATATYPE:
                dtype = parse_datatype(msg.data)
            elif msg.mtype == MSG_LAYOUT:
                layout = parse_layout(msg.data)
            elif msg.mtype == MSG_FILTER:
                if have_filter_msg:
                    raise H5Error("multiple filter pipeline messages")
                have_filter_msg = True
                filters = parse_filter_pipeline(msg.data)
            elif msg.mtype == MSG_ATTRIBUTE:
                attributes += 1
            elif msg.mtype in (MSG_NIL, MSG_FILL_OLD, MSG_FILL, MSG_CONTINUATION, MSG_MTIME, MSG_MTIME_OLD):
                pass
            else:
                raise H5Error(f"unexpected object header message type {msg.mtype:#06x} in {path!r}")
        if shape is None or dtype is None or layout is None:
            raise H5Error(f"dataset {path!r} lacks dataspace, datatype or layout message")
        element_size, kind = dtype
        layout_class, chunk_shape, btree, data_addr, data_size = layout
        if layout_class == 2:
            assert chunk_shape is not None
            if len(chunk_shape) != len(shape) + 1:
                raise H5Error(f"chunk dimensionality {len(chunk_shape)} != rank+1 for shape {shape}")
            if chunk_shape[-1] != element_size:
                raise H5Error(f"chunk element size {chunk_shape[-1]} != datatype size {element_size}")
            if any(c <= 0 for c in chunk_shape):
                raise H5Error(f"invalid chunk shape {chunk_shape}")
        elif layout_class == 1 and filters:
            raise H5Error("contiguous dataset with a filter pipeline")
        for filter_id, _flags, _values in filters:
            if filter_id not in SUPPORTED_FILTERS:
                raise H5Error(f"unsupported HDF5 filter id {filter_id}")
        return Dataset(path, shape, element_size, kind, layout_class, chunk_shape, btree,
                       data_addr, data_size, filters, attributes)

    def chunk_entries(self, btree: int, ndims: int) -> list[tuple[int, int, tuple[int, ...], int]]:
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


def parse_datatype(body: bytes) -> tuple[int, str]:
    """Return (element size, kind) for a little-endian integer or IEEE float datatype."""
    dclass = body[0] & 0x0F
    version = body[0] >> 4
    if version not in (1, 2, 3):
        raise H5Error(f"unsupported datatype version {version}")
    bits0 = body[1]
    (size,) = struct.unpack_from("<I", body, 4)
    if dclass == 0:
        if size not in (1, 2, 4, 8):
            raise H5Error(f"unsupported integer size {size}")
        if bits0 & 0x01:
            raise H5Error("integer datatype is big-endian")
        if bits0 & 0x06:
            raise H5Error("integer datatype has non-zero padding bits")
        bit_offset, precision = struct.unpack_from("<HH", body, 8)
        if bit_offset != 0 or precision != 8 * size:
            raise H5Error(f"integer bit offset/precision {bit_offset}/{precision} is not full width")
        return size, ("int" if bits0 & 0x08 else "uint")
    if dclass == 1:
        if size not in (4, 8):
            raise H5Error(f"unsupported float size {size}")
        if bits0 & 0x41:
            raise H5Error("float datatype is big-endian or VAX-ordered")
        bit_offset, precision = struct.unpack_from("<HH", body, 8)
        if bit_offset != 0 or precision != 8 * size:
            raise H5Error(f"float bit offset/precision {bit_offset}/{precision} is not full width")
        return size, "float"
    raise H5Error(f"datatype class {dclass} is neither fixed-point (integer) nor floating-point")


def parse_layout(body: bytes):
    version = body[0]
    if version != 3:
        raise H5Error(f"unsupported data layout version {version}")
    layout_class = body[1]
    if layout_class == 2:
        ndims = body[2]
        (btree,) = struct.unpack_from("<Q", body, 3)
        chunk = tuple(struct.unpack_from(f"<{ndims}I", body, 11))
        return 2, chunk, btree, None, None
    if layout_class == 1:
        address, size = struct.unpack_from("<QQ", body, 2)
        return 1, None, None, address, size
    raise H5Error(f"unsupported data layout class {layout_class}")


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


def _int_sum(raw: bytes, es: int, signed: bool) -> int:
    if es == 1 and not signed:
        return sum(raw)
    code = {1: "b", 2: "h", 4: "i", 8: "q"}[es]
    code = code if signed else code.upper()
    return sum(memoryview(raw).cast(code)) if len(raw) else 0


def decode_dataset(reader: Reader, ds: Dataset) -> Decoded:
    es = ds.element_size
    shape = ds.shape
    rank = len(shape)
    total = _prod(shape)
    is_int = ds.kind in ("int", "uint")

    def isum(raw: bytes) -> int:
        return _int_sum(raw, es, ds.signed) if is_int else 0

    if ds.layout_class == 1:
        assert ds.data_address is not None and ds.data_size is not None
        if ds.data_size != total * es:
            raise H5Error(f"contiguous data size {ds.data_size} != {total * es}")
        raw = reader.read(ds.data_address, ds.data_size)
        return Decoded(ds, raw, 0, isum(raw), 0, 0)
    assert ds.chunk_shape is not None and ds.btree_address is not None
    if rank < 1:
        raise H5Error("scalar chunked dataset is not supported")
    cshape = ds.chunk_shape[:rank]
    chunk_elems = _prod(cshape)
    chunk_bytes = chunk_elems * es
    entries = reader.chunk_entries(ds.btree_address, len(ds.chunk_shape))
    grid = [()]
    for dim, c in zip(shape, cshape):
        grid = [g + (o,) for g in grid for o in range(0, dim, c)]
    expected = set(grid)
    got = [tuple(o[:rank]) for _s, _m, o, _a in entries]
    if len(got) != len(set(got)) or set(got) != expected:
        raise H5Error(f"chunk grid mismatch: expected {len(expected)} chunks, index has {len(got)} "
                      f"({len(set(got) & expected)} matching)")
    out = bytearray(total * es)
    dstride = [1] * rank
    cstride = [1] * rank
    for k in range(rank - 2, -1, -1):
        dstride[k] = dstride[k + 1] * shape[k + 1]
        cstride[k] = cstride[k + 1] * cshape[k + 1]
    kept_sum = 0
    pad_elems = 0
    pad_sum = 0
    for stored, mask, offsets, address in entries:
        if offsets[rank] != 0:
            raise H5Error(f"nonzero element-dimension chunk offset {offsets}")
        payload = reader.read(address, stored)
        if ds.filters:
            payload = apply_filters(payload, ds.filters, mask, es, chunk_bytes)
        if len(payload) != chunk_bytes:
            raise H5Error(f"decoded chunk size {len(payload)} != {chunk_bytes} at offsets {offsets}")
        origin = offsets[:rank]
        extent = [min(c, d - o) for c, d, o in zip(cshape, shape, origin)]
        run = extent[-1] * es
        lead = [()]
        for k in range(rank - 1):
            lead = [p + (i,) for p in lead for i in range(extent[k])]
        chunk_kept = 0
        for idx in lead:
            src = sum(i * s for i, s in zip(idx, cstride)) * es
            dst = (sum((o + i) * s for o, i, s in zip(origin, idx, dstride)) + origin[-1]) * es
            piece = payload[src : src + run]
            out[dst : dst + run] = piece
            chunk_kept += isum(piece)
        kept_n = _prod(extent)
        kept_sum += chunk_kept
        if kept_n != chunk_elems:
            pad_elems += chunk_elems - kept_n
            pad_sum += isum(payload) - chunk_kept
    return Decoded(ds, bytes(out), len(entries), kept_sum, pad_elems, pad_sum)


def decode_path(buf, path: str) -> Decoded:
    reader = Reader(buf)
    return decode_dataset(reader, reader.dataset(path))


def read_scalar(reader: Reader, path: str):
    """Single value of a one-element integer or float header dataset."""
    ds = reader.dataset(path)
    if _prod(ds.shape) != 1:
        raise H5Error(f"{path!r} has shape {ds.shape}, expected one element")
    raw = decode_dataset(reader, ds).raw
    if ds.kind == "float":
        return struct.unpack("<f" if ds.element_size == 4 else "<d", raw)[0]
    return int.from_bytes(raw, "little", signed=ds.signed)


def open_file(path: str):
    """mmap a local file read-only (caller keeps the returned objects alive)."""
    fh = open(path, "rb")
    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    return fh, mm
