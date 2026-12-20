#!/usr/bin/env python3
"""Synthetic HDF5 writer for self-testing isis_h5.py and the run validators.

Adapted from datasets/cxidb_13_lcls_amo_pnccd_spi_frames_i16/scripts/synth_h5.py.
Writes the structural subset of an ISIS NeXus raw file: superblock v0, v1
object headers, symbol-table groups (TREE/SNOD/HEAP), plus optionally a
version-2 object header ("OHDR") group holding compact Link messages and a v2
dataset header; contiguous scalars; N-D fixed-point datasets chunked with a
v1 B-tree (type 1, two levels, leaves deliberately out of order), a
deflate-only filter pipeline, partial edge chunks padded with garbage, and
optionally one chunk stored uncompressed with filter mask bit 0 set.
"""
from __future__ import annotations

import itertools
import struct
import zlib

UNDEF = 0xFFFFFFFFFFFFFFFF


def _pad8(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 8)


def _dtype_fixed(size: int, signed: bool, big: bool = False) -> bytes:
    bits = (0x08 if signed else 0) | (0x01 if big else 0)
    return struct.pack("<BBBBIHH", 0x10, bits, 0, 0, size, 0, 8 * size)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\0" * 96)  # superblock placeholder

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def ohdr(self, msgs: list[tuple[int, bytes]], v2: bool = False) -> int:
        if v2:
            body = b""
            for t, b in msgs:
                body += struct.pack("<BHB", t, len(b), 0) + b
            body += struct.pack("<BHB", 0, 0, 0)  # NIL gap message
            hdr = b"OHDR" + struct.pack("<BB", 2, 0x02) + struct.pack("<I", len(body))
            return self.alloc(hdr + body + b"\0\0\0\0")  # checksum not verified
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

    def group_v2(self, children: dict[str, int]) -> int:
        msgs = [(0x02, struct.pack("<BBQQ", 0, 0, UNDEF, UNDEF))]
        for n in sorted(children):
            nb = n.encode()
            msgs.append((0x06, struct.pack("<BBB", 1, 0x00, len(nb)) + nb + struct.pack("<Q", children[n])))
        return self.ohdr(msgs, v2=True)

    def scalar(self, value: int, size: int, signed: bool) -> int:
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
        addr = self.alloc(struct.pack("<" + (code if signed else code.upper()), value))
        dspace = struct.pack("<BBBx4xQ", 1, 1, 0, 1)
        layout = struct.pack("<BBQQ", 3, 1, addr, size)
        return self.ohdr([(0x01, dspace), (0x03, _dtype_fixed(size, signed)), (0x08, layout)])

    def chunked(self, dims: tuple[int, ...], values: list[int], cshape: tuple[int, ...], size: int,
                signed: bool, raw_chunk: int | None = None, v2: bool = False, big: bool = False) -> int:
        rank = len(dims)
        code = {1: "b", 2: "h", 4: "i", 8: "q"}[size]
        code = code if signed else code.upper()
        endian = ">" if big else "<"
        strides = [1] * rank
        for d in range(rank - 2, -1, -1):
            strides[d] = strides[d + 1] * dims[d + 1]
        keys = []
        starts = [range(0, dims[d], cshape[d]) for d in range(rank)]
        for n, offs in enumerate(itertools.product(*starts)):
            chunk = bytearray()
            for idx in itertools.product(*[range(c) for c in cshape]):
                pos = [offs[d] + idx[d] for d in range(rank)]
                if all(pos[d] < dims[d] for d in range(rank)):
                    v = values[sum(pos[d] * strides[d] for d in range(rank))]
                else:
                    v = 0x5A  # garbage padding in edge chunks
                chunk += struct.pack(endian + code, v)
            if raw_chunk is not None and n == raw_chunk:
                stored, mask = bytes(chunk), 1
            else:
                stored, mask = zlib.compress(bytes(chunk), 6), 0
            addr = self.alloc(stored)
            keys.append((offs, len(stored), mask, addr))
        keys = keys[1::2] + keys[0::2]  # out-of-order leaves

        def key(sz, mask, offs):
            return struct.pack(f"<II{rank + 1}Q", sz, mask, *offs, 0)

        end = tuple([dims[0]] + [0] * (rank - 1))

        def node(level, entries):
            body = b"".join(key(sz, mk, offs) + struct.pack("<Q", ch) for (offs, sz, mk, ch) in entries)
            body += key(0, 0, end)
            return self.alloc(b"TREE" + struct.pack("<BBHQQ", 1, level, len(entries), UNDEF, UNDEF) + body)

        if len(keys) > 2:
            half = len(keys) // 2
            parents = [(lv[0][0], 0, 0, node(0, lv)) for lv in (keys[:half], keys[half:])]
            btree = node(1, parents)
        else:
            btree = node(0, keys)
        dspace = struct.pack(f"<BBBx4x{rank}Q", 1, rank, 0, *dims)
        layout = struct.pack(f"<BBBQ{rank + 1}I", 3, 2, rank + 1, btree, *cshape, size)
        fp = struct.pack("<BB6x", 1, 1) + struct.pack("<HHHH", 1, 0, 1, 1) + struct.pack("<I", 6) + b"\0" * 4
        return self.ohdr([(0x01, dspace), (0x03, _dtype_fixed(size, signed, big)), (0x08, layout), (0x0B, fp)], v2=v2)

    def finish(self, root: int) -> bytes:
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0])
                       + struct.pack("<HHI", 4, 16, 0)
                       + struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
                       + struct.pack("<QQII16x", 0, root, 1, 0))
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def make_run(event_id: list[int], frame_sizes: list[int], n_spec: int, first_spec: int, n_tof: int,
             hist: list[int], *, total_counts: int | None = None, events_v2: bool = False,
             with_events: bool = True, event_chunk: int = 7, spec_chunk: int = 3) -> bytes:
    """A miniature ISIS raw file: /raw_data_1/{detector_1,detector_1_events}."""
    w = Writer()
    idx, acc = [], 0
    for s in frame_sizes:
        idx.append(acc)
        acc += s
    det = {
        "counts": w.chunked((1, n_spec, n_tof), hist, (1, spec_chunk, n_tof), 4, True),
        "spectrum_index": w.chunked((n_spec,), list(range(first_spec, first_spec + n_spec)), (n_spec,), 4, True),
    }
    raw = {"detector_1": w.group(det)}
    if with_events:
        ev = {
            "event_id": w.chunked((len(event_id),), event_id, (event_chunk,), 4, False, raw_chunk=1, v2=events_v2),
            "event_index": w.chunked((len(idx),), idx, (len(idx),), 8, False),
            "total_counts": w.scalar(len(event_id) if total_counts is None else total_counts, 8, False),
        }
        raw["detector_1_events"] = w.group_v2(ev) if events_v2 else w.group(ev)
    root = w.group({"raw_data_1": w.group(raw)})
    return w.finish(root)
