#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 reader for the CXIDB ID 13 per-shot pnCCD CXI files.

Scope (deliberately narrow; anything else raises H5Error):
  * superblock version 0 or 1, 8-byte offsets and lengths
  * version-1 object headers (with continuation blocks)
  * old-style symbol-table groups (TREE type 0 / SNOD / HEAP)
  * attributes v1 with fixed-length string or numeric payloads (used for the
    detector 'description' text)
  * datasets: dataspace v1/v2, fixed-point datatype, data layout v1/v2/v3
    chunked (v1 B-tree type 1) or contiguous, filter pipeline v1/v2 with the
    deflate filter (id 1) as the only filter
Each chunk is zlib-decompressed and placed by its B-tree chunk offsets; the
padded edge chunks are cropped to the dataset extent.
"""
from __future__ import annotations

import struct
import zlib

SIG = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF


class H5Error(ValueError):
    pass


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
        # root symbol table entry: name offset, object header address, ...
        self.root = struct.unpack_from("<Q", buf, p + 8)[0]

    # -- low level -------------------------------------------------------
    def _rd(self, addr: int, n: int) -> bytes:
        if addr == UNDEF or addr < 0 or addr + n > len(self.buf):
            raise H5Error(f"read out of range: addr={addr} n={n}")
        return self.buf[addr:addr + n]

    def messages(self, addr: int) -> list[tuple[int, bytes]]:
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
                mtype, msize, _flags = struct.unpack_from("<HHB", self.buf, p)
                body = self._rd(p + 8, msize)
                p += 8 + msize
                if mtype == 0x10:
                    caddr, clen = struct.unpack_from("<QQ", body, 0)
                    blocks.append((caddr, clen))
                out.append((mtype, body))
        if len(out) != nmsg:
            raise H5Error(f"object header at {addr}: {len(out)} of {nmsg} messages found")
        return out

    def _heap_name(self, heap_data: int, off: int) -> str:
        end = self.buf.index(b"\0", heap_data + off)
        return self.buf[heap_data + off:end].decode("ascii")

    def group_links(self, addr: int) -> dict[str, int]:
        st = [b for t, b in self.messages(addr) if t == 0x11]
        if len(st) != 1:
            raise H5Error(f"object at {addr} is not a symbol-table group")
        btree, heap = struct.unpack_from("<QQ", st[0], 0)
        h = self._rd(heap, 32)
        if h[:4] != b"HEAP":
            raise H5Error("missing HEAP signature")
        heap_data = struct.unpack_from("<Q", h, 24)[0]
        links: dict[str, int] = {}

        def walk(node: int) -> None:
            head = self._rd(node, 24)
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error("missing group TREE node")
            level, used = head[5], struct.unpack_from("<H", head, 6)[0]
            p = node + 24 + 8  # skip key 0
            for _ in range(used):
                child = struct.unpack_from("<Q", self.buf, p)[0]
                p += 16
                if level > 0:
                    walk(child)
                    continue
                sn = self._rd(child, 8)
                if sn[:4] != b"SNOD" or sn[4] != 1:
                    raise H5Error("missing SNOD v1")
                nsym = struct.unpack_from("<H", sn, 6)[0]
                q = child + 8
                for _k in range(nsym):
                    noff, ohdr, ctype = struct.unpack_from("<QQI", self.buf, q)
                    name = self._heap_name(heap_data, noff)
                    # cache type 2 = soft link (no object header); skip it
                    if ctype != 2:
                        links[name] = ohdr
                    q += 40

        walk(btree)
        return links

    def resolve(self, path: str) -> int:
        addr = self.root
        for part in [x for x in path.split("/") if x]:
            links = self.group_links(addr)
            if part not in links:
                raise H5Error(f"path component {part!r} not found in {path}")
            addr = links[part]
        return addr

    # -- attributes ------------------------------------------------------
    def attributes(self, addr: int) -> dict[str, object]:
        out: dict[str, object] = {}
        for t, b in self.messages(addr):
            if t != 0x0C:
                continue
            ver = b[0]
            if ver != 1:
                raise H5Error(f"unsupported attribute message version {ver}")
            nlen, tlen, slen = struct.unpack_from("<HHH", b, 2)
            pad8 = lambda n: (n + 7) & ~7  # noqa: E731
            p = 8
            name = b[p:p + nlen].split(b"\0")[0].decode("ascii")
            p += pad8(nlen)
            dt = b[p:p + tlen]
            p += pad8(tlen)
            ds = b[p:p + slen]
            p += pad8(slen)
            dims = _dataspace(ds)
            cls, size = dt[0] & 0x0F, struct.unpack_from("<I", dt, 4)[0]
            n = 1
            for d in dims:
                n *= d
            data = b[p:p + n * size]
            if cls == 3:  # fixed-length string
                out[name] = data.split(b"\0")[0].decode("latin-1").strip()
            else:
                out[name] = data
        return out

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
                raise H5Error(f"dataset at {addr} lacks {k} message")
        return info

    def read_contiguous(self, path: str) -> tuple[dict, bytes]:
        info = self.dataset_info(self.resolve(path))
        lay = info["layout"]
        if lay["class"] != 1 or info["filters"]:
            raise H5Error(f"{path}: not an unfiltered contiguous dataset")
        return info, self._rd(lay["address"], lay["size"])

    def read_string(self, path: str) -> str:
        info, raw = self.read_contiguous(path)
        if info["dtype"]["class"] != 3:
            raise H5Error(f"{path}: not a fixed-length string")
        return raw.split(b"\0")[0].decode("latin-1").strip()

    def read_int64_scalar(self, path: str) -> int:
        info, raw = self.read_contiguous(path)
        dt = info["dtype"]
        if not (dt["class"] == 0 and dt["size"] == 8 and not dt["big_endian"]):
            raise H5Error(f"{path}: not a little-endian 64-bit integer")
        return int.from_bytes(raw[:8], "little", signed=dt["signed"])

    def read_int16_2d(self, path: str, expect_dims: tuple[int, int],
                      expect_chunk: tuple[int, int] | None = None) -> bytes:
        """Return the little-endian int16 raster (row-major) of a 2-D dataset."""
        info = self.dataset_info(self.resolve(path))
        dims = tuple(info["dims"])
        dt = info["dtype"]
        if dims != expect_dims:
            raise H5Error(f"{path}: dims {dims} != {expect_dims}")
        if not (dt["class"] == 0 and dt["size"] == 2 and dt["signed"] and not dt["big_endian"]):
            raise H5Error(f"{path}: datatype is not little-endian signed int16: {dt}")
        lay = info["layout"]
        rows, cols = dims
        es = 2
        if lay["class"] == 1:
            if info["filters"]:
                raise H5Error(f"{path}: filters on contiguous layout")
            return self._rd(lay["address"], rows * cols * es)
        if lay["class"] != 2:
            raise H5Error(f"{path}: unsupported layout class {lay['class']}")
        filt = info["filters"]
        if [f[0] for f in filt] != [1]:
            raise H5Error(f"{path}: filter pipeline {filt} is not exactly [deflate]")
        cdims = lay["chunk"]
        if len(cdims) != 3 or cdims[2] != es:
            raise H5Error(f"{path}: chunk dims {cdims} not 2-D with element size 2")
        cr, cc = cdims[0], cdims[1]
        if expect_chunk is not None and (cr, cc) != expect_chunk:
            raise H5Error(f"{path}: chunk shape {(cr, cc)} != {expect_chunk}")
        out = bytearray(rows * cols * es)
        seen: set[tuple[int, int]] = set()
        for r0, c0, mask, raw in self._chunks(lay["address"], 2):
            if mask != 0:
                raise H5Error(f"{path}: chunk ({r0},{c0}) has filter mask {mask}")
            if r0 % cr or c0 % cc or r0 >= rows or c0 >= cols:
                raise H5Error(f"{path}: misaligned chunk offset ({r0},{c0})")
            if (r0, c0) in seen:
                raise H5Error(f"{path}: duplicate chunk ({r0},{c0})")
            seen.add((r0, c0))
            data = zlib.decompress(raw)
            if len(data) != cr * cc * es:
                raise H5Error(f"{path}: chunk ({r0},{c0}) inflates to {len(data)} bytes")
            nr = min(cr, rows - r0)
            nc = min(cc, cols - c0)
            for i in range(nr):
                src = i * cc * es
                dst = ((r0 + i) * cols + c0) * es
                out[dst:dst + nc * es] = data[src:src + nc * es]
        need = ((rows + cr - 1) // cr) * ((cols + cc - 1) // cc)
        if len(seen) != need:
            raise H5Error(f"{path}: {len(seen)} chunks present, {need} required (no fill-value support)")
        return bytes(out)

    def _chunks(self, node: int, rank: int):
        head = self._rd(node, 24)
        if head[:4] != b"TREE" or head[4] != 1:
            raise H5Error("missing raw-data chunk TREE node")
        level, used = head[5], struct.unpack_from("<H", head, 6)[0]
        ksize = 8 + 8 * (rank + 1)
        p = node + 24
        for _ in range(used):
            csize, mask = struct.unpack_from("<II", self.buf, p)
            offs = struct.unpack_from(f"<{rank + 1}Q", self.buf, p + 8)
            child = struct.unpack_from("<Q", self.buf, p + ksize)[0]
            p += ksize + 8
            if level > 0:
                yield from self._chunks(child, rank)
            else:
                if offs[rank] != 0:
                    raise H5Error("non-zero element-size offset in chunk key")
                yield offs[0], offs[1], mask, self._rd(child, csize)


def _dataspace(b: bytes) -> list[int]:
    ver, nd, flags = b[0], b[1], b[2]
    if ver == 1:
        p = 8
    elif ver == 2:
        p = 4
        if b[3] == 0:  # scalar
            return []
    else:
        raise H5Error(f"unsupported dataspace version {ver}")
    dims = list(struct.unpack_from(f"<{nd}Q", b, p))
    return dims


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
        return {"class": cls}
    if ver in (1, 2):
        nd, cls = b[1], b[2]
        if cls == 0:
            return {"class": 0}
        addr = struct.unpack_from("<Q", b, 8)[0]
        dims = list(struct.unpack_from(f"<{nd}I", b, 16))
        if cls == 2:
            return {"class": 2, "address": addr, "chunk": dims}
        return {"class": cls, "address": addr}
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
