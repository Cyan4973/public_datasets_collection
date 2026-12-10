#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for chunked variable-length float32 datasets.

Scope (exactly what PILArNet-M files use, everything else is rejected):
- superblock version 2/3 (Jenkins lookup3 checksum verified), 8-byte offsets
  and lengths, base address 0;
- root group as a version-2 object header ("OHDR", checksum verified) with
  compact Link messages (hard links only), optional continuation blocks
  ("OCHK");
- dataset as a version-1 object header with Dataspace (v1/v2), Datatype
  (class 9 variable-length sequence of class 1 IEEE float32 little-endian),
  Data Layout v3 chunked, and no Filter Pipeline message;
- chunk index as a version-1 B-tree ("TREE", node type 1), any level;
- each chunk holds 16-byte vlen references: u32 element count, u64 global
  heap collection address, u32 object index;
- global heap collections ("GCOL" version 1) with 8-byte aligned objects.

The file may be a partial local copy: a SparseFile maps absolute file offsets
onto one or more locally stored byte ranges, and any read outside them fails.
"""
from __future__ import annotations

import struct

UNDEF = 0xFFFFFFFFFFFFFFFF
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
M32 = 0xFFFFFFFF


class H5Error(Exception):
    pass


def lookup3(data: bytes, initval: int = 0) -> int:
    """Bob Jenkins' hashlittle (lookup3), as used by HDF5 for metadata checksums."""

    def rot(x: int, k: int) -> int:
        return ((x << k) | (x >> (32 - k))) & M32

    length = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & M32
    if length == 0:
        return c
    i = 0
    while length > 12:
        a = (a + int.from_bytes(data[i:i + 4], "little")) & M32
        b = (b + int.from_bytes(data[i + 4:i + 8], "little")) & M32
        c = (c + int.from_bytes(data[i + 8:i + 12], "little")) & M32
        a = (a - c) & M32; a ^= rot(c, 4); c = (c + b) & M32
        b = (b - a) & M32; b ^= rot(a, 6); a = (a + c) & M32
        c = (c - b) & M32; c ^= rot(b, 8); b = (b + a) & M32
        a = (a - c) & M32; a ^= rot(c, 16); c = (c + b) & M32
        b = (b - a) & M32; b ^= rot(a, 19); a = (a + c) & M32
        c = (c - b) & M32; c ^= rot(b, 4); b = (b + a) & M32
        length -= 12
        i += 12
    tail = data[i:i + length] + b"\x00" * (12 - length)
    a = (a + int.from_bytes(tail[0:4], "little")) & M32
    b = (b + int.from_bytes(tail[4:8], "little")) & M32
    c = (c + int.from_bytes(tail[8:12], "little")) & M32
    c ^= b; c = (c - rot(b, 14)) & M32
    a ^= c; a = (a - rot(c, 11)) & M32
    b ^= a; b = (b - rot(a, 25)) & M32
    c ^= b; c = (c - rot(b, 16)) & M32
    a ^= c; a = (a - rot(c, 4)) & M32
    b ^= a; b = (b - rot(a, 14)) & M32
    c ^= b; c = (c - rot(b, 24)) & M32
    return c


class SparseFile:
    """Read absolute offsets of a remote file from locally stored ranges."""

    def __init__(self, segments):
        # segments: iterable of (absolute_start, local_path)
        self.segments = []
        for start, path in segments:
            fh = open(path, "rb")
            fh.seek(0, 2)
            size = fh.tell()
            self.segments.append((start, start + size, fh))
        self.segments.sort(key=lambda s: s[0])

    def read(self, offset: int, size: int) -> bytes:
        for start, end, fh in self.segments:
            if start <= offset and offset + size <= end:
                fh.seek(offset - start)
                data = fh.read(size)
                if len(data) != size:
                    raise H5Error(f"short read at {offset}")
                return data
        raise H5Error(f"range {offset}+{size} is not covered by the local copy")

    def close(self) -> None:
        for _, _, fh in self.segments:
            fh.close()


def parse_superblock(f: SparseFile) -> dict:
    head = f.read(0, 48)
    if head[:8] != HDF5_SIGNATURE:
        raise H5Error("missing HDF5 signature")
    version = head[8]
    if version not in (2, 3):
        raise H5Error(f"unsupported superblock version {version}")
    if head[9] != 8 or head[10] != 8:
        raise H5Error("only 8-byte offsets and lengths are supported")
    base, ext, eof, root = struct.unpack_from("<4Q", head, 12)
    (stored,) = struct.unpack_from("<I", head, 44)
    if lookup3(head[:44]) != stored:
        raise H5Error("superblock checksum mismatch")
    if base != 0:
        raise H5Error("non-zero base address")
    return {"version": version, "eof": eof, "root": root, "ext": ext}


def _v2_messages(f: SparseFile, addr: int):
    """Yield (type, data) for a version-2 object header, following OCHK blocks."""
    pre = f.read(addr, 6)
    if pre[:4] != b"OHDR" or pre[4] != 2:
        raise H5Error(f"no v2 object header at {addr}")
    flags = pre[5]
    pos = 6
    if flags & 0x20:
        pos += 16
    if flags & 0x10:
        pos += 4
    size_len = 1 << (flags & 3)
    chunk0 = int.from_bytes(f.read(addr + pos, size_len), "little")
    pos += size_len
    block_start = addr
    body_start = addr + pos
    block = f.read(block_start, pos + chunk0 + 4)
    if lookup3(block[:-4]) != struct.unpack_from("<I", block, len(block) - 4)[0]:
        raise H5Error(f"object header checksum mismatch at {addr}")
    pending = [(block[pos:pos + chunk0])]
    tracked = bool(flags & 0x04)
    while pending:
        body = pending.pop(0)
        p = 0
        hdr = 6 if tracked else 4
        while p + hdr <= len(body):
            mtype = body[p]
            msize = struct.unpack_from("<H", body, p + 1)[0]
            data = body[p + hdr:p + hdr + msize]
            p += hdr + msize
            if mtype == 0x10:  # continuation
                caddr, clen = struct.unpack_from("<QQ", data, 0)
                cblock = f.read(caddr, clen)
                if cblock[:4] != b"OCHK":
                    raise H5Error("bad continuation block signature")
                if lookup3(cblock[:-4]) != struct.unpack_from("<I", cblock, clen - 4)[0]:
                    raise H5Error("continuation block checksum mismatch")
                pending.append(cblock[4:-4])
            else:
                yield mtype, data
    _ = body_start


def root_links(f: SparseFile, root_addr: int) -> dict:
    links = {}
    for mtype, data in _v2_messages(f, root_addr):
        if mtype == 0x02:  # link info: dense storage must be absent
            lflags = data[1]
            p = 2 + (8 if lflags & 1 else 0)
            heap_addr = struct.unpack_from("<Q", data, p)[0]
            if heap_addr != UNDEF:
                raise H5Error("dense link storage is not supported")
        elif mtype == 0x06:
            if data[0] != 1:
                raise H5Error("unsupported link message version")
            lflags = data[1]
            p = 2
            ltype = 0
            if lflags & 0x08:
                ltype = data[p]; p += 1
            if lflags & 0x04:
                p += 8
            if lflags & 0x10:
                p += 1
            nlen_size = 1 << (lflags & 3)
            nlen = int.from_bytes(data[p:p + nlen_size], "little"); p += nlen_size
            name = data[p:p + nlen].decode("utf-8"); p += nlen
            if ltype != 0:
                raise H5Error(f"link {name!r} is not a hard link")
            links[name] = struct.unpack_from("<Q", data, p)[0]
    return links


def _v1_messages(f: SparseFile, addr: int):
    head = f.read(addr, 16)
    if head[0] != 1:
        raise H5Error(f"no v1 object header at {addr}")
    nmsgs, _refcount, hsize = struct.unpack_from("<HII", head, 2)
    blocks = [(addr + 16, hsize)]
    seen = 0
    while blocks:
        start, size = blocks.pop(0)
        body = f.read(start, size)
        p = 0
        while p + 8 <= size and seen < nmsgs:
            mtype, msize, mflags = struct.unpack_from("<HHB", body, p)
            data = body[p + 8:p + 8 + msize]
            p += 8 + msize
            seen += 1
            if mtype == 0x10:
                caddr, clen = struct.unpack_from("<QQ", data, 0)
                blocks.append((caddr, clen))
            else:
                yield mtype, mflags, data
    if seen != nmsgs:
        raise H5Error(f"object header at {addr}: read {seen} of {nmsgs} messages")


def _parse_float_type(data: bytes, p: int) -> int:
    cls_ver = data[p]
    if cls_ver & 0x0F != 1:
        raise H5Error(f"vlen base class {cls_ver & 0x0F} is not floating point")
    b0, b1, b2 = data[p + 1], data[p + 2], data[p + 3]
    size = struct.unpack_from("<I", data, p + 4)[0]
    off, prec, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", data, p + 8)
    byte_order_be = b0 & 0x01 or b0 & 0x40
    if byte_order_be:
        raise H5Error("base float type is not little-endian")
    if (size, off, prec, eloc, esize, mloc, msize, bias) != (4, 0, 32, 23, 8, 0, 23, 127) or b1 != 31:
        raise H5Error("base float type is not IEEE-754 binary32")
    _ = b2
    return p + 20


def dataset_info(f: SparseFile, addr: int) -> dict:
    info = {"filters": False, "dims": None, "vlen_float32": False, "layout": None}
    for mtype, _mflags, data in _v1_messages(f, addr):
        if mtype == 0x01:
            version, rank, dflags = data[0], data[1], data[2]
            p = 8 if version == 1 else 4
            if version not in (1, 2):
                raise H5Error("unsupported dataspace version")
            info["dims"] = list(struct.unpack_from(f"<{rank}Q", data, p))
        elif mtype == 0x03:
            cls_ver = data[0]
            if cls_ver & 0x0F != 9:
                raise H5Error(f"datatype class {cls_ver & 0x0F} is not variable-length")
            if data[1] & 0x0F != 0:
                raise H5Error("variable-length type is a string, not a sequence")
            size = struct.unpack_from("<I", data, 4)[0]
            if size != 16:
                raise H5Error(f"vlen element size {size} != 16")
            _parse_float_type(data, 8)
            info["vlen_float32"] = True
        elif mtype == 0x08:
            version, lclass = data[0], data[1]
            if version != 3 or lclass != 2:
                raise H5Error(f"layout version {version} class {lclass} is not v3 chunked")
            ndims = data[2]
            btree = struct.unpack_from("<Q", data, 3)[0]
            cdims = list(struct.unpack_from(f"<{ndims}I", data, 11))
            info["layout"] = {"btree": btree, "chunk_dims": cdims}
        elif mtype == 0x0B:
            info["filters"] = True
    if info["filters"]:
        raise H5Error("dataset has a filter pipeline (compressed chunks are not supported)")
    if not info["vlen_float32"] or info["dims"] is None or info["layout"] is None:
        raise H5Error("dataset header lacks dataspace, vlen float32 datatype or layout")
    if len(info["dims"]) != 1 or len(info["layout"]["chunk_dims"]) != 2:
        raise H5Error("only 1-D vlen datasets are supported")
    if info["layout"]["chunk_dims"][1] != 16:
        raise H5Error("chunk element size is not 16")
    return info


def chunk_index(f: SparseFile, btree_addr: int, nd: int = 2):
    """Return sorted [(first_element_offset, chunk_bytes, filter_mask, address)]."""
    out = []
    stack = [btree_addr]
    while stack:
        addr = stack.pop()
        head = f.read(addr, 24)
        if head[:4] != b"TREE" or head[4] != 1:
            raise H5Error(f"no raw-data chunk B-tree node at {addr}")
        level = head[5]
        used = struct.unpack_from("<H", head, 6)[0]
        key_size = 8 + 8 * nd
        body = f.read(addr + 24, used * (key_size + 8) + key_size)
        for i in range(used):
            k = i * (key_size + 8)
            csize, fmask = struct.unpack_from("<II", body, k)
            offsets = struct.unpack_from(f"<{nd}Q", body, k + 8)
            child = struct.unpack_from("<Q", body, k + key_size)[0]
            if level == 0:
                out.append((offsets[0], csize, fmask, child))
            else:
                stack.append(child)
    out.sort()
    return out


def chunk_refs(f: SparseFile, chunk_addr: int, chunk_bytes: int):
    """Return [(length, gcol_addr, obj_index)] for one chunk of vlen references."""
    if chunk_bytes % 16:
        raise H5Error("chunk size is not a multiple of 16")
    raw = f.read(chunk_addr, chunk_bytes)
    return [struct.unpack_from("<IQI", raw, i) for i in range(0, chunk_bytes, 16)]


class GlobalHeap:
    """Parse and cache global heap collections."""

    def __init__(self, f: SparseFile):
        self.f = f
        self.cache: dict[int, dict[int, tuple[int, int]]] = {}

    def objects(self, addr: int) -> dict:
        if addr in self.cache:
            return self.cache[addr]
        head = self.f.read(addr, 16)
        if head[:4] != b"GCOL" or head[4] != 1:
            raise H5Error(f"no global heap collection at {addr}")
        csize = struct.unpack_from("<Q", head, 8)[0]
        objs = {}
        p = 16
        while p + 16 <= csize:
            idx, _refc, _res, osize = struct.unpack_from("<HHIQ", self.f.read(addr + p, 16), 0)
            if idx == 0:  # free space object ends the collection
                break
            objs[idx] = (addr + p + 16, osize)
            p += 16 + ((osize + 7) & ~7)
        if p > csize:
            raise H5Error(f"global heap collection at {addr} overruns its size")
        self.cache = {addr: objs}  # one-entry cache: collections are per event
        return objs

    def read(self, addr: int, index: int) -> bytes:
        objs = self.objects(addr)
        if index not in objs:
            raise H5Error(f"object {index} missing from collection at {addr}")
        start, size = objs[index]
        return self.f.read(start, size)

    def size(self, addr: int, index: int) -> int:
        objs = self.objects(addr)
        if index not in objs:
            raise H5Error(f"object {index} missing from collection at {addr}")
        return objs[index][1]


def open_vlen_dataset(f: SparseFile, name: str) -> dict:
    sb = parse_superblock(f)
    links = root_links(f, sb["root"])
    if name not in links:
        raise H5Error(f"root group has no {name!r} link (links: {sorted(links)})")
    info = dataset_info(f, links[name])
    info["superblock"] = sb
    info["links"] = links
    info["header_addr"] = links[name]
    info["chunks"] = chunk_index(f, info["layout"]["btree"])
    return info
