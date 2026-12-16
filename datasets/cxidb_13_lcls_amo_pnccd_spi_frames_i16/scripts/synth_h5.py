#!/usr/bin/env python3
"""Synthetic HDF5 writer for self-testing cxi_h5.py.

Writes the same structural subset that the CXIDB ID 13 files use: superblock
v0, v1 object headers, symbol-table groups (TREE/SNOD/HEAP), fixed-length
string datasets (contiguous) and a 2-D int16 dataset chunked with a v1 B-tree
(type 1, optionally two levels, keys deliberately stored out of raster order)
and a deflate-only filter pipeline (optionally deflate+shuffle to test
rejection). Edge chunks are zero/garbage padded like HDF5 does.
"""
from __future__ import annotations

import struct
import zlib

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 8)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\0" * 96)  # superblock placeholder

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def ohdr(self, msgs: list[tuple[int, bytes]]) -> int:
        body = b""
        for t, b in msgs:
            b = _pad8(b)
            body += struct.pack("<HHB3x", t, len(b), 0) + b
        hdr = struct.pack("<BBHII4x", 1, 0, len(msgs), 1, len(body))
        return self.alloc(hdr + body)

    def group(self, children: dict[str, int]) -> int:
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

    def string_ds(self, text: str) -> int:
        raw = text.encode() + b"\0"
        addr = self.alloc(raw)
        dspace = struct.pack("<BBBx4x", 1, 0, 0)
        dtype = struct.pack("<BBBBI", 0x13, 0, 0, 0, len(raw))
        layout = struct.pack("<BBQQ", 3, 1, addr, len(raw))
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def int64_ds(self, value: int) -> int:
        addr = self.alloc(struct.pack("<q", value))
        dspace = struct.pack("<BBBx4x", 1, 0, 0)
        dtype = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 8, 0, 64)
        layout = struct.pack("<BBQQ", 3, 1, addr, 8)
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def f64_vec(self, values: list[float]) -> int:
        addr = self.alloc(struct.pack(f"<{len(values)}d", *values))
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, len(values))
        dtype = struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 0x3F, 0, 8, 0, 64, 52, 11, 0, 52, 1023)
        layout = struct.pack("<BBQQ", 3, 1, addr, 8 * len(values))
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout)])

    def int16_chunked(self, rows: int, cols: int, values: list[int], cr: int, cc: int,
                      shuffle: bool = False, two_level: bool = True) -> int:
        keys = []
        for r0 in range(0, rows, cr):
            for c0 in range(0, cols, cc):
                chunk = bytearray()
                for i in range(cr):
                    for j in range(cc):
                        r, c = r0 + i, c0 + j
                        v = values[r * cols + c] if (r < rows and c < cols) else 0x7A5A
                        chunk += struct.pack("<h", v if v < 32768 else v - 65536)
                comp = zlib.compress(bytes(chunk), 6)
                addr = self.alloc(comp)
                keys.append((r0, c0, len(comp), addr))
        # store leaves out of raster order to test offset-based placement
        keys = keys[1::2] + keys[0::2]

        def key(sz, r0, c0):
            return struct.pack("<IIQQQ", sz, 0, r0, c0, 0)

        def node(level, entries, last):
            body = b"".join(key(sz, r0, c0) + struct.pack("<Q", ch) for (r0, c0, sz, ch) in entries)
            body += key(0, *last)
            return self.alloc(b"TREE" + struct.pack("<BBHQQ", 1, level, len(entries), UNDEF, UNDEF) + body)

        end = (rows, 0)
        if two_level and len(keys) > 2:
            half = len(keys) // 2
            leaves = [keys[:half], keys[half:]]
            parents = []
            for lv in leaves:
                parents.append((lv[0][0], lv[0][1], 0, node(0, lv, end)))
            btree = node(1, parents, end)
        else:
            btree = node(0, keys, end)
        dspace = struct.pack("<BBBx4xQQ", 1, 2, 0, rows, cols)
        dtype = struct.pack("<BBBBIHH", 0x10, 0x08, 0, 0, 2, 0, 16)
        layout = struct.pack("<BBBQIII", 3, 2, 3, btree, cr, cc, 2)
        filt = [(1, [6])] if not shuffle else [(2, [2]), (1, [6])]
        fp = struct.pack("<BB6x", 1, len(filt))
        for fid, vals in filt:
            fp += struct.pack("<HHHH", fid, 0, 1, len(vals)) + struct.pack(f"<{len(vals)}I", *vals)
            if len(vals) % 2:
                fp += b"\0" * 4
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0B, fp)])

    def finish(self, root: int) -> bytes:
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_cxi(rows: int, cols: int, halves: dict[int, list[int]], descriptions: dict[int, str],
             cr: int = 64, cc: int = 128, shuffle: bool = False, sample: str = "T4 bacteriophage",
             sums: dict[int, int] | None = None) -> bytes:
    w = Writer()
    dets = {}
    for k, desc in descriptions.items():
        members = {"description": w.string_ds(desc)}
        if k in halves:
            members["data"] = w.int16_chunked(rows, cols, halves[k], cr, cc, shuffle=shuffle)
            members["corner_position"] = w.f64_vec([0.038, 0.039, 0.777])
            members["data_sum"] = w.int64_ds(sums[k] if sums and k in sums else sum(
                v if v < 32768 else v - 65536 for v in halves[k]))
        dets[f"detector_{k}"] = w.group(members)
    instr = w.group(dets)
    samp = w.group({"name": w.string_ds(sample)})
    entry = w.group({"instrument_1": instr, "sample_1": samp,
                     "start_time": w.string_ds("2010-06-18T19:24:42-0700")})
    root = w.group({"entry_1": entry})
    return w.finish(root)
