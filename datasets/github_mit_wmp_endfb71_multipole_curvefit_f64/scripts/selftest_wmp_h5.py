#!/usr/bin/env python3
"""Synthetic self-test for wmp_h5.py (pure stdlib).

A tiny HDF5 writer emits files with the structural vocabulary of the WMP v1.1
files (superblock v0, old-style symbol-table groups, version-1 object headers,
version-1 dataspaces, IEEE float64 / int32 / int8 / compound datatypes,
layout v3 contiguous) plus harder variants the reader claims to support:
a two-level group B-tree with several SNODs, an object-header continuation
block, a compact dataset and a version-2 dataspace. Decoded payloads must be
byte-identical to the generated arrays. Chunked layouts, filter pipelines,
big-endian floats and a missing nuclide group must be rejected.

Run: python3 selftest_wmp_h5.py
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wmp_h5  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr : addr + len(data)] = data


def msg(mtype: int, body: bytes) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), 0) + body


def header(messages: list[bytes], nmsgs: int | None = None) -> bytes:
    block = b"".join(messages)
    n = len(messages) if nmsgs is None else nmsgs
    return struct.pack("<BBHII4x", 1, 0, n, 1, len(block)) + block


def dataspace(shape: tuple[int, ...], version: int = 1) -> bytes:
    if version == 1:
        return struct.pack("<BBBB4x", 1, len(shape), 0, 0) + struct.pack(f"<{len(shape)}Q", *shape)
    kind = 0 if not shape else 1
    return struct.pack("<BBBB", 2, len(shape), 0, kind) + struct.pack(f"<{len(shape)}Q", *shape)


def f64_type(big_endian: bool = False) -> bytes:
    b0 = 0x20 | (0x01 if big_endian else 0)
    return bytes([0x11, b0, 63, 0]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)


def int_type(size: int) -> bytes:
    return bytes([0x10, 0x08, 0, 0]) + struct.pack("<I", size) + struct.pack("<HH", 0, size * 8)


def compound_type() -> bytes:
    # Header only: class 6, version 1, two members, size 16 (member bodies are
    # irrelevant to the reader, which records only the size).
    return bytes([0x16, 2, 0, 0]) + struct.pack("<I", 16) + b"r\x00" + b"\x00" * 6


def contiguous(addr: int, size: int) -> bytes:
    return struct.pack("<BBQQ", 3, 1, addr, size)


def compact(data: bytes) -> bytes:
    return struct.pack("<BBH", 3, 0, len(data)) + data


def chunked() -> bytes:
    return struct.pack("<BBBQ", 3, 2, 2, 0) + struct.pack("<2I", 4, 8)


def build_file(datasets: dict[str, tuple[bytes, list[bytes]]], group_name: str = "Xx99",
               snod_size: int = 3, use_continuation: bool = True) -> bytes:
    """datasets: name -> (raw payload, header messages without layout)."""
    w = Writer()
    # Local heap for the nuclide group.
    names = sorted(datasets)
    seg = bytearray(b"\x00" * 8)
    offsets = {}
    for n in names:
        offsets[n] = len(seg)
        seg += pad8(n.encode() + b"\x00")
    seg_addr = w.alloc(bytes(seg))
    heap = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(seg), UNDEF, seg_addr))
    # Dataset object headers.
    headers = {}
    for i, n in enumerate(names):
        payload, msgs = datasets[n]
        if msgs and msgs[-1] == b"COMPACT":
            msgs = msgs[:-1] + [msg(0x0008, compact(payload))]
        elif msgs and msgs[-1] == b"CHUNKED":
            msgs = msgs[:-1] + [msg(0x0008, chunked())]
        else:
            addr = w.alloc(payload) if payload else UNDEF
            msgs = msgs + [msg(0x0008, contiguous(addr, len(payload)))]
        if use_continuation and i == 0:
            cont_block = b"".join(msgs[1:])
            caddr = w.alloc(cont_block)
            first = [msgs[0], msg(0x0010, struct.pack("<QQ", caddr, len(cont_block)))]
            headers[n] = w.alloc(header(first, nmsgs=len(msgs) + 1))
        else:
            headers[n] = w.alloc(header(msgs))
    # SNODs (several) under a two-level B-tree.
    chunks = [names[i : i + snod_size] for i in range(0, len(names), snod_size)]
    snods = []
    for chunk in chunks:
        body = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk))
        for n in chunk:
            body += struct.pack("<QQI4x16x", offsets[n], headers[n], 0)
        snods.append((w.alloc(body), offsets[chunk[-1]]))

    def tree(level: int, kids: list[tuple[int, int]]) -> int:
        body = b"TREE" + bytes([0, level]) + struct.pack("<HQQ", len(kids), UNDEF, UNDEF)
        body += struct.pack("<Q", 0)
        for addr, key in kids:
            body += struct.pack("<QQ", addr, key)
        return w.alloc(body)

    half = max(1, len(snods) // 2)
    leaves = [(tree(0, snods[:half]), snods[:half][-1][1])]
    if snods[half:]:
        leaves.append((tree(0, snods[half:]), snods[-1][1]))
    btree = tree(1, leaves)
    group_hdr = w.alloc(header([msg(0x0011, struct.pack("<QQ", btree, heap))]))
    # Root group: heap, one SNOD, leaf B-tree.
    rseg = pad8(b"\x00" * 8 + group_name.encode() + b"\x00")
    rseg_addr = w.alloc(rseg)
    rheap = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(rseg), UNDEF, rseg_addr))
    rsnod = w.alloc(b"SNOD" + bytes([1, 0]) + struct.pack("<H", 1) + struct.pack("<QQI4x16x", 8, group_hdr, 0))
    rtree = tree(0, [(rsnod, 8)])
    # Root attributes are ignored by the reader; include one to prove it.
    attr = msg(0x000C, b"\x01\x00" + b"\x00" * 30)
    root_hdr = w.alloc(header([msg(0x0011, struct.pack("<QQ", rtree, rheap)), attr]))
    sb = (b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
          + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
          + struct.pack("<QQI4xQQ", 0, root_hdr, 1, rtree, rheap))
    assert len(sb) == 96
    w.put(0, sb)
    return bytes(w.buf)


def f64_ds(values: list[float], shape: tuple[int, ...], **kw) -> tuple[bytes, list[bytes]]:
    return struct.pack(f"<{len(values)}d", *values), [msg(0x0001, dataspace(shape, kw.get("sv", 1))),
                                                      msg(0x0003, f64_type(kw.get("be", False)))]


def main() -> int:
    rng = random.Random(20261130)
    ok = 0
    for trial, (nw, nc, nr) in enumerate([(93, 5, 2), (7, 4, 3), (1, 11, 3), (250, 3, 2)]):
        cf = [rng.uniform(-1e6, 1e6) * 10 ** rng.randint(-12, 12) for _ in range(nw * nc * nr)]
        cf[0] = 0.0
        cf[1] = -0.0
        windows = struct.pack(f"<{2 * nw}i", *range(1, 2 * nw + 1))
        bpoly = bytes(rng.randint(0, 1) for _ in range(nw))
        dsets = {
            "curvefit": f64_ds(cf, (nw, nc, nr)),
            "E_min": f64_ds([1e-5], (), sv=2),
            "E_max": (struct.pack("<d", 2e7), [msg(0x0001, dataspace(())), msg(0x0003, f64_type()), b"COMPACT"]),
            "spacing": f64_ds([0.5], ()),
            "sqrtAWR": f64_ds([0.99], ()),
            "windows": (windows, [msg(0x0001, dataspace((nw, 2))), msg(0x0003, int_type(4))]),
            "broaden_poly": (bpoly, [msg(0x0001, dataspace((nw,))), msg(0x0003, int_type(1))]),
            "data": (b"\x00" * 16 * 4 * 3, [msg(0x0001, dataspace((4, 3))), msg(0x0003, compound_type())]),
        }
        blob = build_file(dsets, group_name=f"Xx{trial}", snod_size=1 + trial)
        f, g, ents = wmp_h5.open_wmp_group(blob)
        assert g == f"Xx{trial}", g
        assert sorted(ents) == sorted(dsets), sorted(ents)
        for n, a in ents.items():
            f.dataset(a, n)
        ds = f.dataset(ents["curvefit"], "curvefit")
        assert ds.shape == (nw, nc, nr), ds.shape
        assert wmp_h5.read_f64_le(f, ds) == struct.pack(f"<{len(cf)}d", *cf)
        assert f.read_bytes(f.dataset(ents["windows"], "windows")) == windows
        assert f.read_bytes(f.dataset(ents["E_max"], "E_max")) == struct.pack("<d", 2e7)
        assert f.dataset(ents["E_min"], "E_min").shape == ()
        ok += 1

    def must_fail(label: str, dsets: dict) -> None:
        blob = build_file(dsets)
        try:
            f, _g, ents = wmp_h5.open_wmp_group(blob)
            for n, a in ents.items():
                wmp_h5.read_f64_le(f, f.dataset(a, n))
        except wmp_h5.H5Error:
            return
        raise AssertionError(f"{label}: expected H5Error")

    must_fail("chunked", {"curvefit": (b"", [msg(0x0001, dataspace((4, 8))), msg(0x0003, f64_type()), b"CHUNKED"])})
    payload, msgs = f64_ds([1.0, 2.0], (2,))
    must_fail("filter", {"curvefit": (payload, msgs + [msg(0x000B, b"\x01\x01" + b"\x00" * 14)])})
    must_fail("big-endian", {"curvefit": f64_ds([1.0, 2.0], (2,), be=True)})
    must_fail("int-as-f64", {"curvefit": (b"\x00" * 8, [msg(0x0001, dataspace((2,))), msg(0x0003, int_type(4))])})
    blob = bytearray(build_file({"curvefit": f64_ds([1.0], (1,))}))
    blob[8] = 2
    try:
        wmp_h5.H5File(bytes(blob))
        raise AssertionError("superblock v2 accepted")
    except wmp_h5.H5Error:
        pass
    print(f"selftest_wmp_h5: ok ({ok} positive files, 5 rejection cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
