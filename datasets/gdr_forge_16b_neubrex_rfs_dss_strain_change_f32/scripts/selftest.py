#!/usr/bin/env python3
"""Synthetic self-test for dss_h5.py and the independent re-derivation in verify.py.

A minimal pure-Python writer emits files with the structural vocabulary of the
GDR 1721 Neubrex files (superblock v0, symbol-table root group holding
``data``/``depth``/``stamps``/``stamps_unix``, version-1 object headers,
rank-2 float32 ``data`` chunked with a version-1 chunk B-tree and deflate,
scalar fixed-length and global-heap variable-length string attributes), plus
harder variants: partial edge chunks in both dimensions (the real depth axis,
37,427, is not a multiple of 585), multi-level chunk B-trees, continuation
messages, shuffle+deflate and a per-chunk filter mask.  Every decoded row must
equal the generated row byte-exactly, through both dss_h5.iter_row_blocks and
verify.rederive.  Unsupported features must be rejected.

Run: python3 selftest.py   (writes only to a temporary directory)
"""
from __future__ import annotations

import array
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dss_h5  # noqa: E402
import verify  # noqa: E402
from common import NCOLS, STRIDE

CHUNK = (50, 585, 4)  # part 1 chunk shape; part 2 uses (53, 585, 4)  # noqa: E402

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


def dataspace(shape) -> bytes:
    body = struct.pack("<BBBB4x", 1, len(shape), 1 if shape else 0, 0)
    return body + (struct.pack(f"<{len(shape)}Q", *shape) * 2 if shape else b"")


def datatype_float(size: int, big_endian: bool = False, integer: bool = False) -> bytes:
    if integer:
        return struct.pack("<BBBBI", 0x10, 0x08, 0, 0, size) + struct.pack("<HH", 0, size * 8)
    bits0 = 0x20 | (0x01 if big_endian else 0)
    if size == 4:
        return struct.pack("<BBBBI", 0x11, bits0, 31, 0, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
    return struct.pack("<BBBBI", 0x11, bits0, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)


def filter_pipeline(filters) -> bytes:
    body = struct.pack("<BB6x", 1, len(filters))
    for filter_id, name, values in filters:
        name_bytes = pad8(name.encode() + b"\x00")
        body += struct.pack("<HHHH", filter_id, len(name_bytes), 1, len(values)) + name_bytes
        body += struct.pack(f"<{len(values)}I", *values)
        if len(values) % 2:
            body += b"\x00" * 4
    return body


def chunk_btree(w: Writer, entries, ndims: int, fanout: int) -> int:
    key_size = 8 + 8 * ndims

    def key(stored, mask, offsets) -> bytes:
        return struct.pack("<II", stored, mask) + struct.pack(f"<{ndims}Q", *offsets)

    final_key = key(0, 0, tuple([1 << 40] * (ndims - 1) + [0]))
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
            assert len(body) == 24 + len(group) * (key_size + 8) + key_size
            nodes.append((group[0][0], w.alloc(body)))
        if len(nodes) == 1:
            return nodes[0][1]
        items = nodes
        level += 1


def shuffle(data: bytes, es: int) -> bytes:
    count = len(data) // es
    out = bytearray(len(data))
    for b in range(es):
        out[b * count : (b + 1) * count] = data[b : count * es : es]
    return bytes(out)


def chunked_dataset(w: Writer, raw: bytes, shape, chunk, es: int, dtype: bytes, *, filters="deflate",
                    fanout=64, continuation=False, raw_first_chunk=False, drop_chunk=False,
                    extra_filter=None, attrs: list[bytes] = ()) -> int:
    rank = len(shape)
    filt = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (1,)))
    if extra_filter is not None:
        filt.append((extra_filter, "other", ()))
    entries = []
    first = True
    if rank == 1:
        grid = [(a,) for a in range(0, shape[0], chunk[0])]
    else:
        grid = [(a, b) for a in range(0, shape[0], chunk[0]) for b in range(0, shape[1], chunk[1])]
    row_bytes = (shape[1] if rank == 2 else 1) * es
    for offs in grid:
        if drop_chunk and offs == (0,) * rank:
            continue
        block = bytearray(es * (chunk[0] * (chunk[1] if rank == 2 else 1)))
        if rank == 1:
            n = min(chunk[0], shape[0] - offs[0])
            block[: n * es] = raw[offs[0] * es : (offs[0] + n) * es]
        else:
            a, b = offs
            nc = min(chunk[1], shape[1] - b)
            for i in range(min(chunk[0], shape[0] - a)):
                s = (a + i) * row_bytes + b * es
                block[i * chunk[1] * es : i * chunk[1] * es + nc * es] = raw[s : s + nc * es]
        data = bytes(block)
        mask = 0
        if raw_first_chunk and first:
            mask = (1 << len(filt)) - 1
        else:
            for fid, _n, _v in filt:
                if fid == 2:
                    data = shuffle(data, es)
                elif fid == 1:
                    data = zlib.compress(data, 1)
        first = False
        entries.append((len(data), mask, offs + (0,), w.alloc(data)))
    btree = chunk_btree(w, entries, rank + 1, fanout)
    layout = struct.pack("<BBBQ", 3, 2, rank + 1, btree) + struct.pack(f"<{rank + 1}I", *chunk[:rank], es)
    main = [message(1, dataspace(shape)), message(5, struct.pack("<BBBBI", 2, 3, 2, 1, 0), 1)]
    if filt:
        main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout)] + [message(0x0C, a) for a in attrs] + [message(3, dtype, 1)]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        nmsgs = len(msgs) + len(tail)
    else:
        msgs = main + tail
        nmsgs = len(msgs)
    return w.alloc(object_header(msgs, nmsgs))


def attr_fixed(name: str, text: str) -> bytes:
    nb = name.encode() + b"\x00"
    dt = struct.pack("<BBBBI", 0x13, 0, 0, 0, len(text) + 1)
    sp = struct.pack("<BBBB4x", 1, 0, 0, 0)
    return struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(sp)) + pad8(nb) + pad8(dt) + pad8(sp) + \
        text.encode() + b"\x00"


def attr_vlen(name: str, gaddr: int, gindex: int, length: int) -> bytes:
    nb = name.encode() + b"\x00"
    dt = struct.pack("<BBBBI", 0x19, 0x01, 0x01, 0, 16) + struct.pack("<BBBBIHH", 0x10, 0, 0, 0, 1, 0, 8)
    sp = struct.pack("<BBBB4x", 1, 0, 0, 0)
    return struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(sp)) + pad8(nb) + pad8(dt) + pad8(sp) + \
        struct.pack("<IQI", length, gaddr, gindex)


def make_file(raw: bytes, shape, chunk=CHUNK[:2], *, big_endian=False, integer=False, **kw) -> bytes:
    nrows, ncols = shape
    w = Writer()
    # global heap with three strings
    strings = [b"strain", b"micro-strain", b"ft"]
    objs = b""
    for i, s in enumerate(strings, 1):
        objs += struct.pack("<HHIQ", i, 1, 0, len(s)) + pad8(s)
    objs += struct.pack("<HHIQ", 0, 0, 0, 0)
    gcol = b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(objs)) + objs
    gaddr = w.alloc(gcol)
    attrs = [attr_fixed("StartDateTime", "08/09/2024 20:00:24.488974"),
             attr_vlen("DataType", gaddr, 1, 6), attr_vlen("DataUnitLabel", gaddr, 2, 12)]
    data_oh = chunked_dataset(w, raw, shape, chunk, 4, datatype_float(4, big_endian, integer), attrs=attrs, **kw)
    depth = array.array("f", [0.009765625 + 0.3332 * i for i in range(ncols)]).tobytes()
    depth_oh = chunked_dataset(w, depth, (ncols,), (2340,), 4, datatype_float(4), attrs=[attr_vlen("unit", gaddr, 3, 2)])
    stamps = array.array("d", [1.7e15 + 4.9e7 * i for i in range(nrows)]).tobytes()
    su_oh = chunked_dataset(w, stamps, (nrows,), (396,), 8, datatype_float(8))
    # 'stamps' string dataset: contiguous, never decoded
    sdata = w.alloc(b"x" * 26 * nrows)
    st_oh = w.alloc(object_header([message(1, dataspace((nrows,))),
                                   message(3, struct.pack("<BBBBI", 0x13, 1, 0, 0, 26), 1),
                                   message(8, struct.pack("<BBQQ", 3, 1, sdata, 26 * nrows))], 3))
    names = [("data", data_oh), ("depth", depth_oh), ("stamps", st_oh), ("stamps_unix", su_oh)]
    heap_data = b"\x00" * 8
    offsets = []
    for n, _a in names:
        offsets.append(len(heap_data))
        heap_data += pad8(n.encode() + b"\x00")
    heap_data_addr = w.alloc(heap_data)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, len(names))
    for off, (_n, a) in zip(offsets, names):
        snod += struct.pack("<QQII16x", off, a, 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, offsets[-1])
    gtree_addr = w.alloc(gtree)
    root_oh = w.alloc(object_header([message(0x11, struct.pack("<QQ", gtree_addr, heap_addr))], 1))
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", gtree_addr, heap_addr)
    assert len(sb) == 96
    w.buf[0:96] = sb
    return bytes(w.buf)


def random_raw(rng: random.Random, nrows: int, ncols: int) -> bytes:
    # lattice values k * 4/61 like the real files, row 0 all zero
    vals = array.array("f", bytes(4 * ncols))
    for r in range(1, nrows):
        drift = rng.randrange(-3000, 3000)
        vals.extend((drift + rng.randrange(-40, 41)) * (4.0 / 61.0) for _ in range(ncols))
    return vals.tobytes()


def rows_via_reader(data: bytes, shape) -> bytes:
    reader, links = dss_h5.open_file(data)
    assert sorted(links) == ["data", "depth", "stamps", "stamps_unix"], links
    ds = reader.dataset("data", links["data"])
    assert ds.shape == shape and ds.typecode == "f"
    attrs = reader.attributes(ds)
    assert attrs["DataUnitLabel"] == "micro-strain" and attrs["DataType"] == "strain", attrs
    assert attrs["StartDateTime"] == "08/09/2024 20:00:24.488974", attrs
    dep_ds = reader.dataset("depth", links["depth"])
    assert reader.attributes(dep_ds) == {"unit": "ft"}
    depth = array.array("f", dss_h5.decode_1d(reader, dep_ds))
    assert len(depth) == shape[1] and depth[0] == 0.009765625
    st = array.array("d", dss_h5.decode_1d(reader, reader.dataset("stamps_unix", links["stamps_unix"])))
    assert len(st) == shape[0] and st[1] - st[0] == 4.9e7
    out = bytearray()
    expect_r0 = 0
    for r0, nr, block in dss_h5.iter_row_blocks(reader, ds):
        assert r0 == expect_r0 and len(block) == nr * shape[1] * 4
        out += block
        expect_r0 += nr
    assert expect_r0 == shape[0]
    return bytes(out)


def expect_ok(label, raw, shape, chunk=CHUNK[:2], **kw) -> None:
    data = make_file(raw, shape, chunk, **kw)
    assert rows_via_reader(data, shape) == raw, f"{label}: reader rows differ"
    print(f"ok   {label}: shape={shape} chunk={chunk}")


def expect_fail(label, raw, shape, needle, chunk=CHUNK[:2], **kw) -> None:
    data = make_file(raw, shape, chunk, **kw)
    try:
        rows_via_reader(data, shape)
    except dss_h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: malformed file was accepted")


def main() -> int:
    rng = random.Random(20261130)
    small = (23, 1201)
    raw_small = random_raw(rng, *small)
    expect_ok("exact-multiple chunks", raw_small[: 20 * 1170 * 4], (20, 1170), (10, 585))
    expect_ok("edge chunks in both dims", raw_small, small, (10, 585))
    expect_ok("multi-level chunk btree", raw_small, small, (4, 100), fanout=3)
    expect_ok("continuation message", raw_small, small, (10, 585), continuation=True)
    expect_ok("shuffle+deflate", raw_small, small, (10, 585), filters="shuffle+deflate")
    expect_ok("filter mask raw chunk", raw_small, small, (10, 585), raw_first_chunk=True)
    expect_ok("chunk taller than dataset", raw_small, small, (50, 585))
    expect_fail("fletcher32 rejected", raw_small, small, "unsupported HDF5 filter id 3", (10, 585), extra_filter=3)
    expect_fail("big-endian rejected", raw_small, small, "not little-endian", (10, 585), big_endian=True)
    expect_fail("integer type rejected", raw_small, small, "not IEEE floating point", (10, 585), integer=True)
    expect_fail("missing chunk rejected", raw_small, small, "chunk grid mismatch", (10, 585), drop_chunk=True)

    # Full-width file with the real chunk shape: 37,427 columns -> 64 depth
    # chunks, the last one 572 wide; 61 rows -> two chunk rows, the last one
    # 11 (part-1 chunks of 50) or 8 (part-2 chunks of 53) rows tall.
    for chunk in ((50, 585, 4), (53, 585, 4)):
        full_width_case(rng, chunk)
    print("selftest passed")
    return 0


def full_width_case(rng: random.Random, chunk) -> None:
    shape = (61, NCOLS)
    raw = random_raw(rng, *shape)
    data = make_file(raw, shape, chunk[:2])
    assert rows_via_reader(data, shape) == raw
    print(f"ok   full-width real chunk shape via dss_h5: shape={shape} chunk={chunk}")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "synthetic.h5"
        path.write_bytes(data)
        rows = verify.rederive(path, shape[0], chunk)
        assert sorted(rows) == list(range(STRIDE, shape[0], STRIDE)), sorted(rows)
        row_bytes = NCOLS * 4
        for r, b in rows.items():
            assert b == raw[r * row_bytes : (r + 1) * row_bytes], f"verify.rederive row {r} differs"
        print(f"ok   full-width real chunk shape via verify.rederive: rows={sorted(rows)}")
        path.write_bytes(make_file(raw, shape, chunk[:2], drop_chunk=True))
        try:
            verify.rederive(path, shape[0], chunk)
            raise AssertionError("verify accepted an incomplete chunk grid")
        except verify.VerifyError as exc:
            print(f"ok   verify.rederive rejects missing chunk ({exc})")


if __name__ == "__main__":
    raise SystemExit(main())
