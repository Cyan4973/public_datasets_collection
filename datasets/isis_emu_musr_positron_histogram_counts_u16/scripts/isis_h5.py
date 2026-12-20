#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for ISIS NeXus raw run files.

Copied verbatim from the accepted recipe
datasets/isis_sans2d_neutron_event_pixel_id_u32/scripts/isis_h5.py (only this
docstring paragraph differs); EMU muon NeXus v2 files use the same structural
subset (superblock v0, symbol-table groups, chunked v1 B-tree, deflate).

Adapted from datasets/cxidb_13_lcls_amo_pnccd_spi_frames_i16/scripts/cxi_h5.py
(same v0 superblock / v1 object header / symbol-table group discipline), with
the additions an ISIS event-mode file needs:

  * superblock version 0 or 1, 8-byte offsets and lengths
  * object headers version 1, and version 2 ("OHDR"/"OCHK", checksums not
    verified) in case a file was written with the newer library format
  * groups: old-style symbol tables (TREE type 0 / SNOD / HEAP) and compact
    Link messages; dense link storage (fractal heap) raises H5Error
  * datasets: dataspace v1/v2, fixed-point datatypes (any size, either byte
    order, converted to little-endian on read), data layout v1/v2/v3 in the
    compact, contiguous and chunked (v1 B-tree type 1) classes, filter pipeline
    v1/v2 where deflate (id 1) is the only filter
  * chunk filter masks: a chunk whose mask has bit 0 set was stored without
    deflate and is copied as-is
  * partial edge chunks are cropped to the dataset extent (N-D, any rank)
  * missing chunks are an error (no fill-value synthesis)

Anything outside this scope raises H5Error instead of guessing.
"""
from __future__ import annotations

import struct
import sys
import zlib

SIG = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF


class H5Error(ValueError):
    pass


def _prod(xs) -> int:
    n = 1
    for x in xs:
        n *= x
    return n


class H5File:
    def __init__(self, buf: bytes):
        self.buf = buf
        if buf[:8] != SIG:
            raise H5Error("not an HDF5 file (superblock signature at offset 0)")
        sb_ver = buf[8]
        if sb_ver not in (0, 1):
            raise H5Error(f"unsupported superblock version {sb_ver}")
        if buf[13] != 8 or buf[14] != 8:
            raise H5Error("only 8-byte offsets/lengths supported")
        p = 24 if sb_ver == 0 else 28
        base, _fs, eof, _drv = struct.unpack_from("<4Q", buf, p)
        if base != 0:
            raise H5Error("non-zero base address")
        if eof > len(buf):
            raise H5Error(f"file truncated: eof address {eof} > {len(buf)} bytes")
        p += 32
        self.eof = eof
        self.root = struct.unpack_from("<Q", buf, p + 8)[0]

    # -- low level -------------------------------------------------------
    def _rd(self, addr: int, n: int) -> bytes:
        if addr == UNDEF or addr < 0 or n < 0 or addr + n > len(self.buf):
            raise H5Error(f"read out of range: addr={addr} n={n}")
        return self.buf[addr:addr + n]

    def messages(self, addr: int) -> list[tuple[int, bytes]]:
        head = self._rd(addr, 4)
        if head == b"OHDR":
            return self._messages_v2(addr)
        hdr = self._rd(addr, 16)
        ver, _r, nmsg, _refc, size = struct.unpack_from("<BBHII", hdr, 0)
        if ver != 1:
            raise H5Error(f"unsupported object header version {ver} at {addr}")
        blocks = [(addr + 16, size)]
        out: list[tuple[int, bytes]] = []
        while blocks:
            start, length = blocks.pop(0)
            p, end = start, start + length
            while p + 8 <= end and len(out) < nmsg:
                mtype, msize, _flags = struct.unpack_from("<HHB", self._rd(p, 8), 0)
                body = self._rd(p + 8, msize)
                p += 8 + msize
                if mtype == 0x10:
                    caddr, clen = struct.unpack_from("<QQ", body, 0)
                    blocks.append((caddr, clen))
                out.append((mtype, body))
        if len(out) != nmsg:
            raise H5Error(f"object header at {addr}: {len(out)} of {nmsg} messages found")
        return out

    def _messages_v2(self, addr: int) -> list[tuple[int, bytes]]:
        h = self._rd(addr, 6)
        if h[4] != 2:
            raise H5Error(f"unsupported OHDR version {h[4]} at {addr}")
        flags = h[5]
        p = addr + 6
        if flags & 0x20:
            p += 16  # access/modification/change/birth times
        if flags & 0x10:
            p += 4  # max compact / min dense attribute counts
        szw = 1 << (flags & 0x03)
        size = int.from_bytes(self._rd(p, szw), "little")
        p += szw
        track_order = bool(flags & 0x04)
        blocks = [(p, size)]
        out: list[tuple[int, bytes]] = []
        while blocks:
            start, length = blocks.pop(0)
            q, end = start, start + length
            hdr_len = 4 + (2 if track_order else 0)
            while q + hdr_len <= end:
                mtype = self._rd(q, 1)[0]
                msize = struct.unpack_from("<H", self._rd(q + 1, 2), 0)[0]
                q += 4
                if track_order:
                    q += 2
                body = self._rd(q, msize)
                q += msize
                if mtype == 0x10:
                    caddr, clen = struct.unpack_from("<QQ", body, 0)
                    if self._rd(caddr, 4) != b"OCHK":
                        raise H5Error(f"missing OCHK signature at {caddr}")
                    blocks.append((caddr + 4, clen - 8))  # minus signature and checksum
                if mtype != 0:  # skip NIL/gap messages
                    out.append((mtype, body))
        return out

    def _heap_name(self, heap_data: int, off: int) -> str:
        start = heap_data + off
        end = self.buf.index(b"\0", start)
        return bytes(self.buf[start:end]).decode("ascii")

    def group_links(self, addr: int) -> dict[str, int]:
        msgs = self.messages(addr)
        st = [b for t, b in msgs if t == 0x11]
        if not st:
            links = [b for t, b in msgs if t == 0x06]
            linfo = [b for t, b in msgs if t == 0x02]
            if linfo:
                heap = struct.unpack_from("<Q", linfo[0], 2 + (8 if linfo[0][1] & 1 else 0))[0]
                if heap != UNDEF:
                    raise H5Error(f"object at {addr}: dense link storage is out of scope")
            out: dict[str, int] = {}
            for b in links:
                name, target = _decode_link(b)
                if target is not None:
                    out[name] = target
            if not links and not linfo:
                raise H5Error(f"object at {addr} is not a group")
            return out
        if len(st) != 1:
            raise H5Error(f"object at {addr}: {len(st)} symbol-table messages")
        btree, heap = struct.unpack_from("<QQ", st[0], 0)
        h = self._rd(heap, 32)
        if h[:4] != b"HEAP":
            raise H5Error("missing HEAP signature")
        heap_data = struct.unpack_from("<Q", h, 24)[0]
        links: dict[str, int] = {}

        def walk(node: int, depth: int) -> None:
            if depth > 32:
                raise H5Error("group B-tree too deep")
            head = self._rd(node, 24)
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error("missing group TREE node")
            level, used = head[5], struct.unpack_from("<H", head, 6)[0]
            p = node + 24 + 8  # skip key 0
            for _ in range(used):
                child = struct.unpack_from("<Q", self._rd(p, 8), 0)[0]
                p += 16
                if level > 0:
                    walk(child, depth + 1)
                    continue
                sn = self._rd(child, 8)
                if sn[:4] != b"SNOD" or sn[4] != 1:
                    raise H5Error("missing SNOD v1")
                nsym = struct.unpack_from("<H", sn, 6)[0]
                q = child + 8
                for _k in range(nsym):
                    noff, ohdr, ctype = struct.unpack_from("<QQI", self._rd(q, 20), 0)
                    name = self._heap_name(heap_data, noff)
                    if ctype != 2:  # cache type 2 = soft link, no object header
                        links[name] = ohdr
                    q += 40

        walk(btree, 0)
        return links

    def resolve(self, path: str) -> int:
        addr = self.root
        for part in [x for x in path.split("/") if x]:
            links = self.group_links(addr)
            if part not in links:
                raise H5Error(f"path component {part!r} not found in {path}")
            addr = links[part]
        return addr

    def exists(self, path: str) -> bool:
        try:
            self.resolve(path)
            return True
        except H5Error:
            return False

    # -- datasets --------------------------------------------------------
    def dataset_info(self, addr: int) -> dict:
        info: dict = {"filters": []}
        for t, b in self.messages(addr):
            if t == 0x01:
                info["dims"] = _dataspace(b)
            elif t == 0x03:
                cls, ver = b[0] & 0x0F, b[0] >> 4
                bits = b[1]
                size = struct.unpack_from("<I", b, 4)[0]
                info["dtype"] = {
                    "class": cls, "version": ver, "size": size,
                    "big_endian": bool(bits & 1), "signed": bool(bits & 8),
                }
            elif t == 0x08:
                info["layout"] = _layout(b)
            elif t == 0x0B:
                info["filters"] = _filters(b)
        for k in ("dims", "dtype", "layout"):
            if k not in info:
                raise H5Error(f"object at {addr} lacks {k} message (not a dataset?)")
        return info

    def info(self, path: str) -> dict:
        return self.dataset_info(self.resolve(path))

    def read_raw(self, path: str, info: dict | None = None) -> tuple[dict, bytes]:
        """Return (info, row-major element bytes in the stored byte order)."""
        if info is None:
            info = self.info(path)
        dims = tuple(info["dims"])
        es = info["dtype"]["size"]
        total = _prod(dims) * es
        lay = info["layout"]
        if lay["class"] == 0:
            if info["filters"]:
                raise H5Error(f"{path}: filters on compact layout")
            data = lay["data"]
            if len(data) < total:
                raise H5Error(f"{path}: compact data {len(data)} < {total} bytes")
            return info, bytes(data[:total])
        if lay["class"] == 1:
            if info["filters"]:
                raise H5Error(f"{path}: filters on contiguous layout")
            if total == 0:
                return info, b""
            return info, bytes(self._rd(lay["address"], total))
        if lay["class"] != 2:
            raise H5Error(f"{path}: unsupported layout class {lay['class']}")
        if total == 0:
            return info, b""
        out = bytearray(total)
        for offs, cshape, data in self.iter_chunks(path, info):
            _place(out, data, dims, cshape, offs, es)
        return info, bytes(out)

    def iter_chunks(self, path: str, info: dict | None = None):
        """Yield (chunk offsets, chunk shape, decoded padded chunk bytes) of a
        chunked dataset, in B-tree order; checks that every chunk is present
        exactly once once the iteration completes."""
        if info is None:
            info = self.info(path)
        dims = tuple(info["dims"])
        es = info["dtype"]["size"]
        lay = info["layout"]
        if lay["class"] != 2:
            raise H5Error(f"{path}: not a chunked dataset")
        fids = [f[0] for f in info["filters"]]
        if fids not in ([], [1]):
            raise H5Error(f"{path}: filter pipeline {fids} is not [] or [deflate]")
        rank = len(dims)
        cdims = lay["chunk"]
        if len(cdims) != rank + 1 or cdims[rank] != es:
            raise H5Error(f"{path}: chunk dims {cdims} do not match rank {rank} / element size {es}")
        cshape = tuple(cdims[:rank])
        if _prod(dims) == 0:
            return
        if lay["address"] == UNDEF:
            raise H5Error(f"{path}: chunked dataset with no allocated chunks")
        chunk_bytes = _prod(cshape) * es
        seen: set[tuple[int, ...]] = set()
        for offs, mask, raw in self._chunks(lay["address"], rank, 0):
            for d in range(rank):
                if offs[d] % cshape[d] or offs[d] >= dims[d]:
                    raise H5Error(f"{path}: misaligned chunk offset {offs}")
            if offs in seen:
                raise H5Error(f"{path}: duplicate chunk {offs}")
            seen.add(offs)
            if mask & ~1:
                raise H5Error(f"{path}: chunk {offs} unexpected filter mask {mask}")
            if fids == [1] and not (mask & 1):
                try:
                    data = zlib.decompress(raw)
                except zlib.error as exc:
                    raise H5Error(f"{path}: chunk {offs} inflate failed: {exc}") from exc
            else:
                data = raw
            if len(data) != chunk_bytes:
                raise H5Error(f"{path}: chunk {offs} holds {len(data)} bytes, expected {chunk_bytes}")
            yield offs, cshape, data
        need = _prod((dims[d] + cshape[d] - 1) // cshape[d] for d in range(rank))
        if len(seen) != need:
            raise H5Error(f"{path}: {len(seen)} chunks present, {need} required (no fill-value support)")

    def read_uint_le(self, path: str, size: int | None = None) -> tuple[dict, bytes]:
        """Return (info, little-endian bytes) of an unsigned/signed fixed-point dataset."""
        info, raw = self.read_raw(path)
        dt = info["dtype"]
        if dt["class"] != 0:
            raise H5Error(f"{path}: datatype class {dt['class']} is not fixed-point")
        if size is not None and dt["size"] != size:
            raise H5Error(f"{path}: element size {dt['size']} != {size}")
        if dt["big_endian"] and dt["size"] > 1:
            es = dt["size"]
            b = bytearray(len(raw))
            for i in range(es):
                b[i::es] = raw[es - 1 - i::es]
            raw = bytes(b)
        return info, raw

    def read_ints(self, path: str) -> list[int]:
        info, raw = self.read_uint_le(path)
        dt = info["dtype"]
        es = dt["size"]
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[es]
        if not dt["signed"]:
            code = code.upper()
        return list(struct.unpack(f"<{len(raw) // es}{code}", raw))

    def _chunks(self, node: int, rank: int, depth: int):
        if depth > 32:
            raise H5Error("chunk B-tree too deep")
        head = self._rd(node, 24)
        if head[:4] != b"TREE" or head[4] != 1:
            raise H5Error("missing raw-data chunk TREE node")
        level, used = head[5], struct.unpack_from("<H", head, 6)[0]
        ksize = 8 + 8 * (rank + 1)
        p = node + 24
        for _ in range(used):
            kb = self._rd(p, ksize + 8)
            csize, mask = struct.unpack_from("<II", kb, 0)
            offs = struct.unpack_from(f"<{rank + 1}Q", kb, 8)
            child = struct.unpack_from("<Q", kb, ksize)[0]
            p += ksize + 8
            if level > 0:
                yield from self._chunks(child, rank, depth + 1)
            else:
                if offs[rank] != 0:
                    raise H5Error("non-zero element-size offset in chunk key")
                yield tuple(offs[:rank]), mask, self._rd(child, csize)


def _place(out: bytearray, data: bytes, dims, cshape, offs, es: int) -> None:
    """Copy the in-extent part of one chunk into the row-major output buffer."""
    rank = len(dims)
    ext = [min(cshape[d], dims[d] - offs[d]) for d in range(rank)]
    if rank == 0:
        out[:es] = data[:es]
        return
    # strides in elements
    ostr = [1] * rank
    cstr = [1] * rank
    for d in range(rank - 2, -1, -1):
        ostr[d] = ostr[d + 1] * dims[d + 1]
        cstr[d] = cstr[d + 1] * cshape[d + 1]
    run = ext[-1] * es
    idx = [0] * (rank - 1)
    while True:
        src = sum(idx[d] * cstr[d] for d in range(rank - 1)) * es
        dst = (sum((offs[d] + idx[d]) * ostr[d] for d in range(rank - 1)) + offs[-1]) * es
        out[dst:dst + run] = data[src:src + run]
        d = rank - 2
        while d >= 0:
            idx[d] += 1
            if idx[d] < ext[d]:
                break
            idx[d] = 0
            d -= 1
        if d < 0:
            return


def _decode_link(b: bytes) -> tuple[str, int | None]:
    ver, flags = b[0], b[1]
    if ver != 1:
        raise H5Error(f"unsupported link message version {ver}")
    p = 2
    ltype = 0
    if flags & 0x08:
        ltype = b[p]
        p += 1
    if flags & 0x04:
        p += 8
    if flags & 0x10:
        p += 1
    lw = 1 << (flags & 0x03)
    nlen = int.from_bytes(b[p:p + lw], "little")
    p += lw
    name = b[p:p + nlen].decode("utf-8")
    p += nlen
    if ltype != 0:
        return name, None
    return name, struct.unpack_from("<Q", b, p)[0]


def _dataspace(b: bytes) -> list[int]:
    ver, nd = b[0], b[1]
    if ver == 1:
        p = 8
    elif ver == 2:
        p = 4
        if b[3] == 0:  # scalar
            return []
        if b[3] == 2:  # null
            return [0]
    else:
        raise H5Error(f"unsupported dataspace version {ver}")
    return list(struct.unpack_from(f"<{nd}Q", b, p))


def _layout(b: bytes) -> dict:
    ver = b[0]
    if ver == 3:
        cls = b[1]
        if cls == 2:
            nd = b[2]
            addr = struct.unpack_from("<Q", b, 3)[0]
            chunk = list(struct.unpack_from(f"<{nd}I", b, 11))
            return {"class": 2, "address": addr, "chunk": chunk}
        if cls == 1:
            addr, size = struct.unpack_from("<QQ", b, 2)
            return {"class": 1, "address": addr, "size": size}
        if cls == 0:
            size = struct.unpack_from("<H", b, 2)[0]
            return {"class": 0, "data": b[4:4 + size]}
        raise H5Error(f"unsupported layout class {cls}")
    if ver in (1, 2):
        nd, cls = b[1], b[2]
        if cls == 0:
            dims = list(struct.unpack_from(f"<{nd}I", b, 8))
            size = struct.unpack_from("<I", b, 8 + 4 * nd)[0]
            return {"class": 0, "data": b[12 + 4 * nd:12 + 4 * nd + size]}
        addr = struct.unpack_from("<Q", b, 8)[0]
        dims = list(struct.unpack_from(f"<{nd}I", b, 16))
        if cls == 2:
            return {"class": 2, "address": addr, "chunk": dims}
        return {"class": 1, "address": addr}
    raise H5Error(f"unsupported layout version {ver}")


def _filters(b: bytes) -> list[tuple[int, list[int]]]:
    ver, n = b[0], b[1]
    out = []
    if ver == 1:
        p = 8
        for _ in range(n):
            fid, nlen, _fl, nval = struct.unpack_from("<HHHH", b, p)
            p += 8 + ((nlen + 7) & ~7)
            vals = list(struct.unpack_from(f"<{nval}I", b, p))
            p += 4 * nval + (4 if nval % 2 else 0)
            out.append((fid, vals))
    elif ver == 2:
        p = 2
        for _ in range(n):
            fid = struct.unpack_from("<H", b, p)[0]
            p += 2
            nlen = 0
            if fid >= 256:
                nlen = struct.unpack_from("<H", b, p)[0]
                p += 2
            _fl, nval = struct.unpack_from("<HH", b, p)
            p += 4 + nlen
            vals = list(struct.unpack_from(f"<{nval}I", b, p))
            p += 4 * nval
            out.append((fid, vals))
    else:
        raise H5Error(f"unsupported filter pipeline version {ver}")
    return out


def _walk(h5: H5File, addr: int, prefix: str, depth: int = 0) -> None:
    if depth > 6:
        return
    try:
        links = h5.group_links(addr)
    except H5Error:
        try:
            info = h5.dataset_info(addr)
            print(f"{prefix}  dims={info['dims']} dtype={info['dtype']} layout={ {k: v for k, v in info['layout'].items() if k != 'data'} } filters={info['filters']}")
        except H5Error as exc:
            print(f"{prefix}  ? {exc}")
        return
    print(f"{prefix}/")
    for name in sorted(links):
        _walk(h5, links[name], f"{prefix}/{name}", depth + 1)


if __name__ == "__main__":  # debugging aid: list the tree of a file
    with open(sys.argv[1], "rb") as fh:
        f = H5File(fh.read())
    _walk(f, f.root if len(sys.argv) < 3 else f.resolve(sys.argv[2]), sys.argv[2] if len(sys.argv) > 2 else "")
