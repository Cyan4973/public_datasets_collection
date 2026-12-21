"""Synthetic self-test of scripts/hlobpq.py (no network, no downloads).

Builds Parquet column chunks from scratch with an independent Thrift compact
writer, RLE/bit-packed hybrid encoder and the ZSTD compressor, then checks
that hlobpq decodes them exactly:
  * DATA_PAGE v1 (levels inside the compressed body, 4-byte length prefixes)
    and DATA_PAGE_V2 (uncompressed levels, compressed and uncompressed bodies)
  * PLAIN and RLE_DICTIONARY/PLAIN_DICTIONARY INT32 values, PLAIN INT64,
    PLAIN and dictionary BYTE_ARRAY (REQUIRED flat columns)
  * max repetition level 1 / max definition level 4 with every definition
    level 0..4: null lists, empty lists, null elements, null leaves, mixed
    in one page, rows spanning a page boundary
  * list assembly into per-row level lists, and the error paths: levels above
    max, a repeated entry continuing an empty or null list, size/count
    mismatches, trailing bytes, truncated chunks, unsupported codecs
  * schema_leaves() max levels for the orderbooks_perps schema shape
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlobpq as P  # noqa: E402

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - CLI fallback
    _zstd = None


def zcompress(data: bytes) -> bytes:
    if _zstd is not None:
        return _zstd.compress(data)
    import subprocess

    return subprocess.run(["zstd", "-q", "-c"], input=data, capture_output=True, check=True).stdout


# ------------------------------------------------- thrift compact writer ----

I32, I64, BIN, LIST, STRUCT, BOOL = "i32", "i64", "bin", "list", "struct", "bool"
_TCODE = {I32: 5, I64: 6, BIN: 8, LIST: 9, STRUCT: 12}


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zz(n: int) -> bytes:
    return _varint((n << 1) ^ (n >> 63))


def _enc_value(t, v) -> bytes:
    if t in (I32, I64):
        return _zz(v)
    if t == BIN:
        return _varint(len(v)) + v
    if t == STRUCT:
        return enc_struct(v)
    if t == LIST:
        et, items = v
        code = _TCODE[et]
        head = bytes([(len(items) << 4) | code]) if len(items) < 15 else bytes([0xF0 | code]) + _varint(len(items))
        return head + b"".join(_enc_value(et, x) for x in items)
    raise AssertionError(t)


def enc_struct(fields) -> bytes:
    """fields: list of (field_id, type, value) in increasing field_id order."""
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        code = (1 if v else 2) if t == BOOL else _TCODE[t]
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | code)
        else:
            out.append(code)
            out += _zz(fid)
        if t != BOOL:
            out += _enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


# ---------------------------------------------------- RLE hybrid encoder ----


def rle_encode(values, bit_width, rng=None) -> bytes:
    """Mix RLE runs (>= 8 equal values) and single bit-packed groups of 8."""
    out = bytearray()
    i = 0
    n = len(values)
    bw_bytes = (bit_width + 7) // 8
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8 and not (rng and rng.random() < 0.2):
            out += _varint((j - i) << 1)
            out += values[i].to_bytes(bw_bytes, "little") if bw_bytes else b""
            i = j
            continue
        group = list(values[i : i + 8])
        group += [0] * (8 - len(group))
        acc = 0
        for k, v in enumerate(group):
            acc |= v << (k * bit_width)
        out += _varint((1 << 1) | 1)
        out += acc.to_bytes(bit_width, "little")  # 8 values * bw bits = bw bytes
        i += 8
    return bytes(out)


# ---------------------------------------------------------- page builders ----


def page_header(ptype, unc, comp, extra):
    return enc_struct([(1, I32, ptype), (2, I32, unc), (3, I32, comp)] + extra)


def dict_page(values_plain: bytes, nvals: int, codec: int, encoding=0) -> bytes:
    body = zcompress(values_plain) if codec == 6 else values_plain
    hdr = page_header(2, len(values_plain), len(body), [(7, STRUCT, [(1, I32, nvals), (2, I32, encoding)])])
    return hdr + body, len(hdr) + len(values_plain)


def plain_i32(vals) -> bytes:
    return struct.pack(f"<{len(vals)}i", *vals)


def plain_ba(vals) -> bytes:
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def dict_indices(idx, bw) -> bytes:
    return bytes([bw]) + rle_encode(idx, bw)


def levels_v1(levels, max_level) -> bytes:
    if max_level == 0:
        return b""
    enc = rle_encode(levels, max_level.bit_length())
    return struct.pack("<I", len(enc)) + enc


def data_page_v1(rep, dfn, value_bytes, nslots, enc, codec, max_rep, max_def):
    raw = (levels_v1(rep, max_rep) if max_rep else b"") + (levels_v1(dfn, max_def) if max_def else b"") + value_bytes
    body = zcompress(raw) if codec == 6 else raw
    hdr = page_header(0, len(raw), len(body), [(5, STRUCT, [(1, I32, nslots), (2, I32, enc), (3, I32, 3), (4, I32, 3)])])
    return hdr + body, len(hdr) + len(raw)


def data_page_v2(rep, dfn, value_bytes, nslots, nnulls, nrows, enc, codec, max_rep, max_def, compressed=True):
    r = rle_encode(rep, max_rep.bit_length()) if max_rep else b""
    d = rle_encode(dfn, max_def.bit_length()) if max_def else b""
    body = zcompress(value_bytes) if (compressed and codec == 6) else value_bytes
    unc = len(r) + len(d) + len(value_bytes)
    comp = len(r) + len(d) + len(body)
    extra = [(8, STRUCT, [(1, I32, nslots), (2, I32, nnulls), (3, I32, nrows), (4, I32, enc),
                          (5, I32, len(d)), (6, I32, len(r)), (7, BOOL, compressed)])]
    hdr = page_header(3, unc, comp, extra)
    return hdr + r + d + body, len(hdr) + unc


def rows_to_levels(rows):
    """Shred per-row level lists (None list / None slot / ('n', None)) into (rep, def, values).

    Each row: None (null list) or a list whose items are int (n present),
    'E' (null element, def 2) or 'N' (element present, n null, def 3)."""
    rep, dfn, vals = [], [], []
    for row in rows:
        if row is None:
            rep.append(0)
            dfn.append(0)
            continue
        if not row:
            rep.append(0)
            dfn.append(1)
            continue
        for k, item in enumerate(row):
            rep.append(0 if k == 0 else 1)
            if item == "E":
                dfn.append(2)
            elif item == "N":
                dfn.append(3)
            else:
                dfn.append(4)
                vals.append(item)
    return rep, dfn, vals


def expect_error(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except P.ParquetError:
        return
    raise AssertionError(f"{fn.__name__} accepted invalid input")


def info_for(buf, ptype, codec, nslots, unc):
    return {"type": ptype, "encodings": [], "codec": codec, "num_values": nslots, "uncompressed": unc,
            "start": 0, "length": len(buf)}


# ------------------------------------------------------------------ tests ----


def test_rle():
    rng = random.Random(7)
    for bw in (1, 2, 3, 5, 8, 12):
        vals = []
        for _ in range(300):
            if rng.random() < 0.4:
                vals += [rng.randrange(1 << bw)] * rng.randrange(1, 40)
            else:
                vals.append(rng.randrange(1 << bw))
        enc = rle_encode(vals, bw, rng)
        assert P.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, bw
    expect_error(P.rle_hybrid, b"\x10", 0, 1, 3, 8)  # RLE run value truncated
    expect_error(P.rle_hybrid, b"\x00\x01", 0, 2, 1, 1)  # zero-length run


def make_nested_rows(rng, nrows, with_nulls):
    rows = []
    for _ in range(nrows):
        u = rng.random()
        if with_nulls and u < 0.03:
            rows.append(None)
        elif u < 0.08:
            rows.append([])
        else:
            k = rng.choice([20, 20, 20, 19, 17, 1])
            row = []
            for _ in range(k):
                v = rng.random()
                if with_nulls and v < 0.02:
                    row.append("E")
                elif with_nulls and v < 0.04:
                    row.append("N")
                else:
                    row.append(min(int(rng.expovariate(0.6)) + 1, 400))
            rows.append(row)
    return rows


def expected_rows(rows):
    out = []
    for row in rows:
        if row is None:
            out.append(None)
        else:
            out.append([None if x in ("E", "N") else x for x in row])
    return out


def build_nested_chunk(rows, codec, page_kinds, rng):
    """Dictionary page + data pages; page boundaries fall on row starts (rep 0)."""
    rep, dfn, vals = rows_to_levels(rows)
    dvals = sorted(set(vals))
    pos_of = {v: i for i, v in enumerate(dvals)}
    bw = max(1, (len(dvals) - 1).bit_length())
    chunk = bytearray()
    unc_total = 0
    if any(k != "plain" for k in page_kinds):
        page, u = dict_page(plain_i32(dvals), len(dvals), codec)
        chunk += page
        unc_total += u
    # split the slot stream into len(page_kinds) pages at row starts
    starts = [i for i, r in enumerate(rep) if r == 0]
    cuts = sorted(set(starts[(len(starts) * k) // len(page_kinds)] for k in range(1, len(page_kinds))))
    bounds = [0] + cuts + [len(rep)]
    vi = 0
    for (a, b), kind in zip(zip(bounds, bounds[1:]), page_kinds):
        prep, pdef = rep[a:b], dfn[a:b]
        npresent = sum(1 for d in pdef if d == 4)
        pvals = vals[vi : vi + npresent]
        vi += npresent
        nrows = sum(1 for r in prep if r == 0)
        if kind == "plain":
            vb, enc = plain_i32(pvals), 0
        else:
            vb, enc = (dict_indices([pos_of[v] for v in pvals], bw) if pvals else b""), (8 if kind != "v1dict2" else 2)
        if kind in ("v2", "v2raw"):
            page, u = data_page_v2(prep, pdef, vb, b - a, (b - a) - npresent, nrows, enc, codec, 1, 4,
                                   compressed=(kind == "v2"))
        else:
            page, u = data_page_v1(prep, pdef, vb, b - a, enc, codec, 1, 4)
        chunk += page
        unc_total += u
    return bytes(chunk), len(rep), unc_total, (rep, dfn, vals)


def test_nested():
    rng = random.Random(11)
    configs = [
        (6, ["v1"], False),
        (6, ["v1", "v1", "v1dict2"], True),
        (6, ["v2", "v1", "v2raw"], True),
        (0, ["plain", "plain"], True),
        (0, ["v2raw", "v1"], False),
        (6, ["v1", "plain"], True),  # dictionary overflow fallback to PLAIN
    ]
    for codec, kinds, with_nulls in configs:
        rows = make_nested_rows(rng, 600, with_nulls)
        # force edge rows: leading empty list, null list, single null element, single null leaf
        rows[:4] = [[], None if with_nulls else [], ["E"] if with_nulls else [3], ["N", 7] if with_nulls else [7]]
        buf, nslots, unc, (rep, dfn, vals) = build_nested_chunk(rows, codec, kinds, rng)
        info = info_for(buf, P.INT32, codec, nslots, unc)
        stats = {}
        r2, d2, v2 = P.decode_column_chunk(buf, info, P.INT32, 1, 4, stats)
        assert r2 == rep and d2 == dfn and list(v2) == vals, (codec, kinds)
        got, nulls = P.assemble_lists(r2, d2, v2, 4)
        assert got == expected_rows(rows), (codec, kinds)
        assert nulls == sum(1 for row in rows if row for x in row if x in ("E", "N"))
        # corruption: truncated, trailing byte, wrong uncompressed total, wrong count
        expect_error(P.decode_column_chunk, buf[:-1], dict(info, length=len(buf) - 1), P.INT32, 1, 4)
        expect_error(P.decode_column_chunk, buf + b"\x00", dict(info, length=len(buf) + 1), P.INT32, 1, 4)
        expect_error(P.decode_column_chunk, buf, dict(info, uncompressed=unc + 1), P.INT32, 1, 4)
        expect_error(P.decode_column_chunk, buf, dict(info, num_values=nslots + 1), P.INT32, 1, 4)
        expect_error(P.decode_column_chunk, buf, info, P.INT64, 1, 4)
        # declaring a smaller max def level must be caught (levels above max)
        expect_error(P.decode_column_chunk, buf, info, P.INT32, 1, 3)


def test_assemble_errors():
    expect_error(P.assemble_lists, [0, 1], [1, 4], [5], 4)  # continues an empty list
    expect_error(P.assemble_lists, [0, 1], [0, 4], [5], 4)  # continues a null list
    expect_error(P.assemble_lists, [1], [4], [5], 4)  # first slot is a continuation
    expect_error(P.assemble_lists, [0, 1], [4, 1], [5], 4)  # list-level def inside a list
    expect_error(P.assemble_lists, [0], [4], [5, 6], 4)  # unconsumed values
    expect_error(P.assemble_lists, [0], [3], [], 3)  # wrong max def
    rows, nulls = P.assemble_lists([0, 0, 1, 1, 0, 0], [1, 4, 2, 3, 0, 4], [9, 8], 4)
    assert rows == [[], [9, None, None], None, [8]] and nulls == 2


def test_flat():
    rng = random.Random(5)
    for codec in (0, 6):
        # BYTE_ARRAY dictionary column (coin/dex shape), REQUIRED
        names = [b"BTC", b"ETH", b"kPEPE", b"0G", b"hyperliquid", b""]
        col = [rng.choice(names) for _ in range(500)]
        dvals = sorted(set(col))
        pos = {v: i for i, v in enumerate(dvals)}
        bw = max(1, (len(dvals) - 1).bit_length())
        p0, u0 = dict_page(plain_ba(dvals), len(dvals), codec)
        p1, u1 = data_page_v1([], [], dict_indices([pos[v] for v in col[:300]], bw), 300, 8, codec, 0, 0)
        p2, u2 = data_page_v2([], [], dict_indices([pos[v] for v in col[300:]], bw), 200, 0, 200, 2, codec, 0, 0)
        buf = p0 + p1 + p2
        info = info_for(buf, P.BYTE_ARRAY, codec, 500, u0 + u1 + u2)
        r, d, v = P.decode_column_chunk(buf, info, P.BYTE_ARRAY, 0, 0)
        assert r is None and d is None and v == col
        # PLAIN BYTE_ARRAY
        p, u = data_page_v1([], [], plain_ba(col), 500, 0, codec, 0, 0)
        assert P.decode_column_chunk(p, info_for(p, P.BYTE_ARRAY, codec, 500, u), P.BYTE_ARRAY, 0, 0)[2] == col
        # INT64 time column, PLAIN and dictionary
        times = [1765843200079000 + 60_000_000 * k + rng.randrange(-50_000, 50_000) for k in range(400)]
        p, u = data_page_v1([], [], struct.pack("<400q", *times), 400, 0, codec, 0, 0)
        assert list(P.decode_column_chunk(p, info_for(p, P.INT64, codec, 400, u), P.INT64, 0, 0)[2]) == times
        dv = sorted(set(times))
        pp = {v: i for i, v in enumerate(dv)}
        bw = (len(dv) - 1).bit_length()
        q0, w0 = dict_page(struct.pack(f"<{len(dv)}q", *dv), len(dv), codec)
        q1, w1 = data_page_v1([], [], dict_indices([pp[t] for t in times], bw), 400, 8, codec, 0, 0)
        buf = q0 + q1
        assert list(P.decode_column_chunk(buf, info_for(buf, P.INT64, codec, 400, w0 + w1), P.INT64, 0, 0)[2]) == times
        # a REQUIRED column must not carry v2 level bytes
        bad, ub = data_page_v2([0] * 10, [], plain_i32(list(range(10))), 10, 0, 10, 0, codec, 1, 0)
        expect_error(P.decode_column_chunk, bad, info_for(bad, P.INT32, codec, 10, ub), P.INT32, 0, 0)
    # unsupported codec (SNAPPY = 1) is rejected
    p, u = data_page_v1([], [], plain_i32([1, 2, 3]), 3, 0, 0, 0, 0)
    expect_error(P.decode_column_chunk, p, dict(info_for(p, P.INT32, 1, 3, u)), P.INT32, 0, 0)


def test_schema_and_footer():
    def el(name, rep=None, ptype=None, conv=None, nch=None):
        f = []
        if ptype is not None:
            f.append((1, I32, ptype))
        if rep is not None:
            f.append((3, I32, rep))
        f.append((4, BIN, name.encode()))
        if nch is not None:
            f.append((5, I32, nch))
        if conv is not None:
            f.append((6, I32, conv))
        return f

    schema = [el("duckdb_schema", rep=0, nch=4), el("coin", 0, 6, 0), el("time", 0, 2, 10),
              el("bids", 1, None, 3, 1), el("list", 2, nch=1), el("element", 1, nch=3),
              el("px", 1, 6, 0), el("sz", 1, 6, 0), el("n", 1, 1, 13),
              el("asks", 1, None, 3, 1), el("list", 2, nch=1), el("element", 1, nch=1), el("n", 1, 1, 13)]
    meta = enc_struct([(1, I32, 1), (2, LIST, (STRUCT, schema)), (3, I64, 1440), (4, LIST, (STRUCT, []))])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = P.read_footer(tail)
    lv = P.schema_leaves(m)
    assert lv["coin"]["max_rep"] == 0 and lv["coin"]["max_def"] == 0 and lv["coin"]["physical_type"] == 6
    assert lv["time"]["converted_type"] == 10
    for side in ("bids", "asks"):
        n = lv[f"{side}.list.element.n"]
        assert (n["max_rep"], n["max_def"], n["physical_type"], n["converted_type"]) == (1, 4, 1, 13), n
        assert n["repetitions"] == [1, 2, 1, 1]
    assert lv["bids.list.element.px"]["max_def"] == 4
    expect_error(P.footer_length, b"\x00\x00\x00\x00PAR2")
    expect_error(P.read_footer, struct.pack("<I", len(meta) + 1) + b"PAR1")


def main():
    test_rle()
    test_nested()
    test_assemble_errors()
    test_flat()
    test_schema_and_footer()
    print("selftest_hlobpq=ok (rle, nested v1/v2 dict/plain zstd/uncompressed def 0-4, assembly, flat BYTE_ARRAY/INT64, schema, footer, error paths)")


if __name__ == "__main__":
    main()
