"""Synthetic self-test of solpq / soltx value conversion (no data, no network).

Covers: snappy literals (short and 1/2-byte extended lengths), copy-1/2/4 tags
including overlapping copies; RLE/bit-packed hybrid with mixed runs and a
truncated final group; Thrift compact FileMetaData with the real nested
schema shape (balance_changes LIST -> list -> element{account,before,after}),
leaf max repetition/definition levels and column-chunk lookup; nested FLBA(16)
column chunks with null lists, empty lists, multi-element lists spanning
pages, DATA_PAGE v1 PLAIN, a PLAIN dictionary page with RLE_DICTIONARY and
PLAIN_DICTIONARY pages, a dictionary-overflow fallback to PLAIN, DATA_PAGE_V2
(compressed and uncompressed bodies); the DECIMAL(38,9) -> uint64 lamport
conversion on both build and verify paths; and negative cases that must raise
(unknown value encoding, unknown codec, size mismatches, negative,
non-integral and overflowing balances).
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import solpq  # noqa: E402
import soltx  # noqa: E402


def uvarint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n):
    return (n << 1) ^ (n >> 63)


def expect_raise(fn, *args, exc=(solpq.ParquetError, soltx.RecipeError)):
    try:
        fn(*args)
    except exc:
        return
    raise AssertionError(f"{fn.__name__} accepted bad input")


# ------------------------------------------------------------ snappy enc ----


def sn_literal(data):
    n = len(data) - 1
    if n < 60:
        return bytes([n << 2]) + data
    if n < 256:
        return bytes([60 << 2, n]) + data
    return bytes([61 << 2]) + n.to_bytes(2, "little") + data


def sn_copy1(length, offset):
    assert 4 <= length <= 11 and offset < 2048
    return bytes([1 | ((length - 4) << 2) | ((offset >> 8) << 5), offset & 0xFF])


def sn_copy2(length, offset):
    assert 1 <= length <= 64 and offset < 65536
    return bytes([2 | ((length - 1) << 2)]) + offset.to_bytes(2, "little")


def sn_copy4(length, offset):
    return bytes([3 | ((length - 1) << 2)]) + offset.to_bytes(4, "little")


def sn_compress(data):
    """Tiny greedy compressor: literals plus copy-2 of repeated 8-byte words."""
    out = bytearray(uvarint(len(data)))
    i = 0
    lit_start = 0
    last = {}
    while i + 8 <= len(data):
        w = data[i : i + 8]
        j = last.get(w)
        last[w] = i
        if j is not None and i - j < 65536:
            if i > lit_start:
                for k in range(lit_start, i, 200):
                    out += sn_literal(data[k : min(i, k + 200)])
            ln = 8
            while i + ln < len(data) and ln < 64 and data[j + ln] == data[i + ln]:
                ln += 1
            out += sn_copy2(ln, i - j)
            i += ln
            lit_start = i
        else:
            i += 1
    if lit_start < len(data):
        for k in range(lit_start, len(data), 200):
            out += sn_literal(data[k : min(len(data), k + 200)])
    return bytes(out)


def test_snappy():
    expected = bytearray()
    stream = bytearray()
    stream += sn_literal(b"abc")
    expected += b"abc"
    stream += sn_copy1(10, 3)
    expected += (b"abc" * 4)[:10]
    stream += sn_copy2(64, 1)
    expected += bytes([expected[-1]]) * 64
    lit = bytes(range(256)) * 2
    stream += sn_literal(lit[:100])
    expected += lit[:100]
    stream += sn_literal(lit[:300])
    expected += lit[:300]
    stream += sn_copy4(20, 350)
    start = len(expected) - 350
    expected += expected[start : start + 20]
    stream += sn_copy2(33, 7)
    start = len(expected) - 7
    for k in range(33):
        expected.append(expected[start + k])
    blob = uvarint(len(expected)) + bytes(stream)
    assert solpq.snappy_decompress(blob) == bytes(expected), "snappy hand-built stream"
    for bad in (uvarint(4) + sn_copy1(4, 1), uvarint(5) + sn_literal(b"abcd"), uvarint(3) + sn_literal(b"abcd")):
        expect_raise(solpq.snappy_decompress, bad)
    rnd = random.Random(7)
    data = b"".join(enc16(rnd.choice([1, 2039280, 0, rnd.randrange(10**15)])) for _ in range(4000))
    assert solpq.snappy_decompress(sn_compress(data)) == data, "snappy round trip"


# --------------------------------------------------------------- RLE enc ----


def rle_encode(values, bw, plan):
    out = bytearray()
    i = 0
    byte_width = (bw + 7) // 8
    for kind, n in plan:
        if kind == "rle":
            v = values[i]
            assert all(x == v for x in values[i : i + n])
            out += uvarint(n << 1) + v.to_bytes(byte_width, "little")
            i += n
        else:
            vals = values[i : i + 8 * n] + [0] * max(0, 8 * n - len(values[i:]))
            acc = 0
            for k, v in enumerate(vals):
                acc |= v << (k * bw)
            out += uvarint((n << 1) | 1) + acc.to_bytes((8 * n * bw + 7) // 8, "little")
            i += 8 * n
    assert i >= len(values)
    return bytes(out)


def auto_rle(values, bw):
    plan = []
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8:
            plan.append(("rle", j - i))
            i = j
        else:
            g = min(4, (n - i + 7) // 8)
            plan.append(("bp", g))
            i += 8 * g
    return rle_encode(values, bw, plan)


def test_rle():
    rnd = random.Random(3)
    for bw in (1, 3, 7, 12):
        vals = []
        for _ in range(40):
            if rnd.random() < 0.4:
                vals += [rnd.randrange(1 << bw)] * rnd.randrange(8, 40)
            else:
                vals += [rnd.randrange(1 << bw) for _ in range(rnd.randrange(1, 30))]
        enc = auto_rle(vals, bw)
        assert solpq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
    enc = uvarint(3) + bytes([0b101])
    assert solpq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    expect_raise(solpq.rle_hybrid, uvarint(8 << 1), 0, 1, 8, 8)


# ------------------------------------------------------------ thrift enc ----


def t_struct(fields):
    out = bytearray()
    last = 0
    for fid, typ, val in fields:
        if typ == "bool":
            tcode = 1 if val else 2
        else:
            tcode = {"i32": 5, "i64": 6, "bin": 8, "list": 9, "struct": 12}[typ]
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | tcode)
        else:
            out.append(tcode)
            out += uvarint(zz(fid))
        last = fid
        if typ in ("i32", "i64"):
            out += uvarint(zz(val))
        elif typ == "bin":
            out += uvarint(len(val)) + val
        elif typ == "struct":
            out += t_struct(val)
        elif typ == "list":
            etype, items = val
            ecode = {"i32": 5, "bin": 8, "struct": 12}[etype]
            out.append((len(items) << 4) | ecode if len(items) < 15 else 0xF0 | ecode)
            if len(items) >= 15:
                out += uvarint(len(items))
            for it in items:
                if etype == "i32":
                    out += uvarint(zz(it))
                elif etype == "bin":
                    out += uvarint(len(it)) + it
                else:
                    out += t_struct(it)
    out.append(0)
    return bytes(out)


def se(name, rep, children=None, ptype=None, tlen=None, conv=None):
    f = []
    if ptype is not None:
        f.append((1, "i32", ptype))
    if tlen is not None:
        f.append((2, "i32", tlen))
    f.append((3, "i32", rep))
    f.append((4, "bin", name.encode()))
    if children is not None:
        f.append((5, "i32", children))
    if conv is not None:
        f.append((6, "i32", conv))
        if conv == 5:
            f += [(7, "i32", 9), (8, "i32", 38)]
    return f


def build_footer(chunk_specs):
    """chunk_specs: list of (num_rows, [(path, start, length, num_values, unc)])."""
    schema = [
        [(4, "bin", b"duckdb_schema"), (5, "i32", 3)],
        se("signature", 1, ptype=6, conv=0),
        se("block_slot", 1, ptype=2),
        se("balance_changes", 1, children=1, conv=3),
        se("list", 2, children=1),
        se("element", 1, children=3),
        se("account", 1, ptype=6, conv=0),
        se("before", 1, ptype=7, tlen=16, conv=5),
        se("after", 1, ptype=7, tlen=16, conv=5),
    ]
    rgs = []
    total_rows = 0
    for nrows, cols in chunk_specs:
        ccs = []
        for path, start, length, nv, unc in cols:
            md = [
                (1, "i32", 7),
                (2, "list", ("i32", [0])),
                (3, "list", ("bin", [p.encode() for p in path])),
                (4, "i32", 1),
                (5, "i64", nv),
                (6, "i64", unc),
                (7, "i64", length),
                (9, "i64", start),
            ]
            ccs.append([(2, "i64", start), (3, "struct", md)])
        rgs.append([(1, "list", ("struct", ccs)), (2, "i64", 0), (3, "i64", nrows)])
        total_rows += nrows
    meta = t_struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", total_rows), (4, "list", ("struct", rgs))])
    return meta + struct.pack("<I", len(meta)) + b"PAR1"


# ------------------------------------------------------- chunk building ----


def enc16(lamports):
    return (lamports * 10**9).to_bytes(16, "big", signed=True)


def make_records(rnd, n):
    """Each record: None (null list), [] (empty list) or a list of lamports."""
    motifs = [1, 0, 2039280, 1461600, 23385600, 5000000000]
    recs = []
    for _ in range(n):
        u = rnd.random()
        if u < 0.04:
            recs.append(None)
        elif u < 0.08:
            recs.append([])
        else:
            recs.append([rnd.choice(motifs) if rnd.random() < 0.6 else rnd.randrange(2**63) for _ in range(rnd.randrange(1, 9))])
    return recs


def levels(recs):
    reps, defs, vals = [], [], []
    for r in recs:
        if r is None:
            reps.append(0)
            defs.append(0)
        elif not r:
            reps.append(0)
            defs.append(1)
        else:
            for i, v in enumerate(r):
                reps.append(0 if i == 0 else 1)
                defs.append(4)
                vals.append(v)
    return reps, defs, vals


def lvl_v1(lv, bw):
    body = auto_rle(lv, bw)
    return struct.pack("<I", len(body)) + body


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr + body, len(hdr) + unc


def v1_page(reps, defs, value_bytes, enc, codec=1):
    data = lvl_v1(reps, 1) + lvl_v1(defs, 3) + value_bytes
    body = sn_compress(data) if codec == 1 else data
    return page(0, len(data), body, 5, [(1, "i32", len(defs)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])


def v2_page(reps, defs, value_bytes, enc, compressed=True):
    rl = auto_rle(reps, 1)
    dl = auto_rle(defs, 3)
    body = sn_compress(value_bytes) if compressed else value_bytes
    nnull = sum(1 for d in defs if d != 4)
    nrows = sum(1 for r in reps if r == 0)
    fields = [
        (1, "i32", len(defs)),
        (2, "i32", nnull),
        (3, "i32", nrows),
        (4, "i32", enc),
        (5, "i32", len(dl)),
        (6, "i32", len(rl)),
        (7, "bool", compressed),
    ]
    return page(3, len(rl) + len(dl) + len(value_bytes), rl + dl + body, 8, fields)


def split_records(recs, k):
    step = (len(recs) + k - 1) // k
    return [recs[i : i + step] for i in range(0, len(recs), step)]


def dict_values(vals, dictionary):
    pos = {v: i for i, v in enumerate(dictionary)}
    idx = [pos[v] for v in vals]
    bw = max(1, (len(dictionary) - 1).bit_length())
    return bytes([bw]) + auto_rle(idx, bw)


def build_chunk(recs, mode):
    """mode: 'v1plain', 'dict', 'v2'."""
    out = bytearray()
    unc = 0
    groups = split_records(recs, 3)
    if mode == "v1plain":
        for g in groups:
            r, d, v = levels(g)
            b, u = v1_page(r, d, b"".join(enc16(x) for x in v), 0)
            out += b
            unc += u
    elif mode == "dict":
        allv = levels(recs)[2]
        small = sorted(set(x for x in allv if x < 10**10))
        dictionary = small
        draw = b"".join(enc16(x) for x in dictionary)
        b, u = page(2, len(draw), sn_compress(draw), 7, [(1, "i32", len(dictionary)), (2, "i32", 2)])
        out += b
        unc += u
        # first group: dictionary-encodable subset replaced by motifs only
        for gi, g in enumerate(groups):
            r, d, v = levels(g)
            if gi < 2 and all(x in set(dictionary) for x in v):
                b, u = v1_page(r, d, dict_values(v, dictionary), 8 if gi == 0 else 2)
            else:
                b, u = v1_page(r, d, b"".join(enc16(x) for x in v), 0)  # overflow fallback
            out += b
            unc += u
    elif mode == "v2":
        for gi, g in enumerate(groups):
            r, d, v = levels(g)
            b, u = v2_page(r, d, b"".join(enc16(x) for x in v), 0, compressed=gi != 1)
            out += b
            unc += u
    return bytes(out), unc


def test_chunks():
    rnd = random.Random(11)
    path = ("balance_changes", "list", "element", "before")
    for mode in ("v1plain", "dict", "v2"):
        recs = make_records(rnd, 700)
        if mode == "dict":
            # make the first two thirds dictionary-encodable
            cut = 2 * ((len(recs) + 2) // 3)
            recs = [r if (r is None or i >= cut) else [x % 7 for x in r] for i, r in enumerate(recs)]
        buf, unc = build_chunk(recs, mode)
        reps, defs, vals = levels(recs)
        footer = build_footer([(len(recs), [(path, 4, len(buf), len(defs), unc)])])
        meta = solpq.read_footer(b"junk" + footer)
        el, mr, md = solpq.leaf_info(meta, path)
        assert (mr, md) == (1, 4) and el[2] == 16 and el[6] == 5, (mr, md, el)
        (nrows, info), = solpq.column_chunks(meta, path)
        assert nrows == len(recs) and info["start"] == 4 and info["length"] == len(buf)
        st = {}
        r2, d2, v2 = solpq.decode_flba_chunk(buf, info, 16, 1, 4, st)
        assert list(r2) == reps and list(d2) == defs, f"{mode}: levels"
        assert v2 == b"".join(enc16(x) for x in vals), f"{mode}: values"
        assert list(soltx.to_lamports_build(v2)) == vals, f"{mode}: build conversion"
        assert list(soltx.to_lamports_verify(v2)) == vals, f"{mode}: verify conversion"
        if mode == "dict":
            assert st.get("page_type_2") == 1 and st.get("encoding_8") and st.get("encoding_2") and st.get("encoding_0"), st
        if mode == "v2":
            assert st.get("page_type_3") == 3, st
        # wrong sizes must raise
        bad = dict(info, uncompressed=info["uncompressed"] + 1)
        expect_raise(solpq.decode_flba_chunk, buf, bad, 16, 1, 4)
        bad = dict(info, num_values=info["num_values"] + 1)
        expect_raise(solpq.decode_flba_chunk, buf + b"\x00", dict(bad, length=len(buf) + 1), 16, 1, 4)
        expect_raise(solpq.decode_flba_chunk, buf, dict(info, codec=4), 16, 1, 4)
    # unknown value encoding (DELTA_BYTE_ARRAY = 7) must raise
    recs = make_records(rnd, 50)
    r, d, v = levels(recs)
    b, u = v1_page(r, d, b"".join(enc16(x) for x in v), 7)
    info = {"type": 7, "codec": 1, "num_values": len(d), "uncompressed": u, "length": len(b), "start": 0, "encodings": [7]}
    expect_raise(solpq.decode_flba_chunk, b, info, 16, 1, 4)
    # missing schema leaf must raise
    footer = build_footer([(1, [(("balance_changes", "list", "element", "before"), 4, 10, 1, 10)])])
    expect_raise(solpq.leaf_info, solpq.read_footer(footer), ("balance_changes", "list", "element", "fee"))


def test_conversion():
    for bad in ((-1 * 10**9).to_bytes(16, "big", signed=True), (10**9 + 1).to_bytes(16, "big"), (2**64 * 10**9).to_bytes(16, "big")):
        expect_raise(soltx.to_lamports_build, bad)
        expect_raise(soltx.to_lamports_verify, bad)
    edge = [0, 1, 2**32, 2**64 - 1, 2039280]
    raw = b"".join(enc16(x) for x in edge)
    assert list(soltx.to_lamports_build(raw)) == edge
    assert list(soltx.to_lamports_verify(raw)) == edge


def main():
    test_snappy()
    test_rle()
    test_chunks()
    test_conversion()
    print("selftest_solpq: ok")


if __name__ == "__main__":
    main()
