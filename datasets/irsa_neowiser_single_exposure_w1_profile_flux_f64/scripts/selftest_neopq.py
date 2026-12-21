"""Synthetic self-test of neopq (no data, no network).

Covers: snappy literals (short and 1/2-byte extended lengths), copy-1/2/4 tags
including overlapping copies (offset < length); RLE/bit-packed hybrid with mixed
runs and a truncated final group; Thrift compact footer parsing (incl. column
statistics); DOUBLE column chunks with a PLAIN dictionary page, RLE_DICTIONARY / PLAIN_DICTIONARY v1 pages,
a dictionary-overflow fallback to PLAIN pages, DATA_PAGE_V2 pages (levels
outside the snappy block, compressed and uncompressed bodies), nulls, and
negative cases that must raise.
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import neopq  # noqa: E402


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
    # hand-built stream exercising every tag type and overlap
    expected = bytearray()
    stream = bytearray()
    a = b"abc"
    stream += sn_literal(a)
    expected += a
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
    assert neopq.snappy_decompress(blob) == bytes(expected), "snappy hand-built stream"
    # bad offsets / length mismatches must raise
    for bad in (uvarint(4) + sn_copy1(4, 1), uvarint(5) + sn_literal(b"abcd"), uvarint(3) + sn_literal(b"abcd")):
        try:
            neopq.snappy_decompress(bad)
        except neopq.ParquetError:
            pass
        else:
            raise AssertionError("snappy accepted a bad stream")
    rnd = random.Random(7)
    data = b"".join(struct.pack("<d", rnd.choice([136320.0, 8628.5, 966.63, float(f"{rnd.uniform(-5e4, 2e7):.5g}")])) for _ in range(5000))
    assert neopq.snappy_decompress(sn_compress(data)) == data, "snappy round trip"


# --------------------------------------------------------------- RLE enc ----


def rle_encode(values, bw, plan):
    """plan: list of ('rle', n) or ('bp', groups) covering len(values)."""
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
            # stop the bit-packed run before a long repeat if possible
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
        assert neopq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
    # final bit-packed group truncated to the bytes actually needed (3 values, bw 1)
    enc = uvarint(3) + bytes([0b101])
    assert neopq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    try:
        neopq.rle_hybrid(uvarint(8 << 1), 0, 1, 8, 8)
    except neopq.ParquetError:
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


def def_levels_v1(defs):
    body = auto_rle(defs, 1)
    return struct.pack("<I", len(body)) + body


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr, body


def build_chunk(rows, codec, layout):
    """rows: list of int or None. layout: list of page specs; returns (buf, info)."""
    comp = sn_compress if codec == 1 else (lambda b: b)
    parts = []
    distinct = sorted({v for v in rows if v is not None})
    dindex = {v: i for i, v in enumerate(distinct)}
    bw = max(1, (len(distinct) - 1).bit_length())
    need_dict = any(spec[0] in ("v1dict", "v2dict") for spec in layout)
    if need_dict:
        raw = struct.pack(f"<{len(distinct)}d", *distinct)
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
            vals = struct.pack(f"<{len(present)}d", *present)
            enc = 0
        if kind.startswith("v1"):
            raw = def_levels_v1(defs) + vals
            parts.append(page(0, len(raw), comp(raw), 5, [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]))
        else:
            lv = auto_rle(defs, 1)
            compressed = kind != "v2plain_raw"
            body = comp(vals) if compressed else vals
            sub = [
                (1, "i32", n),
                (2, "i32", n - len(present)),
                (3, "i32", n),
                (4, "i32", enc),
                (5, "i32", len(lv)),
                (6, "i32", 0),
                (7, "bool", compressed),
            ]
            parts.append(page(3, len(lv) + len(vals), lv + body, 8, sub))
    assert pos == len(rows)
    buf = b"".join(h + b for h, b in parts)
    unc = sum(len(h) + struct.unpack("<i", struct.pack("<i", 0))[0] for h, _ in parts)
    # uncompressed total = header bytes + declared uncompressed page sizes
    unc = 0
    for h, _ in parts:
        r = neopq.CompactReader(h)
        ph = r.struct()
        unc += len(h) + ph[2]
    info = {"type": neopq.DOUBLE, "codec": codec, "num_values": len(rows), "uncompressed": unc, "start": 0, "length": len(buf)}
    return buf, info


def expand(defs, vals):
    it = iter(vals)
    return [next(it) if d else None for d in defs]


def test_chunks():
    rnd = random.Random(11)
    # w1flux-like doubles: 5-significant-digit decimals, negatives, a small
    # repeated lattice (dictionary hits), rare huge values and odd bit patterns
    lattice = [136320.0, 39320.0, 8628.5, 5438.400000000001, 966.63, -82227.0, 24622000.0, 1e-300]
    rows = []
    for _ in range(3000):
        r = rnd.random()
        if r < 0.1:
            rows.append(None)
        elif r < 0.6:
            rows.append(rnd.choice(lattice))
        else:
            rows.append(float(f"{rnd.lognormvariate(5, 2) * rnd.choice((1, 1, 1, -1)):.5g}"))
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
            defs, vals = neopq.decode_double_chunk(buf, info, 1, st)
            assert expand(defs, vals) == rows, f"chunk codec={codec} layout={layout}"
            present = [v for v in rows if v is not None]
            assert vals.tobytes() == struct.pack(f"<{len(present)}d", *present), "bit-exact doubles"
    # required column (max_def 0), no nulls
    req = [v if v is not None else 7.25 for v in rows]
    buf, info = build_chunk(req, 1, [("v2plain", 3000)])
    # rebuild as a required v2 page: no levels at all
    vals = struct.pack(f"<{len(req)}d", *req)
    body = sn_compress(vals)
    hdr = t_struct([(1, "i32", 3), (2, "i32", len(vals)), (3, "i32", len(body)),
                    (8, "struct", [(1, "i32", 3000), (2, "i32", 0), (3, "i32", 3000), (4, "i32", 0), (5, "i32", 0), (6, "i32", 0)])])
    buf = hdr + body
    info = {"type": neopq.DOUBLE, "codec": 1, "num_values": 3000, "uncompressed": len(hdr) + len(vals), "start": 0, "length": len(buf)}
    defs, got = neopq.decode_double_chunk(buf, info, 0)
    assert list(got) == req and all(defs)
    # negative cases
    buf, info = build_chunk(rows, 1, layouts[2])
    for mutate in (
        lambda b, i: (b[:-1], dict(i, length=len(b) - 1)),  # truncated chunk
        lambda b, i: (b + b"\x00", dict(i, length=len(b) + 1)),  # trailing bytes
        lambda b, i: (b, dict(i, num_values=i["num_values"] + 1)),  # wrong count
        lambda b, i: (b, dict(i, uncompressed=i["uncompressed"] + 1)),  # wrong total size
        lambda b, i: (b, dict(i, type=1)),  # wrong physical type
        lambda b, i: (b, dict(i, length=i["length"] + 5)),  # buffer/length mismatch
    ):
        mb, mi = mutate(buf, info)
        try:
            neopq.decode_double_chunk(mb, mi, 1)
        except neopq.ParquetError:
            pass
        else:
            raise AssertionError("decoder accepted a corrupted chunk")


def test_footer():
    def col(name, start, length, unc):
        md = [
            (1, "i32", 5 if name != b"cntr" else 2),
            (2, "list", ("i32", [3, 2, 4])),
            (3, "list", ("bin", [name])),
            (4, "i32", 1),
            (5, "i64", 1000),
            (6, "i64", unc),
            (7, "i64", length),
            (9, "i64", start),
            (12, "struct", [(3, "i64", 849), (5, "bin", struct.pack("<d", 10709000.0)), (6, "bin", struct.pack("<d", -2073800.0))]),
        ]
        return [(2, "i64", start), (3, "struct", md)]

    names = [b"mjd", b"cntr", b"w1flux"]
    schema = [[(4, "bin", b"schema"), (5, "i32", 3)]]
    schema += [[(1, "i32", 5 if n != b"cntr" else 2), (3, "i32", 1), (4, "bin", n)] for n in names]
    rgs = []
    for k in range(20):  # >= 15 list elements uses the long list header
        rgs.append([(1, "list", ("struct", [col(n, 4 + 3000 * k + 1000 * j, 900, 1200) for j, n in enumerate(names)])),
                    (2, "i64", 3000), (3, "i64", 1000)])
    meta = t_struct([(1, "i32", 1), (2, "list", ("struct", schema)), (3, "i64", 20000), (4, "list", ("struct", rgs)),
                     (6, "bin", b"selftest")])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = neopq.read_footer(tail)
    assert neopq.footer_length(tail[-8:]) == len(meta)
    leaves = neopq.schema_leaves(m)
    assert leaves["w1flux"] == (neopq.DOUBLE, 1) and leaves["cntr"] == (2, 1)
    plan = neopq.column_chunks(m, ["mjd", "w1flux"])
    assert len(plan) == 20 and plan[19][0] == 1000
    assert plan[19][1]["w1flux"]["start"] == 4 + 3000 * 19 + 2000
    assert plan[0][1]["mjd"]["length"] == 900
    try:
        neopq.column_statistics(m, "w1flux")  # 20 row groups: must refuse
    except neopq.ParquetError:
        pass
    else:
        raise AssertionError("column_statistics accepted a multi-row-group file")
    one = t_struct([(1, "i32", 1), (2, "list", ("struct", schema)), (3, "i64", 1000),
                    (4, "list", ("struct", rgs[:1])), (6, "bin", b"selftest")])
    m1 = neopq.read_footer(one + struct.pack("<I", len(one)) + b"PAR1")
    st = neopq.column_statistics(m1, "w1flux")
    assert st == {"null_count": 849, "min": -2073800.0, "max": 10709000.0}, st
    try:
        neopq.read_footer(tail[:-1] + b"X")
    except neopq.ParquetError:
        pass
    else:
        raise AssertionError("footer without magic accepted")


def main():
    test_snappy()
    test_rle()
    test_chunks()
    test_footer()
    print("selftest_neopq=ok")


if __name__ == "__main__":
    main()
