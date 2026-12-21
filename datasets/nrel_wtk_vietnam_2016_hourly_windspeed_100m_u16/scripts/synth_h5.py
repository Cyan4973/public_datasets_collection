#!/usr/bin/env python3
"""Synthetic HDF5 writer used only by selftest.py.

Reproduces the structural subset of the NREL WIND Toolkit wtk_vietnam_2016.h5
file: superblock v0, v1 object headers, a symbol-table root group
(TREE/SNOD/HEAP), a contiguous fixed-length string dataset (time_index), a
*chunked* float32 [n, 2] dataset (coordinates, chunk [k, 2]), and 2-D uint16
datasets chunked [cr, cc] with a version-1 chunk B-tree (type 1) of
configurable fan-out, so small files get three or more levels. Leaves and
nodes are stored out of raster order and chunk data is allocated in shuffled
order with gaps, so arithmetic offsets would be wrong. No filter pipeline.
Attributes: fill_value (int32 scalar), scale_factor (float64 scalar) and units
(variable-length string in a global heap collection). Edge chunks are padded
with zeros like h5py does.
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
    def _attr(name, dt, payload):
        nm = name.encode() + b"\0"
        ds = struct.pack("<BBBx4x", 1, 0, 0)
        return (0x0C, struct.pack("<BxHHH", 1, len(nm), len(dt), len(ds))
                + _pad8(nm) + _pad8(dt) + _pad8(ds) + payload)

    @classmethod
    def attr_int(cls, name, value):
        dt = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 4, 0, 32)
        return cls._attr(name, dt, struct.pack("<i", value))

    @classmethod
    def attr_f64(cls, name, value):
        dt = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x3F, 0, 8, 0, 64, 52, 11, 0, 52, 1023)
        return cls._attr(name, dt, struct.pack("<d", value))

    @classmethod
    def attr_vlen_str(cls, name, heap_addr, index, length):
        base = struct.pack("<BBBBI", 0x13, 0, 0, 0, 1)
        dt = struct.pack("<BBBBI", 0x19, 0x01, 0, 0, 16) + base
        return cls._attr(name, dt, struct.pack("<IQI", length, heap_addr, index))

    def string_vec(self, strings, width):
        raw = b"".join(s.encode().ljust(width, b"\0") for s in strings)
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, len(strings))
        dtype = struct.pack("<BBBBI", 0x13, 0x01, 0, 0, width)
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def _btree(self, origins_addrs, cr, cc, elem, end, fanout, rng):
        """Build a version-1 chunk B-tree bottom-up; return the root address."""
        csize = cr * cc * elem

        def key(sz, r0, c0):
            return struct.pack("<IIQQQ", sz, 0, r0, c0, 0)

        # level-0 entries: (first_origin, size, child_addr)
        entries = [((r0, c0), csize, addr) for (r0, c0), addr in origins_addrs]
        level = 0
        while True:
            groups = [entries[i:i + fanout] for i in range(0, len(entries), fanout)]
            nodes = [None] * len(groups)
            order = list(range(len(groups)))
            rng.shuffle(order)  # allocate nodes out of order
            for gi in order:
                g = groups[gi]
                right = groups[gi + 1][0][0] if gi + 1 < len(groups) else end
                body = b"".join(key(sz, *o) + struct.pack("<Q", ch) for (o, sz, ch) in g)
                body += key(0, *right)
                nodes[gi] = self.alloc(b"TREE" + struct.pack("<BBHQQ", 1, level, len(g), UNDEF, UNDEF)
                                       + body, gap=rng.randrange(0, 24))
            if len(nodes) == 1:
                return nodes[0]
            entries = [(g[0][0], csize, nodes[gi]) for gi, g in enumerate(groups)]
            level += 1

    def chunked2d(self, rows, cols, values, cr, cc, code, attrs, seed=7, fanout=4):
        """values: row-major list; code: struct code ('H' uint16, 'f' float32)."""
        rng = random.Random(seed)
        elem = struct.calcsize(code)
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
                    chunk += struct.pack("<" + code, v)
            addrs[(r0, c0)] = self.alloc(bytes(chunk), gap=rng.randrange(0, 40))
        end = (-(-rows // cr) * cr, 0)
        btree = self._btree([(o, addrs[o]) for o in origins], cr, cc, elem, end, fanout, rng)
        dspace = struct.pack("<BBBx4xQQ", 1, 2, 0, rows, cols)
        if code == "H":
            dtype = struct.pack("<BBBBIHH", 0x10, 0x00, 0, 0, 2, 0, 16)
        elif code == "f":
            dtype = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x1F, 0, 4, 0, 32, 23, 8, 0, 23, 127)
        else:
            raise ValueError(code)
        layout = struct.pack("<BBBQIII", 3, 2, 3, btree, cr, cc, elem)
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)] + attrs)

    def finish(self, root):
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_file(rows, cols, ws_values, other_values, cr, cc, times, coords, coord_chunk,
              scale=100.0, fill=65535, units=b"m s-1"):
    w = Writer()
    heap = w.gheap([units])
    attrs = [w.attr_int("fill_value", fill), w.attr_f64("scale_factor", scale),
             w.attr_vlen_str("units", heap, 1, len(units))]
    flat_coords = [x for pair in coords for x in pair]
    members = {
        "time_index": w.string_vec(times, 25),
        "coordinates": w.chunked2d(cols, 2, flat_coords, coord_chunk, 2, "f", [], seed=5, fanout=3),
        "winddirection_100m": w.chunked2d(rows, cols, other_values, cr, cc, "H", attrs, seed=3),
        "windspeed_100m": w.chunked2d(rows, cols, ws_values, cr, cc, "H", attrs, seed=11),
    }
    root = w.group(members)
    return w.finish(root)
