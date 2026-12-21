#!/usr/bin/env python3
"""Synthetic self-test for h5oina.py, bands_common.decode_map and
verify_bands.gather_check.

A minimal pure-Python HDF5 writer emits files with the structural vocabulary
probed in the NIST mds2-4283 AZtec 6.2 .h5oina files: superblock v0, nested
symbol-table groups (``1/EBSD/Data``, ``1/EBSD/Header``, names with spaces),
version-1 object headers, rank-1 chunked datasets (layout v3, version-1 chunk
B-tree, deflate level 4, padded last chunk whose padding holds garbage),
uint8 Bands/Phase, float32 X/Y stage coordinates, int32 and float32
one-element header datasets.  Variants: multi-level chunk B-tree,
continuation message, shuffle+deflate.  The decoded Bands must equal the
generated raster; build-side checks and verify's independent chunk gather
must accept it.  Wrong inputs must be rejected: uint16 Bands, signed Bands,
wrong X/Y Cells, value above the cap, Bands/Phase zero mismatch, Hit Rate
mismatch, column-major coordinates, missing chunk, constant map, fletcher32,
and a flipped sample byte.

Run: python3 selftest.py
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands_common as C  # noqa: E402
import h5oina as H  # noqa: E402
import verify_bands as V  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        address = len(self.buf)
        self.buf += data
        return address


def message(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def object_header(messages: list[bytes], nmsgs: int) -> bytes:
    block = b"".join(messages)
    return struct.pack("<BBHII", 1, 0, nmsgs, 1, len(block)) + b"\x00" * 4 + block


def dataspace(n: int) -> bytes:
    return struct.pack("<BBBB4x", 1, 1, 1, 0) + struct.pack("<Q", n) * 2


def dt_int(size: int, signed: bool) -> bytes:
    return struct.pack("<BBBBI", 0x10, 0x08 if signed else 0x00, 0, 0, size) + struct.pack("<HH", 0, 8 * size)


def dt_f32() -> bytes:
    return struct.pack("<BBBBI", 0x11, 0x20, 31, 0, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)


def filter_pipeline(filters) -> bytes:
    body = struct.pack("<BB6x", 1, len(filters))
    for filter_id, name, values in filters:
        name_bytes = pad8(name.encode() + b"\x00")
        body += struct.pack("<HHHH", filter_id, len(name_bytes), 1, len(values)) + name_bytes
        body += struct.pack(f"<{len(values)}I", *values)
        if len(values) % 2:
            body += b"\x00" * 4
    return body


def chunk_btree(w: Writer, entries, fanout: int) -> int:
    ndims = 2

    def key(stored, mask, offsets) -> bytes:
        return struct.pack("<II", stored, mask) + struct.pack(f"<{ndims}Q", *offsets)

    final_key = key(0, 0, (1 << 40, 0))
    level = 0
    items = [(key(s, m, o), a) for s, m, o, a in entries]
    while True:
        nodes = []
        for i in range(0, len(items), fanout):
            group = items[i : i + fanout]
            body = b"TREE" + struct.pack("<BBH", 1, level, len(group)) + struct.pack("<QQ", UNDEF, UNDEF)
            for k, child in group:
                body += k + struct.pack("<Q", child)
            body += final_key
            nodes.append((group[0][0], w.alloc(body)))
        if len(nodes) == 1:
            return nodes[0][1]
        items = nodes
        level += 1


def write_dataset(w: Writer, data: bytes, es: int, dtype: bytes, chunk: int, *, rng: random.Random,
                  filters=("deflate",), fanout=64, continuation=False, drop_chunk=False) -> int:
    n = len(data) // es
    filt = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (4,)))
    if "fletcher32" in filters:
        filt.append((3, "fletcher32", ()))
    entries = []
    for start in range(0, n, chunk):
        if drop_chunk and start == 0:
            continue
        piece = data[start * es : (start + chunk) * es]
        piece += bytes(rng.randrange(256) for _ in range(chunk * es - len(piece)))  # padding garbage
        for fid, _n, _v in filt:
            if fid == 2:
                piece = shuffle(piece, es)
            elif fid == 1:
                piece = zlib.compress(piece, 4)
        entries.append((len(piece), 0, (start, 0), w.alloc(piece)))
    btree = chunk_btree(w, entries, fanout)
    layout = struct.pack("<BBBQ", 3, 2, 2, btree) + struct.pack("<2I", chunk, es)
    main = [message(1, dataspace(n)), message(3, dtype, 1), message(5, struct.pack("<BBBBI", 2, 2, 2, 1, 0), 1)]
    if filt:
        main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout), message(0x12, struct.pack("<B3xI", 1, 1730836334))]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        return w.alloc(object_header(msgs, len(msgs) + len(tail)))
    msgs = main + tail
    return w.alloc(object_header(msgs, len(msgs)))


def shuffle(data: bytes, es: int) -> bytes:
    count = len(data) // es
    out = bytearray(len(data))
    for b in range(es):
        out[b * count : (b + 1) * count] = data[b : count * es : es]
    return bytes(out)


def make_group(w: Writer, links: dict[str, int]) -> tuple[int, int, int]:
    heap_data = b"\x00" * 8
    offsets = {}
    for name in links:
        offsets[name] = len(heap_data)
        heap_data += pad8(name.encode() + b"\x00")
    heap_data_addr = w.alloc(heap_data)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    names = sorted(links)
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, len(names))
    for name in names:
        snod += struct.pack("<QQII16x", offsets[name], links[name], 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, offsets[names[-1]])
    gtree_addr = w.alloc(gtree)
    oh = w.alloc(object_header([message(0x11, struct.pack("<QQ", gtree_addr, heap_addr))], 1))
    return oh, gtree_addr, heap_addr


def synth_raster(rng: random.Random, xc: int, yc: int, cap: int, hit: float) -> tuple[bytes, bytes]:
    bands, phase = bytearray(), bytearray()
    for _ in range(xc * yc):
        if rng.random() < hit:
            bands.append(rng.randint(6, cap))
            phase.append(1)
        else:
            bands.append(0)
            phase.append(0)
    return bytes(bands), bytes(phase)


def make_file(bands: bytes, phase: bytes, xc: int, yc: int, cap: int, *, seed=1, chunk=37, bands_dtype=None,
              bands_es=1, header_x=None, hit_rate=None, column_major=False, **kw) -> bytes:
    rng = random.Random(seed)
    w = Writer()
    n = xc * yc
    step = 0.25
    if column_major:
        xs = [step * (i // yc) for i in range(n)]
        ys = [step * (i % yc) for i in range(n)]
    else:
        xs = [step * (i % xc) for i in range(n)]
        ys = [step * (i // xc) for i in range(n)]
    nz = sum(1 for b in bands[::bands_es] if b) if bands_es == 1 else sum(1 for b in bands)
    if hit_rate is None:
        hit_rate = 100.0 * sum(1 for i in range(0, len(bands), bands_es) if bands[i]) / n
    data_links = {
        "Bands": write_dataset(w, bands, bands_es, bands_dtype or dt_int(1, False), chunk, rng=rng, **kw),
        "Phase": write_dataset(w, phase, 1, dt_int(1, False), chunk, rng=rng),
        "X": write_dataset(w, struct.pack(f"<{n}f", *xs), 4, dt_f32(), chunk, rng=rng),
        "Y": write_dataset(w, struct.pack(f"<{n}f", *ys), 4, dt_f32(), chunk, rng=rng),
        "Band Contrast": write_dataset(w, bytes(rng.randrange(256) for _ in range(n)), 1, dt_int(1, False), chunk,
                                       rng=rng),
    }
    del nz
    i32 = lambda v: write_dataset(w, struct.pack("<i", v), 4, dt_int(4, True), 1, rng=rng)  # noqa: E731
    f32 = lambda v: write_dataset(w, struct.pack("<f", v), 4, dt_f32(), 1, rng=rng)  # noqa: E731
    header_links = {
        "X Cells": i32(header_x if header_x is not None else xc),
        "Y Cells": i32(yc),
        "Number Bands Detected": i32(cap),
        "Hough Resolution": i32(30),
        "Camera Exposure Time": f32(1.32),
        "Hit Rate": f32(hit_rate),
    }
    data_oh = make_group(w, data_links)[0]
    header_oh = make_group(w, header_links)[0]
    ebsd_oh = make_group(w, {"Data": data_oh, "Header": header_oh})[0]
    one_oh = make_group(w, {"EBSD": ebsd_oh})[0]
    root_oh, root_bt, root_heap = make_group(w, {"1": one_oh})
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", root_bt, root_heap)
    assert len(sb) == 96
    w.buf[0:96] = sb
    return bytes(w.buf)


def row(xc: int, yc: int) -> dict:
    return {"map_id": "synthetic", "specimen": "X", "trial": 1, "x_cells": xc, "y_cells": yc}


def expect_ok(label: str, data: bytes, bands: bytes, xc: int, yc: int) -> None:
    raw, rep = C.decode_map(data, row(xc, yc))
    assert raw == bands, f"{label}: decoded Bands differ"
    nch = V.gather_check(data, raw, xc, yc, label)
    print(f"ok   {label}: {xc}x{yc} chunks={rep['chunks']}/{nch} hist={rep['histogram']}")


def expect_fail(label: str, data: bytes, xc: int, yc: int, needle: str) -> None:
    try:
        C.decode_map(data, row(xc, yc))
    except (H.H5Error, C.MapError) as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: accepted")


def expect_exit(label: str, fn, needle: str) -> None:
    try:
        fn()
    except SystemExit as exc:
        assert needle in str(exc), f"{label}: unexpected exit {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: accepted")


def main() -> int:
    rng = random.Random(4283)
    xc, yc, cap = 29, 17, 11
    bands, phase = synth_raster(rng, xc, yc, cap, 0.6)
    expect_ok("h5oina-like layout, padded last chunk", make_file(bands, phase, xc, yc, cap), bands, xc, yc)
    expect_ok("multi-level chunk btree", make_file(bands, phase, xc, yc, cap, chunk=11, fanout=3), bands, xc, yc)
    expect_ok("continuation message", make_file(bands, phase, xc, yc, cap, continuation=True), bands, xc, yc)
    expect_ok("shuffle+deflate", make_file(bands, phase, xc, yc, cap, filters=("shuffle", "deflate")),
              bands, xc, yc)
    expect_ok("single chunk larger than dataset", make_file(bands, phase, xc, yc, cap, chunk=1000), bands, xc, yc)

    # scalar reader
    data = make_file(bands, phase, xc, yc, cap)
    rd = H.Reader(data)
    assert H.read_scalar(rd, C.P_XCELLS) == xc and H.read_scalar(rd, C.P_CAP) == cap
    assert abs(H.read_scalar(rd, C.P_EXPOSURE) - 1.32) < 1e-6
    print("ok   scalar header reads (int32, float32)")

    u16 = b"".join(struct.pack("<H", b) for b in bands)
    expect_fail("uint16 Bands rejected", make_file(u16, phase, xc, yc, cap, bands_dtype=dt_int(2, False),
                                                   bands_es=2), xc, yc, "expected uint8")
    expect_fail("signed Bands rejected", make_file(bands, phase, xc, yc, cap, bands_dtype=dt_int(1, True)),
                xc, yc, "expected uint8")
    expect_fail("wrong X Cells rejected", make_file(bands, phase, xc, yc, cap, header_x=xc + 1), xc, yc,
                "X/Y Cells")
    hi = bytearray(bands)
    hi[hi.index(max(hi))] = cap + 1
    expect_fail("value above cap rejected", make_file(bytes(hi), phase, xc, yc, cap), xc, yc, "exceeds the header cap")
    mis = bytearray(bands)
    mis[mis.index(0)] = 7
    expect_fail("Bands/Phase zero mismatch rejected", make_file(bytes(mis), phase, xc, yc, cap, hit_rate=60.0),
                xc, yc, "Phase == 0")
    expect_fail("Hit Rate mismatch rejected", make_file(bands, phase, xc, yc, cap, hit_rate=12.5), xc, yc,
                "Hit Rate")
    expect_fail("column-major coordinates rejected", make_file(bands, phase, xc, yc, cap, column_major=True),
                xc, yc, "row-major")
    expect_fail("missing chunk rejected", make_file(bands, phase, xc, yc, cap, drop_chunk=True), xc, yc,
                "chunk grid mismatch")
    expect_fail("fletcher32 rejected", make_file(bands, phase, xc, yc, cap, filters=("deflate", "fletcher32")),
                xc, yc, "unsupported HDF5 filter id 3")
    zero = bytes(xc * yc)
    expect_fail("constant map rejected", make_file(zero, zero, xc, yc, cap, hit_rate=0.0), xc, yc, "constant map")

    bad = bytearray(bands)
    bad[len(bad) // 2] ^= 0x01
    expect_exit("gather_check flipped byte", lambda: V.gather_check(data, bytes(bad), xc, yc, "s"),
                "differs from source")
    expect_exit("gather_check wrong dims", lambda: V.gather_check(data, bands, xc, yc + 1, "s"), "X/Y Cells")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
