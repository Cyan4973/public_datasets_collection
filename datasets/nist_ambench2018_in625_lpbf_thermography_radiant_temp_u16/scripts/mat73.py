#!/usr/bin/env python3
"""Minimal pure-standard-library reader for MATLAB v7.3 MAT files (HDF5).

Parser core adapted from the accepted recipe
datasets/princeton_magnet_ferrite_single_cycle_vi_f64/scripts/mat73.py;
this copy adds check_u16_le() and uint16_frames() for the NIST AM-Bench
2018 Layer.RadiantTemp dataset. Scope is deliberately narrow and every
unsupported feature is a hard error rather than a guess:

* a MATLAB userblock (512 bytes) followed by an HDF5 superblock version 0
  with 8-byte offsets and lengths; every HDF5 address is relative to the
  superblock base address, which is checked to equal the userblock size;
* version-1 object headers, including continuation blocks (message 0x10);
* old-style groups: Symbol Table message (0x11) -> version-1 B-tree of node
  type 0 -> SNOD symbol nodes, link names in a local heap (HEAP);
* Dataspace (0x01, v1/v2), Datatype (0x03), Filter Pipeline (0x0B, v1/v2),
  Data Layout (0x08, v3) and Attribute (0x0C, v1/v3, fixed-length string
  values only) messages;
* chunk indexes in version-1 B-trees of node type 1.

The only filter accepted is deflate (filter id 1). A pipeline containing
shuffle, fletcher32, szip, nbit, scaleoffset or anything else is rejected, and
so is any chunk whose filter mask skips the deflate filter.
"""
from __future__ import annotations

import struct
import zlib

HDF5_SIG = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF


class H5Error(Exception):
    pass


class Dataset:
    def __init__(self, name):
        self.name = name
        self.shape = None
        self.dtype = None
        self.layout = None
        self.filters = None
        self.attrs = {}


class MatFile:
    def __init__(self, raw: bytes, userblock: int = 512):
        self.raw = raw
        if raw[userblock:userblock + 8] != HDF5_SIG:
            raise H5Error(f"no HDF5 superblock signature at {userblock}")
        self.userblock = userblock
        sb = raw[userblock:userblock + 96]
        if sb[8] != 0:
            raise H5Error(f"unsupported superblock version {sb[8]}")
        if sb[13] != 8 or sb[14] != 8:
            raise H5Error(f"unsupported offset/length sizes {sb[13]}/{sb[14]}")
        base, _free, eof, _drv = struct.unpack("<QQQQ", sb[24:56])
        if base != userblock:
            raise H5Error(f"superblock base address {base} != superblock position {userblock}")
        if eof != len(raw):  # MATLAB writes the end-of-file address as the full file size
            raise H5Error(f"superblock end-of-file address {eof} != file size {len(raw)}")
        self.base = base
        _lnk, root_oh, _ct, _res = struct.unpack("<QQII", sb[56:80])
        self.root_oh = root_oh

    # -- low level -------------------------------------------------------
    def rd(self, addr: int, n: int) -> bytes:
        if addr == UNDEF:
            raise H5Error("read of undefined address")
        a = self.base + addr
        out = self.raw[a:a + n]
        if len(out) != n:
            raise H5Error(f"short read at {addr} (+{n})")
        return out

    def messages(self, oh_addr: int):
        h = self.rd(oh_addr, 16)
        if h[0] != 1:
            raise H5Error(f"object header at {oh_addr}: unsupported version {h[0]}")
        nmsg = struct.unpack("<H", h[2:4])[0]
        size = struct.unpack("<I", h[8:12])[0]
        blocks = [(oh_addr + 16, size)]
        out = []
        while blocks:
            a, sz = blocks.pop(0)
            d = self.rd(a, sz)
            p = 0
            while p + 8 <= sz:
                mtype, msize, mflags = struct.unpack("<HHB", d[p:p + 5])
                body = d[p + 8:p + 8 + msize]
                if len(body) != msize:
                    raise H5Error(f"truncated message in object header {oh_addr}")
                if mtype == 0x10:
                    ca, cl = struct.unpack("<QQ", body[:16])
                    blocks.append((ca, cl))
                elif mtype != 0:
                    out.append((mtype, mflags, body))
                p += 8 + msize
        if len(out) > nmsg:
            raise H5Error(f"object header {oh_addr}: more messages than declared")
        return out

    def _local_heap(self, addr: int) -> bytes:
        h = self.rd(addr, 32)
        if h[:4] != b"HEAP":
            raise H5Error(f"bad local heap signature at {addr}")
        size, _free, data = struct.unpack("<QQQ", h[8:32])
        return self.rd(data, size)

    @staticmethod
    def _cstr(buf: bytes, off: int) -> str:
        end = buf.index(b"\0", off)
        return buf[off:end].decode("utf-8")

    def group_members(self, oh_addr: int) -> dict:
        symtab = None
        for t, _f, b in self.messages(oh_addr):
            if t == 0x11:
                symtab = struct.unpack("<QQ", b[:16])
        if symtab is None:
            raise H5Error(f"object at {oh_addr} is not an old-style group")
        btree, heap = symtab
        names = self._local_heap(heap)
        out = {}

        def walk(a, depth=0):
            if depth > 32:
                raise H5Error("group B-tree too deep")
            n = self.rd(a, 24)
            if n[:4] != b"TREE" or n[4] != 0:
                raise H5Error(f"bad group B-tree node at {a}")
            level = n[5]
            ent = struct.unpack("<H", n[6:8])[0]
            body = self.rd(a + 24, (2 * ent + 1) * 8)
            kc = struct.unpack("<" + "Q" * (2 * ent + 1), body)
            for i in range(ent):
                child = kc[2 * i + 1]
                if level > 0:
                    walk(child, depth + 1)
                    continue
                s = self.rd(child, 8)
                if s[:4] != b"SNOD" or s[4] != 1:
                    raise H5Error(f"bad symbol node at {child}")
                ns = struct.unpack("<H", s[6:8])[0]
                ents = self.rd(child + 8, ns * 40)
                for j in range(ns):
                    lo, oh = struct.unpack("<QQ", ents[j * 40:j * 40 + 16])
                    out[self._cstr(names, lo)] = oh

        walk(btree)
        return out

    def resolve(self, path: str) -> int:
        oh = self.root_oh
        for part in [p for p in path.split("/") if p]:
            members = self.group_members(oh)
            if part not in members:
                raise H5Error(f"{path}: member {part!r} not found (have {sorted(members)})")
            oh = members[part]
        return oh

    # -- dataset description --------------------------------------------
    @staticmethod
    def _parse_dataspace(b: bytes):
        ver, rank = b[0], b[1]
        if ver == 1:
            off = 8
        elif ver == 2:
            off = 4
        else:
            raise H5Error(f"unsupported dataspace version {ver}")
        return tuple(struct.unpack("<" + "Q" * rank, b[off:off + 8 * rank]))

    @staticmethod
    def _parse_datatype(b: bytes):
        cls = b[0] & 0x0F
        bits = b[1] | (b[2] << 8) | (b[3] << 16)
        size = struct.unpack("<I", b[4:8])[0]
        return {"class": cls, "size": size, "bits": bits}

    @staticmethod
    def _parse_filters(b: bytes):
        ver, nf = b[0], b[1]
        out = []
        if ver == 1:
            p = 8
            for _ in range(nf):
                fid, nlen, flags, nval = struct.unpack("<HHHH", b[p:p + 8])
                p += 8
                p += nlen
                vals = struct.unpack("<" + "I" * nval, b[p:p + 4 * nval])
                p += 4 * nval
                if nval % 2:
                    p += 4
                out.append((fid, flags, vals))
        elif ver == 2:
            p = 2
            for _ in range(nf):
                fid = struct.unpack("<H", b[p:p + 2])[0]
                p += 2
                nlen = 0
                if fid >= 256:
                    nlen = struct.unpack("<H", b[p:p + 2])[0]
                    p += 2
                flags, nval = struct.unpack("<HH", b[p:p + 4])
                p += 4
                p += nlen
                vals = struct.unpack("<" + "I" * nval, b[p:p + 4 * nval])
                p += 4 * nval
                out.append((fid, flags, vals))
        else:
            raise H5Error(f"unsupported filter pipeline version {ver}")
        return out

    @staticmethod
    def _parse_layout(b: bytes):
        ver = b[0]
        if ver != 3:
            raise H5Error(f"unsupported data layout version {ver}")
        cls = b[1]
        if cls == 2:
            nd = b[2]
            btree = struct.unpack("<Q", b[3:11])[0]
            dims = struct.unpack("<" + "I" * nd, b[11:11 + 4 * nd])
            return {"class": "chunked", "btree": btree, "chunk": dims[:-1], "elem_size": dims[-1]}
        if cls == 1:
            addr, size = struct.unpack("<QQ", b[2:18])
            return {"class": "contiguous", "addr": addr, "size": size}
        if cls == 0:
            size = struct.unpack("<H", b[2:4])[0]
            if 4 + size > len(b):
                raise H5Error("compact layout data overruns message")
            return {"class": "compact", "size": size, "data": bytes(b[4:4 + size])}
        raise H5Error(f"unknown layout class {cls}")

    def _parse_attribute(self, b: bytes):
        ver = b[0]
        if ver == 1:
            nsz, dtsz, dssz = struct.unpack("<HHH", b[2:8])
            pad = lambda n: (n + 7) & ~7  # noqa: E731
            p = 8
            name = b[p:p + nsz].split(b"\0")[0].decode("utf-8")
            p += pad(nsz)
            dt = self._parse_datatype(b[p:p + dtsz])
            p += pad(dtsz)
            ds = self._parse_dataspace(b[p:p + dssz]) if dssz else ()
            p += pad(dssz)
        elif ver == 3:
            nsz, dtsz, dssz = struct.unpack("<HHH", b[2:8])
            p = 9
            name = b[p:p + nsz].split(b"\0")[0].decode("utf-8")
            p += nsz
            dt = self._parse_datatype(b[p:p + dtsz])
            p += dtsz
            ds = self._parse_dataspace(b[p:p + dssz]) if dssz else ()
            p += dssz
        else:
            return None, None
        data = b[p:]
        if dt["class"] == 3:
            n = dt["size"]
            for d in ds:
                n *= d
            return name, data[:n].split(b"\0")[0].decode("latin-1")
        return name, None

    def dataset(self, path: str) -> Dataset:
        oh = self.resolve(path)
        ds = Dataset(path)
        for t, _f, b in self.messages(oh):
            if t == 0x01:
                ds.shape = self._parse_dataspace(b)
            elif t == 0x03:
                ds.dtype = self._parse_datatype(b)
            elif t == 0x08:
                ds.layout = self._parse_layout(b)
            elif t == 0x0B:
                ds.filters = self._parse_filters(b)
            elif t == 0x0C:
                k, v = self._parse_attribute(b)
                if k is not None:
                    ds.attrs[k] = v
        if ds.shape is None or ds.dtype is None or ds.layout is None:
            raise H5Error(f"{path}: missing dataspace/datatype/layout message")
        return ds

    # -- chunked data ----------------------------------------------------
    def chunk_index(self, ds: Dataset):
        """Return sorted list of (offsets tuple, file address, stored size, filter mask)."""
        if ds.layout["class"] != "chunked":
            raise H5Error(f"{ds.name}: layout is {ds.layout['class']}, expected chunked")
        nd = len(ds.layout["chunk"]) + 1
        keysz = 8 + 8 * nd
        out = []

        def walk(a, depth=0):
            if depth > 32:
                raise H5Error("chunk B-tree too deep")
            n = self.rd(a, 24)
            if n[:4] != b"TREE" or n[4] != 1:
                raise H5Error(f"bad chunk B-tree node at {a}: {n[:5]!r}")
            level = n[5]
            ent = struct.unpack("<H", n[6:8])[0]
            body = self.rd(a + 24, ent * (keysz + 8) + keysz)
            p = 0
            for _ in range(ent):
                csize, mask = struct.unpack("<II", body[p:p + 8])
                offs = struct.unpack("<" + "Q" * nd, body[p + 8:p + keysz])
                p += keysz
                child = struct.unpack("<Q", body[p:p + 8])[0]
                p += 8
                if level > 0:
                    walk(child, depth + 1)
                else:
                    if offs[-1] != 0:
                        raise H5Error(f"chunk key element offset {offs[-1]} != 0")
                    out.append((offs[:-1], child, csize, mask))

        walk(ds.layout["btree"])
        out.sort()
        return out

    def read_chunk(self, ds: Dataset, addr: int, csize: int, mask: int) -> bytes:
        filters = ds.filters or []
        if [f[0] for f in filters] != [1]:
            raise H5Error(f"{ds.name}: filter pipeline {filters!r} is not deflate-only")
        if mask != 0:
            raise H5Error(f"{ds.name}: chunk at {addr} has filter mask {mask:#x} (deflate skipped)")
        out = zlib.decompress(self.rd(addr, csize))
        n = ds.layout["elem_size"]
        for c in ds.layout["chunk"]:
            n *= c
        if len(out) != n:
            raise H5Error(f"{ds.name}: chunk at {addr} inflated to {len(out)} bytes, expected {n}")
        return out


def check_u16_le(ds: Dataset):
    """Datatype must be HDF5 fixed-point (class 0), 2 bytes, little-endian, unsigned."""
    dt = ds.dtype
    if dt.get("class") != 0 or dt.get("size") != 2 or (dt.get("bits", 0) & 0x09) != 0:
        raise H5Error(f"{ds.name}: datatype {dt} is not unsigned 16-bit little-endian")
    if ds.attrs.get("MATLAB_class") != "uint16":
        raise H5Error(f"{ds.name}: MATLAB_class {ds.attrs.get('MATLAB_class')!r} != 'uint16'")


def uint16_frames(m: MatFile, ds: Dataset) -> tuple[bytearray, int, int, int]:
    """Assemble a MATLAB (R, C, N) uint16 array stored as HDF5 (N, C, R).

    Returns (buffer, N, C, R): N frames of C*R values each, row index fastest
    (MATLAB column-major order, identical to the HDF5 row-major (N, C, R)
    layout), little-endian. Every value must be covered by exactly one chunk.
    """
    check_u16_le(ds)
    if len(ds.shape) != 3:
        raise H5Error(f"{ds.name}: rank {len(ds.shape)} != 3")
    n, c, r = ds.shape
    ca, cb, cc = ds.layout["chunk"]
    if ds.layout["elem_size"] != 2:
        raise H5Error(f"{ds.name}: chunk element size {ds.layout['elem_size']}")
    out = bytearray(2 * n * c * r)
    filled = 0
    seen = set()
    for offs, addr, csize, mask in m.chunk_index(ds):
        k0, c0, r0 = offs
        if k0 % ca or c0 % cb or r0 % cc or k0 >= n or c0 >= c or r0 >= r or offs in seen:
            raise H5Error(f"{ds.name}: misaligned or duplicate chunk offset {offs}")
        seen.add(offs)
        data = m.read_chunk(ds, addr, csize, mask)
        nr = min(cc, r - r0)
        for i in range(min(ca, n - k0)):
            k = k0 + i
            if cc == r and r0 == 0:
                # whole columns: one contiguous copy per frame slice
                ncol = min(cb, c - c0)
                src = 2 * (i * cb * cc)
                dst = 2 * ((k * c + c0) * r)
                out[dst:dst + 2 * ncol * r] = data[src:src + 2 * ncol * r]
                filled += ncol * r
                continue
            for j in range(min(cb, c - c0)):
                src = 2 * ((i * cb + j) * cc)
                dst = 2 * ((k * c + c0 + j) * r + r0)
                out[dst:dst + 2 * nr] = data[src:src + 2 * nr]
                filled += nr
    if filled != n * c * r:
        raise H5Error(f"{ds.name}: chunks cover {filled} of {n * c * r} values")
    return out, n, c, r
