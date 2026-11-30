#!/usr/bin/env python3
"""Synthetic self-test for ddacs_h5.py and ddacs_zip.py.

HDF5: a minimal pure-Python writer (adapted from the apple_hypersim recipe's
selftest) emits files with the structural vocabulary of the DDACS simulation
files: superblock v0, nested symbol-table groups ``/OP10/blank`` (plus an
``OP20`` sibling and root attribute messages), version-1 object headers, a
rank-4 little-endian float64 dataset chunked (1, c1, 1, 2) with a version-1
chunk B-tree and the shuffle -> deflate pipeline in the same message order as
the real files.  Partial edge chunks (11025 is not a multiple of 1379) are
exercised, as are multi-level chunk B-trees, continuation messages and
per-chunk filter masks.  Decoded bytes must equal the C-order bytes of the
generated array exactly.  Unsupported features (fletcher32, big-endian,
float32, missing chunks, wrong path) must be rejected.

ZIP: stdlib ``zipfile`` writes stored archives, one with >65535 entries so it
carries ZIP64 EOCD records; ``parse_tail``/``extract`` must recover members
byte-exactly, reject a corrupted member, a short range and a truncated tail;
a hand-built central-directory entry with a ZIP64 extra field must resolve its
>4 GiB offset.

Run: python3 -I selftest.py
"""
from __future__ import annotations

import io
import random
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ddacs_h5  # noqa: E402
import ddacs_zip  # noqa: E402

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
    return struct.pack("<BBBB4x", 1, len(shape), 1, 0) + struct.pack(f"<{len(shape)}Q", *shape) * 2


def datatype(big_endian=False, size=8) -> bytes:
    bits0 = 0x20 | (0x01 if big_endian else 0)
    if size == 8:
        return struct.pack("<BBBBI", 0x11, bits0, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
    return struct.pack("<BBBBI", 0x11, bits0, 31, 0, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)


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


def group(w: Writer, children: dict[str, int], attributes: int = 0) -> tuple[int, int, int]:
    """Write a symbol-table group; return (object header, btree, heap) addresses."""
    names = sorted(children)
    heap_data = b"\x00" * 8
    offsets = {}
    for n in names:
        offsets[n] = len(heap_data)
        heap_data += pad8(n.encode() + b"\x00")
    heap_data_addr = w.alloc(heap_data)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, len(names))
    for n in names:
        snod += struct.pack("<QQII16x", offsets[n], children[n], 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, offsets[names[-1]])
    gtree_addr = w.alloc(gtree)
    msgs = [message(0x11, struct.pack("<QQ", gtree_addr, heap_addr))]
    msgs += [message(0x0C, b"attr-%d" % i) for i in range(attributes)]
    return w.alloc(object_header(msgs, len(msgs))), gtree_addr, heap_addr


def write_dataset(w: Writer, values, shape, chunk, *, filters="shuffle+deflate", fanout=64,
                  continuation=False, raw_first_chunk=False, drop_chunk=False, big_endian=False,
                  size=8, extra_filter=None) -> int:
    es = 8
    rank = len(shape)
    filt = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (4,)))
    if extra_filter is not None:
        filt.append((extra_filter, "other", ()))
    strides = [1] * rank
    for k in range(rank - 2, -1, -1):
        strides[k] = strides[k + 1] * shape[k + 1]
    origins = [()]
    for d, c in zip(shape, chunk):
        origins = [o + (x,) for o in origins for x in range(0, d, c)]
    cells = [()]
    for c in chunk:
        cells = [o + (x,) for o in cells for x in range(c)]
    entries = []
    first = True
    for org in origins:
        if drop_chunk and org == (0,) * rank:
            continue
        block = []
        for cell in cells:
            pos = [o + i for o, i in zip(org, cell)]
            if all(p < d for p, d in zip(pos, shape)):
                block.append(values[sum(p * s for p, s in zip(pos, strides))])
            else:
                block.append(0)  # edge-chunk padding (fill value)
        data = struct.pack(f"<{len(block)}Q", *block)
        mask = 0
        if raw_first_chunk and first:
            mask = (1 << len(filt)) - 1
        else:
            for fid, _n, _v in filt:  # pipeline order: shuffle first, then deflate
                if fid == 2:
                    data = shuffle(data, es)
                elif fid == 1:
                    data = zlib.compress(data, 4)
        first = False
        entries.append((len(data), mask, tuple(org) + (0,), w.alloc(data)))
    btree = chunk_btree(w, entries, rank + 1, fanout)
    layout = struct.pack("<BBBQ", 3, 2, rank + 1, btree) + struct.pack(f"<{rank + 1}I", *chunk, es)
    main = [message(1, dataspace(shape)), message(3, datatype(big_endian, size), 1),
            message(5, struct.pack("<BBBBI", 2, 3, 0, 1, 0), 1)]
    if filt:
        main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout), message(0x12, struct.pack("<B3xI", 1, 1582607456))]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        return w.alloc(object_header(msgs, len(msgs) + len(tail)))
    msgs = main + tail
    return w.alloc(object_header(msgs, len(msgs)))


def make_file(values, shape, chunk, name="element_shell_stress", **kw) -> bytes:
    w = Writer()
    ds = write_dataset(w, values, shape, chunk, **kw)
    other = write_dataset(w, values[: 4 * 6], (4, 6), (2, 3), filters="deflate")
    blank, _b, _h = group(w, {name: ds, "node_ids": other})
    op10, _b, _h = group(w, {"blank": blank})
    op20, _b, _h = group(w, {"blank": blank})
    root_oh, gtree, heap = group(w, {"OP10": op10, "OP20": op20}, attributes=3)
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", gtree, heap)
    w.buf[0:96] = sb
    return bytes(w.buf)


PATH = "/OP10/blank/element_shell_stress"


def expect_ok(label, values, shape, chunk, **kw) -> None:
    data = make_file(values, shape, chunk, **kw)
    ds, raw, nchunks = ddacs_h5.decode_path(data, PATH)
    assert ds.shape == shape, (label, ds.shape)
    assert raw == struct.pack(f"<{len(values)}Q", *values), f"{label}: decoded bytes differ"
    print(f"ok   {label}: shape={shape} chunk={chunk} chunks={nchunks}")


def expect_fail(label, values, shape, chunk, needle, path=PATH, **kw) -> None:
    data = make_file(values, shape, chunk, **kw)
    try:
        ddacs_h5.decode_path(data, path)
    except ddacs_h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: malformed file was accepted")


def zip_selftest(rng: random.Random) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ddacs_zip_selftest_"))
    for label, n_pad in (("plain zip", 10), ("zip64 EOCD zip", 65600)):
        bio = io.BytesIO()
        members = {}
        with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_STORED) as zf:
            for i in range(n_pad):
                zf.writestr(f"{i}.txt", b"x")
            for k, name in enumerate(("258864.h5", "203316.h5")):
                payload = rng.randbytes(7000 + k * 333)
                members[name] = payload
                with zf.open(name, "w", force_zip64=bool(k)) as fh:
                    fh.write(payload)
        blob = bio.getvalue()
        size = len(blob)
        if n_pad > 65535:
            assert b"PK\x06\x06" in blob[-200:], "zip64 EOCD expected"
        tail_start = max(0, size - 4 * 1024 * 1024)
        entries = ddacs_zip.parse_tail(blob[tail_start:], tail_start, size)
        assert len(entries) == n_pad + 2, (label, len(entries))
        cd = {n: (m, c, cs, us, o) for n, m, c, cs, us, o in entries}
        for name, payload in members.items():
            s, e = ddacs_zip.member_range(cd, name, size)
            out = tmp / name
            ddacs_zip.extract(blob[s : e + 1], s, cd, name, out)
            assert out.read_bytes() == payload, label
            bad = bytearray(blob[s : e + 1])
            bad[60] ^= 0xFF
            for broken, why in ((bytes(bad), "corrupted"), (blob[s : s + 100], "short")):
                try:
                    ddacs_zip.extract(broken, s, cd, name, out)
                    raise AssertionError(f"{why} member accepted")
                except ddacs_zip.ZipError:
                    pass
        try:
            ddacs_zip.parse_tail(blob[tail_start:-1], tail_start, size)
            raise AssertionError("truncated tail accepted")
        except ddacs_zip.ZipError:
            pass
        if n_pad > 65535:
            try:
                ddacs_zip.parse_tail(blob[-2000:], size - 2000, size)
                raise AssertionError("tail missing the central directory accepted")
            except ddacs_zip.ZipError:
                pass
        print(f"ok   {label}: {len(entries)} entries, members byte-exact, bad ranges rejected")
    # Central-directory entry whose offset and sizes live in a ZIP64 extra field.
    name = b"400950.h5"
    extra = struct.pack("<HHQQQ", 0x0001, 24, 5_000_000_000, 5_000_000_000, 41_000_000_123)
    entry = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 45, 45, 0, 0, 0, 0, 0x1234ABCD,
                        0xFFFFFFFF, 0xFFFFFFFF, len(name), len(extra), 0, 0, 0, 0, 0xFFFFFFFF) + name + extra
    eocd = struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 1, 1, len(entry), 0, 0)
    got = ddacs_zip.parse_tail(entry + eocd, 0, len(entry) + len(eocd))
    assert got == [("400950.h5", 0, 0x1234ABCD, 5_000_000_000, 5_000_000_000, 41_000_000_123)], got
    shutil.rmtree(tmp, ignore_errors=True)
    print("ok   zip64 extra-field sizes and offset resolved")


def main() -> int:
    rng = random.Random(20261130)
    shape = (4, 25, 3, 6)
    n = 4 * 25 * 3 * 6
    values = []
    for _ in range(n):
        x = rng.uniform(-800.0, 800.0)
        values.append(struct.unpack("<Q", struct.pack("<d", x))[0])
    values[:5] = [0, 0x8000000000000000, 0x7FF8000000000001, 1, 0xFFEFFFFFFFFFFFFF]
    expect_ok("ddacs-like layout, edge chunks along elements", values, shape, (1, 7, 1, 2))
    expect_ok("edge chunks in every dim", values, shape, (3, 7, 2, 4))
    expect_ok("multi-level chunk btree", values, shape, (1, 7, 1, 2), fanout=5)
    expect_ok("continuation message", values, shape, (1, 7, 1, 2), continuation=True)
    expect_ok("filter mask raw chunk", values, shape, (1, 7, 1, 2), raw_first_chunk=True)
    expect_ok("deflate only", values, shape, (2, 9, 3, 3), filters="deflate")
    expect_ok("single chunk bigger than dataset", values, shape, (5, 32, 4, 8))
    expect_fail("fletcher32 rejected", values, shape, (1, 7, 1, 2), "unsupported HDF5 filter id 3", extra_filter=3)
    expect_fail("big-endian rejected", values, shape, (1, 7, 1, 2), "not little-endian", big_endian=True)
    expect_fail("float32 rejected", values, shape, (1, 7, 1, 2), "is not 8", size=4)
    expect_fail("missing chunk rejected", values, shape, (1, 7, 1, 2), "chunk grid mismatch", drop_chunk=True)
    expect_fail("wrong path rejected", values, shape, (1, 7, 1, 2), "lacks 'element_shell_stress'",
                name="element_shell_strain")
    zip_selftest(rng)
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
