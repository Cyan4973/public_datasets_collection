"""Synthetic self-test of cemspq (no data, no network).

Copied from the accepted pudl_epamats_hourly_unit_mercury_mass_lbs_f64
selftest_matspq.py (itself from the pudl_ferc_eqr selftest_eqrpq.py, extended
with INT64 column chunks), plus a check of the INT64 column statistics
(min_value/max_value and the deprecated min/max fallback) that this recipe uses
to select row groups by reporting year.

Covers: RLE/bit-packed hybrid with mixed runs, wide bit widths and a truncated
final group; Thrift compact footer parsing (long list headers, dictionary page
offsets); DOUBLE and BYTE_ARRAY column chunks, uncompressed and ZSTD, with a
PLAIN dictionary page, RLE_DICTIONARY / PLAIN_DICTIONARY v1 pages, a
dictionary-overflow fallback to PLAIN pages, DATA_PAGE_V2 pages (levels outside
the compressed block, compressed and uncompressed bodies), nulls, negative
zero / subnormal / extreme doubles (bit-exact), a required column, and
negative cases that must raise.
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cemspq  # noqa: E402
from compression import zstd  # noqa: E402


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
            g = min(40, (n - i + 7) // 8)
            plan.append(("bp", g))
            i += 8 * g
    return rle_encode(values, bw, plan)


def test_rle():
    rnd = random.Random(3)
    for bw in (1, 3, 7, 12, 17, 20, 24, 31):
        vals = []
        for _ in range(60):
            if rnd.random() < 0.4:
                vals += [rnd.randrange(1 << bw)] * rnd.randrange(8, 40)
            else:
                vals += [rnd.randrange(1 << bw) for _ in range(rnd.randrange(1, 300))]
        enc = auto_rle(vals, bw)
        assert cemspq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
    enc = uvarint(3) + bytes([0b101])  # final group truncated to needed bytes
    assert cemspq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    enc = uvarint(3) + (0x3FFFF | (5 << 17)).to_bytes(5, "little")  # bw 17, 2 values, 5 of 17 bytes
    assert cemspq.rle_hybrid(enc, 0, len(enc), 17, 2) == [0x1FFFF, 5]
    try:
        cemspq.rle_hybrid(uvarint(8 << 1), 0, 1, 8, 8)
    except cemspq.ParquetError:
        pass
    else:
        raise AssertionError("rle accepted a truncated run")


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


def plain_bytes(ptype, vals):
    if ptype == cemspq.DOUBLE:
        return b"".join(struct.pack("<Q", v) for v in vals)  # vals are raw bit patterns
    if ptype == cemspq.INT64:
        return b"".join(struct.pack("<q", v) for v in vals)
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr, body


def build_chunk(rows, ptype, codec, layout):
    """rows: list of values (DOUBLE as raw u64 bit patterns, BYTE_ARRAY as bytes) or None."""
    comp = (lambda b: zstd.compress(b, level=3)) if codec == 6 else (lambda b: b)
    parts = []
    distinct = sorted({v for v in rows if v is not None})
    dindex = {v: i for i, v in enumerate(distinct)}
    bw = max(1, (len(distinct) - 1).bit_length())
    if any(spec[0] in ("v1dict", "v2dict") for spec in layout):
        raw = plain_bytes(ptype, distinct)
        parts.append(page(2, len(raw), comp(raw), 7, [(1, "i32", len(distinct)), (2, "i32", 0)]))
    pos = 0
    for kind, n in layout:
        chunk = rows[pos : pos + n]
        pos += n
        defs = [0 if v is None else 1 for v in chunk]
        present = [v for v in chunk if v is not None]
        if kind.endswith("dict"):
            vals = bytes([bw]) + (auto_rle([dindex[v] for v in present], bw) if present else b"")
            enc = 8 if kind == "v2dict" else 2
        else:
            vals = plain_bytes(ptype, present)
            enc = 0
        if kind.startswith("v1"):
            body = auto_rle(defs, 1)
            raw = struct.pack("<I", len(body)) + body + vals
            parts.append(page(0, len(raw), comp(raw), 5, [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]))
        else:
            lv = auto_rle(defs, 1)
            compressed = kind != "v2plain_raw"
            body = comp(vals) if compressed else vals
            sub = [(1, "i32", n), (2, "i32", n - len(present)), (3, "i32", n), (4, "i32", enc),
                   (5, "i32", len(lv)), (6, "i32", 0), (7, "bool", compressed)]
            parts.append(page(3, len(lv) + len(vals), lv + body, 8, sub))
    assert pos == len(rows)
    buf = b"".join(h + b for h, b in parts)
    unc = 0
    for h, _ in parts:
        unc += len(h) + cemspq.CompactReader(h).struct()[2]
    info = {"type": ptype, "codec": codec, "num_values": len(rows), "uncompressed": unc, "start": 0, "length": len(buf)}
    return buf, info


def expand(defs, vals):
    it = iter(vals)
    return [next(it) if d else None for d in defs]


def as_bits(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


def test_chunks():
    rnd = random.Random(11)
    specials = [as_bits(x) for x in (0.0, -0.0, 5e-324, 1.7976931348623157e308, -2772200.0, 34.85404, -19.372827, 1.0)]
    specials.append(0x7FF8000000000001)  # a NaN payload must survive bit-exactly
    lattice = [as_bits(x) for x in (25.0, 50.0, 30.25, 47.25, 0.1)]
    drows = []
    for _ in range(4000):
        r = rnd.random()
        if r < 0.08:
            drows.append(None)
        elif r < 0.6:
            drows.append(rnd.choice(lattice))
        elif r < 0.65:
            drows.append(rnd.choice(specials))
        else:
            drows.append(as_bits(round(rnd.uniform(-200, 2000), rnd.randrange(0, 7))))
    words = [b"ENERGY", b"ENERGY IMBALANCE", b"CAPACITY", b"$/MWH", b"", "Ü-\u00e9".encode()]
    brows = []
    for _ in range(4000):
        r = rnd.random()
        if r < 0.05:
            brows.append(None)
        elif r < 0.9:
            brows.append(rnd.choice(words))
        else:
            brows.append(bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 40))))
    irows = []
    t0 = 1420088400000000  # 2015-01-01T05:00:00 in microseconds
    for k in range(4000):
        r = rnd.random()
        if r < 0.05:
            irows.append(None)
        elif r < 0.5:
            irows.append(t0 + 3600_000_000 * k)
        elif r < 0.9:
            irows.append(rnd.choice([2015, 2016, 2026, 6155, 10671, 55856]))
        else:
            irows.append(rnd.choice([0, -1, -(1 << 63), (1 << 63) - 1, 1 << 40, -123456789012]))
    layouts = [
        [("v1plain", 4000)],
        [("v1dict", 1500), ("v1dict", 1500), ("v1dict", 1000)],
        [("v1dict", 1200), ("v1plain", 1900), ("v1plain", 900)],  # dictionary overflow fallback
        [("v2dict", 1500), ("v2plain", 1500), ("v2plain_raw", 1000)],
        [("v1dict", 700), ("v2dict", 1300), ("v1plain", 1000), ("v2plain", 1000)],
    ]
    for codec in (0, 6):
        for layout in layouts:
            buf, info = build_chunk(drows, cemspq.DOUBLE, codec, layout)
            defs, vals = cemspq.decode_chunk(buf, info, 1, {})
            got = [None if v is None else as_bits(v) for v in expand(defs, vals)]
            assert got == drows, f"double chunk codec={codec} layout={layout}"
            buf, info = build_chunk(brows, cemspq.BYTE_ARRAY, codec, layout)
            defs, vals = cemspq.decode_chunk(buf, info, 1, {})
            assert expand(defs, vals) == brows, f"byte_array chunk codec={codec} layout={layout}"
            buf, info = build_chunk(irows, cemspq.INT64, codec, layout)
            defs, vals = cemspq.decode_chunk(buf, info, 1, {})
            assert expand(defs, vals) == irows, f"int64 chunk codec={codec} layout={layout}"
    # required DOUBLE column (max_def 0): v2 page without levels
    req = [v if v is not None else as_bits(7.5) for v in drows]
    vals = plain_bytes(cemspq.DOUBLE, req)
    body = zstd.compress(vals)
    hdr = t_struct([(1, "i32", 3), (2, "i32", len(vals)), (3, "i32", len(body)),
                    (8, "struct", [(1, "i32", 4000), (2, "i32", 0), (3, "i32", 4000), (4, "i32", 0), (5, "i32", 0), (6, "i32", 0)])])
    buf = hdr + body
    info = {"type": cemspq.DOUBLE, "codec": 6, "num_values": 4000, "uncompressed": len(hdr) + len(vals), "start": 0, "length": len(buf)}
    defs, got = cemspq.decode_chunk(buf, info, 0)
    assert [as_bits(v) for v in got] == req and all(defs)
    # negative cases
    buf, info = build_chunk(drows, cemspq.DOUBLE, 6, layouts[2])
    for mutate in (
        lambda b, i: (b[:-1], dict(i, length=len(b) - 1)),
        lambda b, i: (b + b"\x00", dict(i, length=len(b) + 1)),
        lambda b, i: (b, dict(i, num_values=i["num_values"] + 1)),
        lambda b, i: (b, dict(i, uncompressed=i["uncompressed"] + 1)),
        lambda b, i: (b, dict(i, type=1)),
        lambda b, i: (b, dict(i, codec=1)),
        lambda b, i: (b, dict(i, length=i["length"] + 5)),
    ):
        mb, mi = mutate(buf, info)
        try:
            cemspq.decode_chunk(mb, mi, 1)
        except cemspq.ParquetError:
            pass
        else:
            raise AssertionError("decoder accepted a corrupted chunk")


def test_footer():
    def col(name, ptype, start, length, unc, dict_off):
        md = [
            (1, "i32", ptype),
            (2, "list", ("i32", [0, 3, 8])),
            (3, "list", ("bin", [name])),
            (4, "i32", 6),
            (5, "i64", 1000),
            (6, "i64", unc),
            (7, "i64", length),
            (9, "i64", start + 50),
            (11, "i64", start),
        ]
        if not dict_off:
            md = md[:7] + [(9, "i64", start)]
        if ptype == 2:  # INT64 year column with statistics; odd starts use the deprecated min/max ids
            y0 = 2000 + start // 3000
            if (start // 3000) % 2:
                stats = [(1, "bin", struct.pack("<q", y0 + 1)), (2, "bin", struct.pack("<q", y0))]
            else:
                stats = [(5, "bin", struct.pack("<q", y0 + 1)), (6, "bin", struct.pack("<q", y0))]
            md = md + [(12, "struct", stats)]
        return [(2, "i64", 0), (3, "struct", md)]

    names = [(b"seller_company_id_ferc", 6), (b"product_name", 6), (b"price", 5), (b"year", 2)]
    schema = [[(4, "bin", b"schema"), (5, "i32", 4)]]
    schema += [[(1, "i32", t), (3, "i32", 1), (4, "bin", n)] for n, t in names]
    rgs = []
    for k in range(20):
        rgs.append([(1, "list", ("struct", [col(n, t, 4 + 3000 * k + 700 * j, 600, 1200, j != 1) for j, (n, t) in enumerate(names)])),
                    (2, "i64", 3000), (3, "i64", 1000)])
    meta = t_struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", 20000), (4, "list", ("struct", rgs)),
                     (6, "bin", b"selftest")])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = cemspq.read_footer(tail)
    assert cemspq.footer_length(tail[-8:]) == len(meta)
    leaves = cemspq.schema_leaves(m)
    assert leaves["price"] == (5, 1) and leaves["product_name"] == (6, 1)
    plan = cemspq.column_chunks(m, ["seller_company_id_ferc", "product_name", "price", "year"])
    assert len(plan) == 20 and plan[19][0] == 1000
    assert plan[19][1]["price"]["start"] == 4 + 3000 * 19 + 1400
    assert plan[3][1]["product_name"]["start"] == 4 + 3000 * 3 + 700
    assert plan[0][1]["seller_company_id_ferc"]["length"] == 600
    assert "stat_min" not in plan[0][1]["price"]
    for k in range(20):
        y = plan[k][1]["year"]
        y0 = 2000 + (4 + 3000 * k + 2100) // 3000
        assert (y["stat_min"], y["stat_max"]) == (y0, y0 + 1), (k, y)
    try:
        cemspq.read_footer(tail[:-1] + b"X")
    except cemspq.ParquetError:
        pass
    else:
        raise AssertionError("footer without magic accepted")


def main():
    test_rle()
    test_chunks()
    test_footer()
    print("selftest_cemspq=ok")


if __name__ == "__main__":
    main()
