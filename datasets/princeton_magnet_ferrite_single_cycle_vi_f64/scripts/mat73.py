#!/usr/bin/env python3
"""Minimal pure-standard-library reader for MATLAB v7.3 MAT files (HDF5).

Scope is deliberately narrow, matching what the Princeton MagNet Cycle.mat
files use, and every unsupported feature is a hard error rather than a guess:

* a MATLAB userblock (512 bytes here) followed by an HDF5 superblock
  version 0 with 8-byte offsets and lengths; every HDF5 address is relative
  to the superblock base address, which is checked to equal the userblock
  size;
* version-1 object headers, including continuation blocks (message 0x10);
* old-style groups: Symbol Table message (0x11) -> version-1 B-tree of node
  type 0 -> SNOD symbol nodes, link names in a local heap (HEAP);
* Dataspace (0x01, v1/v2), Datatype (0x03, IEEE float class only),
  Filter Pipeline (0x0B, v1/v2), Data Layout (0x08, v3 chunked) and
  Attribute (0x0C, v1/v3, fixed-length string values only) messages;
* chunk indexes in version-1 B-trees of node type 1.

The only filter accepted is deflate (filter id 1).  A pipeline containing
shuffle, fletcher32, szip, nbit, scaleoffset or anything else is rejected, and
so is any chunk whose filter mask skips the deflate filter.

``raw`` is any object supporting ``raw[a:b]`` slicing on absolute file
offsets (``bytes`` or ``mmap``), or an object with a ``read(addr, n)``
method.
"""
from __future__ import annotations

import struct
import zlib

HDF5_SIG = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF


class H5Error(Exception):
    pass


class _Reader:
    def __init__(self, raw):
        self.raw = raw
        self.has_read = hasattr(raw, "read") and not hasattr(raw, "__getitem__")

    def read(self, addr: int, n: int) -> bytes:
        if self.has_read:
            out = self.raw.read(addr, n)
        else:
            out = bytes(self.raw[addr:addr + n])
        if len(out) != n:
            raise H5Error(f"short read at {addr} (+{n}): got {len(out)}")
        return out


class Dataset:
    def __init__(self, name):
        self.name = name
        self.shape = None
        self.dtype = None          # dict with class, size, byte_order, props
        self.layout = None         # dict with class, btree, chunk dims
        self.filters = None        # list of (id, flags, client values)
        self.attrs = {}

    def __repr__(self):
        return (f"Dataset({self.name!r}, shape={self.shape}, dtype={self.dtype}, "
                f"layout={self.layout}, filters={self.filters}, attrs={self.attrs})")


class MatFile:
    def __init__(self, raw, userblock_candidates=(512, 0, 1024, 2048, 4096)):
        self.r = _Reader(raw)
        self.base = None
        for ub in userblock_candidates:
            try:
                sig = self.r.read(ub, 8)
            except H5Error:
                continue
            if sig == HDF5_SIG:
                self.userblock = ub
                break
        else:
            raise H5Error("no HDF5 superblock signature found")
        sb = self.r.read(self.userblock, 96)
        self.header_text = self.r.read(0, min(self.userblock, 116)) if self.userblock else b""
        ver = sb[8]
        if ver != 0:
            raise H5Error(f"unsupported superblock version {ver}")
        if sb[13] != 8 or sb[14] != 8:
            raise H5Error(f"unsupported offset/length sizes {sb[13]}/{sb[14]}")
        base, _free, eof, _drv = struct.unpack("<QQQQ", sb[24:56])
        if base != self.userblock:
            raise H5Error(f"superblock base address {base} != superblock position {self.userblock}")
        self.base = base
        self.eof_field = eof
        _lnk, root_oh, _ct, _res = struct.unpack("<QQII", sb[56:80])
        self.root_oh = root_oh

    # -- low level -------------------------------------------------------
    def rd(self, addr: int, n: int) -> bytes:
        if addr == UNDEF:
            raise H5Error("read of undefined address")
        return self.r.read(self.base + addr, n)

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
        ver, rank, flags = b[0], b[1], b[2]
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
        dt = {"class": cls, "size": size, "bits": bits}
        if cls == 1:  # floating point
            bit_off, prec, eloc, esz, mloc, msz, ebias = struct.unpack("<HHBBBBI", b[8:20])
            byte_order = "big" if (bits & 0x01) else "little"
            if bits & 0x40:
                byte_order = "vax"
            dt.update(byte_order=byte_order, bit_offset=bit_off, precision=prec,
                      exp_loc=eloc, exp_size=esz, mant_loc=mloc, mant_size=msz,
                      exp_bias=ebias, mant_norm=(bits >> 4) & 0x3, sign_loc=(bits >> 8) & 0xFF)
        elif cls == 3:  # string
            dt.update(padding=bits & 0x0F, charset=(bits >> 4) & 0x0F)
        return dt

    @staticmethod
    def _parse_filters(b: bytes):
        ver, nf = b[0], b[1]
        out = []
        if ver == 1:
            p = 8
            for _ in range(nf):
                fid, nlen, flags, nval = struct.unpack("<HHHH", b[p:p + 8])
                p += 8
                p += nlen  # name, already padded to a multiple of 8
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
            return {"class": "compact"}
        raise H5Error(f"unknown layout class {cls}")

    def _parse_attribute(self, b: bytes):
        ver = b[0]
        if ver == 1:
            nsz, dtsz, dssz = struct.unpack("<HHH", b[2:8])
            pad = lambda n: (n + 7) & ~7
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
        raw = self.rd(addr, csize)
        out = zlib.decompress(raw)
        n = ds.layout["elem_size"]
        for c in ds.layout["chunk"]:
            n *= c
        if len(out) != n:
            raise H5Error(f"{ds.name}: chunk at {addr} inflated to {len(out)} bytes, expected {n}")
        return out


def check_f64_le(ds: Dataset):
    dt = ds.dtype
    want = dict(cls=1, size=8, byte_order="little", bit_offset=0, precision=64,
                exp_loc=52, exp_size=11, mant_loc=0, mant_size=52, exp_bias=1023, sign_loc=63)
    got = dict(cls=dt.get("class"), size=dt.get("size"), byte_order=dt.get("byte_order"),
               bit_offset=dt.get("bit_offset"), precision=dt.get("precision"),
               exp_loc=dt.get("exp_loc"), exp_size=dt.get("exp_size"), mant_loc=dt.get("mant_loc"),
               mant_size=dt.get("mant_size"), exp_bias=dt.get("exp_bias"), sign_loc=dt.get("sign_loc"))
    if got != want:
        raise H5Error(f"{ds.name}: datatype {got} is not IEEE binary64 little-endian")
