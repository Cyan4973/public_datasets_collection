#!/usr/bin/env python3
"""Synthetic self-test for m4raw_h5.py.

A minimal pure-Python HDF5 writer emits files with the structural vocabulary
of the upstream M4Raw GRE files (superblock v0, symbol-table root group with
three links, version-1 object headers, compound {r, i} float32 datatype
message version 1, deflate-only filter pipeline, chunked layout v3 with
[S, C, FE, 1] column chunks indexed by a version-1 chunk B-tree), plus
variants the reader claims to support: compound datatype version 3, chunks
written in shuffled file order and listed in shuffled B-tree order (placement
must follow the key offsets), multi-level chunk B-trees, a continuation
message, per-chunk filter masks, and general (non-column) chunk shapes with
clipped edge chunks.  Each decoded payload must equal the C-order interleaved
re/im float32 bytes of the generated array exactly.  Unsupported features
(shuffle, fletcher32, missing chunks, swapped or misplaced members, float64
members, big-endian members, non-compound types) must be rejected.

Run: python3 selftest.py
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m4raw_h5  # noqa: E402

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

    def put(self, address: int, data: bytes) -> None:
        self.buf[address: address + len(data)] = data


def message(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def object_header(messages: list[bytes], nmsgs: int) -> bytes:
    block = b"".join(messages)
    return struct.pack("<BBHII", 1, 0, nmsgs, 1, len(block)) + b"\x00" * 4 + block


def dataspace(shape: tuple[int, ...]) -> bytes:
    body = struct.pack("<BBBB4x", 1, len(shape), 1, 0)
    return body + struct.pack(f"<{len(shape)}Q", *shape) * 2


def float_member(size: int = 4, big_endian: bool = False) -> bytes:
    precision, exp_loc, exp_size, mant_loc, mant_size, bias, sign = {
        4: (32, 23, 8, 0, 23, 127, 31), 8: (64, 52, 11, 0, 52, 1023, 63)}[size]
    bits0 = 0x20 | (0x01 if big_endian else 0)
    return struct.pack("<BBBBI", 0x11, bits0, sign, 0, size) + struct.pack(
        "<HHBBBBI", 0, precision, exp_loc, exp_size, mant_loc, mant_size, bias)


def compound(members: list[tuple[str, int]], version: int = 1, msize: int = 4,
             big_endian: bool = False, total: int = 8) -> bytes:
    body = struct.pack("<BBBBI", (version << 4) | 6, len(members), 0, 0, total)
    for name, offset in members:
        if version < 3:
            body += pad8(name.encode() + b"\x00")
            body += struct.pack("<IB3xII", offset, 0, 0, 0) + b"\x00" * 16
        else:
            body += name.encode() + b"\x00" + bytes([offset])
        body += float_member(msize, big_endian)
    return body


def filter_pipeline(filters: list[tuple[int, str, tuple[int, ...]]]) -> bytes:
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

    def key(stored: int, mask: int, offsets: tuple[int, ...]) -> bytes:
        return struct.pack("<II", stored, mask) + struct.pack(f"<{ndims}Q", *offsets)

    final_key = key(0, 0, tuple([1 << 40] * (ndims - 1) + [0]))
    items = [(key(s, m, o), a) for s, m, o, a in entries]
    level = 0
    while True:
        nodes = []
        for i in range(0, len(items), fanout):
            group = items[i: i + fanout]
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


def make_file(values: list[float], shape: tuple[int, ...], chunk: tuple[int, ...], *,
              filters: str = "deflate", fanout: int = 64, continuation: bool = False,
              raw_first_chunk: bool = False, drop_chunk: bool = False, shuffle_order: bool = True,
              members=(("r", 0), ("i", 4)), dt_version: int = 1, msize: int = 4,
              big_endian: bool = False, plain_float: bool = False, seed: int = 1) -> bytes:
    rank = len(shape)
    total = 1
    for d in shape:
        total *= d
    assert len(values) == 2 * total
    full = struct.pack(f"<{2 * total}f", *values)
    es = 8
    w = Writer()
    rng = random.Random(seed)
    filt: list[tuple[int, str, tuple[int, ...]]] = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (4,)))
    if "fletcher32" in filters:
        filt.append((3, "fletcher32", ()))
    strides = [1] * rank
    for k in range(rank - 2, -1, -1):
        strides[k] = strides[k + 1] * shape[k + 1]
    origins = [()]
    for d, c in zip(shape, chunk):
        origins = [o + (x,) for o in origins for x in range(0, d, c)]
    blobs = []
    for n, origin in enumerate(origins):
        if drop_chunk and n == len(origins) // 2:
            continue
        cells = [()]
        for c in chunk:
            cells = [t + (i,) for t in cells for i in range(c)]
        data = bytearray()
        for t in cells:
            idx = [o + i for o, i in zip(origin, t)]
            if all(x < d for x, d in zip(idx, shape)):
                flat = sum(x * s for x, s in zip(idx, strides))
                data += full[flat * es: flat * es + es]
            else:
                data += b"\x00" * es  # HDF5 stores full edge chunks
        data = bytes(data)
        mask = 0
        if raw_first_chunk and n == 0:
            mask = (1 << len(filt)) - 1
        else:
            for fid, _n, _v in filt:
                if fid == 1:
                    data = zlib.compress(data, 4)
                elif fid == 2:
                    count = len(data) // es
                    data = b"".join(data[b::es] for b in range(es))
                    assert len(data) == count * es
                elif fid == 3:
                    data = data + b"\x00\x00\x00\x00"
        blobs.append((origin, mask, data))
    write_order = list(range(len(blobs)))
    if shuffle_order:
        rng.shuffle(write_order)
    entries = [None] * len(blobs)
    for i in write_order:
        origin, mask, data = blobs[i]
        entries[i] = (len(data), mask, origin + (0,), w.alloc(data))
    if shuffle_order:
        rng.shuffle(entries)
    btree = chunk_btree(w, entries, rank + 1, fanout)
    layout = struct.pack("<BBBQ", 3, 2, rank + 1, btree) + struct.pack(f"<{rank + 1}I", *chunk, es)
    if plain_float:
        dt = float_member(4)
    else:
        dt = compound(list(members), dt_version, msize, big_endian)
    msgs_main = [message(1, dataspace(shape)), message(3, dt, 1),
                 message(5, struct.pack("<BBBBI", 2, 3, 0, 1, 0), 1)]
    if filt:
        msgs_main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout), message(0x12, struct.pack("<B3xI", 1, 1655000000))]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = msgs_main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        nmsgs = len(msgs) + len(tail)
    else:
        msgs = msgs_main + tail
        nmsgs = len(msgs)
    ds_addr = w.alloc(object_header(msgs, nmsgs))
    # Two decoy contiguous datasets so the root group carries three links.
    decoy = struct.pack("<16f", *range(16))
    decoy_addr = w.alloc(decoy)
    decoy_layout = struct.pack("<BBQQ", 3, 1, decoy_addr, len(decoy))
    decoy_oh = w.alloc(object_header([message(1, dataspace((16,))), message(3, float_member(4), 1),
                                      message(8, decoy_layout)], 3))
    names = [b"ismrmrd_header", b"kspace", b"reconstruction_rss"]
    heap = b"\x00" * 8
    offs = []
    for nm in names:
        offs.append(len(heap))
        heap += pad8(nm + b"\x00")
    heap_data_addr = w.alloc(heap)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap), UNDEF, heap_data_addr))
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, 3)
    for nm, off in zip(names, offs):
        snod += struct.pack("<QQII16x", off, ds_addr if nm == b"kspace" else decoy_oh, 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, offs[-1])
    gtree_addr = w.alloc(gtree)
    root_oh = w.alloc(object_header([message(0x11, struct.pack("<QQ", gtree_addr, heap_addr))], 1))
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", gtree_addr, heap_addr)
    assert len(sb) == 96
    w.put(0, sb)
    return bytes(w.buf)


def gen_values(rng: random.Random, n: int) -> list[float]:
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.25:
            out.append(0.0)
        elif r < 0.5:
            out.append(float(rng.randint(-60, 60)))
        else:
            out.append(struct.unpack("<f", struct.pack("<f", rng.gauss(0, 30)))[0])
    return out


def expect_ok(label: str, values, shape, chunk, **kw) -> None:
    data = make_file(values, shape, chunk, **kw)
    dec = m4raw_h5.decode_file(data)
    want = struct.pack(f"<{len(values)}f", *values)
    assert dec.dataset.shape == shape, (label, dec.dataset.shape)
    assert dec.dataset.members == [("r", 0), ("i", 4)], label
    assert dec.raw == want, f"{label}: decoded bytes differ"
    assert dec.root_links == ["ismrmrd_header", "kspace", "reconstruction_rss"], label
    print(f"ok   {label}: shape={shape} chunk={chunk} chunks={dec.chunk_count} dtv={dec.dataset.datatype_version}")


def expect_fail(label: str, values, shape, chunk, needle: str, **kw) -> None:
    data = make_file(values, shape, chunk, **kw)
    try:
        m4raw_h5.decode_file(data)
    except m4raw_h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: malformed file was accepted")


def main() -> int:
    rng = random.Random(20261130)
    shape = (3, 4, 24, 20)  # [slice, coil, FE, PE], small analogue of 18x4x256x256
    n = 2 * 3 * 4 * 24 * 20
    vals = gen_values(rng, n)
    col = (3, 4, 24, 1)
    expect_ok("column chunks deflate, shuffled order (upstream layout)", vals, shape, col)
    expect_ok("column chunks, file order", vals, shape, col, shuffle_order=False)
    expect_ok("column chunks multi-level btree", vals, shape, col, fanout=3)
    expect_ok("compound datatype v3", vals, shape, col, dt_version=3)
    expect_ok("continuation message", vals, shape, col, continuation=True)
    expect_ok("filter mask raw chunk", vals, shape, col, raw_first_chunk=True)
    expect_ok("no filter pipeline", vals, shape, col, filters="")
    expect_ok("general chunks with clipped edges", vals, shape, (2, 3, 7, 6), fanout=5)
    expect_ok("general chunks covering FE", vals, shape, (1, 1, 24, 8))
    expect_fail("shuffle rejected", vals, shape, col, "unsupported HDF5 filter id 2", filters="shuffle+deflate")
    expect_fail("fletcher32 rejected", vals, shape, col, "unsupported HDF5 filter id 3", filters="deflate+fletcher32")
    expect_fail("missing chunk rejected", vals, shape, col, "chunk grid mismatch", drop_chunk=True)
    expect_fail("swapped members rejected", vals, shape, col, "compound members", members=(("i", 0), ("r", 4)))
    expect_fail("misplaced member rejected", vals, shape, col, "compound members", members=(("r", 0), ("i", 2)))
    expect_fail("float64 members rejected", vals, shape, col, "size", msize=8)
    expect_fail("big-endian member rejected", vals, shape, col, "not little-endian", big_endian=True)
    expect_fail("plain float rejected", vals, shape, col, "not compound", plain_float=True)
    # Corrupted deflate stream must fail loudly.
    data = bytearray(make_file(vals, shape, col, shuffle_order=False))
    reader, links = m4raw_h5.open_file(bytes(data))
    ds = reader.dataset("kspace", links["kspace"])
    stored, _m, _o, addr = reader.chunk_entries(ds.btree_address, 5)[0]
    data[addr + stored // 2] ^= 0xFF
    try:
        m4raw_h5.decode_file(bytes(data))
    except (m4raw_h5.H5Error, zlib.error) as exc:
        print(f"ok   corrupted chunk rejected ({type(exc).__name__})")
    else:
        raise AssertionError("corrupted chunk accepted")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
