"""Synthetic self-test of hlpq (no data, no network).

Covers: snappy literals (short and 1/2-byte extended lengths), copy-1/2/4 tags
including overlapping copies (offset < length) and a greedy-compressor round
trip; RLE/bit-packed hybrid with mixed runs and a truncated final group;
Thrift compact footer parsing including the DECIMAL schema fields
(converted_type, scale, precision, LogicalType.DECIMAL) and the long list
header; REQUIRED FLBA(9) DECIMAL column chunks with PLAIN v1 pages, a PLAIN
FLBA dictionary page with RLE_DICTIONARY / PLAIN_DICTIONARY pages, a
dictionary-overflow fallback to PLAIN, DATA_PAGE_V2 pages (compressed and
uncompressed bodies), negative values and the int64 extremes; and negative
cases that must raise (int64 overflow, level bytes or nulls on a REQUIRED
page, truncation, trailing bytes, wrong counts/sizes/physical type).
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlpq  # noqa: E402

W = 9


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


def must_raise(fn, what):
    try:
        fn()
    except hlpq.ParquetError:
        return
    raise AssertionError(f"accepted {what}")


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
    """Tiny greedy compressor: literals plus copy-2 of repeated 9-byte words."""
    out = bytearray(uvarint(len(data)))
    i = 0
    lit_start = 0
    last = {}
    while i + 9 <= len(data):
        w = data[i : i + 9]
        j = last.get(w)
        last[w] = i
        if j is not None and i - j < 65536:
            if i > lit_start:
                for k in range(lit_start, i, 200):
                    out += sn_literal(data[k : min(i, k + 200)])
            ln = 9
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
    stream += sn_copy1(10, 3)  # overlap: offset 3 < length 10
    expected += (b"abc" * 4)[:10]
    stream += sn_copy2(64, 1)  # run-length style overlap (offset 1)
    expected += bytes([expected[-1]]) * 64
    lit = bytes(range(256)) * 2
    stream += sn_literal(lit[:100])  # 1-byte extended literal length
    expected += lit[:100]
    stream += sn_literal(lit[:300])  # 2-byte extended literal length
    expected += lit[:300]
    stream += sn_copy4(20, 350)
    start = len(expected) - 350
    expected += expected[start : start + 20]
    stream += sn_copy2(33, 7)  # overlap with copy-2
    start = len(expected) - 7
    for k in range(33):
        expected.append(expected[start + k])
    blob = uvarint(len(expected)) + bytes(stream)
    assert hlpq.snappy_decompress(blob) == bytes(expected), "snappy hand-built stream"
    for bad in (uvarint(4) + sn_copy1(4, 1), uvarint(5) + sn_literal(b"abcd"), uvarint(3) + sn_literal(b"abcd")):
        must_raise(lambda: hlpq.snappy_decompress(bad), "a bad snappy stream")
    rnd = random.Random(7)
    data = b"".join(rnd.choice([0, 10**10, -(10**9), rnd.randrange(-(10**15), 10**15)]).to_bytes(W, "big", signed=True)
                    for _ in range(5000))
    assert hlpq.snappy_decompress(sn_compress(data)) == data, "snappy round trip"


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
    for bw in (1, 3, 7, 12, 20):
        vals = []
        for _ in range(40):
            if rnd.random() < 0.4:
                vals += [rnd.randrange(1 << bw)] * rnd.randrange(8, 40)
            else:
                vals += [rnd.randrange(1 << bw) for _ in range(rnd.randrange(1, 30))]
        enc = auto_rle(vals, bw)
        assert hlpq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
    enc = uvarint(3) + bytes([0b101])
    assert hlpq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    must_raise(lambda: hlpq.rle_hybrid(uvarint(8 << 1), 0, 1, 8, 8), "a truncated RLE run")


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


# ------------------------------------------------------- chunk building ----


def flba(vals):
    return b"".join(v.to_bytes(W, "big", signed=True) for v in vals)


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr, body


def build_chunk(rows, codec, layout):
    """rows: list of ints (REQUIRED column). layout: list of (kind, n)."""
    comp = sn_compress if codec == 1 else (lambda b: b)
    parts = []
    distinct = sorted(set(rows))
    dindex = {v: i for i, v in enumerate(distinct)}
    bw = max(1, (len(distinct) - 1).bit_length())
    if any(k.endswith("dict") for k, _ in layout):
        raw = flba(distinct)
        parts.append(page(2, len(raw), comp(raw), 7, [(1, "i32", len(distinct)), (2, "i32", 0)]))
    pos = 0
    for kind, n in layout:
        chunk = rows[pos : pos + n]
        pos += n
        if kind.endswith("dict"):
            vals = bytes([bw]) + auto_rle([dindex[v] for v in chunk], bw)
            enc = 8 if kind == "v2dict" else 2
        else:
            vals = flba(chunk)
            enc = 0
        if kind.startswith("v1"):
            parts.append(page(0, len(vals), comp(vals), 5, [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]))
        else:
            compressed = kind != "v2plain_raw"
            body = comp(vals) if compressed else vals
            sub = [(1, "i32", n), (2, "i32", 0), (3, "i32", n), (4, "i32", enc), (5, "i32", 0), (6, "i32", 0),
                   (7, "bool", compressed)]
            parts.append(page(3, len(vals), body, 8, sub))
    assert pos == len(rows)
    buf = b"".join(h + b for h, b in parts)
    unc = 0
    for h, _ in parts:
        ph = hlpq.CompactReader(h).struct()
        unc += len(h) + ph[2]
    info = {"type": hlpq.FIXED_LEN_BYTE_ARRAY, "codec": codec, "num_values": len(rows), "uncompressed": unc,
            "start": 0, "length": len(buf)}
    return buf, info


def test_chunks():
    rnd = random.Random(11)
    rows = []
    for _ in range(3000):
        r = rnd.random()
        if r < 0.5:
            rows.append(0)
        elif r < 0.8:
            rows.append(rnd.randrange(-(10**6), 10**6) * 10**4)
        else:
            rows.append(rnd.randrange(-(10**16), 10**16))
    rows[5] = hlpq.INT64_MIN
    rows[6] = hlpq.INT64_MAX
    rows[7] = -1
    layouts = [
        [("v1plain", 3000)],
        [("v1dict", 1000), ("v1dict", 1000), ("v1dict", 1000)],
        [("v1dict", 1200), ("v1plain", 900), ("v1plain", 900)],  # dictionary overflow fallback
        [("v2dict", 1500), ("v2plain", 1000), ("v2plain_raw", 500)],
        [("v1dict", 700), ("v2dict", 800), ("v1plain", 750), ("v2plain", 750)],
    ]
    for codec in (0, 1):
        for layout in layouts:
            buf, info = build_chunk(rows, codec, layout)
            st = {}
            vals = hlpq.decode_flba_decimal_chunk(buf, info, W, st)
            assert list(vals) == rows, f"chunk codec={codec} layout={layout}"
    # little-endian int64 output bytes
    buf, info = build_chunk(rows, 1, layouts[0])
    vals = hlpq.decode_flba_decimal_chunk(buf, info, W)
    if sys.byteorder != "little":
        vals.byteswap()
    assert vals.tobytes() == struct.pack(f"<{len(rows)}q", *rows)
    # value beyond int64 must raise
    big = rows[:10] + [1 << 63]
    raw = flba(big)
    hdr, body = page(0, len(raw), sn_compress(raw), 5, [(1, "i32", len(big)), (2, "i32", 0), (3, "i32", 3), (4, "i32", 3)])
    b2 = hdr + body
    info2 = {"type": 7, "codec": 1, "num_values": len(big), "uncompressed": len(hdr) + len(raw), "start": 0, "length": len(b2)}
    must_raise(lambda: hlpq.decode_flba_decimal_chunk(b2, info2, W), "an int64 overflow")
    # REQUIRED v2 page with definition-level bytes or nulls must raise
    vals_raw = flba(rows[:100])
    for sub in (
        [(1, "i32", 100), (2, "i32", 0), (3, "i32", 100), (4, "i32", 0), (5, "i32", 2), (6, "i32", 0), (7, "bool", False)],
        [(1, "i32", 100), (2, "i32", 3), (3, "i32", 100), (4, "i32", 0), (5, "i32", 0), (6, "i32", 0), (7, "bool", False)],
    ):
        hdr, body = page(3, len(vals_raw), vals_raw, 8, sub)
        b3 = hdr + body
        info3 = {"type": 7, "codec": 0, "num_values": 100, "uncompressed": len(hdr) + len(vals_raw), "start": 0,
                 "length": len(b3)}
        must_raise(lambda: hlpq.decode_flba_decimal_chunk(b3, info3, W), "levels/nulls on a REQUIRED page")
    # structural corruption
    buf, info = build_chunk(rows, 1, layouts[2])
    for mutate in (
        lambda b, i: (b[:-1], dict(i, length=len(b) - 1)),
        lambda b, i: (b + b"\x00", dict(i, length=len(b) + 1)),
        lambda b, i: (b, dict(i, num_values=i["num_values"] + 1)),
        lambda b, i: (b, dict(i, uncompressed=i["uncompressed"] + 1)),
        lambda b, i: (b, dict(i, type=2)),
        lambda b, i: (b, dict(i, length=i["length"] + 5)),
    ):
        mb, mi = mutate(buf, info)
        must_raise(lambda: hlpq.decode_flba_decimal_chunk(mb, mi, W), "a corrupted chunk")
    # PLAIN page whose byte length is not a multiple of the width
    raw = flba(rows[:50]) + b"\x00"
    hdr, body = page(0, len(raw), raw, 5, [(1, "i32", 50), (2, "i32", 0), (3, "i32", 3), (4, "i32", 3)])
    b4 = hdr + body
    info4 = {"type": 7, "codec": 0, "num_values": 50, "uncompressed": len(hdr) + len(raw), "start": 0, "length": len(b4)}
    must_raise(lambda: hlpq.decode_flba_decimal_chunk(b4, info4, W), "a PLAIN page with trailing bytes")


def test_footer():
    def col(name, start, length, unc, ptype):
        md = [
            (1, "i32", ptype),
            (2, "list", ("i32", [0, 3])),
            (3, "list", ("bin", [name])),
            (4, "i32", 1),
            (5, "i64", 1000),
            (6, "i64", unc),
            (7, "i64", length),
            (9, "i64", start),
        ]
        return [(2, "i64", start), (3, "struct", md)]

    names = [(b"timestamp", 2), (b"realized_pnl", 7), (b"fee", 7)]
    schema = [[(4, "bin", b"arrow_schema"), (5, "i32", 3)]]
    schema.append([(1, "i32", 2), (3, "i32", 0), (4, "bin", b"timestamp")])
    dec = (10, "struct", [(5, "struct", [(1, "i32", 10), (2, "i32", 20)])])
    schema.append([(1, "i32", 7), (2, "i32", 9), (3, "i32", 0), (4, "bin", b"realized_pnl"), (6, "i32", 5),
                   (7, "i32", 10), (8, "i32", 20), dec])
    schema.append([(1, "i32", 7), (2, "i32", 9), (3, "i32", 1), (4, "bin", b"fee"), (6, "i32", 5), (7, "i32", 6),
                   (8, "i32", 20)])
    rgs = []
    for k in range(17):  # >= 15 list elements uses the long list header
        rgs.append([(1, "list", ("struct", [col(n, 4 + 3000 * k + 1000 * j, 900, 1200, t) for j, (n, t) in enumerate(names)])),
                    (2, "i64", 3000), (3, "i64", 1000)])
    meta = t_struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", 17000), (4, "list", ("struct", rgs)),
                     (6, "bin", b"selftest")])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = hlpq.read_footer(tail)
    assert hlpq.footer_length(tail[-8:]) == len(meta)
    ds = hlpq.decimal_schema(m, "realized_pnl")
    assert ds == {"physical_type": 7, "type_length": 9, "repetition": 0, "converted_type": 5, "scale": 10,
                  "precision": 20, "logical_decimal_scale": 10, "logical_decimal_precision": 20}, ds
    ds2 = hlpq.decimal_schema(m, "fee")
    assert ds2["scale"] == 6 and ds2["repetition"] == 1 and ds2["logical_decimal_scale"] is None
    plan = hlpq.column_chunks(m, "realized_pnl")
    assert len(plan) == 17 and plan[16][0] == 1000
    assert plan[16][1]["start"] == 4 + 3000 * 16 + 1000 and plan[0][1]["length"] == 900 and plan[0][1]["type"] == 7
    must_raise(lambda: hlpq.column_chunks(m, "nope"), "a missing column")
    must_raise(lambda: hlpq.decimal_schema(m, "nope"), "a missing schema leaf")
    must_raise(lambda: hlpq.read_footer(tail[:-1] + b"X"), "a footer without magic")
    must_raise(lambda: hlpq.read_footer(tail[-(len(meta) + 7):]), "a footer longer than the tail")


def test_alt_convert():
    import hlpnl

    rnd = random.Random(5)
    vals = [0, -1, 1, hlpq.INT64_MIN, hlpq.INT64_MAX] + [rnd.randrange(-(1 << 63), 1 << 63) for _ in range(2000)]
    raw = b"xx" + flba(vals)
    assert hlpnl.alt_convert(raw, 2, len(raw), W) == vals == hlpq.be_signed(raw, 2, len(raw), W)
    neg = (-(1 << 71)).to_bytes(W, "big", signed=True)
    assert hlpnl.alt_convert(neg, 0, W, W) == [-(1 << 71)]


def main():
    test_alt_convert()
    test_snappy()
    test_rle()
    test_chunks()
    test_footer()
    print("selftest_hlpq=ok")


if __name__ == "__main__":
    main()
