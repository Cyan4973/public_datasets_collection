#!/usr/bin/env python3
"""Pure-stdlib reader for the CXIDB ID 217 X-ray diffraction HDF5 files.

Scope is exactly the structure of ``R0xxStageN.h5`` (written by MATLAB's
HDF5 1.8 library):

* superblock version 0, 8-byte offsets/lengths, base address 0, EOF == size
* symbol-table root group (v1 B-tree node type 0, local heap, SNOD v1)
* version-1 object headers (continuation messages followed)
* three root datasets: DetAllType, EvtAllType, EngAllType
* dataspace message v1/v2; datatype class 0 (fixed point, LE) or class 1
  (IEEE float, LE); data layout message v3 class 1 (contiguous); no filters

DetAllType must be signed 16-bit little-endian, full precision, with HDF5
(C-order) shape (32, 185, 388, N): the shot index is the fastest axis, so the
value of pixel p in shot k is element p*N + k. EvtAllType / EngAllType must hold
N values ((N,), (1,N) or (N,1)) with 4-byte elements. Anything else raises H5Error.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

SIGNATURE = b"\x89HDF\r\n\x1a\n"
DET_NAME = "DetAllType"
AUX_NAMES = ("EvtAllType", "EngAllType")
CSPAD_SHAPE = (32, 185, 388)
PIXELS = 32 * 185 * 388  # 2,296,960
SHOT_BYTES = PIXELS * 2  # 4,593,920

MSG_NIL, MSG_DATASPACE, MSG_DATATYPE = 0x0000, 0x0001, 0x0003
MSG_FILL_OLD, MSG_FILL, MSG_LAYOUT, MSG_FILTER = 0x0004, 0x0005, 0x0008, 0x000B
MSG_ATTRIBUTE, MSG_MTIME_OLD, MSG_CONTINUATION = 0x000C, 0x000E, 0x0010
MSG_SYMBOL_TABLE, MSG_MTIME = 0x0011, 0x0012
ALLOWED = {MSG_NIL, MSG_DATASPACE, MSG_DATATYPE, MSG_FILL_OLD, MSG_FILL, MSG_LAYOUT,
           MSG_ATTRIBUTE, MSG_MTIME_OLD, MSG_CONTINUATION, MSG_MTIME}


class H5Error(ValueError):
    pass


@dataclass
class DSet:
    name: str
    shape: tuple
    dclass: int          # 0 fixed point, 1 float
    signed: bool
    size: int            # element size in bytes
    address: int
    nbytes: int

    @property
    def kind(self) -> str:
        if self.dclass == 1:
            return {4: "f", 8: "d"}[self.size]
        return {1: "b", 2: "h", 4: "i", 8: "q"}[self.size] if self.signed else \
               {1: "B", 2: "H", 4: "I", 8: "Q"}[self.size]


class Reader:
    """``buf`` may be bytes, bytearray, mmap, or a header prefix plus ``file_size``."""

    def __init__(self, buf, file_size: int | None = None):
        self.buf = buf
        self.avail = len(buf)
        self.size = len(buf) if file_size is None else file_size

    def read(self, addr: int, n: int) -> bytes:
        if addr < 0 or n < 0 or addr + n > self.avail:
            raise H5Error(f"read [{addr},{addr + n}) outside available {self.avail} bytes")
        return bytes(self.buf[addr:addr + n])

    def superblock(self):
        h = self.read(0, 96)
        if h[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature")
        if tuple(h[8:12]) != (0, 0, 0, 0) or h[13] != 8 or h[14] != 8:
            raise H5Error(f"unsupported superblock versions/sizes {tuple(h[8:16])}")
        base, _free, eof, _drv = struct.unpack_from("<4Q", h, 24)
        if base != 0:
            raise H5Error("nonzero base address")
        if eof != self.size:
            raise H5Error(f"superblock EOF {eof} != file size {self.size}")
        _no, root_oh, cache, _r = struct.unpack_from("<QQII", h, 56)
        if cache != 1:
            raise H5Error("root entry lacks symbol-table scratch pad")
        btree, heap = struct.unpack_from("<QQ", h, 80)
        return root_oh, btree, heap

    def messages(self, addr: int):
        ver, _r, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", self.read(addr, 16), 0)
        if ver != 1:
            raise H5Error(f"object header v{ver} at {addr}")
        blocks, out, seen = [(addr + 16, hsize)], [], set()
        while blocks and len(out) < nmsgs:
            start, size = blocks.pop(0)
            if (start, size) in seen:
                raise H5Error("continuation loop")
            seen.add((start, size))
            blk = self.read(start, size)
            pos = 0
            while pos + 8 <= size and len(out) < nmsgs:
                mtype, msize, mflags = struct.unpack_from("<HHB", blk, pos)
                body = blk[pos + 8:pos + 8 + msize]
                if len(body) != msize:
                    raise H5Error("truncated header message")
                out.append((mtype, mflags, body))
                if mtype == MSG_CONTINUATION:
                    blocks.append(struct.unpack_from("<QQ", body, 0))
                pos += 8 + msize
        if len(out) != nmsgs:
            raise H5Error(f"object header at {addr}: {len(out)} of {nmsgs} messages")
        return out

    def root_links(self, btree: int, heap: int) -> dict:
        hh = self.read(heap, 32)
        if hh[:4] != b"HEAP" or hh[4] != 0:
            raise H5Error("bad local heap")
        dsize, _free, daddr = struct.unpack_from("<QQQ", hh, 8)
        hd = self.read(daddr, dsize)
        links = {}

        def walk(node, depth):
            if depth > 8:
                raise H5Error("group B-tree too deep")
            head = self.read(node, 24)
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error("bad group B-tree node")
            level, used = head[5], struct.unpack_from("<H", head, 6)[0]
            body = self.read(node + 24, (2 * used + 1) * 8)
            for i in range(used):
                child = struct.unpack_from("<Q", body, 8 + 16 * i)[0]
                if level:
                    walk(child, depth + 1)
                    continue
                sn = self.read(child, 8)
                if sn[:4] != b"SNOD" or sn[4] != 1:
                    raise H5Error("bad SNOD")
                nsym = struct.unpack_from("<H", sn, 6)[0]
                tab = self.read(child + 8, 40 * nsym)
                for k in range(nsym):
                    noff, oh, _c, _r = struct.unpack_from("<QQII", tab, 40 * k)
                    end = hd.find(b"\0", noff)
                    if end < 0:
                        raise H5Error("unterminated link name")
                    name = hd[noff:end].decode("ascii")
                    if name in links:
                        raise H5Error(f"duplicate link {name}")
                    links[name] = oh

        walk(btree, 0)
        return links

    def dataset(self, name: str, addr: int) -> DSet:
        shape = dtype = layout = None
        for mtype, mflags, body in self.messages(addr):
            if mflags & 0x02:
                raise H5Error("shared header messages unsupported")
            if mtype not in ALLOWED:
                raise H5Error(f"unexpected message {mtype:#06x} in {name}")
            if mtype == MSG_DATASPACE:
                shape = parse_dataspace(body)
            elif mtype == MSG_DATATYPE:
                dtype = parse_datatype(body)
            elif mtype == MSG_LAYOUT:
                if body[0] != 3 or body[1] != 1:
                    raise H5Error(f"{name}: layout v{body[0]} class {body[1]} is not v3 contiguous")
                layout = struct.unpack_from("<QQ", body, 2)
        if shape is None or dtype is None or layout is None:
            raise H5Error(f"{name}: missing dataspace/datatype/layout")
        dclass, signed, size = dtype
        n = 1
        for d in shape:
            n *= d
        if layout[1] != n * size:
            raise H5Error(f"{name}: contiguous size {layout[1]} != {n}*{size}")
        if layout[0] + layout[1] > self.size:
            raise H5Error(f"{name}: data [{layout[0]},+{layout[1]}) beyond EOF {self.size}")
        return DSet(name, shape, dclass, signed, size, layout[0], layout[1])


def parse_dataspace(b: bytes) -> tuple:
    ver, rank, flags = b[0], b[1], b[2]
    if ver == 1:
        pos = 8
        if flags & 0x02:
            raise H5Error("dataspace permutation unsupported")
    elif ver == 2:
        pos = 4
        if b[3] != 1:
            raise H5Error("dataspace not simple")
    else:
        raise H5Error(f"dataspace v{ver}")
    return tuple(struct.unpack_from(f"<{rank}Q", b, pos))


def parse_datatype(b: bytes):
    dclass, ver = b[0] & 0x0F, b[0] >> 4
    if ver not in (1, 2, 3):
        raise H5Error(f"datatype v{ver}")
    bits0 = b[1]
    size = struct.unpack_from("<I", b, 4)[0]
    if dclass == 0:
        if bits0 & 0x07 or bits0 & 0xF0 or b[2] or b[3]:
            raise H5Error(f"fixed-point flags {bits0:#x} (need little-endian, no padding)")
        off, prec = struct.unpack_from("<HH", b, 8)
        if off != 0 or prec != 8 * size or size not in (1, 2, 4, 8):
            raise H5Error(f"fixed-point offset/precision {off}/{prec} size {size}")
        return 0, bool(bits0 & 0x08), size
    if dclass == 1:
        if bits0 & 0x41 or size not in (4, 8):
            raise H5Error("float datatype not little-endian 4/8 bytes")
        return 1, True, size
    raise H5Error(f"datatype class {dclass}")


@dataclass
class Layout:
    shots: int
    det: DSet
    aux: dict          # name -> DSet
    links: list


def parse_layout(buf, file_size: int | None = None, pixel_shape: tuple = CSPAD_SHAPE) -> Layout:
    """Parse the header structures. ``buf`` may be only a prefix of the file."""
    r = Reader(buf, file_size)
    root_oh, btree, heap = r.superblock()
    stab = [b for t, _f, b in r.messages(root_oh) if t == MSG_SYMBOL_TABLE]
    if len(stab) != 1 or struct.unpack_from("<QQ", stab[0], 0) != (btree, heap):
        raise H5Error("root symbol-table message missing or inconsistent")
    links = r.root_links(btree, heap)
    if sorted(links) != sorted((DET_NAME,) + AUX_NAMES):
        raise H5Error(f"root links {sorted(links)} != DetAllType/EvtAllType/EngAllType")
    det = r.dataset(DET_NAME, links[DET_NAME])
    if det.dclass != 0 or not det.signed or det.size != 2:
        raise H5Error("DetAllType is not signed 16-bit little-endian fixed point")
    if len(det.shape) != len(pixel_shape) + 1 or det.shape[:-1] != tuple(pixel_shape) or det.shape[-1] < 1:
        raise H5Error(f"DetAllType shape {det.shape} is not {tuple(pixel_shape)} + (N,)")
    n = det.shape[-1]
    aux = {}
    for name in AUX_NAMES:
        d = r.dataset(name, links[name])
        if d.shape not in ((n,), (1, n), (n, 1)) or d.size != 4:
            raise H5Error(f"{name}: shape {d.shape} size {d.size}, expected ({n},)/(1,{n}) x 4 bytes")
        aux[name] = d
    # The three contiguous blocks must not overlap and must end exactly at EOF.
    blocks = sorted([(det.address, det.nbytes)] + [(d.address, d.nbytes) for d in aux.values()])
    for (a0, n0), (a1, _n1) in zip(blocks, blocks[1:]):
        if a0 + n0 > a1:
            raise H5Error("overlapping data blocks")
    if blocks[-1][0] + blocks[-1][1] != r.size:
        raise H5Error(f"last data block ends at {blocks[-1][0] + blocks[-1][1]} != EOF {r.size}")
    if det.address > 65536:
        raise H5Error(f"DetAllType data address {det.address} unexpectedly far from header")
    return Layout(n, det, aux, sorted(links))
