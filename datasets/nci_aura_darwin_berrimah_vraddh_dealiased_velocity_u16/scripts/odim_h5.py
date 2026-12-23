#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the HDF5 subset used by ODIM_H5 polar
volumes. Copied from the accepted recipe fmi_opendata_fikor_pvol_phidp_u16
(scripts/odim_h5.py); the only change is that array-valued attributes (AURA
files carry e.g. how/rapic_DBZLVL[159], quality1/how/key_values[15]) are
returned as NonScalar placeholders instead of raising, since this recipe
never needs their values.

Scope (anything else raises H5Error):
- superblock version 0 at offset 0, 8-byte offsets and lengths
- version-1 object headers with continuation messages
- old-style symbol-table groups (v1 group B-tree type 0 + SNOD + local heap)
- attribute messages v1/v2/v3 with scalar or 1-element simple dataspaces and
  fixed-point, IEEE float or fixed-length string datatypes (multi-element
  attributes are skipped as NonScalar)
- datasets: dataspace v1/v2, fixed-point datatype, layout v3 chunked with a
  v1 raw-data chunk B-tree (type 1); filter pipeline v1/v2 consisting of
  exactly one deflate filter (id 1); edge chunks are cropped to the dataspace

The byte source is any object with read(addr, n) -> bytes and size; a plain
in-memory or mmap'ed file is wrapped by BytesSource.
"""
from __future__ import annotations

import struct
import zlib

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

MSG_DATASPACE = 0x0001
MSG_DATATYPE = 0x0003
MSG_LAYOUT = 0x0008
MSG_FILTERS = 0x000B
MSG_ATTRIBUTE = 0x000C
MSG_CONTINUATION = 0x0010
MSG_SYMBOL_TABLE = 0x0011

FILTER_DEFLATE = 1


class H5Error(ValueError):
    pass


class NonScalar:
    """Placeholder for array-valued attributes (e.g. AURA rapic_DBZLVL); their
    values are not needed by this recipe and are not decoded."""

    def __init__(self, kind, size, shape):
        self.kind, self.size, self.shape = kind, size, shape

    def __repr__(self):
        return f"NonScalar({self.kind}{self.size * 8}{list(self.shape)})"


class BytesSource:
    def __init__(self, raw):
        self.raw = raw
        self.size = len(raw)

    def read(self, addr: int, n: int) -> bytes:
        if addr < 0 or addr + n > self.size:
            raise H5Error(f"read {addr}+{n} outside file of {self.size} bytes")
        return bytes(self.raw[addr:addr + n])


class H5File:
    def __init__(self, src):
        self.src = src
        sb = src.read(0, 96)
        if sb[:8] != HDF5_SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        if sb[8] != 0:
            raise H5Error(f"unsupported superblock version {sb[8]}")
        if (sb[9], sb[10], sb[12], sb[13], sb[14]) != (0, 0, 0, 8, 8):
            raise H5Error("unexpected superblock v0 field values")
        base, _free, eof, _drv = struct.unpack_from("<4Q", sb, 24)
        if base != 0:
            raise H5Error(f"base address {base} != 0")
        if eof != src.size:
            raise H5Error(f"superblock end-of-file {eof} != file size {src.size}")
        _name, self.root_header, _cache, _res = struct.unpack_from("<QQII", sb, 56)
        self._msg_cache: dict[int, list] = {}

    def rd(self, addr: int, n: int) -> bytes:
        if addr == UNDEF:
            raise H5Error("undefined address dereferenced")
        return self.src.read(addr, n)

    # --------------------------------------------------------- object headers
    def messages(self, header: int) -> list[tuple[int, bytes]]:
        if header in self._msg_cache:
            return self._msg_cache[header]
        head = self.rd(header, 16)
        version, _r, count, _refs, size = struct.unpack_from("<BBHII", head, 0)
        if version != 1:
            raise H5Error(f"unsupported object header version {version} at {header}")
        pending = [(header + 16, size)]
        visited = {header}
        out: list[tuple[int, bytes]] = []
        seen = 0
        while pending:
            start, length = pending.pop(0)
            block = self.rd(start, length)
            cur = 0
            while cur + 8 <= length:
                mtype, msize, _flags = struct.unpack_from("<HHB", block, cur)
                payload = block[cur + 8:cur + 8 + msize]
                if len(payload) != msize:
                    raise H5Error("object header message exceeds its block")
                seen += 1
                if mtype == MSG_CONTINUATION:
                    caddr, clen = struct.unpack_from("<QQ", payload, 0)
                    if caddr in visited:
                        raise H5Error("object header continuation loop")
                    visited.add(caddr)
                    pending.append((caddr, clen))
                elif mtype != 0:
                    out.append((mtype, payload))
                cur += 8 + msize
        if seen != count:
            raise H5Error(f"object header message count {seen} != declared {count}")
        self._msg_cache[header] = out
        return out

    @staticmethod
    def single(msgs, mtype: int) -> bytes:
        found = [p for t, p in msgs if t == mtype]
        if len(found) != 1:
            raise H5Error(f"expected one message of type {mtype:#x}, found {len(found)}")
        return found[0]

    # ------------------------------------------------------------- attributes
    def attrs(self, header: int) -> dict:
        out = {}
        for mtype, p in self.messages(header):
            if mtype != MSG_ATTRIBUTE:
                continue
            name, value = decode_attribute(p)
            if name in out:
                raise H5Error(f"duplicate attribute {name!r}")
            out[name] = value
        return out

    # ------------------------------------------------------------------ groups
    def group_links(self, header: int) -> dict[str, int]:
        table = self.single(self.messages(header), MSG_SYMBOL_TABLE)
        btree, heap = struct.unpack_from("<QQ", table, 0)
        h = self.rd(heap, 32)
        if h[:4] != b"HEAP" or h[4] != 0:
            raise H5Error("bad local heap")
        dsize, _free, data_addr = struct.unpack_from("<QQQ", h, 8)
        heap_data = self.rd(data_addr, dsize)
        out: dict[str, int] = {}

        def visit(node: int, expected_level) -> None:
            hdr = self.rd(node, 24)
            if hdr[:4] != b"TREE" or hdr[4] != 0:
                raise H5Error("bad group B-tree node")
            level = hdr[5]
            if expected_level is not None and level != expected_level:
                raise H5Error("group B-tree level mismatch")
            used = struct.unpack_from("<H", hdr, 6)[0]
            body = self.rd(node + 24, 8 + 16 * used)
            for i in range(used):
                child = struct.unpack_from("<Q", body, 8 + 16 * i)[0]
                if level == 0:
                    sn = self.rd(child, 8)
                    if sn[:4] != b"SNOD" or sn[4] != 1:
                        raise H5Error("bad SNOD")
                    nsym = struct.unpack_from("<H", sn, 6)[0]
                    ents = self.rd(child + 8, 40 * nsym)
                    for j in range(nsym):
                        name_off, obj = struct.unpack_from("<QQ", ents, 40 * j)
                        end = heap_data.find(b"\0", name_off)
                        if end < 0:
                            raise H5Error("unterminated heap name")
                        name = heap_data[name_off:end].decode("ascii")
                        if name in out:
                            raise H5Error(f"duplicate group member {name!r}")
                        out[name] = obj
                else:
                    visit(child, level - 1)

        visit(btree, None)
        return out

    def resolve(self, path: str) -> int:
        header = self.root_header
        for part in [p for p in path.split("/") if p]:
            links = self.group_links(header)
            if part not in links:
                raise H5Error(f"missing HDF5 path component {part!r} in {path!r}")
            header = links[part]
        return header

    # ---------------------------------------------------------------- datasets
    def dataset_info(self, header: int) -> dict:
        msgs = self.messages(header)
        info = {
            "shape": decode_dataspace(self.single(msgs, MSG_DATASPACE)),
            "dtype": decode_datatype(self.single(msgs, MSG_DATATYPE)),
            "filters": decode_filters(self.single(msgs, MSG_FILTERS)),
        }
        lay = self.single(msgs, MSG_LAYOUT)
        if lay[0] != 3 or lay[1] != 2:
            raise H5Error(f"layout version/class {lay[0]}/{lay[1]} is not v3 chunked")
        rank = lay[2]
        info["chunk_btree"] = struct.unpack_from("<Q", lay, 3)[0]
        info["chunk_dims"] = struct.unpack_from(f"<{rank}I", lay, 11)
        return info

    def chunk_entries(self, btree: int, rank: int) -> list[tuple[int, int, tuple, int]]:
        key_size = 8 + 8 * rank
        out = []

        def visit(node: int, expected_level) -> None:
            hdr = self.rd(node, 24)
            if hdr[:4] != b"TREE" or hdr[4] != 1:
                raise H5Error("bad chunk B-tree node")
            level = hdr[5]
            if expected_level is not None and level != expected_level:
                raise H5Error("chunk B-tree level mismatch")
            used = struct.unpack_from("<H", hdr, 6)[0]
            body = self.rd(node + 24, used * (key_size + 8) + key_size)
            for i in range(used):
                pos = i * (key_size + 8)
                size, mask = struct.unpack_from("<II", body, pos)
                offs = struct.unpack_from(f"<{rank}Q", body, pos + 8)
                child = struct.unpack_from("<Q", body, pos + key_size)[0]
                if level == 0:
                    out.append((size, mask, offs, child))
                else:
                    visit(child, level - 1)

        visit(btree, None)
        return out

    def read_u16_2d(self, path: str) -> tuple[tuple[int, int], bytes]:
        """Row-major little-endian uint16 bytes of a deflate-chunked 2-D
        uint16 dataset, with edge chunks cropped to the dataspace."""
        info = self.dataset_info(self.resolve(path))
        shape = info["shape"]
        if len(shape) != 2:
            raise H5Error(f"{path}: rank {len(shape)} != 2")
        if info["dtype"] != ("uint", 2, "little"):
            raise H5Error(f"{path}: datatype {info['dtype']} is not uint16 LE")
        pipe = [fid for fid, _flags, _cd in info["filters"]]
        if pipe != [FILTER_DEFLATE]:
            raise H5Error(f"{path}: filter pipeline {info['filters']} is not deflate-only")
        cd = info["chunk_dims"]
        if len(cd) != 3 or cd[2] != 2:
            raise H5Error(f"{path}: chunk dims {cd} unexpected")
        rows, cols = shape
        cr, cc = cd[0], cd[1]
        expected = {(r, c) for r in range(0, rows, cr) for c in range(0, cols, cc)}
        out = bytearray(rows * cols * 2)
        got = set()
        for size, mask, offs, addr in self.chunk_entries(info["chunk_btree"], 3):
            if mask != 0:
                raise H5Error(f"{path}: chunk filter mask {mask} != 0")
            r0, c0, z = offs
            if z != 0 or (r0, c0) not in expected or (r0, c0) in got:
                raise H5Error(f"{path}: unexpected chunk offset {offs}")
            got.add((r0, c0))
            dec = zlib.decompressobj()
            raw = dec.decompress(self.rd(addr, size)) + dec.flush()
            if not dec.eof or dec.unused_data or len(raw) != cr * cc * 2:
                raise H5Error(f"{path}: chunk {offs} inflates to {len(raw)} bytes, expected {cr * cc * 2}")
            nr = min(cr, rows - r0)
            nc = min(cc, cols - c0)
            for i in range(nr):
                dst = ((r0 + i) * cols + c0) * 2
                out[dst:dst + nc * 2] = raw[i * cc * 2:i * cc * 2 + nc * 2]
        if got != expected:
            raise H5Error(f"{path}: {len(expected - got)} chunks missing")
        return (rows, cols), bytes(out)


def decode_dataspace(p: bytes) -> tuple[int, ...]:
    version, rank = p[0], p[1]
    if version == 1:
        pos = 8
    elif version == 2:
        if p[3] == 0:
            return ()
        pos = 4
    else:
        raise H5Error(f"unsupported dataspace version {version}")
    return tuple(struct.unpack_from(f"<{rank}Q", p, pos))


def decode_datatype(p: bytes) -> tuple[str, int, str]:
    cls = p[0] & 0x0F
    bits = p[1]
    size = struct.unpack_from("<I", p, 4)[0]
    order = "big" if bits & 0x01 else "little"
    if cls == 0:
        return ("int" if bits & 0x08 else "uint", size, order)
    if cls == 1:
        return ("float", size, order)
    if cls == 3:
        return ("string", size, "na")
    return (f"class{cls}", size, order)


def decode_attribute(p: bytes):
    version = p[0]
    name_size, dt_size, ds_size = struct.unpack_from("<HHH", p, 2)
    if version == 1:
        pad = lambda n: (n + 7) & ~7
        pos = 8
        name = p[pos:pos + name_size]
        pos += pad(name_size)
        dt = p[pos:pos + dt_size]
        pos += pad(dt_size)
        ds = p[pos:pos + ds_size]
        pos += pad(ds_size)
    elif version in (2, 3):
        pos = 8 if version == 2 else 9
        name = p[pos:pos + name_size]
        pos += name_size
        dt = p[pos:pos + dt_size]
        pos += dt_size
        ds = p[pos:pos + ds_size]
        pos += ds_size
    else:
        raise H5Error(f"unsupported attribute message version {version}")
    name = name.rstrip(b"\0").decode("ascii")
    shape = decode_dataspace(ds)
    n = 1
    for d in shape:
        n *= d
    kind, size, order = decode_datatype(dt)
    if n != 1:
        return name, NonScalar(kind, size, shape)
    data = p[pos:pos + size]
    if len(data) != size:
        raise H5Error(f"attribute {name!r} payload truncated")
    e = ">" if order == "big" else "<"
    if kind == "string":
        return name, data.split(b"\0", 1)[0].decode("ascii")
    if kind == "float" and size in (4, 8):
        return name, struct.unpack(e + ("f" if size == 4 else "d"), data)[0]
    if kind in ("int", "uint") and size in (1, 2, 4, 8):
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
        return name, struct.unpack(e + (code if kind == "int" else code.upper()), data)[0]
    raise H5Error(f"attribute {name!r} has unsupported datatype {kind}/{size}")


def decode_filters(p: bytes) -> list[tuple[int, int, tuple]]:
    version, count = p[0], p[1]
    out = []
    if version == 1:
        pos = 8
        for _ in range(count):
            fid, name_len, flags, nv = struct.unpack_from("<4H", p, pos)
            pos += 8 + ((name_len + 7) & ~7)
            vals = struct.unpack_from(f"<{nv}I", p, pos)
            pos += 4 * nv + (4 if nv % 2 else 0)
            out.append((fid, flags, vals))
    elif version == 2:
        pos = 2
        for _ in range(count):
            fid = struct.unpack_from("<H", p, pos)[0]
            pos += 2
            name_len = 0
            if fid >= 256:
                name_len = struct.unpack_from("<H", p, pos)[0]
                pos += 2
            flags, nv = struct.unpack_from("<HH", p, pos)
            pos += 4 + name_len
            vals = struct.unpack_from(f"<{nv}I", p, pos)
            pos += 4 * nv
            out.append((fid, flags, vals))
    else:
        raise H5Error(f"unsupported filter pipeline version {version}")
    if pos > len(p):
        raise H5Error("filter pipeline message truncated")
    return out
