#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for netCDF-4 files (read-only subset).

Supports what the MOSAiC ASFS Level-1 'fast' netCDF-4 files need:

* superblock v0/v1 (root symbol-table entry) and v2/v3
* object headers v1 and v2 (with continuation blocks)
* groups with compact Link messages, dense link storage (Link Info message ->
  fractal heap + v2 B-tree name index, record type 5) or old-style symbol
  tables are NOT needed and not implemented (fatal if met)
* fractal heaps with a direct-block or indirect-block root, managed objects
* v2 B-tree leaf/internal nodes (record types 5 and 8)
* dataspace v1/v2, datatype (fixed-point / float / string), fill value v2/v3,
  data layout v3 (contiguous / chunked), filter pipeline v1/v2
* compact attributes (Attribute message v1/v2/v3) and dense attributes
* chunked datasets indexed by a v1 B-tree (node type 1)
* filters: shuffle (2) and deflate (1); no others

All reads go through a ``reader`` object exposing ``read(offset, n) -> bytes``,
so the same code works on a whole file or on a set of downloaded byte ranges
(``SparseReader``).  Every structure is signature- and bounds-checked; anything
unexpected raises ``HDF5Error``.

Run ``python3 hdf5lite.py`` to execute the synthetic self-test.
"""

import os
import struct
import zlib

UNDEF = 0xFFFFFFFFFFFFFFFF


class HDF5Error(Exception):
    pass


# ---------------------------------------------------------------------------
# readers
# ---------------------------------------------------------------------------
class BytesReader:
    def __init__(self, data):
        self.data = data

    def read(self, off, n):
        if off < 0 or off + n > len(self.data):
            raise HDF5Error("read out of bounds: %d+%d > %d" % (off, n, len(self.data)))
        return bytes(self.data[off:off + n])


class SparseReader:
    """Byte ranges {begin: bytes}; a read must fall inside one range."""

    def __init__(self, ranges):
        self.ranges = sorted(ranges.items())
        self.accessed = []

    def read(self, off, n):
        for b, d in self.ranges:
            if b <= off and off + n <= b + len(d):
                self.accessed.append((off, n))
                return d[off - b:off - b + n]
        raise HDF5Error("read %d+%d not covered by local ranges" % (off, n))


def jenkins_lookup3(data, initval=0):
    """Bob Jenkins' lookup3 hashlittle(), as used by HDF5 (H5_checksum_lookup3)."""
    M = 0xFFFFFFFF

    def rot(x, k):
        return ((x << k) | (x >> (32 - k))) & M

    length = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & M
    i = 0
    while length > 12:
        a = (a + data[i] + (data[i + 1] << 8) + (data[i + 2] << 16) + (data[i + 3] << 24)) & M
        b = (b + data[i + 4] + (data[i + 5] << 8) + (data[i + 6] << 16) + (data[i + 7] << 24)) & M
        c = (c + data[i + 8] + (data[i + 9] << 8) + (data[i + 10] << 16) + (data[i + 11] << 24)) & M
        a = (a - c) & M; a ^= rot(c, 4); c = (c + b) & M
        b = (b - a) & M; b ^= rot(a, 6); a = (a + c) & M
        c = (c - b) & M; c ^= rot(b, 8); b = (b + a) & M
        a = (a - c) & M; a ^= rot(c, 16); c = (c + b) & M
        b = (b - a) & M; b ^= rot(a, 19); a = (a + c) & M
        c = (c - b) & M; c ^= rot(b, 4); b = (b + a) & M
        length -= 12
        i += 12
    if length == 0:
        return c
    tail = data[i:i + length] + bytes(12 - length)
    if length > 8:
        c = (c + int.from_bytes(tail[8:12], "little")) & M
    if length > 4:
        b = (b + int.from_bytes(tail[4:8], "little")) & M
    a = (a + int.from_bytes(tail[0:4], "little")) & M
    c ^= b; c = (c - rot(b, 14)) & M
    a ^= c; a = (a - rot(c, 11)) & M
    b ^= a; b = (b - rot(a, 25)) & M
    c ^= b; c = (c - rot(b, 16)) & M
    a ^= c; a = (a - rot(c, 4)) & M
    b ^= a; b = (b - rot(a, 14)) & M
    c ^= b; c = (c - rot(b, 24)) & M
    return c


def _u(b, off, n):
    return int.from_bytes(b[off:off + n], "little")


# ---------------------------------------------------------------------------
# file
# ---------------------------------------------------------------------------
class HDF5File:
    def __init__(self, reader, verify_checksums=True):
        self.r = reader
        self.verify = verify_checksums
        sb = self.r.read(0, 8)
        if sb != b"\x89HDF\r\n\x1a\n":
            raise HDF5Error("no HDF5 signature at offset 0")
        ver = self.r.read(8, 1)[0]
        self.sb_version = ver
        if ver in (0, 1):
            h = self.r.read(8, 16)
            self.so = h[5]  # size of offsets
            self.sl = h[6]  # size of lengths
            if self.so != 8 or self.sl != 8:
                raise HDF5Error("unsupported offset/length sizes %d/%d" % (self.so, self.sl))
            p = 24 if ver == 0 else 28
            addrs = self.r.read(p, 32)
            self.base = _u(addrs, 0, 8)
            self.eof = _u(addrs, 16, 8)
            if self.base != 0:
                raise HDF5Error("non-zero base address")
            ste = self.r.read(p + 32, 40)
            self.root_oh = _u(ste, 8, 8)
        elif ver in (2, 3):
            h = self.r.read(8, 4 + 32 + 4)
            self.so, self.sl = h[1], h[2]
            if self.so != 8 or self.sl != 8:
                raise HDF5Error("unsupported offset/length sizes")
            self.base = _u(h, 4, 8)
            self.eof = _u(h, 20, 8)
            self.root_oh = _u(h, 28, 8)
        else:
            raise HDF5Error("unsupported superblock version %d" % ver)

    # -- checksums ---------------------------------------------------------
    def _check(self, block, what):
        if not self.verify:
            return
        want = _u(block, len(block) - 4, 4)
        got = jenkins_lookup3(block[:-4])
        if want != got:
            raise HDF5Error("%s checksum mismatch (%08x != %08x)" % (what, got, want))

    # -- object headers ----------------------------------------------------
    def object_header(self, addr):
        """Return list of (type, flags, body_bytes) messages."""
        head = self.r.read(addr, 4)
        msgs = []
        if head == b"OHDR":
            pre = self.r.read(addr, 6)
            if pre[4] != 2:
                raise HDF5Error("OHDR version %d" % pre[4])
            flags = pre[5]
            p = 6
            if flags & 0x20:
                p += 16
            if flags & 0x10:
                p += 4
            szlen = 1 << (flags & 3)
            size0 = _u(self.r.read(addr + p, szlen), 0, szlen)
            p += szlen
            block = self.r.read(addr, p + size0 + 4)
            self._check(block, "OHDR@%d" % addr)
            self._v2_msgs(block, p, p + size0, flags, msgs)
            i = 0
            while i < len(msgs):
                t, fl, body = msgs[i]
                if t == 0x10:
                    caddr, clen = _u(body, 0, 8), _u(body, 8, 8)
                    cb = self.r.read(caddr, clen)
                    if cb[:4] != b"OCHK":
                        raise HDF5Error("missing OCHK at %d" % caddr)
                    self._check(cb, "OCHK@%d" % caddr)
                    self._v2_msgs(cb, 4, clen - 4, flags, msgs)
                i += 1
        else:
            pre = self.r.read(addr, 16)
            if pre[0] != 1:
                raise HDF5Error("unknown object header at %d" % addr)
            nmsg = _u(pre, 2, 2)
            size0 = _u(pre, 8, 4)
            blocks = [(addr + 16, size0)]
            bi = 0
            while bi < len(blocks):
                baddr, blen = blocks[bi]
                b = self.r.read(baddr, blen)
                p = 0
                while p + 8 <= blen:
                    t, sz, fl = _u(b, p, 2), _u(b, p + 2, 2), b[p + 4]
                    body = b[p + 8:p + 8 + sz]
                    msgs.append((t, fl, body))
                    if t == 0x10:
                        blocks.append((_u(body, 0, 8), _u(body, 8, 8)))
                    p += 8 + sz
                bi += 1
            if len(msgs) < nmsg:
                raise HDF5Error("v1 object header message count short")
        return msgs

    @staticmethod
    def _v2_msgs(block, p, end, flags, out):
        hsz = 6 if flags & 0x04 else 4
        while p + hsz <= end:  # a trailing gap smaller than a header is allowed
            t = block[p]
            sz = _u(block, p + 1, 2)
            fl = block[p + 3]
            p += 4
            if flags & 0x04:
                p += 2
            if p + sz > end:
                raise HDF5Error("message overruns object header chunk")
            out.append((t, fl, block[p:p + sz]))
            p += sz

    # -- fractal heap ------------------------------------------------------
    def fractal_heap(self, addr):
        b = self.r.read(addr, 4)
        if b != b"FRHP":
            raise HDF5Error("missing FRHP at %d" % addr)
        fixed = 4 + 1 + 2 + 2 + 1 + 4 + 8 * 12 + 2 + 8 + 8 + 2 + 2 + 8 + 2
        h = self.r.read(addr, fixed)
        hp = {}
        p = 5
        hp["id_len"] = _u(h, p, 2); p += 2
        hp["filter_len"] = _u(h, p, 2); p += 2
        hp["flags"] = h[p]; p += 1
        hp["max_man"] = _u(h, p, 4); p += 4
        p += 8 + 8  # next huge id, huge btree addr
        p += 8 + 8  # free space, free space manager addr
        hp["man_space"] = _u(h, p, 8); p += 8
        p += 8 + 8  # allocated, iterator offset
        hp["n_man"] = _u(h, p, 8); p += 8
        p += 8 * 4  # huge size/count, tiny size/count
        hp["width"] = _u(h, p, 2); p += 2
        hp["start_block"] = _u(h, p, 8); p += 8
        hp["max_direct"] = _u(h, p, 8); p += 8
        hp["max_heap_bits"] = _u(h, p, 2); p += 2
        p += 2  # starting rows
        hp["root"] = _u(h, p, 8); p += 8
        hp["cur_rows"] = _u(h, p, 2); p += 2
        if hp["filter_len"]:
            raise HDF5Error("filtered fractal heaps not supported")
        full = self.r.read(addr, p + 4)
        self._check(full, "FRHP@%d" % addr)
        hp["addr"] = addr
        hp["off_size"] = (hp["max_heap_bits"] + 7) // 8

        def limit_enc(v):
            return (v.bit_length() - 1) // 8 + 1

        hp["len_size"] = min(limit_enc(hp["max_direct"]), limit_enc(hp["max_man"]))
        return hp

    def _row_block_size(self, hp, row):
        return hp["start_block"] if row == 0 else hp["start_block"] * (1 << (row - 1))

    def heap_object(self, hp, heap_id):
        kind = (heap_id[0] >> 4) & 3
        if (heap_id[0] >> 6) != 0:
            raise HDF5Error("heap id version")
        if kind != 0:
            raise HDF5Error("only managed heap objects supported (type %d)" % kind)
        off = _u(heap_id, 1, hp["off_size"])
        ln = _u(heap_id, 1 + hp["off_size"], hp["len_size"])
        return self._heap_read(hp, off, ln)

    def _heap_read(self, hp, off, ln):
        if hp["cur_rows"] == 0:
            return self._direct_read(hp, hp["root"], 0, hp["start_block"], off, ln)
        return self._indirect_read(hp, hp["root"], 0, hp["cur_rows"], off, ln)

    def _direct_read(self, hp, baddr, boff, bsize, off, ln):
        hdr = self.r.read(baddr, 5 + 8 + hp["off_size"])
        if hdr[:4] != b"FHDB":
            raise HDF5Error("missing FHDB at %d" % baddr)
        if _u(hdr, 5, 8) != hp["addr"]:
            raise HDF5Error("FHDB heap address mismatch")
        if _u(hdr, 13, hp["off_size"]) != boff:
            raise HDF5Error("FHDB block offset mismatch")
        if hp["flags"] & 2 and self.verify:
            blk = bytearray(self.r.read(baddr, bsize))
            hlen = 13 + hp["off_size"]
            want = _u(blk, hlen, 4)
            blk[hlen:hlen + 4] = b"\0\0\0\0"
            if jenkins_lookup3(bytes(blk)) != want:
                raise HDF5Error("FHDB checksum mismatch at %d" % baddr)
        rel = off - boff
        if rel < 0 or rel + ln > bsize:
            raise HDF5Error("heap object outside direct block")
        return self.r.read(baddr + rel, ln)

    def _indirect_read(self, hp, baddr, boff, nrows, off, ln):
        width = hp["width"]
        max_dblock_rows = (hp["max_direct"].bit_length() - 1) - (hp["start_block"].bit_length() - 1) + 2
        nd = min(nrows, max_dblock_rows) * width
        ni = max(0, nrows - max_dblock_rows) * width
        hlen = 5 + 8 + hp["off_size"]
        blk = self.r.read(baddr, hlen + 8 * (nd + ni) + 4)
        if blk[:4] != b"FHIB":
            raise HDF5Error("missing FHIB at %d" % baddr)
        self._check(blk, "FHIB@%d" % baddr)
        p = hlen
        cur = boff
        for k in range(nd + ni):
            row = k // width
            child = _u(blk, p + 8 * k, 8)
            if k < nd:
                size = self._row_block_size(hp, row)
                if cur <= off < cur + size:
                    if child == UNDEF:
                        raise HDF5Error("heap object in unallocated block")
                    return self._direct_read(hp, child, cur, size, off, ln)
                cur += size
            else:
                size = self._row_block_size(hp, row)
                span = size * width  # child indirect block covers its rows
                # child indirect block rows: log2(size) - log2(start) + 1 rows ... compute span
                child_rows = (size.bit_length() - 1) - (hp["start_block"].bit_length() - 1) + 1
                span = 0
                for rr in range(child_rows):
                    span += self._row_block_size(hp, rr) * width
                if cur <= off < cur + span:
                    return self._indirect_read(hp, child, cur, child_rows, off, ln)
                cur += span
        raise HDF5Error("heap offset %d not found" % off)

    # -- v2 B-tree ---------------------------------------------------------
    def v2btree_records(self, addr):
        h = self.r.read(addr, 4 + 1 + 1 + 4 + 2 + 2 + 1 + 1 + 8 + 2 + 8 + 4)
        if h[:4] != b"BTHD":
            raise HDF5Error("missing BTHD at %d" % addr)
        self._check(h, "BTHD@%d" % addr)
        btype = h[5]
        node_size = _u(h, 6, 4)
        rec_size = _u(h, 10, 2)
        depth = _u(h, 12, 2)
        root = _u(h, 16, 8)
        nroot = _u(h, 24, 2)
        total = _u(h, 26, 8)
        out = []
        if root != UNDEF and nroot:
            self._v2node(root, depth, nroot, btype, node_size, rec_size, total, out)
        if len(out) != total:
            raise HDF5Error("v2 B-tree record count %d != %d" % (len(out), total))
        return btype, out

    def _v2node(self, addr, depth, nrec, btype, node_size, rec_size, total, out):
        b = self.r.read(addr, node_size)
        if depth == 0:
            if b[:4] != b"BTLF" or b[5] != btype:
                raise HDF5Error("bad BTLF at %d" % addr)
            end = 6 + nrec * rec_size
            if self.verify and _u(b, end, 4) != jenkins_lookup3(b[:end]):
                raise HDF5Error("BTLF checksum mismatch at %d" % addr)
            for i in range(nrec):
                out.append(b[6 + i * rec_size:6 + (i + 1) * rec_size])
            return
        if b[:4] != b"BTIN" or b[5] != btype:
            raise HDF5Error("bad BTIN at %d" % addr)
        # max records per node gives the width of the 'number of records' field
        maxrec_leaf = (node_size - 10) // rec_size

        def nbytes(v):
            return (v.bit_length() + 7) // 8 or 1

        cnt_size = nbytes(maxrec_leaf)
        tot_size = nbytes(total) if depth > 1 else 0
        p = 6
        recs = []
        for i in range(nrec):
            recs.append(b[p:p + rec_size])
            p += rec_size
        children = []
        for i in range(nrec + 1):
            ca = _u(b, p, 8); p += 8
            cn = _u(b, p, cnt_size); p += cnt_size
            p += tot_size
            children.append((ca, cn))
        if self.verify and _u(b, p, 4) != jenkins_lookup3(b[:p]):
            raise HDF5Error("BTIN checksum mismatch at %d" % addr)
        for i, (ca, cn) in enumerate(children):
            self._v2node(ca, depth - 1, cn, btype, node_size, rec_size, total, out)
            if i < nrec:
                out.append(recs[i])

    # -- links ---------------------------------------------------------------
    @staticmethod
    def parse_link_message(body):
        if body[0] != 1:
            raise HDF5Error("link message version %d" % body[0])
        fl = body[1]
        p = 2
        ltype = 0
        if fl & 0x08:
            ltype = body[p]; p += 1
        corder = None
        if fl & 0x04:
            corder = _u(body, p, 8); p += 8
        if fl & 0x10:
            p += 1
        nsz = 1 << (fl & 3)
        nlen = _u(body, p, nsz); p += nsz
        name = body[p:p + nlen].decode("utf-8"); p += nlen
        if ltype != 0:
            raise HDF5Error("non-hard link %r" % name)
        return name, _u(body, p, 8), corder

    def group_links(self, oh_addr):
        """Return {name: object_header_address} for a group, plus the method used."""
        msgs = self.object_header(oh_addr)
        links = {}
        linfo = None
        for t, fl, body in msgs:
            if t == 0x06:
                n, a, _ = self.parse_link_message(body)
                links[n] = a
            elif t == 0x02:
                linfo = body
            elif t == 0x11:
                raise HDF5Error("old-style symbol-table groups not supported")
        method = "compact"
        if linfo is not None:
            if linfo[0] != 0:
                raise HDF5Error("link info version")
            p = 2 + (8 if linfo[1] & 1 else 0)
            heap_addr = _u(linfo, p, 8)
            name_bt = _u(linfo, p + 8, 8)
            if heap_addr != UNDEF:
                method = "dense"
                hp = self.fractal_heap(heap_addr)
                btype, recs = self.v2btree_records(name_bt)
                if btype != 5:
                    raise HDF5Error("name index B-tree type %d" % btype)
                for rec in recs:
                    h = _u(rec, 0, 4)
                    body = self.heap_object(hp, rec[4:4 + hp["id_len"]])
                    n, a, _ = self.parse_link_message(body)
                    if jenkins_lookup3(n.encode("utf-8")) != h:
                        raise HDF5Error("link name hash mismatch for %r" % n)
                    if n in links:
                        raise HDF5Error("duplicate link %r" % n)
                    links[n] = a
                if len(links) != hp["n_man"]:
                    raise HDF5Error("dense links %d != heap objects %d" % (len(links), hp["n_man"]))
        return links, method

    # -- datasets ------------------------------------------------------------
    def dataset_info(self, oh_addr):
        msgs = self.object_header(oh_addr)
        info = {"attrs": {}, "filters": None, "fill": None}
        ainfo = None
        for t, fl, body in msgs:
            if t == 0x01:
                info["dims"], info["maxdims"] = self._dataspace(body)
            elif t == 0x03:
                info["dtype"] = self._datatype(body)
            elif t == 0x05:
                info["fill"] = self._fill(body)
            elif t == 0x08:
                info["layout"] = self._layout(body)
            elif t == 0x0B:
                info["filters"] = self._filters(body)
            elif t == 0x0C:
                n, v = self._attribute(body)
                info["attrs"][n] = v
            elif t == 0x15:
                ainfo = body
        if ainfo is not None:
            p = 2 + (2 if ainfo[1] & 1 else 0)
            heap_addr = _u(ainfo, p, 8)
            name_bt = _u(ainfo, p + 8, 8)
            if heap_addr != UNDEF:
                hp = self.fractal_heap(heap_addr)
                btype, recs = self.v2btree_records(name_bt)
                if btype != 8:
                    raise HDF5Error("attribute name B-tree type %d" % btype)
                for rec in recs:
                    body = self.heap_object(hp, rec[:hp["id_len"]])
                    n, v = self._attribute(body)
                    info["attrs"][n] = v
        return info

    @staticmethod
    def _dataspace(b):
        ver, rank, fl = b[0], b[1], b[2]
        p = 8 if ver == 1 else 4
        if ver == 2 and b[3] == 2:
            return None, None
        dims = [_u(b, p + 8 * i, 8) for i in range(rank)]
        p += 8 * rank
        maxd = [_u(b, p + 8 * i, 8) for i in range(rank)] if fl & 1 else None
        return dims, maxd

    @staticmethod
    def _datatype(b):
        cls = b[0] & 0x0F
        ver = b[0] >> 4
        bits = b[1] | (b[2] << 8) | (b[3] << 16)
        size = _u(b, 4, 4)
        d = {"class": cls, "version": ver, "size": size, "bits": bits}
        if cls in (0, 1):
            d["little_endian"] = (bits & 1) == 0
            if cls == 0:
                d["signed"] = bool(bits & 8)
            else:
                d["props"] = b[8:20]
        return d

    @staticmethod
    def _fill(b):
        ver = b[0]
        if ver in (1, 2):
            defined = b[3]
            if defined and len(b) >= 8:
                sz = _u(b, 4, 4)
                return {"version": ver, "alloc": b[1], "time": b[2], "value": b[8:8 + sz]}
            return {"version": ver, "alloc": b[1], "time": b[2], "value": None}
        if ver == 3:
            fl = b[1]
            if fl & 0x20:
                sz = _u(b, 2, 4)
                return {"version": 3, "flags": fl, "value": b[6:6 + sz]}
            return {"version": 3, "flags": fl, "value": None}
        raise HDF5Error("fill value message version %d" % ver)

    @staticmethod
    def _layout(b):
        ver = b[0]
        if ver != 3:
            raise HDF5Error("layout message version %d" % ver)
        cls = b[1]
        if cls == 1:
            return {"class": "contiguous", "addr": _u(b, 2, 8), "size": _u(b, 10, 8)}
        if cls == 2:
            nd = b[2]
            addr = _u(b, 3, 8)
            dims = [_u(b, 11 + 4 * i, 4) for i in range(nd)]
            return {"class": "chunked", "btree": addr, "chunk": dims[:-1], "elem": dims[-1]}
        raise HDF5Error("layout class %d" % cls)

    @staticmethod
    def _filters(b):
        ver, n = b[0], b[1]
        p = 8 if ver == 1 else 2
        out = []
        for _ in range(n):
            fid = _u(b, p, 2); p += 2
            nlen = 0
            if ver == 1 or fid >= 256:
                nlen = _u(b, p, 2); p += 2
            fl = _u(b, p, 2); p += 2
            nv = _u(b, p, 2); p += 2
            if nlen:
                p += nlen if ver != 1 else ((nlen + 7) // 8) * 8
            vals = [_u(b, p + 4 * i, 4) for i in range(nv)]
            p += 4 * nv
            if ver == 1 and nv % 2:
                p += 4
            out.append((fid, fl, tuple(vals)))
        return out

    def _attribute(self, b):
        ver = b[0]
        if ver == 1:
            nsz, dtsz, dssz = _u(b, 2, 2), _u(b, 4, 2), _u(b, 6, 2)
            p = 8
            name = b[p:p + nsz].rstrip(b"\0").decode("utf-8", "replace"); p += (nsz + 7) // 8 * 8
            dt = b[p:p + dtsz]; p += (dtsz + 7) // 8 * 8
            ds = b[p:p + dssz]; p += (dssz + 7) // 8 * 8
        elif ver in (2, 3):
            nsz, dtsz, dssz = _u(b, 2, 2), _u(b, 4, 2), _u(b, 6, 2)
            p = 8 + (1 if ver == 3 else 0)
            name = b[p:p + nsz].rstrip(b"\0").decode("utf-8", "replace"); p += nsz
            dt = b[p:p + dtsz]; p += dtsz
            ds = b[p:p + dssz]; p += dssz
        else:
            raise HDF5Error("attribute version %d" % ver)
        dtype = self._datatype(dt)
        dims, _ = self._dataspace(ds) if ds else ([], None)
        n = 1
        for d in dims or []:
            n *= d
        raw = b[p:]
        if dtype["class"] == 3:  # fixed string
            return name, raw[:dtype["size"] * n].rstrip(b"\0").decode("utf-8", "replace")
        if dtype["class"] == 1 and dtype["size"] in (4, 8):
            fmt = "<%d%s" % (n, "f" if dtype["size"] == 4 else "d")
            return name, struct.unpack_from(fmt, raw, 0)
        if dtype["class"] == 0 and dtype["size"] in (1, 2, 4, 8):
            c = {1: "b", 2: "h", 4: "i", 8: "q"}[dtype["size"]]
            if not dtype.get("signed"):
                c = c.upper()
            return name, struct.unpack_from("<%d%s" % (n, c), raw, 0)
        return name, ("<class %d size %d>" % (dtype["class"], dtype["size"]))

    # -- v1 B-tree chunk index -----------------------------------------------
    def chunk_index(self, btree_addr, rank):
        """Return list of (chunk_offsets_tuple, addr, nbytes, filter_mask) sorted by offset."""
        out = []
        self._v1node(btree_addr, rank, out, None)
        out.sort(key=lambda e: e[0])
        return out

    def _v1node(self, addr, rank, out, want_level):
        h = self.r.read(addr, 24)
        if h[:4] != b"TREE":
            raise HDF5Error("missing TREE at %d" % addr)
        if h[4] != 1:
            raise HDF5Error("v1 B-tree node type %d (want 1)" % h[4])
        level = h[5]
        if want_level is not None and level != want_level:
            raise HDF5Error("v1 B-tree level mismatch")
        n = _u(h, 6, 2)
        ksz = 8 + 8 * (rank + 1)
        body = self.r.read(addr + 24, n * (ksz + 8) + ksz)
        p = 0
        for i in range(n):
            csize = _u(body, p, 4)
            fmask = _u(body, p + 4, 4)
            offs = tuple(_u(body, p + 8 + 8 * k, 8) for k in range(rank + 1))
            child = _u(body, p + ksz, 8)
            p += ksz + 8
            if level == 0:
                out.append((offs[:rank], child, csize, fmask))
            else:
                self._v1node(child, rank, out, level - 1)
        self.v1_nodes = getattr(self, "v1_nodes", [])
        self.v1_nodes.append((addr, 24 + n * (ksz + 8) + ksz))


# ---------------------------------------------------------------------------
# chunk decode
# ---------------------------------------------------------------------------
def unshuffle(buf, elem):
    n = len(buf) // elem
    if n * elem != len(buf):
        raise HDF5Error("shuffled chunk not a multiple of element size")
    out = bytearray(len(buf))
    for j in range(elem):
        out[j::elem] = buf[j * n:(j + 1) * n]
    return bytes(out)


def shuffle(buf, elem):
    return b"".join(buf[j::elem] for j in range(elem))


def decode_chunk(raw, filters, filter_mask, chunk_bytes, elem):
    """Apply the inverse of the filter pipeline (in reverse order)."""
    data = raw
    for k in range(len(filters) - 1, -1, -1):
        fid = filters[k][0]
        if filter_mask & (1 << k):
            continue
        if fid == 1:
            data = zlib.decompress(data)
        elif fid == 2:
            data = unshuffle(data, elem)
        else:
            raise HDF5Error("unsupported filter id %d" % fid)
    if len(data) != chunk_bytes:
        raise HDF5Error("decoded chunk %d bytes, expected %d" % (len(data), chunk_bytes))
    return data


# ---------------------------------------------------------------------------
# synthetic self-test: write a tiny HDF5 file with the same structures
# ---------------------------------------------------------------------------
class _Writer:
    """Builds a small HDF5 file (superblock v0, v2 object headers, dense links
    in a direct-block fractal heap + v2 B-tree name index, chunked shuffle+deflate
    datasets with a v1 B-tree) to exercise the reader."""

    def __init__(self):
        self.buf = bytearray()

    def alloc(self, data):
        off = len(self.buf)
        self.buf += data
        return off

    def place(self, off, data):
        self.buf[off:off + len(data)] = data

    @staticmethod
    def ohdr(msgs):
        body = b""
        for t, data in msgs:
            body += bytes([t]) + struct.pack("<H", len(data)) + b"\x00" + data
        pre = b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body))
        blk = pre + body
        return blk + struct.pack("<I", jenkins_lookup3(blk))

    @staticmethod
    def link_msg(name, addr, corder):
        nb = name.encode()
        return bytes([1, 0x0C, 0]) + struct.pack("<Q", corder) + bytes([len(nb)]) + nb + struct.pack("<Q", addr)

    def dataset(self, values, chunk, fill=-9999.0, long_name="x"):
        n = len(values)
        nchunks = (n + chunk - 1) // chunk
        chunks = []
        for c in range(nchunks):
            part = list(values[c * chunk:(c + 1) * chunk])
            part += [fill] * (chunk - len(part))
            raw = struct.pack("<%dd" % chunk, *part)
            comp = zlib.compress(shuffle(raw, 8), 4)
            chunks.append((c * chunk, self.alloc(comp), len(comp)))
        # v1 B-tree: split into leaves of up to 3 entries + one root level
        def node(level, entries, last_key_off):
            b = b"TREE" + bytes([1, level]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", UNDEF, UNDEF)
            for (off, addr, size) in entries:
                b += struct.pack("<II", size if level == 0 else 0, 0) + struct.pack("<QQ", off, 0) + struct.pack("<Q", addr)
            b += struct.pack("<II", 0, 0) + struct.pack("<QQ", last_key_off, 0)
            return b
        leaves = []
        for i in range(0, len(chunks), 3):
            grp = chunks[i:i + 3]
            end = chunks[i + 3][0] if i + 3 < len(chunks) else nchunks * chunk
            leaves.append((grp[0][0], self.alloc(node(0, grp, end)), 0))
        root = self.alloc(node(1, leaves, nchunks * chunk))
        ds = bytes([2, 1, 1, 0]) + struct.pack("<QQ", n, UNDEF)
        dt = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
        fv = bytes([3, 0x20]) + struct.pack("<I", 8) + struct.pack("<d", fill)
        lay = bytes([3, 2, 2]) + struct.pack("<Q", root) + struct.pack("<II", chunk, 8)
        flt = bytes([2, 2]) + struct.pack("<HHH", 2, 1, 1) + struct.pack("<I", 8) + struct.pack("<HHH", 1, 1, 1) + struct.pack("<I", 4)
        ln = long_name.encode()
        # dataspace in attribute: version 2 scalar
        at = bytes([3, 0]) + struct.pack("<HHH", 10, 8, 4) + bytes([0]) + b"long_name\0" + \
            bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(ln)) + bytes([2, 0, 0, 0]) + ln
        return self.alloc(self.ohdr([(1, ds), (3, dt), (5, fv), (8, lay), (11, flt), (12, at)]))

    def build(self, datasets):
        self.buf = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0))
        self.buf += struct.pack("<QQQQ", 0, UNDEF, 0, UNDEF)
        self.buf += struct.pack("<QQII", 0, 0, 0, 0) + bytes(16)  # root STE, patched later
        addrs = {}
        for name, (vals, chunk, ln) in datasets.items():
            addrs[name] = self.dataset(vals, chunk, long_name=ln)
        # fractal heap: direct root block
        start_block = 512
        max_heap_bits = 32
        off_size = 4
        len_size = 2
        heap_hdr_size = 4 + 1 + 2 + 2 + 1 + 4 + 8 * 12 + 2 + 8 + 8 + 2 + 2 + 8 + 2 + 4
        heap_addr = self.alloc(bytes(heap_hdr_size))
        dblk_hdr = 5 + 8 + off_size + 4
        objs = b""
        ids = []
        for i, (name, a) in enumerate(addrs.items()):
            m = self.link_msg(name, a, i)
            ids.append((name, dblk_hdr + len(objs), len(m)))
            objs += m
        db = bytearray(b"FHDB" + bytes([0]) + struct.pack("<Q", heap_addr) + struct.pack("<I", 0) + bytes(4) + objs)
        db += bytes(start_block - len(db))
        db[5 + 8 + off_size:5 + 8 + off_size + 4] = struct.pack("<I", jenkins_lookup3(bytes(db)))
        dblock_addr = self.alloc(bytes(db))
        h = b"FRHP" + bytes([0]) + struct.pack("<HH", 7, 0) + bytes([0x02]) + struct.pack("<I", 4096)
        h += struct.pack("<QQ", 0, UNDEF) + struct.pack("<QQ", 0, UNDEF)
        h += struct.pack("<QQQ", start_block, start_block, len(objs) + dblk_hdr) + struct.pack("<Q", len(ids))
        h += struct.pack("<QQQQ", 0, 0, 0, 0)
        h += struct.pack("<H", 4) + struct.pack("<QQ", start_block, 65536) + struct.pack("<HH", max_heap_bits, 1)
        h += struct.pack("<Q", dblock_addr) + struct.pack("<H", 0)
        h += struct.pack("<I", jenkins_lookup3(h))
        self.place(heap_addr, h)
        # v2 B-tree name index (single leaf), records sorted by hash
        recs = []
        for name, off, ln in ids:
            hid = bytes([0]) + struct.pack("<I", off) + struct.pack("<H", ln)
            recs.append((jenkins_lookup3(name.encode()), hid))
        recs.sort()
        node_size = 512
        leaf = b"BTLF" + bytes([0, 5]) + b"".join(struct.pack("<I", hh) + hid for hh, hid in recs)
        leaf += struct.pack("<I", jenkins_lookup3(leaf))
        leaf += bytes(node_size - len(leaf))
        leaf_addr = self.alloc(leaf)
        bh = b"BTHD" + bytes([0, 5]) + struct.pack("<IHH", node_size, 11, 0) + bytes([100, 40])
        bh += struct.pack("<QHQ", leaf_addr, len(recs), len(recs))
        bh += struct.pack("<I", jenkins_lookup3(bh))
        bt_addr = self.alloc(bh)
        linfo = bytes([0, 0]) + struct.pack("<QQ", heap_addr, bt_addr)
        root = self.alloc(self.ohdr([(2, linfo)]))
        self.place(24 + 32 + 8, struct.pack("<Q", root))
        self.place(24 + 16, struct.pack("<Q", len(self.buf)))
        return bytes(self.buf)


def _selftest():
    import random
    rng = random.Random(7)
    a = [round(rng.gauss(0, 0.5), 3) for _ in range(1000)]
    b = [rng.uniform(-3, 3) for _ in range(777)]
    c = [float(i) for i in range(64)]
    w = _Writer()
    data = w.build({"metek_x": (a, 64, "wind velocity in x"),
                    "metek_z": (b, 64, "wind velocity in z"),
                    "time": (c, 16, "time")})
    for rdr in (BytesReader(data), SparseReader({0: data})):
        f = HDF5File(rdr)
        links, method = f.group_links(f.root_oh)
        assert method == "dense", method
        assert sorted(links) == ["metek_x", "metek_z", "time"], links
        for name, want in (("metek_x", a), ("metek_z", b), ("time", c)):
            info = f.dataset_info(links[name])
            assert info["dims"] == [len(want)], info["dims"]
            assert info["dtype"]["class"] == 1 and info["dtype"]["size"] == 8 and info["dtype"]["little_endian"]
            lay = info["layout"]
            assert [x[0] for x in info["filters"]] == [2, 1]
            idx = f.chunk_index(lay["btree"], 1)
            out = bytearray()
            for (off,), addr, size, mask in idx:
                assert off == len(out) // 8
                out += decode_chunk(rdr.read(addr, size), info["filters"], mask, lay["chunk"][0] * 8, 8)
            vals = struct.unpack("<%dd" % len(want), bytes(out[:8 * len(want)]))
            assert list(vals) == want, name
            assert info["attrs"]["long_name"].endswith(name[-1]) or name == "time"
            assert struct.unpack("<d", info["fill"]["value"])[0] == -9999.0
    # lookup3 known answers (from lookup3.c driver: hashlittle("", 0) etc.)
    assert jenkins_lookup3(b"") == 0xDEADBEEF
    assert jenkins_lookup3(b"Four score and seven years ago") == 0x17770551
    print("hdf5lite selftest ok")


if __name__ == "__main__":
    _selftest()
