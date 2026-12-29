"""Synthetic self-test of ztfpq (no data, no network).

Covers: snappy literals (short and 1/2-byte extended lengths), copy-1/2/4 tags
including overlapping copies; RLE/bit-packed hybrid with mixed runs at several
bit widths and a truncated final group; Thrift compact footer parsing with a
nested schema (struct > list > element and list > item leaves; max definition
and repetition levels derived from the tree) and column statistics; nested
list<double> column chunks with repetition levels (bit width 1) and definition
levels (bit width 2 or 3) covering null lists, empty lists, null items and
present items, a PLAIN dictionary page with RLE_DICTIONARY / PLAIN_DICTIONARY v1
pages, a dictionary-overflow fallback to PLAIN pages, DATA_PAGE_V2 pages
(levels outside the snappy block, compressed and uncompressed bodies); and
negative cases that must raise.
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztfpq  # noqa: E402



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
    assert ztfpq.snappy_decompress(blob) == bytes(expected), "snappy hand-built stream"
    # bad offsets / length mismatches must raise
    for bad in (uvarint(4) + sn_copy1(4, 1), uvarint(5) + sn_literal(b"abcd"), uvarint(3) + sn_literal(b"abcd")):
        try:
            ztfpq.snappy_decompress(bad)
        except ztfpq.ParquetError:
            pass
        else:
            raise AssertionError("snappy accepted a bad stream")
    rnd = random.Random(7)
    data = b"".join(struct.pack("<d", rnd.choice([136320.0, 8628.5, 966.63, float(f"{rnd.uniform(-5e4, 2e7):.5g}")])) for _ in range(5000))
    assert ztfpq.snappy_decompress(sn_compress(data)) == data, "snappy round trip"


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
        assert ztfpq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
    # final bit-packed group truncated to the bytes actually needed (3 values, bw 1)
    enc = uvarint(3) + bytes([0b101])
    assert ztfpq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    try:
        ztfpq.rle_hybrid(uvarint(8 << 1), 0, 1, 8, 8)
    except ztfpq.ParquetError:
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


def levels_of(rows, base):
    """Dremel levels of list<double> rows for an optional list of optional items.

    base = number of optional ancestors above the list (0 for the per-field
    files' top-level hmjd column, 1 for the HATS lightcurve struct). Returns
    (reps, defs, present_values, row_starts) where row_starts are level-slot
    indices at which each row begins.
    """
    reps, defs, present, starts = [], [], [], []
    for row in rows:
        starts.append(len(reps))
        if row is None:
            reps.append(0)
            defs.append(base + 0)
        elif not row:
            reps.append(0)
            defs.append(base + 1)
        else:
            for k, v in enumerate(row):
                reps.append(0 if k == 0 else 1)
                if v is None:
                    defs.append(base + 2)
                else:
                    defs.append(base + 3)
                    present.append(v)
    return reps, defs, present, starts


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr, body


def build_chunk(rows, base, codec, layout):
    """layout: list of (kind, n_rows); returns (buf, info, reps, defs, present)."""
    comp = sn_compress if codec == 1 else (lambda b: b)
    max_def = base + 3
    dbw, rbw = max_def.bit_length(), 1
    reps, defs, present, starts = levels_of(rows, base)
    starts.append(len(reps))
    distinct = sorted(set(present))
    dindex = {v: i for i, v in enumerate(distinct)}
    bw = max(1, (len(distinct) - 1).bit_length())
    parts = []
    if any(k.endswith("dict") for k, _ in layout):
        raw = struct.pack(f"<{len(distinct)}d", *distinct)
        parts.append(page(2, len(raw), comp(raw), 7, [(1, "i32", len(distinct)), (2, "i32", 0)]))
    r0 = 0
    for kind, nrows in layout:
        a, b = starts[r0], starts[r0 + nrows]
        r0 += nrows
        pr, pd = reps[a:b], defs[a:b]
        pv = []
        vi = sum(1 for d in defs[:a] if d == max_def)
        for d in pd:
            if d == max_def:
                pv.append(present[vi])
                vi += 1
        n = b - a
        if kind.endswith("dict"):
            vals = bytes([bw]) + (auto_rle([dindex[v] for v in pv], bw) if pv else b"")
            enc = 8 if kind.startswith("v2") else 2
        else:
            vals = struct.pack(f"<{len(pv)}d", *pv)
            enc = 0
        rl, dl = auto_rle(pr, rbw), auto_rle(pd, dbw)
        if kind.startswith("v1"):
            raw = struct.pack("<I", len(rl)) + rl + struct.pack("<I", len(dl)) + dl + vals
            parts.append(page(0, len(raw), comp(raw), 5, [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]))
        else:
            compressed = kind != "v2plain_raw"
            body = comp(vals) if compressed else vals
            sub = [
                (1, "i32", n),
                (2, "i32", n - len(pv)),
                (3, "i32", nrows),
                (4, "i32", enc),
                (5, "i32", len(dl)),
                (6, "i32", len(rl)),
                (7, "bool", compressed),
            ]
            parts.append(page(3, len(rl) + len(dl) + len(vals), rl + dl + body, 8, sub))
    assert r0 == len(rows)
    buf = b"".join(h + b for h, b in parts)
    unc = 0
    for h, _ in parts:
        unc += len(h) + ztfpq.CompactReader(h).struct()[2]
    info = {"type": ztfpq.DOUBLE, "codec": codec, "num_values": len(reps), "uncompressed": unc, "start": 0, "length": len(buf)}
    return buf, info, reps, defs, present


def make_rows(rnd, nrows):
    """Lightcurve-like rows: ascending HMJD epochs on the 1e-5 lattice drawn
    from a small shared exposure list, plus null lists, empty lists and null
    items."""
    exposures = sorted({round(58200 + rnd.random() * 2800, 5) for _ in range(300)})
    rows = []
    for _ in range(nrows):
        r = rnd.random()
        if r < 0.03:
            rows.append(None)
        elif r < 0.06:
            rows.append([])
        else:
            k = rnd.randrange(1, 60)
            row = sorted(rnd.sample(exposures, k))
            if rnd.random() < 0.05:
                row[rnd.randrange(k)] = None
            rows.append(row)
    return rows


def test_chunks():
    rnd = random.Random(11)
    rows = make_rows(rnd, 600)
    layouts = [
        [("v1plain", 600)],
        [("v1dict", 200), ("v1dict", 200), ("v1dict", 200)],
        [("v1dict", 250), ("v1plain", 200), ("v1plain", 150)],  # dictionary overflow fallback
        [("v2dict", 300), ("v2plain", 200), ("v2plain_raw", 100)],
        [("v1dict", 100), ("v2dict", 200), ("v1plain", 150), ("v2plain", 150)],
    ]
    for base in (0, 1):
        max_def = base + 3
        for codec in (0, 1):
            for layout in layouts:
                buf, info, reps, defs, present = build_chunk(rows, base, codec, layout)
                st = {}
                r, d, v = ztfpq.decode_double_chunk(buf, info, max_def, 1, st)
                assert list(r) == reps and list(d) == defs, f"levels base={base} codec={codec} layout={layout}"
                assert v.tobytes() == struct.pack(f"<{len(present)}d", *present), "bit-exact doubles"
                assert r.count(0) == len(rows)
    # flat required column via the same entry point (max_def 0, max_rep 0)
    req = [round(58300 + k * 0.01, 5) for k in range(3000)]
    vals = struct.pack(f"<{len(req)}d", *req)
    body = sn_compress(vals)
    hdr = t_struct([(1, "i32", 3), (2, "i32", len(vals)), (3, "i32", len(body)),
                    (8, "struct", [(1, "i32", 3000), (2, "i32", 0), (3, "i32", 3000), (4, "i32", 0), (5, "i32", 0), (6, "i32", 0)])])
    info = {"type": ztfpq.DOUBLE, "codec": 1, "num_values": 3000, "uncompressed": len(hdr) + len(vals), "start": 0, "length": len(hdr) + len(body)}
    r, d, got = ztfpq.decode_double_chunk(hdr + body, info, 0, 0)
    assert list(got) == req and not any(r) and len(d) == 3000
    # negative cases
    buf, info, *_ = build_chunk(rows, 0, 1, layouts[2])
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
            ztfpq.decode_double_chunk(mb, mi, 3, 1)
        except ztfpq.ParquetError:
            pass
        else:
            raise AssertionError("decoder accepted a corrupted chunk")
    # definition levels above max_def must be rejected (decode a max_def 4 chunk as max_def 3)
    buf, info, *_ = build_chunk(rows, 1, 1, layouts[1])
    try:
        ztfpq.decode_double_chunk(buf, info, 3, 1)
    except ztfpq.ParquetError:
        pass
    else:
        raise AssertionError("decoder accepted out-of-range definition levels")


def test_footer():
    def col(path, start, length, unc, ptype=5):
        md = [
            (1, "i32", ptype),
            (2, "list", ("i32", [8, 0, 3])),
            (3, "list", ("bin", path)),
            (4, "i32", 1),
            (5, "i64", 5000),
            (6, "i64", unc),
            (7, "i64", length),
            (9, "i64", start),
            (12, "struct", [(3, "i64", 0), (5, "bin", struct.pack("<d", 60961.16665)), (6, "bin", struct.pack("<d", 58280.4654))]),
        ]
        return [(2, "i64", start), (3, "struct", md)]

    # schema: root{objectid, hmjd: optional list{repeated list{optional item}},
    #              lightcurve: optional struct{mag: optional list{repeated list{optional element}}}}
    schema = [
        [(4, "bin", b"schema"), (5, "i32", 3)],
        [(1, "i32", 2), (3, "i32", 1), (4, "bin", b"objectid")],
        [(3, "i32", 1), (4, "bin", b"hmjd"), (5, "i32", 1)],
        [(3, "i32", 2), (4, "bin", b"list"), (5, "i32", 1)],
        [(1, "i32", 5), (3, "i32", 1), (4, "bin", b"item")],
        [(3, "i32", 1), (4, "bin", b"lightcurve"), (5, "i32", 1)],
        [(3, "i32", 1), (4, "bin", b"mag"), (5, "i32", 1)],
        [(3, "i32", 2), (4, "bin", b"list"), (5, "i32", 1)],
        [(1, "i32", 4), (3, "i32", 1), (4, "bin", b"element")],
    ]
    paths = [[b"objectid"], [b"hmjd", b"list", b"item"], [b"lightcurve", b"mag", b"list", b"element"]]
    rgs = []
    for k in range(16):  # >= 15 list elements uses the long list header
        rgs.append([(1, "list", ("struct", [col(p, 4 + 3000 * k + 1000 * j, 900, 1200, (2, 5, 4)[j]) for j, p in enumerate(paths)])),
                    (2, "i64", 3000), (3, "i64", 1000)])
    meta = t_struct([(1, "i32", 1), (2, "list", ("struct", schema)), (3, "i64", 16000), (4, "list", ("struct", rgs)),
                     (6, "bin", b"selftest")])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = ztfpq.read_footer(tail)
    assert ztfpq.footer_length(tail[-8:]) == len(meta)
    leaves = ztfpq.schema_leaves(m)
    assert leaves["objectid"] == {"type": 2, "repetition": 1, "max_def": 1, "max_rep": 0}, leaves
    assert leaves["hmjd.list.item"] == {"type": 5, "repetition": 1, "max_def": 3, "max_rep": 1}, leaves
    assert leaves["lightcurve.mag.list.element"] == {"type": 4, "repetition": 1, "max_def": 4, "max_rep": 1}, leaves
    nrows, info, st = ztfpq.row_group_chunk(m, 15, "hmjd.list.item")
    assert nrows == 1000 and info["start"] == 4 + 3000 * 15 + 1000 and info["length"] == 900
    assert st == {"null_count": 0, "min": 58280.4654, "max": 60961.16665}, st
    for bad in (lambda: ztfpq.row_group_chunk(m, 16, "hmjd.list.item"), lambda: ztfpq.row_group_chunk(m, 0, "nope"),
                lambda: ztfpq.read_footer(tail[:-1] + b"X")):
        try:
            bad()
        except ztfpq.ParquetError:
            pass
        else:
            raise AssertionError("footer helper accepted bad input")


def main():
    test_snappy()
    test_rle()
    test_chunks()
    test_footer()
    print("selftest_ztfpq=ok")


if __name__ == "__main__":
    main()
