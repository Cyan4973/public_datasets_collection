#!/usr/bin/env python3
"""Self-test for h5walk.py on hand-assembled synthetic HDF5 files.

The writer below emits the same old-style structures the ExoMolOP TauREx
files use (superblock v0, symbol-table root group with a v1 B-tree and two
SNOD nodes, v1 object headers with a continuation block, contiguous v3
layout, vlen strings in a global heap, a fixed-string 'units' attribute) and
checks that the walker reads back exactly what was written. It also checks
that chunked layouts, filter pipelines, big-endian floats, truncated buffers
and wrong end-of-file addresses are detected.

Run: python3 -I scripts/selftest_h5walk.py
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5walk  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 8)


def msg(mtype: int, payload: bytes, flags: int = 0) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", mtype, len(payload), flags) + payload


def dataspace(dims) -> bytes:
    return struct.pack("<BBBx4x", 1, len(dims), 0) + b"".join(struct.pack("<Q", d) for d in dims)


def f64_type(big_endian: bool = False) -> bytes:
    bits0 = 0x20 | (1 if big_endian else 0)
    return bytes([0x11, bits0, 0x3F, 0x00]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)


def vlen_str_type() -> bytes:
    base = bytes([0x10, 0, 0, 0]) + struct.pack("<I", 1) + struct.pack("<HH", 0, 8)
    return bytes([0x19, 0x01, 0x01, 0x00]) + struct.pack("<I", 16) + base


def fixed_str_type(n: int) -> bytes:
    return bytes([0x13, 0, 0, 0]) + struct.pack("<I", n)


def contiguous(addr: int, size: int) -> bytes:
    return struct.pack("<BBQQ", 3, 1, addr, size)


def chunked() -> bytes:
    return struct.pack("<BBBQ", 3, 2, 2, 1234) + struct.pack("<II", 4, 8)


def attribute(name: str, text: str) -> bytes:
    nm = name.encode() + b"\0"
    dt = fixed_str_type(len(text))
    ds = struct.pack("<BBBx4x", 1, 0, 0)  # scalar via rank 0 (v1)
    return struct.pack("<BxHHH", 1, len(nm), len(dt), len(ds)) + pad8(nm) + pad8(dt) + pad8(ds) + text.encode()


def object_header(messages: list[bytes]) -> bytes:
    body = b"".join(messages)
    return struct.pack("<BxHII4x", 1, len(messages), 1, len(body)) + body


class Builder:
    def __init__(self) -> None:
        self.buf = bytearray(96)  # superblock placeholder

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def reserve(self, size: int) -> int:
        return self.alloc(b"\0" * size)

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr : addr + len(data)] = data


def make_file(variant: str = "ok"):
    b = Builder()
    p = [10.0 ** (k - 5) for k in range(3)]
    t = [100.0, 200.0, 300.0, 400.0]
    nbin = 5
    xs = [((i + 1) * 1.234567890123e-25) * (1 + 1e-9 * j) for i in range(len(p) * len(t)) for j in range(nbin)]
    xs[3] = 0.0

    # global heap with two vlen strings
    strings = [b"CH4", b"12C-1H4__YT34to10"]
    objs = b""
    for k, s in enumerate(strings, 1):
        objs += struct.pack("<HH4xQ", k, 1, len(s)) + pad8(s)
    gcol_size = 16 + len(objs) + 16
    gcol = b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", gcol_size) + objs + struct.pack("<HH4xQ", 0, 0, 0)
    gcol_addr = b.alloc(gcol)

    p_data = b.alloc(struct.pack("<3d", *p))
    t_data = b.alloc(struct.pack("<4d", *t))
    xs_fmt = ">" if variant == "bigendian" else "<"
    xs_data = b.alloc(struct.pack(xs_fmt + f"{len(xs)}d", *xs))
    name_data = b.alloc(struct.pack("<IQI", 3, gcol_addr, 1))
    iso_data = b.alloc(struct.pack("<IQI", 17, gcol_addr, 2))

    def vlen_ds(addr):
        return object_header([msg(1, dataspace([1])), msg(3, vlen_str_type()), msg(8, contiguous(addr, 16))])

    hdr = {}
    hdr["mol_name"] = b.alloc(vlen_ds(name_data))
    hdr["key_iso_ll"] = b.alloc(vlen_ds(iso_data))
    hdr["p"] = b.alloc(object_header([msg(1, dataspace([3])), msg(3, f64_type()), msg(8, contiguous(p_data, 24)), msg(12, attribute("units", "bar"))]))
    hdr["t"] = b.alloc(object_header([msg(1, dataspace([4])), msg(3, f64_type()), msg(8, contiguous(t_data, 32)), msg(12, attribute("units", "kelvin"))]))

    # xsecarr: layout + attribute live in a continuation block
    layout_msg = msg(8, chunked() if variant == "chunked" else contiguous(xs_data, 8 * len(xs)))
    cont_msgs = [layout_msg, msg(12, attribute("units", "cm^2/molecule"))]
    if variant == "filtered":
        cont_msgs.append(msg(11, struct.pack("<BB6x", 1, 1) + struct.pack("<HHH", 1, 0, 1) + b"\0\0" + struct.pack("<I", 4) + b"\0" * 4))
    cont_block = b"".join(cont_msgs)
    cont_addr = b.alloc(cont_block)
    main_msgs = [
        msg(1, dataspace([len(p), len(t), nbin])),
        msg(3, f64_type(big_endian=(variant == "bigendian"))),
        msg(0x10, struct.pack("<QQ", cont_addr, len(cont_block))),
    ]
    # header count covers messages in both blocks
    body = b"".join(main_msgs)
    xs_hdr = struct.pack("<BxHII4x", 1, len(main_msgs) + len(cont_msgs), 1, len(body)) + body
    hdr["xsecarr"] = b.alloc(xs_hdr)

    # local heap with names
    names = ["mol_name", "key_iso_ll", "p", "t", "xsecarr"]
    heap_data = bytearray(b"\0" * 8)
    name_off = {}
    for n in names:
        name_off[n] = len(heap_data)
        heap_data += pad8(n.encode() + b"\0")
    heap_data_addr = b.alloc(bytes(heap_data))
    heap_addr = b.alloc(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))

    def snod(entries):
        out = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(entries))
        for n in entries:
            out += struct.pack("<QQI4x16x", name_off[n], hdr[n], 0)
        return out

    snod_a = b.alloc(snod(sorted(names)[:2]))
    snod_b = b.alloc(snod(sorted(names)[2:]))
    keys = [0, name_off[sorted(names)[1]], name_off[sorted(names)[-1]]]
    tree = b"TREE" + bytes([0, 0]) + struct.pack("<H", 2) + struct.pack("<QQ", UNDEF, UNDEF)
    tree += struct.pack("<QQQQQ", keys[0], snod_a, keys[1], snod_b, keys[2])
    tree_addr = b.alloc(tree)
    root_hdr = b.alloc(object_header([msg(0x11, struct.pack("<QQ", tree_addr, heap_addr))]))

    eof = len(b.buf) + (8 if variant == "badeof" else 0)
    sb = h5walk.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQI4xQQ", 0, root_hdr, 1, tree_addr, heap_addr)
    assert len(sb) == 96
    b.put(0, sb)
    return bytes(b.buf), p, t, xs


def expect(cond: bool, label: str) -> None:
    if not cond:
        raise SystemExit(f"SELFTEST FAIL: {label}")
    print(f"ok  {label}")


def main() -> int:
    raw, p, t, xs = make_file("ok")
    h = h5walk.H5(raw)
    links = h.group_links(h.root_header)
    expect(set(links) == {"mol_name", "key_iso_ll", "p", "t", "xsecarr"}, "root links across two SNOD nodes")
    ds = h.dataset(links["xsecarr"])
    expect(ds["shape"] == (3, 4, 5), "dataspace shape (3,4,5)")
    expect(h5walk.is_ieee_f64_le(ds["datatype"]), "datatype is H5T_IEEE_F64LE")
    expect(ds["layout"]["class"] == 1 and ds["layout"]["size"] == 8 * 60, "contiguous layout found via continuation block")
    expect(not ds["filtered"], "no filter pipeline")
    expect(ds["attributes"].get("units") == ["cm^2/molecule"], "fixed-string units attribute")
    values = h.read_dataset(ds)
    expect(values == xs, "xsecarr values round-trip exactly (incl. one exact zero)")
    expect(raw[ds["layout"]["address"] : ds["layout"]["address"] + 8] == struct.pack("<d", xs[0]), "raw offset holds first double")
    expect(h.read_dataset(h.dataset(links["p"])) == p, "p grid")
    expect(h.read_dataset(h.dataset(links["t"])) == t, "t grid")
    expect(h.read_dataset(h.dataset(links["mol_name"])) == ["CH4"], "vlen string mol_name via global heap")
    expect(h.read_dataset(h.dataset(links["key_iso_ll"])) == ["12C-1H4__YT34to10"], "vlen string key_iso_ll")

    raw, *_ = make_file("chunked")
    h = h5walk.H5(raw)
    ds = h.dataset(h.group_links(h.root_header)["xsecarr"])
    expect(ds["layout"]["class"] == 2, "chunked layout reported as class 2")
    try:
        h.read_dataset(ds)
        expect(False, "chunked read must fail")
    except h5walk.Unsupported:
        expect(True, "chunked read rejected")

    raw, *_ = make_file("filtered")
    h = h5walk.H5(raw)
    ds = h.dataset(h.group_links(h.root_header)["xsecarr"])
    expect(ds["filtered"], "filter pipeline detected")

    raw, *_ = make_file("bigendian")
    h = h5walk.H5(raw)
    ds = h.dataset(h.group_links(h.root_header)["xsecarr"])
    expect(not h5walk.is_ieee_f64_le(ds["datatype"]), "big-endian float rejected by is_ieee_f64_le")

    raw, *_ = make_file("ok")
    try:
        h = h5walk.H5(raw[: len(raw) // 2], len(raw))
        h.read_dataset(h.dataset(h.group_links(h.root_header)["xsecarr"]))
        expect(False, "truncated buffer must fail")
    except h5walk.Truncated:
        expect(True, "truncated buffer raises Truncated")

    raw, *_ = make_file("badeof")
    try:
        h5walk.H5(raw)
        expect(False, "bad EOF must fail")
    except ValueError:
        expect(True, "superblock EOF mismatch rejected")
    print("h5walk selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
