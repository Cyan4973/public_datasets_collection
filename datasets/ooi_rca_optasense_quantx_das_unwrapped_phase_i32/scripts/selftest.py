#!/usr/bin/env python3
"""Synthetic self-test for optasense_h5.py and verify.rederive.

A minimal pure-Python HDF5 writer emits files with the structure of the
OptaSense QuantX files: superblock v0, nested symbol-table groups
``/Acquisition/Raw[0]``, group attributes (int, float, fixed string),
``RawData`` [locus, time] int32 chunked with shuffle+deflate through a
version-1 chunk B-tree, a ``Dimensions`` string-array attribute and the
datatype message in a continuation block (as in the real files), plus
``RawDataTime`` int64 with shuffle+deflate.  Variants: partial edge chunks in
both dimensions, multi-level B-trees, a raw (filter-masked) chunk.  Every
decoded trace must equal the generated trace byte-exactly through both the
reader and verify.rederive; malformed files must be rejected.

Run: python3 selftest.py   (writes only to a temporary directory)
"""
from __future__ import annotations

import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import optasense_h5 as h5  # noqa: E402
import verify  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self):
        self.buf = bytearray(96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        a = len(self.buf)
        self.buf += data
        return a


def message(mtype, body, flags=0):
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def object_header(msgs, nmsgs):
    block = b"".join(msgs)
    return struct.pack("<BBHII", 1, 0, nmsgs, 1, len(block)) + b"\x00" * 4 + block


def dataspace(shape):
    body = struct.pack("<BBBB4x", 1, len(shape), 1 if shape else 0, 0)
    return body + (struct.pack(f"<{len(shape)}Q", *shape) * 2 if shape else b"")


def dt_int(size, signed=True, big=False):
    return struct.pack("<BBBBI", 0x10, (0x08 if signed else 0) | (1 if big else 0), 0, 0, size) + \
        struct.pack("<HH", 0, size * 8)


def dt_f32():
    return struct.pack("<BBBBI", 0x11, 0x20, 31, 0, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)


def dt_str(n):
    return struct.pack("<BBBBI", 0x13, 0, 0, 0, n)


def attr(name, dtype, shape, data):
    nb = name.encode() + b"\x00"
    sp = dataspace(shape)
    return struct.pack("<BBHHH", 1, 0, len(nb), len(dtype), len(sp)) + pad8(nb) + pad8(dtype) + pad8(sp) + data


def a_int(name, v):
    return attr(name, dt_int(4, False), (), struct.pack("<I", v))


def a_f32(name, v):
    return attr(name, dt_f32(), (), struct.pack("<f", v))


def a_str(name, s):
    return attr(name, dt_str(len(s) + 1), (), s.encode() + b"\x00")


def a_strs(name, items, n):
    return attr(name, dt_str(n), (len(items),), b"".join(i.encode().ljust(n, b"\x00") for i in items))


def shuffle(data, es):
    count = len(data) // es
    out = bytearray(len(data))
    for b in range(es):
        out[b * count : (b + 1) * count] = data[b : count * es : es]
    return bytes(out)


def chunk_btree(w, entries, ndims, fanout):
    def key(s, m, o):
        return struct.pack("<II", s, m) + struct.pack(f"<{ndims}Q", *o)

    final = key(0, 0, tuple([1 << 40] * (ndims - 1) + [0]))
    items = [(key(s, m, o), a) for s, m, o, a in entries]
    level = 0
    while True:
        nodes = []
        for i in range(0, len(items), fanout):
            grp = items[i : i + fanout]
            body = b"TREE" + struct.pack("<BBH", 1, level, len(grp)) + struct.pack("<QQ", UNDEF, UNDEF)
            for k, c in grp:
                body += k + struct.pack("<Q", c)
            nodes.append((grp[0][0], w.alloc(body + final)))
        if len(nodes) == 1:
            return nodes[0][1]
        items = nodes
        level += 1


def chunked(w, raw, shape, chunk, es, dtype, *, fanout=8, raw_chunk=None, drop_chunk=False,
            extra_filter=None, attrs=(), continuation=True, order_seed=None):
    rank = len(shape)
    filt = [(2, "shuffle", (es,)), (1, "deflate", (4,))]
    if extra_filter:
        filt.append((extra_filter, "other", ()))
    grid = [(a,) for a in range(0, shape[0], chunk[0])] if rank == 1 else \
        [(a, b) for a in range(0, shape[0], chunk[0]) for b in range(0, shape[1], chunk[1])]
    # real files write chunks in time order; emulate a non-sorted physical order
    phys = list(grid)
    if order_seed is not None:
        random.Random(order_seed).shuffle(phys)
    addrs = {}
    row_bytes = (shape[1] if rank == 2 else 1) * es
    ccols = chunk[1] if rank == 2 else 1
    for offs in phys:
        if drop_chunk and offs == grid[-1]:
            continue
        block = bytearray(es * chunk[0] * ccols)
        if rank == 1:
            k = min(chunk[0], shape[0] - offs[0])
            block[: k * es] = raw[offs[0] * es : (offs[0] + k) * es]
        else:
            a, b = offs
            nc = min(ccols, shape[1] - b)
            for i in range(min(chunk[0], shape[0] - a)):
                s = (a + i) * row_bytes + b * es
                block[i * ccols * es : i * ccols * es + nc * es] = raw[s : s + nc * es]
        data = bytes(block)
        mask = 0
        if raw_chunk is not None and offs == raw_chunk:
            mask = 0b11
        else:
            data = zlib.compress(shuffle(data, es), 4)
        addrs[offs] = (len(data), mask, w.alloc(data))
    entries = [(s, m, o + (0,), a) for o in grid if o in addrs for s, m, a in [addrs[o]]]
    btree = chunk_btree(w, entries, rank + 1, fanout)
    fp = struct.pack("<BB6x", 1, len(filt))
    for fid, nm, vals in filt:
        nb = pad8(nm.encode() + b"\x00")
        fp += struct.pack("<HHHH", fid, len(nb), 1, len(vals)) + nb + struct.pack(f"<{len(vals)}I", *vals)
        if len(vals) % 2:
            fp += b"\x00" * 4
    layout = struct.pack("<BBBQ", 3, 2, rank + 1, btree) + struct.pack(f"<{rank + 1}I", *chunk[:rank], es)
    head = [message(1, dataspace(shape)), message(5, struct.pack("<BBBBI", 2, 3, 2, 1, 0), 1),
            message(0x0B, fp, 1), message(8, layout), message(0x12, struct.pack("<BBBBI", 1, 0, 0, 0, 0))]
    head += [message(0x0C, a) for a in attrs]
    tail = [message(3, dtype, 1), message(0, b"\x00" * 8)]
    if continuation:
        blk = b"".join(tail)
        ca = w.alloc(blk)
        msgs = head + [message(0x10, struct.pack("<QQ", ca, len(blk)))]
        return w.alloc(object_header(msgs, len(msgs) + len(tail)))
    return w.alloc(object_header(head + tail, len(head) + len(tail)))


def group(w, links, attrs=()):
    heap_data = b"\x00" * 8
    offs = []
    for n, _a in links:
        offs.append(len(heap_data))
        heap_data += pad8(n.encode() + b"\x00")
    hd = w.alloc(heap_data)
    heap = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, hd))
    ordered = sorted(zip(offs, links), key=lambda x: x[1][0])
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, len(links))
    for off, (_n, a) in ordered:
        snod += struct.pack("<QQII16x", off, a, 0, 0)
    sn = w.alloc(snod)
    gt = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gt += struct.pack("<QQQ", 0, sn, ordered[-1][0] if ordered else 0)
    gta = w.alloc(gt)
    msgs = [message(0x11, struct.pack("<QQ", gta, heap))] + [message(0x0C, a) for a in attrs]
    return w.alloc(object_header(msgs, len(msgs))), gta, heap


def make_file(raw, shape, chunk, times, *, dtype=None, dims=("locus", "time"), **kw):
    nloci, ntime = shape
    w = Writer()
    data_oh = chunked(w, raw, shape, chunk, 4, dtype or dt_int(4), attrs=[a_strs("Dimensions", list(dims), 6)],
                      **kw)
    traw = struct.pack(f"<{ntime}q", *times)
    time_oh = chunked(w, traw, (ntime,), (chunk[1] * 4,), 8, dt_int(8), attrs=[a_int("Count", ntime)])
    raw_attrs = [a_int("NumberOfLoci", nloci), a_f32("OutputDataRate", 200.0), a_str("RawDataUnit", "rad * 2PI/2^16")]
    raw_oh, _, _ = group(w, [("RawData", data_oh), ("RawDataTime", time_oh)], raw_attrs)
    acq_oh, _, _ = group(w, [("Raw[0]", raw_oh)], [a_int("NumberOfLoci", nloci), a_f32("GaugeLength", 51.0476188659668),
                                                   a_f32("SpatialSamplingInterval", 2.0419046878814697),
                                                   a_str("VendorCode", "OptaSense IU Setup 1.7.3 test")])
    root_oh, gta, heap = group(w, [("Acquisition", acq_oh)])
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", gta, heap)
    assert len(sb) == 96
    w.buf[:96] = sb
    return bytes(w.buf)


def random_raw(rng, nloci, ntime):
    """Random-walk int32 traces, some reaching the int32 limits."""
    out = bytearray()
    for r in range(nloci):
        v = rng.randrange(-(1 << 31), 1 << 31)
        step = rng.choice([50, 3000, 40000])
        vals = []
        for _ in range(ntime):
            v = (v + rng.randrange(-step, step + 1) + (1 << 31)) % (1 << 32) - (1 << 31)
            vals.append(v)
        out += struct.pack(f"<{ntime}i", *vals)
    return bytes(out)


def check_case(label, shape, chunk, loci, rng, **kw):
    raw = random_raw(rng, *shape)
    times = [1636000000000000 + 5000 * i for i in range(shape[1])]
    data = make_file(raw, shape, chunk, times, **kw)
    reader = h5.Reader(data)
    acq = reader.group_attributes(("Acquisition",))
    assert acq["NumberOfLoci"] == shape[0] and abs(acq["GaugeLength"] - 51.0476188659668) < 1e-9, acq
    assert acq["VendorCode"].startswith("OptaSense IU Setup 1.7.3"), acq
    rawg = reader.group_attributes(("Acquisition", "Raw[0]"))
    assert rawg["RawDataUnit"] == "rad * 2PI/2^16" and rawg["OutputDataRate"] == 200.0, rawg
    ds = reader.dataset(("Acquisition", "Raw[0]", "RawData"))
    assert ds.shape == shape and (ds.kind, ds.signed, ds.element_size) == ("int", True, 4)
    assert ds.attributes["Dimensions"] == ["locus", "time"], ds.attributes
    assert [f[0] for f in ds.filters] == [2, 1]
    tds = reader.dataset(("Acquisition", "Raw[0]", "RawDataTime"))
    assert list(struct.unpack(f"<{shape[1]}q", h5.decode_1d(reader, tds))) == times
    rb = shape[1] * 4
    got = dict(h5.iter_selected_rows(reader, ds, loci))
    assert sorted(got) == sorted(set(loci))
    for r in loci:
        assert got[r] == raw[r * rb : (r + 1) * rb], f"{label}: reader trace {r} differs"
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "synthetic.h5"
        p.write_bytes(data)
        vgot = verify.rederive(p, loci, shape, chunk)
        for r in loci:
            assert vgot[r] == raw[r * rb : (r + 1) * rb], f"{label}: verify trace {r} differs"
    print(f"ok   {label}: shape={shape} chunk={chunk} loci={len(loci)}")


def expect_fail(label, shape, chunk, needle, rng, *, verify_too=True, **kw):
    raw = random_raw(rng, *shape)
    times = [5000 * i for i in range(shape[1])]
    data = make_file(raw, shape, chunk, times, **kw)
    try:
        reader = h5.Reader(data)
        ds = reader.dataset(("Acquisition", "Raw[0]", "RawData"))
        list(h5.iter_selected_rows(reader, ds, [0]))
        raise AssertionError(f"{label}: reader accepted a malformed file")
    except h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
    if verify_too:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.h5"
            p.write_bytes(data)
            try:
                verify.rederive(p, [0], shape, chunk)
                raise AssertionError(f"{label}: verify accepted a malformed file")
            except verify.VerifyError:
                pass
    print(f"ok   {label}: rejected")


def main() -> int:
    rng = random.Random(20261223)
    # unshuffle is the exact inverse of shuffle
    blob = bytes(rng.randrange(256) for _ in range(4 * 1001 + 3))
    assert h5.unshuffle(shuffle(blob[: 4 * 1001], 4), 4) == blob[: 4 * 1001]
    print("ok   unshuffle inverts shuffle")
    check_case("exact multiple chunks", (20, 64), (10, 16), [0, 3, 10, 19], rng)
    check_case("edge chunks both dims", (23, 75), (10, 16), [0, 9, 10, 20, 22], rng, order_seed=1)
    check_case("multi-level chunk btree", (37, 90), (5, 8), list(range(0, 37, 4)), rng, fanout=3, order_seed=2)
    check_case("filter-masked raw chunk", (23, 75), (10, 16), [1, 12, 21], rng, raw_chunk=(10, 16))
    check_case("chunk taller than dataset", (7, 40), (10, 16), [0, 6], rng)
    check_case("real chunk shape, every 32nd locus", (1030, 300), (510, 128), list(range(5, 1030, 32)), rng,
               order_seed=3)
    expect_fail("missing chunk", (23, 75), (10, 16), "chunk grid mismatch", rng, drop_chunk=True)
    expect_fail("fletcher32 filter", (23, 75), (10, 16), "unsupported HDF5 filter id 3", rng, extra_filter=3,
                verify_too=False)
    expect_fail("big-endian int32", (23, 75), (10, 16), "not little-endian", rng, dtype=dt_int(4, big=True))
    # float payload is decodable by the reader; build.py rejects it by kind
    raw = random_raw(rng, 23, 75)
    d = make_file(raw, (23, 75), (10, 16), [0] * 75, dtype=dt_f32())
    assert h5.Reader(d).dataset(("Acquisition", "Raw[0]", "RawData")).kind == "float"
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "f.h5"
        p.write_bytes(d)
        try:
            verify.rederive(p, [0], (23, 75), (10, 16))
            raise AssertionError("verify accepted float32 RawData")
        except verify.VerifyError:
            pass
    print("ok   float32 RawData flagged (reader kind=float, verify rejects)")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
