#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader over a sparse local byte-range cache.

Supported subset (everything else is a hard error): superblock v0/v1 with
8-byte offsets/lengths, version-1 object headers with continuation messages,
symbol-table groups (group B-tree type 0, SNOD, local heap), dataspace v1/v2,
fixed-point / floating-point / string datatypes, attribute messages v1-v3 with
scalar or small simple dataspaces, and chunked layout v3 (or v1/v2) indexed by
a version-1 chunk B-tree (type 1) of any rank, walked in full
(``chunk_index``) or pruned to wanted chunk origins (``chunk_index_pruned``,
added for the 664 GB WIND Toolkit file whose full index is never read). Filter pipelines are parsed and
reported but never applied: callers must require an empty pipeline.

The cache directory holds files named ``<offset>_<length>.bin`` that each hold
exactly that byte range of the remote file. When the reader needs bytes that
are not cached it raises ``Need`` listing the missing ranges (aligned 64 KiB
metadata blocks), so download.sh can fetch them with curl and retry. Chunk
offsets are only ever taken from B-tree leaf entries, never computed.
"""
from __future__ import annotations

import bisect
import os
import re
import struct
from pathlib import Path

UNDEF = 0xFFFFFFFFFFFFFFFF
META_BLOCK = 1 << 16
RANGE_RE = re.compile(r"^(\d+)_(\d+)\.bin$")


class Need(Exception):
    def __init__(self, ranges):
        super().__init__(f"{len(ranges)} missing ranges")
        self.ranges = sorted(set(ranges))


class H5Error(Exception):
    pass


def u(fmt, buf, pos=0):
    return struct.unpack_from("<" + fmt, buf, pos)


class RangeStore:
    def __init__(self, root, file_size: int):
        self.root = Path(root)
        self.file_size = file_size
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
            lo = off - off % META_BLOCK
            hi = off + n
            hi = min(self.file_size, hi + (-hi) % META_BLOCK)
            raise Need([(lo, hi - lo)])
        start, path = hit
        with open(path, "rb") as fh:
            fh.seek(off - start)
            data = fh.read(n)
        if len(data) != n:
            raise H5Error(f"short read from {path}")
        return data


def parse_datatype(b, pos=0):
    """Return (dict, size_in_bytes_of_message_consumed_is_not_tracked)."""
    cls = b[pos] & 0x0F
    ver = b[pos] >> 4
    f0, f1, f2 = b[pos + 1], b[pos + 2], b[pos + 3]
    size = u("I", b, pos + 4)[0]
    dt = {"class": cls, "version": ver, "size": size}
    if cls == 0:
        dt["big_endian"] = bool(f0 & 1)
        dt["signed"] = bool(f0 & 8)
        dt["bit_offset"], dt["precision"] = u("HH", b, pos + 8)
    elif cls == 1:
        dt["big_endian"] = bool(f0 & 1)
    elif cls == 3:
        dt["padding"] = f0 & 0x0F
        dt["charset"] = f0 >> 4
    elif cls == 9:
        dt["vlen_type"] = f0 & 0x0F  # 1 = string
    return dt


def parse_dataspace(b, pos=0):
    ver, rank, flags = b[pos], b[pos + 1], b[pos + 2]
    if ver == 1:
        p = pos + 8
    elif ver == 2:
        p = pos + 4
    else:
        raise H5Error(f"dataspace version {ver}")
    dims = list(u("Q" * rank, b, p))
    return dims


def decode_value(dt, dims, raw):
    n = 1
    for d in dims:
        n *= d
    cls, size = dt["class"], dt["size"]
    if cls == 3:
        vals = []
        for i in range(n):
            s = raw[i * size:(i + 1) * size].split(b"\0", 1)[0]
            vals.append(s.decode("utf-8", "replace"))
    elif cls == 0:
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
        if not dt["signed"]:
            code = code.upper()
        vals = list(struct.unpack((">" if dt["big_endian"] else "<") + code * n, raw[:size * n]))
    elif cls == 1:
        code = {4: "f", 8: "d"}[size]
        vals = list(struct.unpack((">" if dt["big_endian"] else "<") + code * n, raw[:size * n]))
    elif cls == 9 and dt.get("vlen_type") == 1:
        # (length u32, global heap collection address u64, object index u32)
        vals = [("vlen", *u("IQI", raw, 16 * i)) for i in range(n)]
    else:
        return None
    return vals[0] if not dims else vals


def parse_attribute(b):
    ver = b[0]
    if ver == 1:
        nlen, tlen, slen = u("HHH", b, 2)
        p = 8
        pad = lambda x: x + (-x) % 8  # noqa: E731
        name = b[p:p + nlen].split(b"\0", 1)[0].decode()
        p += pad(nlen)
        dt = parse_datatype(b, p)
        p += pad(tlen)
        dims = parse_dataspace(b, p)
        p += pad(slen)
    elif ver in (2, 3):
        nlen, tlen, slen = u("HHH", b, 2)
        p = 8 if ver == 2 else 9
        name = b[p:p + nlen].split(b"\0", 1)[0].decode()
        p += nlen
        dt = parse_datatype(b, p)
        p += tlen
        dims = parse_dataspace(b, p)
        p += slen
    else:
        raise H5Error(f"attribute message version {ver}")
    return name, dt, dims, decode_value(dt, dims, b[p:])


class Dataset:
    def __init__(self, name):
        self.name = name
        self.dims = None
        self.dtype = None
        self.layout_class = None
        self.chunk_dims = None
        self.btree = None
        self.filters = []
        self.attrs = {}
        self.address = None
        self.size = None
        self.fill_defined = None

    def describe(self):
        return {
            "name": self.name,
            "dims": self.dims,
            "dtype": self.dtype,
            "layout_class": self.layout_class,
            "chunk_dims": self.chunk_dims,
            "btree": self.btree,
            "filters": [f[0] for f in self.filters],
            "attrs": self.attrs,
            "address": self.address,
            "size": self.size,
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
        self.group_leaf_k, self.group_internal_k = u("HH", sb, 16)
        pos = 24 if ver == 0 else 28
        base, _fs, eof, _drv = u("QQQQ", sb, pos)
        if base != 0:
            raise H5Error("non-zero base address")
        self.eof = eof
        pos += 32
        _lno, root_oh, _ct, _res = u("QQII", sb, pos)
        self.root_oh = root_oh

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

    def dataset(self, path):
        ds = Dataset(path)
        for mtype, _f, b in self.messages(self.resolve(path)):
            if mtype == 0x01:
                ds.dims = parse_dataspace(b)
            elif mtype == 0x03:
                ds.dtype = parse_datatype(b)
            elif mtype == 0x05:
                ds.fill_defined = b[3] if b[0] in (1, 2) and len(b) > 3 else None
            elif mtype == 0x08:
                ver = b[0]
                if ver == 3:
                    ds.layout_class = b[1]
                    if b[1] == 1:
                        ds.address, ds.size = u("QQ", b, 2)
                    elif b[1] == 2:
                        nd = b[2]
                        ds.btree = u("Q", b, 3)[0]
                        ds.chunk_dims = list(u("I" * nd, b, 11))
                elif ver in (1, 2):
                    nd, cls = b[1], b[2]
                    ds.layout_class = cls
                    if cls == 2:
                        ds.btree = u("Q", b, 8)[0]
                        ds.chunk_dims = list(u("I" * nd, b, 16))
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
            elif mtype == 0x0C:
                name, _dt, _dims, val = parse_attribute(b)
                ds.attrs[name] = self._resolve_vlen(val)
        if ds.dims is None or ds.dtype is None or ds.layout_class is None:
            raise H5Error(f"incomplete dataset header for {path}")
        return ds

    def global_heap_object(self, addr, index):
        head = self.s.read(addr, 16)
        if head[:4] != b"GCOL":
            raise H5Error(f"bad global heap signature at {addr}")
        csize = u("Q", head, 8)[0]
        data = self.s.read(addr, csize)
        pos = 16
        while pos + 16 <= csize:
            idx, _rc, _res, osize = u("HHIQ", data, pos)
            if idx == 0:
                break
            if idx == index:
                return data[pos + 16: pos + 16 + osize]
            pos += 16 + osize + (-osize) % 8
        raise H5Error(f"global heap object {index} not found at {addr}")

    def _resolve_vlen(self, val):
        if isinstance(val, tuple) and val and val[0] == "vlen":
            _tag, ln, addr, idx = val
            return self.global_heap_object(addr, idx)[:ln].decode("utf-8", "replace")
        if isinstance(val, list):
            return [self._resolve_vlen(v) for v in val]
        return val

    def chunk_index(self, ds: Dataset, want=None):
        """Walk the version-1 chunk B-tree of a chunked dataset.

        Returns {chunk_origin_tuple: (file_addr, stored_size, filter_mask)}
        for every leaf entry whose origin is in ``want`` (all if None). The
        whole tree is visited level by level so missing nodes are requested
        in one batch; keys are checked for strict ordering.
        """
        if ds.layout_class != 2 or ds.btree in (None, UNDEF):
            raise H5Error(f"{ds.name}: not a chunked dataset with a B-tree")
        rank = len(ds.dims)
        nd = rank + 1
        if len(ds.chunk_dims) != nd:
            raise H5Error(f"{ds.name}: chunk dims {ds.chunk_dims} vs rank {rank}")
        ksize = 8 + 8 * nd
        frontier = [(ds.btree, None)]
        found = {}
        n_leaves = 0
        while frontier:
            missing, nodes = [], []
            for addr, exp_level in frontier:
                try:
                    head = self.s.read(addr, 24)
                    if head[:4] != b"TREE" or head[4] != 1:
                        raise H5Error(f"bad chunk B-tree node at {addr}")
                    level, used = head[5], u("H", head, 6)[0]
                    if exp_level is not None and level != exp_level:
                        raise H5Error(f"B-tree level {level} at {addr}, expected {exp_level}")
                    body = self.s.read(addr + 24, (used + 1) * ksize + used * 8)
                    nodes.append((level, used, body))
                except Need as need:
                    missing.extend(need.ranges)
            if missing:
                raise Need(missing)
            nxt = []
            for level, used, body in nodes:
                keys, kids = [], []
                for i in range(used + 1):
                    p = i * (ksize + 8)
                    csize, fmask = u("II", body, p)
                    offs = u("Q" * nd, body, p + 8)
                    keys.append((csize, fmask, offs[:rank], offs[rank]))
                    if i < used:
                        kids.append(u("Q", body, p + ksize)[0])
                for i in range(used - 1):
                    if keys[i][2] >= keys[i + 1][2]:
                        raise H5Error(f"{ds.name}: unordered B-tree keys {keys[i][2]} {keys[i + 1][2]}")
                for i in range(used):
                    if keys[i][3] != 0:
                        raise H5Error(f"{ds.name}: nonzero element-offset key component")
                    if level > 0:
                        nxt.append((kids[i], level - 1))
                    else:
                        origin = keys[i][2]
                        for d in range(rank):
                            if origin[d] % ds.chunk_dims[d] or origin[d] >= ds.dims[d]:
                                raise H5Error(f"{ds.name}: misaligned chunk origin {origin}")
                        n_leaves += 1
                        if want is None or origin in want:
                            if origin in found:
                                raise H5Error(f"{ds.name}: duplicate chunk {origin}")
                            found[origin] = (kids[i], keys[i][0], keys[i][1])
            frontier = nxt
        self.last_leaf_count = n_leaves
        return found

    def chunk_index_pruned(self, ds: Dataset, want):
        """Like chunk_index, but descend only into subtrees that can hold a
        wanted origin.

        In a version-1 chunk B-tree, key i of a node is the smallest chunk
        origin stored under child i and key i+1 bounds it from above (it is
        the left key of child i+1; the last key is the node's right bound).
        Child i is therefore visited iff some wanted origin w satisfies
        key[i] <= w < key[i+1] (for the last child only key[i] <= w is
        required, so a loose right bound can never hide a chunk). Origins are
        compared lexicographically on the dataset-rank prefix. A wrong
        pruning rule can only make wanted chunks go missing, which callers
        treat as fatal; it can never yield a wrong address. Returns the same
        mapping as chunk_index; ``visited_nodes`` and ``last_leaf_count``
        (leaf entries seen, not the total) are recorded.
        """
        if ds.layout_class != 2 or ds.btree in (None, UNDEF):
            raise H5Error(f"{ds.name}: not a chunked dataset with a B-tree")
        rank = len(ds.dims)
        nd = rank + 1
        if len(ds.chunk_dims) != nd:
            raise H5Error(f"{ds.name}: chunk dims {ds.chunk_dims} vs rank {rank}")
        wanted = sorted(tuple(w) for w in want)
        ksize = 8 + 8 * nd
        frontier = [(ds.btree, None)]
        found = {}
        n_leaves = 0
        visited = 0
        while frontier:
            missing, nodes = [], []
            for addr, exp_level in frontier:
                try:
                    head = self.s.read(addr, 24)
                    if head[:4] != b"TREE" or head[4] != 1:
                        raise H5Error(f"bad chunk B-tree node at {addr}")
                    level, used = head[5], u("H", head, 6)[0]
                    if exp_level is not None and level != exp_level:
                        raise H5Error(f"B-tree level {level} at {addr}, expected {exp_level}")
                    body = self.s.read(addr + 24, (used + 1) * ksize + used * 8)
                    nodes.append((level, used, body))
                except Need as need:
                    missing.extend(need.ranges)
            if missing:
                raise Need(missing)
            visited += len(nodes)
            nxt = []
            for level, used, body in nodes:
                keys, kids = [], []
                for i in range(used + 1):
                    p = i * (ksize + 8)
                    csize, fmask = u("II", body, p)
                    offs = u("Q" * nd, body, p + 8)
                    keys.append((csize, fmask, tuple(offs[:rank]), offs[rank]))
                    if i < used:
                        kids.append(u("Q", body, p + ksize)[0])
                for i in range(used - 1):
                    if keys[i][2] >= keys[i + 1][2]:
                        raise H5Error(f"{ds.name}: unordered B-tree keys {keys[i][2]} {keys[i + 1][2]}")
                for i in range(used):
                    if keys[i][3] != 0:
                        raise H5Error(f"{ds.name}: nonzero element-offset key component")
                    if level > 0:
                        lo = keys[i][2]
                        j = bisect.bisect_left(wanted, lo)
                        if j < len(wanted) and (i == used - 1 or wanted[j] < keys[i + 1][2]):
                            nxt.append((kids[i], level - 1))
                    else:
                        origin = keys[i][2]
                        for d in range(rank):
                            if origin[d] % ds.chunk_dims[d] or origin[d] >= ds.dims[d]:
                                raise H5Error(f"{ds.name}: misaligned chunk origin {origin}")
                        n_leaves += 1
                        if origin in want:
                            if origin in found:
                                raise H5Error(f"{ds.name}: duplicate chunk {origin}")
                            found[origin] = (kids[i], keys[i][0], keys[i][1])
            frontier = nxt
        self.last_leaf_count = n_leaves
        self.visited_nodes = visited
        return found
