#!/usr/bin/env python3
"""Synthetic HDF5 writer used only by selftest.py.

Reproduces the structural subset of the NSRDB vietnam_2016.h5 file: superblock
v0, v1 object headers, symbol-table root group (TREE/SNOD/HEAP), a contiguous
fixed-length string dataset (time_index), a contiguous float32 [n, 2] dataset
(coordinates), and 2-D int16 datasets chunked [cr, cc] with a version-1 chunk
B-tree (type 1, two levels, leaves deliberately stored out of raster order and
chunk data allocated in shuffled order with gaps, so arithmetic offsets would
be wrong), no filter pipeline, and attributes scale_factor (int32 scalar) and
unit (variable-length string stored in a global heap collection). Edge chunks
are padded with zeros like h5py does for the time edge.
"""
from __future__ import annotations

import random
import struct

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 8)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\0" * 96)

    def alloc(self, data: bytes, gap: int = 0) -> int:
        self.buf += b"\xEE" * gap
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def ohdr(self, msgs):
        body = b""
        for t, b in msgs:
            b = _pad8(b)
            body += struct.pack("<HHB3x", t, len(b), 0) + b
        hdr = struct.pack("<BBHII4x", 1, 0, len(msgs), 1, len(body))
        return self.alloc(hdr + body)

    def group(self, children):
        names = sorted(children)
        heap = b"\0" * 8
        offs = {}
        for n in names:
            offs[n] = len(heap)
            heap += _pad8(n.encode() + b"\0")
        heap_data = self.alloc(heap)
        heap_addr = self.alloc(b"HEAP" + struct.pack("<B3xQQQ", 0, len(heap), UNDEF, heap_data))
        ents = b"".join(struct.pack("<QQII16x", offs[n], children[n], 0, 0) for n in names)
        snod = self.alloc(b"SNOD" + struct.pack("<BBH", 1, 0, len(names)) + ents)
        tree = self.alloc(b"TREE" + struct.pack("<BBHQQ", 0, 0, 1, UNDEF, UNDEF)
                          + struct.pack("<QQQ", 0, snod, offs[names[-1]]))
        return self.ohdr([(0x11, struct.pack("<QQ", tree, heap_addr))])

    def gheap(self, objects):
        body = b""
        for i, obj in enumerate(objects, 1):
            body += struct.pack("<HHIQ", i, 1, 0, len(obj)) + _pad8(obj)
        body += struct.pack("<HHIQ", 0, 0, 0, 0)
        size = 16 + len(body)
        return self.alloc(b"GCOL" + struct.pack("<B3xQ", 1, size) + body)

    @staticmethod
    def attr_int(name, value):
        nm = name.encode() + b"\0"
        dt = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 4, 0, 32)
        ds = struct.pack("<BBBx4x", 1, 0, 0)
        return (0x0C, struct.pack("<BxHHH", 1, len(nm), len(dt), len(ds))
                + _pad8(nm) + _pad8(dt) + _pad8(ds) + struct.pack("<i", value))

    @staticmethod
    def attr_vlen_str(name, heap_addr, index, length):
        nm = name.encode() + b"\0"
        base = struct.pack("<BBBBI", 0x13, 0, 0, 0, 1)
        dt = struct.pack("<BBBBI", 0x19, 0x01, 0, 0, 16) + base
        ds = struct.pack("<BBBx4x", 1, 0, 0)
        return (0x0C, struct.pack("<BxHHH", 1, len(nm), len(dt), len(ds))
                + _pad8(nm) + _pad8(dt) + _pad8(ds) + struct.pack("<IQI", length, heap_addr, index))

    def string_vec(self, strings, width):
        raw = b"".join(s.encode().ljust(width, b"\0") for s in strings)
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, len(strings))
        dtype = struct.pack("<BBBBI", 0x13, 0x01, 0, 0, width)
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def f32_pairs(self, pairs):
        raw = b"".join(struct.pack("<ff", a, b) for a, b in pairs)
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4xQQ", 1, 2, 0, len(pairs), 2)
        dtype = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x1F, 0, 4, 0, 32, 23, 8, 0, 23, 127)
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def int16_chunked(self, rows, cols, values, cr, cc, unit_heap, seed=7, scale=1):
        rng = random.Random(seed)
        origins = [(r0, c0) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
        alloc_order = origins[:]
        rng.shuffle(alloc_order)
        addrs = {}
        for (r0, c0) in alloc_order:
            chunk = bytearray()
            for i in range(cr):
                for j in range(cc):
                    r, c = r0 + i, c0 + j
                    v = values[r * cols + c] if (r < rows and c < cols) else 0
                    chunk += struct.pack("<h", v)
            addrs[(r0, c0)] = self.alloc(bytes(chunk), gap=rng.randrange(0, 40))
        keys = [(r0, c0, cr * cc * 2, addrs[(r0, c0)]) for (r0, c0) in origins]

        def key(sz, r0, c0):
            return struct.pack("<IIQQQ", sz, 0, r0, c0, 0)

        def node(level, entries, last):
            body = b"".join(key(sz, r0, c0) + struct.pack("<Q", ch) for (r0, c0, sz, ch) in entries)
            body += key(0, *last)
            return self.alloc(b"TREE" + struct.pack("<BBHQQ", 1, level, len(entries), UNDEF, UNDEF) + body)

        end = (rows, 0)
        third = max(1, len(keys) // 3)
        groups = [keys[i:i + third] for i in range(0, len(keys), third)]
        leaf_nodes = []
        for g in reversed(groups):  # allocate leaves in reverse order
            leaf_nodes.append((g[0][0], g[0][1], 0, node(0, g, end)))
        leaf_nodes.reverse()
        btree = node(1, leaf_nodes, end)
        dspace = struct.pack("<BBBx4xQQ", 1, 2, 0, rows, cols)
        dtype = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 2, 0, 16)
        layout = struct.pack("<BBBQIII", 3, 2, 3, btree, cr, cc, 2)
        heap_addr, idx, ln = unit_heap
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout),
                          self.attr_int("scale_factor", scale),
                          self.attr_vlen_str("unit", heap_addr, idx, ln)])

    def finish(self, root):
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_file(rows, cols, ghi_values, other_values, cr, cc, times, coords, scale=1):
    w = Writer()
    heap = w.gheap([b"W/m2"])
    members = {
        "time_index": w.string_vec(times, 25),
        "coordinates": w.f32_pairs(coords),
        "dni": w.int16_chunked(rows, cols, other_values, cr, cc, (heap, 1, 4), seed=3),
        "ghi": w.int16_chunked(rows, cols, ghi_values, cr, cc, (heap, 1, 4), seed=11, scale=scale),
    }
    root = w.group(members)
    return w.finish(root)
