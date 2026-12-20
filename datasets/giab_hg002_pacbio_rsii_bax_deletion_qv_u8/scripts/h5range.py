#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader over a sparse local byte-range cache.

Only the subset of HDF5 used by PacBio RS II bax.h5 files is supported:
superblock v0/v1, version-1 object headers (with continuation messages),
symbol-table groups (v1 group B-tree type 0, SNOD, local heap), fixed-point
datatypes, contiguous / compact / chunked (v1 B-tree type 1) layouts and the
deflate + shuffle filters. Anything else is a hard error.

The cache directory holds files named ``<offset>_<length>.bin`` that each
contain exactly that byte range of the remote file. When the reader needs
bytes that are not cached it raises ``Need`` listing the missing ranges, so
the caller (download.sh) can fetch them with curl and retry. build.sh and
verify.sh run against a complete cache and never see ``Need``.
"""
from __future__ import annotations

import bisect
import os
import re
import struct
import zlib
from pathlib import Path

UNDEF = 0xFFFFFFFFFFFFFFFF
META_BLOCK = 1 << 16  # metadata fetch granularity (aligned 64 KiB blocks)
RANGE_RE = re.compile(r"^(\d+)_(\d+)\.bin$")


class Need(Exception):
    """Raised when bytes are missing from the cache."""

    def __init__(self, ranges):
        super().__init__(f"{len(ranges)} missing ranges")
        self.ranges = sorted(set(ranges))


class H5Error(Exception):
    pass


class RangeStore:
    def __init__(self, root: Path, file_size: int):
        self.root = Path(root)
        self.file_size = file_size
        self.starts: list[int] = []
        self.entries: list[tuple[int, int, Path]] = []
        self.max_len = 0
        self._cache: dict[Path, bytes] = {}
        self.reload()

    def reload(self):
        items = []
        if self.root.is_dir():
            for name in os.listdir(self.root):
                m = RANGE_RE.match(name)
                if not m:
                    continue
                off, ln = int(m.group(1)), int(m.group(2))
                path = self.root / name
                if path.stat().st_size != ln:
                    raise H5Error(f"cached range {name} has size {path.stat().st_size}")
                items.append((off, ln, path))
        items.sort()
        self.entries = items
        self.starts = [e[0] for e in items]
        self.max_len = max((e[1] for e in items), default=0)
        self._cache.clear()

    def find(self, off: int, n: int):
        i = bisect.bisect_right(self.starts, off) - 1
        while i >= 0:
            s, ln, path = self.entries[i]
            if off + n <= s + ln:
                return s, path
            if s + self.max_len < off:
                break
            i -= 1
        return None

    def has(self, off: int, n: int) -> bool:
        return self.find(off, n) is not None

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or n < 0 or off + n > self.file_size:
            raise H5Error(f"read beyond EOF off={off} n={n} size={self.file_size}")
        hit = self.find(off, n)
        if hit is None:
            raise Need(self.meta_ranges(off, n))
        start, path = hit
        with open(path, "rb") as fh:
            fh.seek(off - start)
            return fh.read(n)

    def meta_ranges(self, off: int, n: int):
        lo = off - off % META_BLOCK
        hi = off + n
        hi = min(self.file_size, hi + (-hi) % META_BLOCK)
        return [(lo, hi - lo)]


def u(fmt, buf, pos=0):
    return struct.unpack_from("<" + fmt, buf, pos)


class Dataset:
    def __init__(self, name):
        self.name = name
        self.dims = None
        self.dtype_class = None
        self.elem_size = None
        self.signed = None
        self.big_endian = None
        self.layout_class = None
        self.address = None
        self.size = None
        self.compact = None
        self.chunk_dims = None
        self.btree = None
        self.filters = []

    def describe(self):
        return {
            "name": self.name,
            "dims": self.dims,
            "elem_size": self.elem_size,
            "signed": self.signed,
            "big_endian": self.big_endian,
            "layout_class": self.layout_class,
            "chunk_dims": self.chunk_dims,
            "btree": self.btree,
            "address": self.address,
            "filters": [f[0] for f in self.filters],
        }


class H5File:
    def __init__(self, store: RangeStore):
        self.s = store
        sb = store.read(0, 128)
        if sb[:8] != b"\x89HDF\r\n\x1a\n":
            raise H5Error("missing HDF5 signature at offset 0")
        ver = sb[8]
        if ver not in (0, 1):
            raise H5Error(f"unsupported superblock version {ver}")
        if sb[13] != 8 or sb[14] != 8:
            raise H5Error("only 8-byte offsets/lengths supported")
        pos = 24 if ver == 0 else 28
        base, _fs, eof, _drv = u("QQQQ", sb, pos)
        if base != 0:
            raise H5Error("non-zero base address")
        self.eof = eof
        pos += 32
        # root group symbol table entry
        _lno, root_oh, cache_type, _res = u("QQII", sb, pos)
        self.root_oh = root_oh
        self._root_scratch = sb[pos + 24: pos + 40] if cache_type == 1 else None

    # -- object headers --------------------------------------------------
    def messages(self, addr):
        hdr = self.s.read(addr, 16)
        if hdr[:4] == b"OHDR":
            raise H5Error("version 2 object headers unsupported")
        ver, _r, nmsg, _rc, hsize = u("BBHII", hdr)
        if ver != 1:
            raise H5Error(f"object header version {ver} at {addr}")
        blocks = [(addr + 16, hsize)]
        out = []
        while blocks and len(out) < nmsg:
            boff, blen = blocks.pop(0)
            data = self.s.read(boff, blen)
            pos = 0
            while pos + 8 <= blen and len(out) < nmsg:
                mtype, msize, mflags = u("HHB", data, pos)
                body = data[pos + 8: pos + 8 + msize]
                pos += 8 + msize
                if mtype == 0x10:
                    coff, clen = u("QQ", body)
                    blocks.append((coff, clen))
                out.append((mtype, mflags, body))
        return out

    # -- groups ----------------------------------------------------------
    def group_members(self, oh_addr):
        stab = None
        for mtype, _f, body in self.messages(oh_addr):
            if mtype == 0x11:
                stab = u("QQ", body)
        if stab is None:
            raise H5Error(f"object at {oh_addr} is not a symbol-table group")
        btree, heap = stab
        h = self.s.read(heap, 32)
        if h[:4] != b"HEAP":
            raise H5Error("bad local heap signature")
        seg_size, _free, seg_addr = u("QQQ", h, 8)
        heapdata = self.s.read(seg_addr, seg_size)
        members = {}
        for snod in self._group_btree_leaves(btree):
            sn = self.s.read(snod, 8)
            if sn[:4] != b"SNOD":
                raise H5Error("bad SNOD signature")
            nsym = u("H", sn, 6)[0]
            ents = self.s.read(snod + 8, 40 * nsym)
            for i in range(nsym):
                lno, ohaddr = u("QQ", ents, 40 * i)
                end = heapdata.index(b"\0", lno)
                members[heapdata[lno:end].decode()] = ohaddr
        return members

    def _group_btree_leaves(self, addr):
        node = self.s.read(addr, 24)
        if node[:4] != b"TREE" or node[4] != 0:
            raise H5Error("bad group B-tree node")
        level, used = node[5], u("H", node, 6)[0]
        body = self.s.read(addr + 24, 8 + used * 16)
        children = [u("Q", body, 8 + 16 * i)[0] for i in range(used)]
        if level == 0:
            return children
        out = []
        for c in children:
            out.extend(self._group_btree_leaves(c))
        return out

    def resolve(self, path):
        addr = self.root_oh
        for part in [p for p in path.split("/") if p]:
            members = self.group_members(addr)
            if part not in members:
                raise H5Error(f"missing HDF5 member {part!r} in {path}")
            addr = members[part]
        return addr

    # -- datasets --------------------------------------------------------
    def dataset(self, path):
        ds = Dataset(path)
        for mtype, _f, b in self.messages(self.resolve(path)):
            if mtype == 0x01:
                ver, rank, flags = b[0], b[1], b[2]
                pos = 8 if ver == 1 else 4
                ds.dims = list(u("Q" * rank, b, pos))
            elif mtype == 0x03:
                cls = b[0] & 0x0F
                ds.dtype_class = cls
                ds.elem_size = u("I", b, 4)[0]
                if cls == 0:
                    ds.big_endian = bool(b[1] & 1)
                    ds.signed = bool(b[1] & 8)
            elif mtype == 0x08:
                ver = b[0]
                if ver == 3:
                    ds.layout_class = b[1]
                    if b[1] == 0:
                        n = u("H", b, 2)[0]
                        ds.compact = b[4:4 + n]
                    elif b[1] == 1:
                        ds.address, ds.size = u("QQ", b, 2)
                    elif b[1] == 2:
                        nd = b[2]
                        ds.btree = u("Q", b, 3)[0]
                        ds.chunk_dims = list(u("I" * nd, b, 11))
                    else:
                        raise H5Error("unknown layout class")
                elif ver in (1, 2):
                    nd, cls = b[1], b[2]
                    ds.layout_class = cls
                    pos = 8
                    if cls in (1, 2):
                        addr = u("Q", b, pos)[0]
                        pos += 8
                    dims = list(u("I" * nd, b, pos))
                    pos += 4 * nd
                    if cls == 1:
                        ds.address = addr
                    elif cls == 2:
                        ds.btree = addr
                        ds.chunk_dims = dims
                    else:
                        n = u("I", b, pos)[0]
                        ds.compact = b[pos + 4: pos + 4 + n]
                else:
                    raise H5Error(f"layout message version {ver}")
            elif mtype == 0x0B:
                ver, nf = b[0], b[1]
                pos = 8 if ver == 1 else 2
                for _ in range(nf):
                    fid = u("H", b, pos)[0]
                    if ver == 1 or fid >= 256:
                        nlen, flags, ncv = u("HHH", b, pos + 2)
                        pos += 8
                    else:
                        nlen = 0
                        flags, ncv = u("HH", b, pos + 2)
                        pos += 6
                    if nlen:
                        pos += nlen + ((-nlen) % 8 if ver == 1 else 0)
                    cvals = list(u("I" * ncv, b, pos))
                    pos += 4 * ncv
                    if ver == 1 and ncv % 2:
                        pos += 4
                    ds.filters.append((fid, flags, cvals))
        if ds.dims is None or ds.elem_size is None or ds.layout_class is None:
            raise H5Error(f"incomplete dataset header for {path}")
        if ds.dtype_class != 0:
            raise H5Error(f"{path}: only fixed-point datatypes supported")
        for fid, _fl, _cv in ds.filters:
            if fid not in (1, 2):
                raise H5Error(f"{path}: unsupported filter id {fid}")
        return ds

    # -- chunk index -----------------------------------------------------
    def chunk_list(self, ds: Dataset, lo: int = 0, hi: int | None = None):
        """Return [(element_offset, file_addr, stored_size, filter_mask)] for
        every chunk of a rank-1 chunked dataset intersecting elements [lo, hi).
        Nodes are read level by level so missing nodes are requested in one
        batch."""
        if len(ds.dims) != 1:
            raise H5Error("chunk_list supports rank-1 datasets only")
        if hi is None:
            hi = ds.dims[0]
        nd = 2
        ksize = 8 + 8 * nd
        frontier = [ds.btree]
        leaves = []
        while frontier:
            missing = []
            nodes = []
            for addr in frontier:
                try:
                    head = self.s.read(addr, 24)
                    if head[:4] != b"TREE" or head[4] != 1:
                        raise H5Error(f"bad chunk B-tree node at {addr}")
                    used = u("H", head, 6)[0]
                    body = self.s.read(addr + 24, (used + 1) * ksize + used * 8)
                    nodes.append((head[5], used, body))
                except Need as need:
                    missing.extend(need.ranges)
            if missing:
                raise Need(missing)
            nxt = []
            for level, used, body in nodes:
                keys = []
                kids = []
                for i in range(used + 1):
                    p = i * (ksize + 8)
                    csize, fmask, off0, _offe = u("IIQQ", body, p)
                    keys.append((csize, fmask, off0))
                    if i < used:
                        kids.append(u("Q", body, p + ksize)[0])
                for i in range(used):
                    start = keys[i][2]
                    end = keys[i + 1][2] if level > 0 else start + ds.chunk_dims[0]
                    if level > 0:
                        # child i covers [key_i, key_{i+1}); be inclusive at end
                        if end >= lo and start < hi:
                            nxt.append(kids[i])
                    elif end > lo and start < hi:
                        leaves.append((start, kids[i], keys[i][0], keys[i][1]))
            frontier = nxt
        leaves.sort()
        return leaves

    def chunk_ranges_missing(self, chunks):
        return [(addr, size) for _o, addr, size, _m in chunks if not self.s.has(addr, size)]

    def decode_chunk(self, ds: Dataset, addr, size, fmask):
        raw = self.s.read(addr, size)
        for idx in range(len(ds.filters) - 1, -1, -1):
            fid, _fl, cvals = ds.filters[idx]
            if fmask & (1 << idx):
                continue
            if fid == 1:
                raw = zlib.decompress(raw)
            elif fid == 2:
                es = cvals[0] if cvals else ds.elem_size
                n = len(raw) // es
                out = bytearray(len(raw))
                for b in range(es):
                    out[b::es] = raw[b * n:(b + 1) * n]
                raw = bytes(out)
        want = ds.chunk_dims[0] * ds.elem_size
        if len(raw) != want:
            raise H5Error(f"chunk at {addr} decoded to {len(raw)} bytes, want {want}")
        return raw

    def read_all(self, ds: Dataset) -> bytes:
        """Read a whole small rank-1 dataset; raises Need with every missing
        range (chunks batched)."""
        n = ds.dims[0] * ds.elem_size
        if ds.layout_class == 0:
            return bytes(ds.compact[:n])
        if ds.layout_class == 1:
            if ds.address == UNDEF:
                raise H5Error(f"{ds.name}: unallocated contiguous storage")
            if not self.s.has(ds.address, n):
                raise Need([(ds.address, n)])
            return self.s.read(ds.address, n)
        chunks = self.chunk_list(ds)
        missing = self.chunk_ranges_missing(chunks)
        if missing:
            raise Need(missing)
        buf = bytearray()
        expect = 0
        for off, addr, size, fmask in chunks:
            if off != expect:
                raise H5Error(f"{ds.name}: chunk gap at element {expect}")
            buf += self.decode_chunk(ds, addr, size, fmask)
            expect += ds.chunk_dims[0]
        return bytes(buf[:n])


    # -- attributes ------------------------------------------------------
    def _global_heap_object(self, addr, index):
        head = self.s.read(addr, 16)
        if head[:4] != b"GCOL":
            raise H5Error(f"bad global heap signature at {addr}")
        size = u("Q", head, 8)[0]
        data = self.s.read(addr, size)
        pos = 16
        while pos + 16 <= size:
            idx, _rc, _res, osz = u("HHIQ", data, pos)
            if idx == 0:
                break
            if idx == index:
                return data[pos + 16: pos + 16 + osz]
            pos += 16 + osz + (-osz) % 8
        raise H5Error(f"global heap object {index} missing at {addr}")

    def attributes(self, path):
        """Return {name: value} for the version-1 attribute messages of an
        object: variable-length strings (global heap), fixed strings and
        scalar fixed-point integers. Other attribute types map to None."""
        out = {}
        for mtype, _f, b in self.messages(self.resolve(path)):
            if mtype != 0x0C:
                continue
            if b[0] != 1:
                raise H5Error(f"{path}: attribute message version {b[0]}")
            nsz, dtsz, dssz = u("HHH", b, 2)
            pad = lambda n: n + (-n) % 8  # noqa: E731
            pos = 8
            name = b[pos:pos + nsz].split(b"\0", 1)[0].decode()
            pos += pad(nsz)
            dt = b[pos:pos + dtsz]
            pos += pad(dtsz) + pad(dssz)
            cls, size = dt[0] & 0x0F, u("I", dt, 4)[0]
            if cls == 9:
                n, gaddr, gidx = u("IQI", b, pos)
                out[name] = self._global_heap_object(gaddr, gidx)[:n].decode("utf-8", "replace")
            elif cls == 3:
                out[name] = b[pos:pos + size].split(b"\0", 1)[0].decode("utf-8", "replace")
            elif cls == 0 and size in (1, 2, 4, 8):
                code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
                out[name] = struct.unpack_from(("<" if not dt[1] & 1 else ">") + (code if dt[1] & 8 else code.upper()), b, pos)[0]
            else:
                out[name] = None
        return out


def as_ints(ds: Dataset, raw: bytes):
    code = {1: "b", 2: "h", 4: "i", 8: "q"}[ds.elem_size]
    if not ds.signed:
        code = code.upper()
    return list(struct.unpack(("<" if not ds.big_endian else ">") + code * (len(raw) // ds.elem_size), raw))
