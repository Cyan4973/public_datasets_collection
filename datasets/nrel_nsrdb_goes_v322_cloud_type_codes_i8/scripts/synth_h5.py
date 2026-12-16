#!/usr/bin/env python3
"""Synthetic HDF5 writer used only by selftest.py.

Reproduces the structural subset of NSRDB GOES nsrdb_2010.h5 that the recipe
reads: superblock v0, v1 object headers, symbol-table root group
(TREE/SNOD/HEAP), a contiguous fixed-length string dataset (time_index), a
contiguous version-1 compound dataset (meta: latitude f32, longitude f32,
elevation i16, timezone i16, country S36, state S31, county S51; 130-byte
rows), and 2-D int8 datasets chunked [cr, cc] (layout element size 1) with a
version-1 chunk B-tree (type 1, two levels, leaves allocated in reverse order
and chunk data allocated in shuffled order with gaps, so arithmetic offsets
would be wrong), no filter pipeline, float64 attributes scale_factor,
psm_scale_factor, physical_min, physical_max and fixed-length string
attributes psm_units, units, data_source. Edge chunks are zero padded.
"""
from __future__ import annotations

import random
import struct

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 8)


F64 = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x3F, 0, 8, 0, 64, 52, 11, 0, 52, 1023)
F32 = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x1F, 0, 4, 0, 32, 23, 8, 0, 23, 127)
I16 = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 2, 0, 16)
I8 = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 1, 0, 8)


def fstr(n):
    return struct.pack("<BBBBI", 0x13, 0x01, 0, 0, n)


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

    @staticmethod
    def attr(name, dt, value_bytes):
        nm = name.encode() + b"\0"
        ds = struct.pack("<BBBx4x", 1, 0, 0)
        return (0x0C, struct.pack("<BxHHH", 1, len(nm), len(dt), len(ds))
                + _pad8(nm) + _pad8(dt) + _pad8(ds) + value_bytes)

    def attr_f64(self, name, v):
        return self.attr(name, F64, struct.pack("<d", v))

    def attr_str(self, name, s):
        raw = s.encode()
        return self.attr(name, fstr(len(raw)), raw)

    def string_vec(self, strings, width):
        raw = b"".join(s.encode().ljust(width, b"\0") for s in strings)
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, len(strings))
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, fstr(width)), (0x08, layout)])

    def meta_table(self, rows):
        members = [("latitude", 0, F32), ("longitude", 4, F32), ("elevation", 8, I16),
                   ("timezone", 10, I16), ("country", 12, fstr(36)), ("state", 48, fstr(31)),
                   ("county", 79, fstr(51))]
        dt = struct.pack("<BBBBI", 0x16, len(members), 0, 0, 130)
        for name, off, sub in members:
            dt += _pad8(name.encode() + b"\0") + struct.pack("<IB3xII16x", off, 0, 0, 0) + sub
        raw = b""
        for lat, lon, elev, tz, country in rows:
            raw += (struct.pack("<ffhh", lat, lon, elev, tz) + country.encode().ljust(36, b"\0")
                    + b"st".ljust(31, b"\0") + b"co".ljust(51, b"\0"))
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, len(rows))
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, dt), (0x08, layout)])

    def int8_chunked(self, rows, cols, values, cr, cc, attrs, seed=7):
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
                    chunk += struct.pack("<b", v)
            addrs[(r0, c0)] = self.alloc(bytes(chunk), gap=rng.randrange(0, 40))
        keys = [(r0, c0, cr * cc, addrs[(r0, c0)]) for (r0, c0) in origins]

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
        layout = struct.pack("<BBBQIII", 3, 2, 3, btree, cr, cc, 1)
        return self.ohdr([(0x01, dspace), (0x03, I8), (0x08, layout)] + attrs)

    def finish(self, root):
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_file(rows, cols, ct_values, other_values, cr, cc, times, meta_rows, psm_units,
              scale=1.0, data_source="UW-GOES"):
    w = Writer()

    def attrs(src):
        return [w.attr_f64("scale_factor", scale), w.attr_f64("psm_scale_factor", 1.0),
                w.attr_f64("physical_min", -15.0), w.attr_f64("physical_max", 12.0),
                w.attr_str("psm_units", psm_units), w.attr_str("units", psm_units),
                w.attr_str("data_source", src)]

    members = {
        "time_index": w.string_vec(times, 25),
        "meta": w.meta_table(meta_rows),
        "cloud_fill_flag": w.int8_chunked(rows, cols, other_values, cr, cc, attrs("decoy"), seed=3),
        "cloud_type": w.int8_chunked(rows, cols, ct_values, cr, cc, attrs(data_source), seed=11),
    }
    root = w.group(members)
    return w.finish(root)
