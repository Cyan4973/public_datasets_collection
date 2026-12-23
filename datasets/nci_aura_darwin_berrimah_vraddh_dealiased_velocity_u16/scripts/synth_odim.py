#!/usr/bin/env python3
"""Synthetic ODIM_H5-like HDF5 writer for self-testing odim_h5.py / phidp.py.

Writes the structural subset seen in FMI PVOL files: superblock v0, v1 object
headers (optionally split with a continuation message), symbol-table groups
whose members are spread over two SNOD nodes, v1 attribute messages (fixed
string, IEEE double, int64), and 2-D uint16 datasets chunked with a two-level
v1 B-tree (leaves out of order), a deflate-only filter pipeline, and partial
edge chunks padded with garbage. Optional knobs produce invalid variants
(shuffle filter, big-endian datatype) that the reader must reject.
"""
from __future__ import annotations

import itertools
import struct
import zlib

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 8)


def _dt_fixed(size: int, signed: bool, big: bool = False) -> bytes:
    bits = (0x08 if signed else 0) | (0x01 if big else 0)
    return struct.pack("<BBBBIHH", 0x10, bits, 0, 0, size, 0, 8 * size)


def _dt_double() -> bytes:
    return struct.pack("<BBBBIHHBBBBI", 0x11, 0x20, 63, 0, 8, 0, 64, 52, 11, 0, 52, 1023)


def _dt_string(n: int) -> bytes:
    return struct.pack("<BBBBI", 0x13, 0, 0, 0, n)


SCALAR_DS = struct.pack("<BBBx4x", 1, 0, 0)


def attr_msg(name: str, value) -> bytes:
    if isinstance(value, str):
        data = value.encode() + b"\0"
        dt = _dt_string(len(data))
    elif isinstance(value, float):
        data = struct.pack("<d", value)
        dt = _dt_double()
    else:
        data = struct.pack("<q", value)
        dt = _dt_fixed(8, True)
    nb = name.encode() + b"\0"
    return (struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(SCALAR_DS))
            + _pad8(nb) + _pad8(dt) + _pad8(SCALAR_DS) + data)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\0" * 96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def ohdr(self, msgs: list[tuple[int, bytes]], split: bool = False) -> int:
        def enc(ms):
            body = b""
            for t, b in ms:
                b = _pad8(b)
                body += struct.pack("<HHB3x", t, len(b), 0) + b
            return body

        if split and len(msgs) >= 2:
            half = len(msgs) // 2
            tail = enc(msgs[half:])
            caddr = self.alloc(tail)
            head = enc(msgs[:half] + [(0x10, struct.pack("<QQ", caddr, len(tail)))])
            count = len(msgs) + 1
        else:
            head = enc(msgs)
            count = len(msgs)
        return self.alloc(struct.pack("<BBHII4x", 1, 0, count, 1, len(head)) + head)

    def group(self, children: dict[str, int], attrs: dict | None = None, split: bool = False) -> int:
        names = sorted(children)
        heap = b"\0" * 8
        offs = {}
        for n in names:
            offs[n] = len(heap)
            heap += _pad8(n.encode() + b"\0")
        heap_data = self.alloc(heap)
        heap_addr = self.alloc(b"HEAP" + struct.pack("<B3xQQQ", 0, len(heap), UNDEF, heap_data))
        parts = [names[: (len(names) + 1) // 2], names[(len(names) + 1) // 2:]]
        parts = [p for p in parts if p]
        snods = []
        for p in parts:
            ents = b"".join(struct.pack("<QQII16x", offs[n], children[n], 0, 0) for n in p)
            snods.append((self.alloc(b"SNOD" + struct.pack("<BBH", 1, 0, len(p)) + ents), offs[p[-1]]))
        body = struct.pack("<Q", 0)
        for addr, key in snods:
            body += struct.pack("<QQ", addr, key)
        tree = self.alloc(b"TREE" + struct.pack("<BBHQQ", 0, 0, len(snods), UNDEF, UNDEF) + body)
        msgs = [(0x11, struct.pack("<QQ", tree, heap_addr))]
        for k, v in (attrs or {}).items():
            msgs.append((0x0C, attr_msg(k, v)))
        return self.ohdr(msgs, split=split)

    def _empty_group(self, attrs: dict, split: bool = False) -> int:
        heap_data = self.alloc(b"\0" * 8)
        heap_addr = self.alloc(b"HEAP" + struct.pack("<B3xQQQ", 0, 8, UNDEF, heap_data))
        tree = self.alloc(b"TREE" + struct.pack("<BBHQQ", 0, 0, 0, UNDEF, UNDEF) + struct.pack("<Q", 0))
        msgs = [(0x11, struct.pack("<QQ", tree, heap_addr))]
        msgs += [(0x0C, attr_msg(k, v)) for k, v in attrs.items()]
        return self.ohdr(msgs, split=split)

    def chunked_u16(self, dims: tuple[int, int], values: list[int], cshape: tuple[int, int],
                    shuffle: bool = False, big: bool = False) -> int:
        rows, cols = dims
        keys = []
        for r0, c0 in itertools.product(range(0, rows, cshape[0]), range(0, cols, cshape[1])):
            chunk = bytearray()
            for i, j in itertools.product(range(cshape[0]), range(cshape[1])):
                r, c = r0 + i, c0 + j
                v = values[r * cols + c] if r < rows and c < cols else 0xA5A5
                chunk += struct.pack(">H" if big else "<H", v)
            stored = zlib.compress(bytes(chunk), 6)
            keys.append(((r0, c0, 0), len(stored), self.alloc(stored)))
        keys = keys[1::2] + keys[0::2]

        def key(sz, offs):
            return struct.pack("<II3Q", sz, 0, *offs)

        def node(level, entries):
            body = b"".join(key(sz, offs) + struct.pack("<Q", ch) for (offs, sz, ch) in entries)
            body += key(0, (rows, 0, 0))
            return self.alloc(b"TREE" + struct.pack("<BBHQQ", 1, level, len(entries), UNDEF, UNDEF) + body)

        if len(keys) > 2:
            half = len(keys) // 2
            parents = [(lv[0][0], 0, node(0, lv)) for lv in (keys[:half], keys[half:])]
            btree = node(1, parents)
        else:
            btree = node(0, keys)
        dspace = struct.pack("<BBBx4x2Q", 1, 2, 0, rows, cols)
        layout = struct.pack("<BBBQ3I", 3, 2, 3, btree, cshape[0], cshape[1], 2)
        filters = [(1, (6,))]
        if shuffle:
            filters = [(2, (2,))] + filters
        fp = struct.pack("<BB6x", 1, len(filters))
        for fid, cd in filters:
            fp += struct.pack("<HHHH", fid, 0, 1, len(cd)) + struct.pack(f"<{len(cd)}I", *cd)
            if len(cd) % 2:
                fp += b"\0" * 4
        msgs = [(0x01, dspace), (0x03, _dt_fixed(2, False, big)), (0x08, layout), (0x0B, fp),
                (0x0C, attr_msg("CLASS", "IMAGE"))]
        return self.ohdr(msgs, split=True)

    def finish(self, root: int) -> bytes:
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_volume(sweeps, phidp_values, *, phidp_index=None, gain=0.005493331705679495,
                cshape=(4, 6), shuffle=False, big=False, source="WMO:02933,RAD:FI46,NOD:fikor") -> bytes:
    """sweeps: list of (elangle, nrays, nbins); phidp_values: one flat list per sweep."""
    w = Writer()
    root = {
        "what": w._empty_group({"object": "SCAN", "source": source, "version": "H5rad 2.3",
                                "date": "20230807", "time": "001500"}),
        "where": w._empty_group({"lat": 60.1, "lon": 21.6, "height": 61.0}),
    }
    for i, (el, nrays, nbins) in enumerate(sweeps, start=1):
        pidx = (phidp_index or {}).get(i, 3)
        members = {
            "where": w._empty_group({"elangle": el, "nrays": nrays, "nbins": nbins, "rscale": 500.0}, split=True),
            "what": w._empty_group({"product": "SCAN"}),
        }
        for k in range(1, 5):
            if k == pidx:
                q, g, vals = "PHIDP", gain, phidp_values[i - 1]
            else:
                q, g, vals = f"Q{k}", 0.01, [(r * 7 + k) % 65536 for r in range(nrays * nbins)]
            mw = w._empty_group({"gain": g, "nodata": 65535.0, "offset": -g, "quantity": q, "undetect": 0.0})
            data = w.chunked_u16((nrays, nbins), vals, cshape, shuffle=shuffle and k == pidx,
                                 big=big and k == pidx)
            members[f"data{k}"] = w.group({"data": data, "what": mw})
        root[f"dataset{i}"] = w.group(members)
    return w.finish(w.group(root))
