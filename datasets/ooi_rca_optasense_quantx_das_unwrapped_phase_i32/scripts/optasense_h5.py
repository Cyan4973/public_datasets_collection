#!/usr/bin/env python3
"""Pure-standard-library reader for the OptaSense QuantX HDF5 files of the
OOI RCA 2021 community DAS experiment.

Adapted from datasets/gdr_forge_16b_neubrex_rfs_dss_strain_change_f32/
scripts/dss_h5.py (superblock v0 / symbol-table groups / version-1 object
headers / version-1 chunk B-tree).  Changes for this recipe:

* nested symbol-table groups are resolved by path
  (``Acquisition/Raw[0]/RawData``);
* datatype class 0 (fixed point) is decoded: little-endian signed 32-bit
  (RawData) and 64-bit (RawDataTime) integers;
* scalar attributes of class 0/1/3 and 1-D fixed-string arrays (the
  ``Dimensions`` attribute, ``[b'locus', b'time']``) are decoded;
* ``iter_selected_rows`` streams a rank-2 [locus, time] dataset one chunk row
  (510 loci) at a time, decoding every time chunk of that row, and yields the
  complete time series of the requested loci only.

Anything outside the supported subset raises ``H5Error``.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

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
    shape: tuple
    max_shape: tuple | None
    kind: str  # 'int' or 'float'
    signed: bool
    element_size: int
    layout_class: int
    chunk_shape: tuple | None
    btree_address: int | None
    data_address: int | None
    data_size: int | None
    filters: list = field(default_factory=list)
    attributes: dict = field(default_factory=dict)


def parse_dataspace(body: bytes):
    version, rank, flags = struct.unpack_from("<BBB", body, 0)
    if version == 1:
        pos = 8
        if flags & 0x02:
            raise H5Error("dataspace permutation index is not supported")
    elif version == 2:
        pos = 4
        if body[3] == 0:  # scalar
            return (), None
        if body[3] != 1:
            raise H5Error(f"dataspace type {body[3]} is not simple")
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    dims = tuple(struct.unpack_from(f"<{rank}Q", body, pos)) if rank else ()
    pos += 8 * rank
    max_dims = tuple(struct.unpack_from(f"<{rank}Q", body, pos)) if (flags & 0x01 and rank) else None
    return dims, max_dims


def parse_datatype(body: bytes):
    """Return (kind, signed, size) for LE fixed-point or IEEE float types."""
    dclass = body[0] & 0x0F
    version = body[0] >> 4
    if version not in (1, 2, 3):
        raise H5Error(f"unsupported datatype version {version}")
    bits0 = body[1]
    (size,) = struct.unpack_from("<I", body, 4)
    if dclass == 0:
        if bits0 & 0x01:
            raise H5Error("fixed-point datatype is not little-endian")
        if bits0 & 0x06:
            raise H5Error("fixed-point datatype has padding bits")
        bit_offset, precision = struct.unpack_from("<HH", body, 8)
        if bit_offset != 0 or precision != size * 8:
            raise H5Error(f"fixed-point offset/precision {bit_offset}/{precision} for size {size}")
        if size not in (1, 2, 4, 8):
            raise H5Error(f"unsupported integer size {size}")
        return "int", bool(bits0 & 0x08), size
    if dclass == 1:
        if bits0 & 0x41:
            raise H5Error("floating-point datatype is not little-endian")
        if size not in (4, 8):
            raise H5Error(f"unsupported float size {size}")
        return "float", True, size
    raise H5Error(f"datatype class {dclass} is not numeric")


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


def parse_filter_pipeline(body: bytes):
    version, nfilters = body[0], body[1]
    filters = []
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
    for filter_id, _f, _v in filters:
        if filter_id not in (FILTER_DEFLATE, FILTER_SHUFFLE):
            raise H5Error(f"unsupported HDF5 filter id {filter_id}")
    return filters


def unshuffle(data: bytes, element_size: int) -> bytes:
    """Inverse of the HDF5 shuffle filter (byte planes -> interleaved)."""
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
    if len(data) != expected:
        raise H5Error(f"decoded chunk size {len(data)} != {expected}")
    return data


class Reader:
    def __init__(self, buf):
        self.buf = buf
        self.size = len(buf)
        self.root_oh = self._superblock()

    def read(self, address: int, length: int) -> bytes:
        if address < 0 or length < 0 or address + length > self.size:
            raise H5Error(f"read [{address}, {address + length}) outside file of {self.size} bytes")
        return bytes(self.buf[address : address + length])

    def _superblock(self) -> int:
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
        _name_off, root_oh, _cache, _res = struct.unpack_from("<QQII", head, 56)
        return root_oh

    def object_header(self, address: int) -> list:
        prefix = self.read(address, 16)
        version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", prefix, 0)
        if version != 1:
            raise H5Error(f"object header at {address} has version {version}, expected 1")
        blocks = [(address + 16, hsize)]
        seen = set()
        messages = []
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

    # ------------------------------------------------------------------ groups
    def group_links(self, oh_address: int) -> dict:
        msgs = self.object_header(oh_address)
        stab = [m for m in msgs if m.mtype == MSG_SYMBOL_TABLE]
        if len(stab) != 1:
            raise H5Error(f"object at {oh_address} is not a symbol-table group")
        btree, heap = struct.unpack_from("<QQ", stab[0].data, 0)
        hdr = self.read(heap, 32)
        if hdr[:4] != b"HEAP" or hdr[4] != 0:
            raise H5Error("local heap signature/version mismatch")
        data_size, _free, data_addr = struct.unpack_from("<QQQ", hdr, 8)
        heap_data = self.read(data_addr, data_size)
        links: dict = {}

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
                    end = heap_data.find(b"\x00", name_off)
                    if end < 0:
                        raise H5Error("unterminated link name in local heap")
                    name = heap_data[name_off:end].decode("ascii")
                    if name in links:
                        raise H5Error(f"duplicate link {name!r}")
                    links[name] = oh_addr

        walk(btree, 0)
        return links

    def resolve(self, path) -> int:
        address = self.root_oh
        for name in path:
            links = self.group_links(address)
            if name not in links:
                raise H5Error(f"link {name!r} not found (have {sorted(links)})")
            address = links[name]
        return address

    # -------------------------------------------------------------- attributes
    def attributes_of(self, messages) -> dict:
        out: dict = {}
        for m in messages:
            if m.mtype != MSG_ATTRIBUTE:
                continue
            body = m.data
            if body[0] != 1:
                raise H5Error(f"unsupported attribute message version {body[0]}")
            name_size, dt_size, ds_size = struct.unpack_from("<HHH", body, 2)
            pos = 8
            name = body[pos : pos + name_size].rstrip(b"\x00").decode("latin-1")
            pos += (name_size + 7) // 8 * 8
            dtype = body[pos : pos + dt_size]
            pos += (dt_size + 7) // 8 * 8
            space = body[pos : pos + ds_size]
            pos += (ds_size + 7) // 8 * 8
            dims, _ = parse_dataspace(space)
            count = 1
            for d in dims:
                count *= d
            dclass = dtype[0] & 0x0F
            (size,) = struct.unpack_from("<I", dtype, 4)
            data = body[pos:]
            if dclass == 3:
                vals = [data[i * size : (i + 1) * size].split(b"\x00", 1)[0].decode("latin-1") for i in range(count)]
            elif dclass == 0 and size in (1, 2, 4, 8) and not dtype[1] & 0x01:
                signed = bool(dtype[1] & 0x08)
                vals = [int.from_bytes(data[i * size : (i + 1) * size], "little", signed=signed) for i in range(count)]
            elif dclass == 1 and size in (4, 8) and not dtype[1] & 0x41:
                vals = list(struct.unpack_from(f"<{count}{'f' if size == 4 else 'd'}", data, 0))
            else:
                vals = [None]
            out[name] = vals[0] if not dims else vals
        return out

    def group_attributes(self, path) -> dict:
        return self.attributes_of(self.object_header(self.resolve(path)))

    # ----------------------------------------------------------------- dataset
    def dataset(self, path) -> Dataset:
        address = self.resolve(path)
        messages = self.object_header(address)
        shape = max_shape = kind = layout = None
        signed = False
        element_size = 0
        filters = []
        nfilter = 0
        for msg in messages:
            if msg.flags & 0x02:
                raise H5Error(f"shared object header message {msg.mtype:#06x} is not supported")
            if msg.mtype == MSG_DATASPACE:
                shape, max_shape = parse_dataspace(msg.data)
            elif msg.mtype == MSG_DATATYPE:
                kind, signed, element_size = parse_datatype(msg.data)
            elif msg.mtype == MSG_LAYOUT:
                layout = parse_layout(msg.data)
            elif msg.mtype == MSG_FILTER:
                nfilter += 1
                filters = parse_filter_pipeline(msg.data)
            elif msg.mtype in (MSG_NIL, MSG_FILL_OLD, MSG_FILL, MSG_CONTINUATION, MSG_MTIME,
                               MSG_MTIME_OLD, MSG_ATTRIBUTE):
                pass
            else:
                raise H5Error(f"unexpected object header message {msg.mtype:#06x} in {'/'.join(path)}")
        if nfilter > 1:
            raise H5Error("multiple filter pipeline messages")
        if shape is None or kind is None or layout is None:
            raise H5Error(f"dataset {'/'.join(path)} lacks dataspace, datatype or layout")
        layout_class, chunk_shape, btree, data_addr, data_size = layout
        if layout_class == 2:
            if len(chunk_shape) != len(shape) + 1 or chunk_shape[-1] != element_size:
                raise H5Error(f"chunk shape {chunk_shape} inconsistent with shape {shape}")
        elif filters:
            raise H5Error("contiguous dataset with a filter pipeline")
        return Dataset("/".join(path), shape, max_shape, kind, signed, element_size, layout_class,
                       chunk_shape, btree, data_addr, data_size, filters, self.attributes_of(messages))

    # ------------------------------------------------------------- chunk index
    def chunk_entries(self, ds: Dataset) -> list:
        """(stored_size, filter_mask, offsets, address) of every chunk, checked
        to cover the chunk grid exactly once."""
        ndims = len(ds.chunk_shape)
        key_size = 8 + 8 * ndims
        out = []
        seen_nodes = set()

        def walk(node: int, expect_level, depth: int) -> None:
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

        walk(ds.btree_address, None, 0)
        rank = len(ds.shape)
        grid = [()]
        for dim, c in zip(ds.shape, ds.chunk_shape[:rank]):
            grid = [g + (o,) for g in grid for o in range(0, dim, c)]
        got = [o[:rank] for _s, _m, o, _a in out]
        if len(got) != len(set(got)) or set(got) != set(grid):
            raise H5Error(f"chunk grid mismatch: expected {len(grid)} chunks, index has {len(got)} "
                          f"({len(set(got) & set(grid))} matching)")
        if any(o[rank] != 0 for _s, _m, o, _a in out):
            raise H5Error("nonzero element-dimension chunk offset")
        return out


def decode_1d(reader: Reader, ds: Dataset) -> bytes:
    if len(ds.shape) != 1:
        raise H5Error(f"{ds.path} is not rank 1")
    es = ds.element_size
    (n,) = ds.shape
    if ds.layout_class == 1:
        if ds.data_size != n * es:
            raise H5Error(f"contiguous data size {ds.data_size} != {n * es}")
        return reader.read(ds.data_address, ds.data_size)
    c = ds.chunk_shape[0]
    out = bytearray(n * es)
    for stored, mask, offsets, address in reader.chunk_entries(ds):
        payload = apply_filters(reader.read(address, stored), ds.filters, mask, es, c * es)
        o = offsets[0]
        k = min(c, n - o)
        out[o * es : (o + k) * es] = payload[: k * es]
    return bytes(out)


def iter_selected_rows(reader: Reader, ds: Dataset, rows):
    """Yield (row, bytes) for each requested row of a rank-2 chunked dataset,
    in increasing row order; each value holds the complete row (shape[1]
    elements, trailing partial time chunk trimmed)."""
    if len(ds.shape) != 2 or ds.layout_class != 2:
        raise H5Error(f"{ds.path} is not a rank-2 chunked dataset")
    nrows, ncols = ds.shape
    crows, ccols = ds.chunk_shape[:2]
    es = ds.element_size
    chunk_bytes = crows * ccols * es
    wanted = sorted(set(rows))
    if wanted and (wanted[0] < 0 or wanted[-1] >= nrows):
        raise H5Error("requested row outside dataset")
    by_row: dict = {}
    for stored, mask, offsets, address in reader.chunk_entries(ds):
        by_row.setdefault(offsets[0], []).append((offsets[1], stored, mask, address))
    row_bytes = ncols * es
    for r0 in sorted(by_row):
        local = [r for r in wanted if r0 <= r < r0 + crows]
        if not local:
            continue
        outs = {r: bytearray(row_bytes) for r in local}
        cols = sorted(by_row[r0])
        if [c for c, *_ in cols] != list(range(0, ncols, ccols)):
            raise H5Error(f"incomplete chunk row at {r0}")
        for c0, stored, mask, address in cols:
            payload = apply_filters(reader.read(address, stored), ds.filters, mask, es, chunk_bytes)
            width = min(ccols, ncols - c0) * es
            for r in local:
                s = (r - r0) * ccols * es
                outs[r][c0 * es : c0 * es + width] = payload[s : s + width]
        for r in local:
            yield r, bytes(outs[r])
