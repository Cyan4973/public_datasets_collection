#!/usr/bin/env python3
"""Synthetic self-test for spring_h5.py, spring_zip.py and the binary16 stats.

HDF5: a minimal pure-Python writer (adapted from the accepted
apple_hypersim_normal_cam_f16 self-test) emits files with the structural
vocabulary of the Spring .flo5 files: superblock v0, symbol-table root group
holding ``flow``, version-1 object headers, rank-3 float16 dataset
[H, W, 2] chunked (h, w, 1) in a version-1 chunk B-tree, deflate level 5.
Harder variants (edge chunks, multi-level B-trees, continuation messages,
shuffle, filter masks) are also covered.  Each decoded payload must equal
the C-order bytes of the generated array exactly, NaN payloads included.
Unsupported features (fletcher32, big-endian, integer type, missing chunks,
wrong dataset name) must be rejected.

ZIP: stdlib ``zipfile`` writes deflated archives (one forced into zip64 EOCD
records by having more than 65535 entries); the eocd/extract path must
recover each member byte-exactly, reject a renamed local header, a corrupted
member and a wrong CRC.  A hand-built archive whose local header carries a
longer extra field than its central-directory entry (plus zip64 local sizes)
must still extract, and a central-directory entry with a zip64 extra field
must resolve its >4 GiB offset.

Stats: flowstats.word_stats must agree with a brute-force struct-'e'
computation on synthetic words including NaN, Inf, signed zeros and
subnormals.

Run: python3 selftest.py
"""
from __future__ import annotations

import io
import math
import random
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flowstats  # noqa: E402
import spring_h5  # noqa: E402
import spring_zip  # noqa: E402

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
        self.buf[address : address + len(data)] = data


def message(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def object_header(messages: list[bytes], nmsgs: int) -> bytes:
    block = b"".join(messages)
    return struct.pack("<BBHII", 1, 0, nmsgs, 1, len(block)) + b"\x00" * 4 + block


def dataspace(shape: tuple[int, ...]) -> bytes:
    body = struct.pack("<BBBB4x", 1, len(shape), 1, 0)
    return body + struct.pack(f"<{len(shape)}Q", *shape) * 2


def datatype_f16(big_endian: bool = False, integer: bool = False) -> bytes:
    if integer:
        return struct.pack("<BBBBI", 0x10, 0x08, 0, 0, 2) + struct.pack("<HH", 0, 16)
    bits0 = 0x20 | (0x01 if big_endian else 0)
    # class 1 v1, implied-MSB mantissa, sign at bit 15, size 2, precision 16,
    # exponent at 10 (5 bits), mantissa at 0 (10 bits), bias 15 = IEEE binary16
    return struct.pack("<BBBBI", 0x11, bits0, 15, 0, 2) + struct.pack("<HHBBBBI", 0, 16, 10, 5, 0, 10, 15)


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

    def key(stored: int, mask: int, offsets) -> bytes:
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


def make_file(words: list[int], shape, chunk, *, filters: str = "deflate", fanout: int = 64,
              continuation: bool = False, raw_first_chunk: bool = False, drop_chunk: bool = False,
              big_endian: bool = False, integer: bool = False, extra_filter: int | None = None,
              name: str = "flow", shuffle_chunks: bool = False, rng: random.Random | None = None) -> bytes:
    es = 2
    d0, d1, d2 = shape
    assert len(words) == d0 * d1 * d2
    w = Writer()
    filt = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (5,)))
    if extra_filter is not None:
        filt.append((extra_filter, "other", ()))
    entries = []
    first = True
    grid = [(a, b, c) for a in range(0, d0, chunk[0]) for b in range(0, d1, chunk[1]) for c in range(0, d2, chunk[2])]
    if shuffle_chunks and rng is not None:
        # chunk data written to the file in a scrambled order; B-tree keys stay sorted
        storage_order = grid[:]
        rng.shuffle(storage_order)
    else:
        storage_order = grid
    addresses = {}
    for a, b, c in storage_order:
        if drop_chunk and (a, b, c) == (0, 0, 0):
            continue
        block = [0] * (chunk[0] * chunk[1] * chunk[2])
        for i in range(chunk[0]):
            for j in range(chunk[1]):
                for k in range(chunk[2]):
                    if a + i < d0 and b + j < d1 and c + k < d2:
                        block[(i * chunk[1] + j) * chunk[2] + k] = words[((a + i) * d1 + b + j) * d2 + c + k]
        data = struct.pack(f"<{len(block)}H", *block)
        mask = 0
        if raw_first_chunk and first:
            mask = (1 << len(filt)) - 1
        else:
            for fid, _n, _v in filt:
                if fid == 2:
                    data = shuffle(data, es)
                elif fid == 1:
                    data = zlib.compress(data, 5)
        first = False
        addresses[(a, b, c)] = (len(data), mask, w.alloc(data))
    for a, b, c in grid:
        if (a, b, c) in addresses:
            stored, mask, addr = addresses[(a, b, c)]
            entries.append((stored, mask, (a, b, c, 0), addr))
    btree = chunk_btree(w, entries, 4, fanout)
    layout = struct.pack("<BBBQ", 3, 2, 4, btree) + struct.pack("<4I", *chunk, es)
    main = [message(1, dataspace(shape)), message(3, datatype_f16(big_endian, integer), 1),
            message(5, struct.pack("<BBBBI", 2, 2, 2, 1, 0), 1)]
    if filt:
        main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout), message(0, b"\x00" * 8)]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        nmsgs = len(msgs) + len(tail)
    else:
        msgs = main + tail
        nmsgs = len(msgs)
    ds_addr = w.alloc(object_header(msgs, nmsgs))
    heap_data = pad8(b"\x00" * 8 + name.encode() + b"\x00")
    heap_data_addr = w.alloc(heap_data)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, 1) + struct.pack("<QQII16x", 8, ds_addr, 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, 8)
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


def flow_words(rng: random.Random, n: int) -> list[int]:
    """Smooth-ish signed displacements with NaN holes, as binary16 words."""
    out = []
    u = 0.0
    for i in range(n):
        r = rng.random()
        if r < 0.01:
            out.append(rng.choice((0x7E00, 0xFE00, 0x7C01)))
            continue
        u = 0.9 * u + rng.gauss(0, 2.0)
        out.append(struct.unpack("<H", struct.pack("<e", u))[0])
    return out


def expect_ok(label: str, words, shape, chunk, **kw) -> None:
    data = make_file(words, shape, chunk, **kw)
    dec = spring_h5.decode_file(data)
    want = struct.pack(f"<{len(words)}H", *words)
    assert dec.dataset.shape == shape, (label, dec.dataset.shape)
    assert dec.dataset.typecode == "e" and dec.dataset.element_size == 2, label
    assert dec.raw == want, f"{label}: decoded bytes differ"
    assert dec.root_links == ["flow"], label
    print(f"ok   {label}: shape={shape} chunk={chunk} chunks={dec.chunk_count}")


def expect_fail(label: str, words, shape, chunk, needle: str, **kw) -> None:
    data = make_file(words, shape, chunk, **kw)
    try:
        spring_h5.decode_file(data)
    except spring_h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: malformed file was accepted")


def must_fail(label: str, fn) -> None:
    try:
        fn()
    except spring_zip.ZipError as exc:
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: accepted")


def zip_selftest(rng: random.Random) -> None:
    target = "spring/train/0001/flow_FW_left/flow_FW_left_0001.flo5"
    other = "spring/train/0001/flow_FW_left/flow_FW_left_0002.flo5"
    for label, n_extra in (("plain deflate zip", 10), ("zip64 EOCD deflate zip", 65600)):
        bio = io.BytesIO()
        members = {}
        with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for i in range(n_extra):
                zf.writestr(f"spring/train/pad/{i:06d}.txt", b"x")
            for name in (target, other):
                payload = bytes(rng.randrange(64) for _ in range(20000))
                members[name] = payload
                zf.writestr(name, payload)
        blob = bio.getvalue()
        size = len(blob)
        tail_start = max(0, size - 131072)
        cd_off, cd_size, n = spring_zip.parse_eocd(blob[tail_start:], tail_start, size)
        assert n == n_extra + 2, (label, n)
        if n_extra > 65535:
            assert b"PK\x06\x06" in blob[tail_start:], "zip64 EOCD expected"
        cd = blob[cd_off:cd_off + cd_size]
        ents = {e[0]: e for e in spring_zip.iter_cd(cd)}
        for name, payload in members.items():
            _n, _f, method, crc, csize, usize, off, nlen = ents[name]
            assert method == 8 and usize == len(payload) and csize < usize, (label, method, csize, usize)
            slab = blob[off:off + 30 + nlen + 1024 + csize]
            assert spring_zip.extract(slab, name, csize, usize, crc) == payload, label
            wrong = other if name == target else target
            must_fail(f"{label}: renamed local header", lambda: spring_zip.extract(slab, wrong, csize, usize, crc))
            bad = bytearray(slab)
            bad[30 + nlen + csize // 2] ^= 0x55
            must_fail(f"{label}: corrupted member", lambda: spring_zip.extract(bytes(bad), name, csize, usize, crc))
            must_fail(f"{label}: wrong CRC", lambda: spring_zip.extract(slab, name, csize, usize, crc ^ 1))
            must_fail(f"{label}: wrong size", lambda: spring_zip.extract(slab, name, csize, usize + 1, crc))
        must_fail(f"{label}: truncated tail", lambda: spring_zip.parse_eocd(blob[tail_start:-1], tail_start, size))
        print(f"ok   {label}: {n} entries, members recovered byte-exactly")

    # Hand-built archive: local extra field (zip64 sizes + 37-byte padding
    # field) longer than the central-directory extra (none), sizes sentinel.
    payload = bytes(rng.randrange(16) for _ in range(30000))
    comp_obj = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = comp_obj.compress(payload) + comp_obj.flush()
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    name = target.encode()
    lextra = struct.pack("<HHQQ", 0x0001, 16, len(payload), len(comp)) + struct.pack("<HH", 0xCAFE, 37) + b"\x00" * 37
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 45, 0, 8, 0, 0, crc, 0xFFFFFFFF, 0xFFFFFFFF,
                        len(name), len(lextra)) + name + lextra + comp
    slab = local + b"\x00" * 1024
    assert spring_zip.extract(slab, target, len(comp), len(payload), crc) == payload
    print(f"ok   local extra ({len(lextra)} bytes) differing from CD extra, zip64 local sizes")
    # data-descriptor flag: sizes/CRC zero in the local header, CD values used
    local_dd = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x0008, 8, 0, 0, 0, 0, 0, len(name), 0) + name + comp
    assert spring_zip.extract(local_dd + b"\x00" * 64, target, len(comp), len(payload), crc) == payload
    print("ok   data-descriptor member")
    # stored member must be rejected (Spring members are deflated)
    local_st = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc, len(payload), len(payload),
                           len(name), 0) + name + payload
    must_fail("stored method", lambda: spring_zip.extract(local_st, target, len(payload), len(payload), crc))
    # central directory entry whose offset lives in a zip64 extra field
    cname = b"big/member.flo5"
    extra = struct.pack("<HHQ", 0x0001, 8, 47_000_000_123)
    entry = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 45, 45, 0, 8, 0, 0, 0x1234ABCD, 777, 999,
                        len(cname), len(extra), 0, 0, 0, 0, 0xFFFFFFFF) + cname + extra
    got = list(spring_zip.iter_cd(entry))
    assert got == [(cname.decode(), 0, 8, 0x1234ABCD, 777, 999, 47_000_000_123, len(cname))], got
    print("ok   zip64 extra-field offset resolved")


def stats_selftest(rng: random.Random) -> None:
    words = [0x0000, 0x8000, 0x0001, 0x8001, 0x03FF, 0x7BFF, 0xFBFF, 0x7C00, 0xFC00, 0x7E00, 0xFE00, 0x7C01, 0x3C00]
    words += [rng.randrange(0x10000) for _ in range(50001)]  # even total: (u, v) pairs
    raw = struct.pack(f"<{len(words)}H", *words)
    got = flowstats.word_stats(raw)
    vals = struct.unpack(f"<{len(words)}e", raw)
    finite = [v for v in vals if math.isfinite(v)]
    assert got["nan_value_count"] == sum(1 for v in vals if math.isnan(v))
    assert got["inf_value_count"] == sum(1 for v in vals if math.isinf(v))
    assert got["finite_value_count"] == len(finite)
    assert got["min"] == min(finite) and got["max"] == max(finite)
    assert got["distinct_word_count"] == len(set(words))
    assert got["zero_value_count"] == sum(1 for v in finite if v == 0.0)
    # the independent bit-level decoder used by verify must agree with struct 'e'
    for w in range(0x10000):
        a = flowstats.half_bits_to_float(w)
        b = struct.unpack("<e", struct.pack("<H", w))[0]
        assert (math.isnan(a) and math.isnan(b)) or (a == b and math.copysign(1, a) == math.copysign(1, b)), hex(w)
    print("ok   binary16 statistics and bit-level decoder agree with struct 'e' (all 65,536 words)")


def main() -> int:
    rng = random.Random(20261130)
    shape = (90, 160, 2)
    words = flow_words(rng, 90 * 160 * 2)
    expect_ok("spring-like layout (exact chunks, u/v split by chunk)", words, shape, (15, 32, 1))
    expect_ok("chunks stored out of order", words, shape, (15, 32, 1), shuffle_chunks=True, rng=rng)
    expect_ok("edge chunks in every dim", words, shape, (16, 30, 1))
    expect_ok("both components per chunk", words, shape, (30, 40, 2))
    expect_ok("multi-level chunk btree", words, shape, (9, 16, 1), fanout=4)
    expect_ok("continuation message", words, shape, (15, 32, 1), continuation=True)
    expect_ok("shuffle+deflate", words, shape, (15, 32, 1), filters="shuffle+deflate")
    expect_ok("filter mask raw chunk", words, shape, (15, 32, 1), raw_first_chunk=True)
    expect_ok("unfiltered chunks", words, shape, (45, 80, 1), filters="")
    expect_fail("fletcher32 rejected", words, shape, (15, 32, 1), "unsupported HDF5 filter id 3", extra_filter=3)
    expect_fail("big-endian rejected", words, shape, (15, 32, 1), "not little-endian", big_endian=True)
    expect_fail("integer type rejected", words, shape, (15, 32, 1), "not IEEE floating point", integer=True)
    expect_fail("missing chunk rejected", words, shape, (15, 32, 1), "chunk grid mismatch", drop_chunk=True)
    expect_fail("wrong dataset name rejected", words, shape, (15, 32, 1), "lacks 'flow'", name="disp")
    zip_selftest(rng)
    stats_selftest(rng)
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
