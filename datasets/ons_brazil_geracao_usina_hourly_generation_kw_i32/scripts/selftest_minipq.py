"""Synthetic self-test for minipq: snappy ops, thrift compact, and parquet pages.

Run: python3 -I scripts/selftest_minipq.py   (no network, no data files)
"""

from __future__ import annotations

import io
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

# ------------------------------------------------------------ snappy ops ----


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


def lit(data):
    n = len(data) - 1
    if n < 60:
        return bytes([n << 2]) + data
    for extra in (1, 2, 3, 4):
        if n < 1 << (8 * extra):
            return bytes([(59 + extra) << 2]) + n.to_bytes(extra, "little") + data
    raise ValueError


def copy1(offset, length):
    assert 4 <= length <= 11 and offset < 2048
    return bytes([1 | ((length - 4) << 2) | ((offset >> 8) << 5), offset & 0xFF])


def copy2(offset, length):
    assert 1 <= length <= 64 and offset < 65536
    return bytes([2 | ((length - 1) << 2)]) + offset.to_bytes(2, "little")


def copy4(offset, length):
    assert 1 <= length <= 64
    return bytes([3 | ((length - 1) << 2)]) + offset.to_bytes(4, "little")


def apply_reference(ops):
    """Byte-by-byte reference expansion of an op list."""
    out = bytearray()
    for op in ops:
        if op[0] == "lit":
            out += op[1]
        else:
            _, offset, length = op
            for _ in range(length):
                out.append(out[-offset])
    return bytes(out)


def encode_ops(ops):
    body = bytearray()
    for op in ops:
        if op[0] == "lit":
            body += lit(op[1])
        elif op[0] == "c1":
            body += copy1(op[1], op[2])
        elif op[0] == "c2":
            body += copy2(op[1], op[2])
        else:
            body += copy4(op[1], op[2])
    expected = apply_reference(ops)
    return uvarint(len(expected)) + bytes(body), expected


def test_snappy():
    cases = [
        [("lit", b"a")],
        [("lit", b"abcd"), ("c1", 4, 4), ("c1", 1, 11)],  # overlapping run
        [("lit", b"xy"), ("c2", 2, 64), ("c2", 1, 1)],
        [("lit", bytes(range(256)) * 300), ("c4", 70000, 64), ("c4", 3, 50)],
        [("lit", os.urandom(70)), ("c1", 70, 9), ("c2", 79, 33), ("c4", 5, 64)],
        [("lit", b"z" * 5000)],  # 2-byte literal length
        [("lit", os.urandom(70000))],  # 3-byte literal length
    ]
    rng = random.Random(1234)
    for _ in range(300):  # random op mixes
        ops = [("lit", bytes(rng.randrange(256) for _ in range(rng.randint(1, 80))))]
        size = len(ops[0][1])
        for _ in range(rng.randint(1, 60)):
            k = rng.randrange(4)
            if k == 0:
                d = bytes(rng.randrange(256) for _ in range(rng.randint(1, 100)))
                ops.append(("lit", d))
                size += len(d)
                continue
            if k == 1:
                off = rng.randint(1, min(size, 2047))
                ln = rng.randint(4, 11)
                ops.append(("c1", off, ln))
            elif k == 2:
                off = rng.randint(1, min(size, 65535))
                ln = rng.randint(1, 64)
                ops.append(("c2", off, ln))
            else:
                off = rng.randint(1, size)
                ln = rng.randint(1, 64)
                ops.append(("c4", off, ln))
            size += ln
        cases.append(ops)
    for ops in cases:
        enc, expected = encode_ops(ops)
        got = minipq.snappy_decompress(enc)
        assert got == expected, ops[:3]
    # corruptions must be rejected
    enc, _ = encode_ops([("lit", b"abcd"), ("c1", 4, 4)])
    bad = [enc[:-1], uvarint(99) + enc[1:], uvarint(8) + lit(b"ab") + copy2(5, 4)]
    for b in bad:
        try:
            minipq.snappy_decompress(b)
        except minipq.SnappyError:
            pass
        else:
            raise AssertionError("corrupt snappy accepted")
    print(f"snappy ok cases={len(cases)}")


# ------------------------------------------------------- thrift writer ----


def zz(n):
    return uvarint((n << 1) ^ (n >> 63))


class W:
    """Tiny compact-protocol struct writer: fields = [(fid, type, value)]."""

    @staticmethod
    def value(t, v):
        if t in (5, 6):
            return zz(v)
        if t == 8:
            return uvarint(len(v)) + v
        if t == 12:
            return W.struct(v)
        if t == 9:
            et, items = v
            h = (len(items) << 4 | et) if len(items) < 15 else (0xF0 | et)
            out = bytes([h]) + (uvarint(len(items)) if len(items) >= 15 else b"")
            return out + b"".join(W.value(et, x) for x in items)
        raise ValueError(t)

    @staticmethod
    def struct(fields):
        out = bytearray()
        last = 0
        for fid, t, v in fields:
            if t == "bool":
                tt = 1 if v else 2
                payload = b""
            else:
                tt = t
                payload = W.value(t, v)
            d = fid - last
            if 0 < d <= 15:
                out.append((d << 4) | tt)
            else:
                out.append(tt)
                out += zz(fid)
            out += payload
            last = fid
        out.append(0)
        return bytes(out)


def snappy_literal_block(data):
    """Valid snappy block made of literals only (plus one copy when possible)."""
    if len(data) > 8 and data[:4] == data[4:8]:
        return uvarint(len(data)) + lit(data[:4]) + copy1(4, 4) + (lit(data[8:]) if data[8:] else b"")
    out = bytearray(uvarint(len(data)))
    for i in range(0, len(data), 60000):
        out += lit(data[i : i + 60000])
    return bytes(out)


def plain_ba(values):
    return b"".join(struct.pack("<I", len(v)) + v for v in values)


def rle_bitpacked(bits, width):
    """Encode as one bit-packed run (groups of 8) of `width`-bit values."""
    padded = list(bits) + [0] * (-len(bits) % 8)
    acc = 0
    for i, v in enumerate(padded):
        acc |= v << (i * width)
    nbytes = len(padded) * width // 8
    return uvarint(((len(padded) // 8) << 1) | 1) + acc.to_bytes(nbytes, "little")


def rle_run(value, count, width):
    return uvarint(count << 1) + value.to_bytes((width + 7) // 8, "little")


def page(ptype, unc, comp_payload, sub_fid, sub_fields):
    header = W.struct([(1, 5, ptype), (2, 5, unc), (3, 5, len(comp_payload)), (sub_fid, 12, sub_fields)])
    return header + comp_payload


def build_parquet(rows_json, ids, v2=False):
    """Two columns: required id BYTE_ARRAY (PLAIN), optional json BYTE_ARRAY
    (dictionary page + RLE_DICTIONARY page + PLAIN fallback page[s])."""
    body = bytearray(b"PAR1")
    # id column: one PLAIN v1 page, required
    id_off = len(body)
    raw = plain_ba(ids)
    comp = snappy_literal_block(raw)
    body += page(0, len(raw), comp, 5, [(1, 5, len(ids)), (2, 5, 0), (3, 5, 3), (4, 5, 3)])
    id_len = len(body) - id_off
    # json column: dictionary holds first 3 distinct values
    js_off = len(body)
    dict_vals = []
    for r in rows_json[:5]:
        if r is not None and r not in dict_vals:
            dict_vals.append(r)
    raw = plain_ba(dict_vals)
    comp = snappy_literal_block(raw)
    body += page(2, len(raw), comp, 7, [(1, 5, len(dict_vals)), (2, 5, 0)])
    data_off = len(body)
    # page A: rows 0..4, dictionary indices with a null at row 1
    a_rows = rows_json[:5]
    defs = [0 if r is None else 1 for r in a_rows]
    idx = [dict_vals.index(r) for r in a_rows if r is not None]
    bw = 2
    dlev = rle_bitpacked(defs, 1)
    # one RLE run for the leading index, then a bit-packed run for the rest
    vals = bytes([bw]) + rle_run(idx[0], 1, bw) + rle_bitpacked(idx[1:], bw)
    if v2:
        comp = snappy_literal_block(vals)
        hdr = [(1, 5, len(a_rows)), (2, 5, defs.count(0)), (3, 5, len(a_rows)), (4, 5, 8), (5, 5, len(dlev)), (6, 5, 0)]
        payload = dlev + comp
        body += page(3, len(dlev) + len(vals), payload, 8, hdr)
    else:
        raw = struct.pack("<I", len(dlev)) + dlev + vals
        comp = snappy_literal_block(raw)
        body += page(0, len(raw), comp, 5, [(1, 5, len(a_rows)), (2, 5, 8), (3, 5, 3), (4, 5, 3)])
    # page B: remaining rows, PLAIN fallback, with def levels
    b_rows = rows_json[5:]
    defs = [0 if r is None else 1 for r in b_rows]
    dlev = rle_run(1, len(defs), 1) if all(defs) else rle_bitpacked(defs, 1)
    raw = struct.pack("<I", len(dlev)) + dlev + plain_ba([r for r in b_rows if r is not None])
    comp = snappy_literal_block(raw)
    body += page(0, len(raw), comp, 5, [(1, 5, len(b_rows)), (2, 5, 0), (3, 5, 3), (4, 5, 3)])
    js_len = len(body) - js_off
    schema = [
        [(4, 8, b"schema"), (5, 5, 2)],
        [(1, 5, 6), (3, 5, 0), (4, 8, b"id")],
        [(1, 5, 6), (3, 5, 1), (4, 8, b"json")],
    ]
    cols = [
        [(2, 6, id_off), (3, 12, [(1, 5, 6), (2, 9, (5, [0, 3])), (3, 9, (8, [b"id"])), (4, 5, 1), (5, 6, len(ids)), (6, 6, 0), (7, 6, id_len), (9, 6, id_off)])],
        [(2, 6, js_off), (3, 12, [(1, 5, 6), (2, 9, (5, [0, 3, 8])), (3, 9, (8, [b"json"])), (4, 5, 1), (5, 6, len(rows_json)), (6, 6, 0), (7, 6, js_len), (9, 6, data_off), (11, 6, js_off)])],
    ]
    meta = W.struct([
        (1, 5, 1),
        (2, 9, (12, schema)),
        (3, 6, len(ids)),
        (4, 9, (12, [[(1, 9, (12, cols)), (2, 6, 0), (3, 6, len(ids))]])),
        (6, 8, b"minipq selftest"),
    ])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body)


def test_parquet():
    for v2 in (False, True):
        rows = [b'{"a": 1}', None, b'{"b": 2.5}', b'{"a": 1}', b'{"c": [1,2]}'] + [
            (b'{"x": %d}' % i) * (i + 1) if i % 4 else None for i in range(17)
        ]
        ids = [b"id%03d" % i for i in range(len(rows))]
        blob = build_parquet(rows, ids, v2=v2)
        meta, meta_off = minipq.read_footer(blob[-4096:], len(blob))
        info = minipq.describe(meta)
        assert info["num_rows"] == len(rows)
        assert [l["name"] for l in info["leaves"]] == ["id", "json"]
        cols = info["row_groups"][0]["columns"]
        fh = io.BytesIO(blob)
        got_ids = list(minipq.iter_byte_array_column(fh, cols[0], 0))
        stats = {}
        got_js = list(minipq.iter_byte_array_column(fh, cols[1], 1, stats))
        assert got_ids == ids, got_ids
        assert got_js == rows, (got_js, rows)
        print(f"parquet ok v2={v2} rows={len(rows)} page_types={stats['page_types']}")


if __name__ == "__main__":
    test_snappy()
    test_parquet()
    print("selftest ok")
