"""Synthetic self-test for minipq (no network, no data files).

Derived from the accepted self-test of
datasets/hf_unitree_g1_dex3_teleop_joint_state_f32/scripts/selftest_minipq.py.

Covers: raw snappy (all tag kinds, overlapping copies, corruption rejection),
the RLE/bit-packed hybrid at bit widths 0-19 (random run/bit-packed mixes),
schema-tree level derivation, and full column-chunk decoding of
  * a LIST<FLOAT> column (repetition + definition levels) with a PLAIN
    dictionary page, RLE_DICTIONARY pages, then PLAIN fallback pages, rows
    split across page boundaries, including null lists, empty lists and null
    elements
  * an OPTIONAL INT32 scalar column (dictionary + PLAIN fallback), the shape of
    ColliderML's event_id
in both DATA_PAGE v1 and DATA_PAGE_V2 layouts. Added for this recipe: every
column is decoded a second time from ONLY its own byte range through
RangeFile (the way the recipe stores range-fetched chunks), walk_pages() must
tile each chunk exactly, out-of-range reads must fail, and a ColliderML-shaped
file (variable-length lists of hundreds of mm coordinates with repeats, all
elements present) round-trips with the row split at repetition level 0.

Run: python3 -I scripts/selftest_minipq.py
"""

from __future__ import annotations

import io
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402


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


def snappy_block(data, rng):
    """Valid snappy block: literals with occasional back-references."""
    out = bytearray(uvarint(len(data)))
    i = 0
    while i < len(data):
        if i >= 8 and rng.random() < 0.3:
            ln = 0
            off = rng.randint(1, min(i, 2047))
            while ln < 11 and i + ln < len(data) and data[i + ln] == data[i + ln - off]:
                ln += 1
            if ln >= 4:
                out += copy1(off, ln)
                i += ln
                continue
        n = min(len(data) - i, rng.randint(1, 70000))
        out += lit(data[i : i + n])
        i += n
    return bytes(out)


# ------------------------------------------------------- hybrid encoder ----


def hybrid_encode(values, width, rng):
    """Reference RLE/bit-packed hybrid encoder with a random mix of runs."""
    out = bytearray()
    i, n = 0, len(values)
    byte_width = (width + 7) // 8
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if (j - i >= 8 and rng.random() < 0.7) or n - i < 8 and rng.random() < 0.5:
            run = j - i if rng.random() < 0.8 else rng.randint(1, j - i)
            out += uvarint(run << 1) + values[i].to_bytes(byte_width, "little")
            i += run
            continue
        groups = rng.randint(1, max(1, (n - i) // 8)) if n - i >= 8 else 1
        chunk = list(values[i : i + groups * 8])
        chunk += [0] * (groups * 8 - len(chunk))  # padding only possible at the very end
        acc = 0
        for k, v in enumerate(chunk):
            acc |= v << (k * width)
        out += uvarint((groups << 1) | 1) + acc.to_bytes(groups * width, "little")
        i += groups * 8
    return bytes(out)


def test_hybrid():
    rng = random.Random(7)
    cases = 0
    for width in (0, 1, 2, 3, 5, 8, 11, 16, 19):
        for _ in range(40):
            n = rng.randint(1, 600)
            hi = (1 << width) - 1
            vals = []
            while len(vals) < n:
                v = rng.randint(0, hi)
                vals += [v] * (rng.randint(1, 30) if rng.random() < 0.4 else 1)
            vals = vals[:n]
            enc = hybrid_encode(vals, width, rng)
            got = minipq.rle_hybrid_ints(enc, 0, len(enc), width, n)
            assert got == vals, (width, n)
            if width <= 8:
                lev = minipq.rle_hybrid_levels(enc, 0, len(enc), width, n)
                assert bytes(lev) == bytes(vals), (width, n)
            cases += 1
    try:
        minipq.rle_hybrid_levels(uvarint(3) + b"\x01", 0, 2, 1, 16)
    except minipq.ParquetError:
        pass
    else:
        raise AssertionError("truncated bit-packed run accepted")
    print(f"hybrid ok cases={cases}")


# ------------------------------------------------- synthetic parquet file ----


def page(ptype, unc, comp_payload, sub_fid, sub_fields):
    header = W.struct([(1, 5, ptype), (2, 5, unc), (3, 5, len(comp_payload)), (sub_fid, 12, sub_fields)])
    return header + comp_payload


def column_chunk(slots, dict_values, max_def, max_rep, v2, rng, page_slots):
    """Encode one column chunk from `slots` = [(rep, def, value_bytes_or_None)].

    Values not in the dictionary force the PLAIN fallback from that page on.
    Returns (bytes relative to chunk start, dict page present, data page offset).
    """
    out = bytearray()
    lookup = {v: i for i, v in enumerate(dict_values)}
    if dict_values:
        raw = b"".join(dict_values)
        comp = snappy_block(raw, rng)
        out += page(2, len(raw), comp, 7, [(1, 5, len(dict_values)), (2, 5, 0)])
    data_off = len(out)
    fallback = not dict_values
    rbw, dbw = max_rep.bit_length(), max_def.bit_length()
    idx_bw = max(1, (len(dict_values) - 1).bit_length()) if dict_values else 0
    i = 0
    while i < len(slots):
        n = min(page_slots, len(slots) - i)
        chunk = slots[i : i + n]
        i += n
        present = [s[2] for s in chunk if s[1] == max_def]
        if not fallback and any(v not in lookup for v in present):
            fallback = True
        rl = hybrid_encode([s[0] for s in chunk], rbw, rng) if max_rep else b""
        dl = hybrid_encode([s[1] for s in chunk], dbw, rng) if max_def else b""
        if fallback:
            enc, vals = 0, b"".join(present)
        else:
            enc = 8
            vals = bytes([idx_bw]) + hybrid_encode([lookup[v] for v in present], idx_bw, rng)
        nulls = sum(1 for s in chunk if s[1] != max_def)
        rows = sum(1 for s in chunk if s[0] == 0)
        if v2:
            comp = snappy_block(vals, rng)
            hdr = [(1, 5, n), (2, 5, nulls), (3, 5, rows), (4, 5, enc), (5, 5, len(dl)), (6, 5, len(rl))]
            out += page(3, len(rl) + len(dl) + len(vals), rl + dl + comp, 8, hdr)
        else:
            raw = b""
            if max_rep:
                raw += struct.pack("<I", len(rl)) + rl
            if max_def:
                raw += struct.pack("<I", len(dl)) + dl
            raw += vals
            comp = snappy_block(raw, rng)
            out += page(0, len(raw), comp, 5, [(1, 5, n), (2, 5, enc), (3, 5, 3), (4, 5, 3)])
    return bytes(out), bool(dict_values), data_off


def build_file(rows, ids, v2, rng, page_slots=37):
    """rows: list of None (null list) or list of (float bytes or None); ids: INT32 per row."""
    state = []
    for r in rows:
        if r is None:
            state.append((0, 0, None))
        elif not r:
            state.append((0, 1, None))
        else:
            for k, v in enumerate(r):
                state.append((0 if k == 0 else 1, 3 if v is not None else 2, v))
    ev = [(0, 1, struct.pack("<i", e)) for e in ids]
    present = [s[2] for s in state if s[1] == 3]
    # dictionary covers the distinct values of the first ~third of the column only
    dict_vals = list(dict.fromkeys(present[: len(present) // 3]))
    ev_dict = list(dict.fromkeys(s[2] for s in ev[: len(ev) // 2]))
    body = bytearray(b"PAR1")
    chunks = []
    for name, slots, dv, md, mr, ptype in (
        ([b"event_id"], ev, ev_dict, 1, 0, 1),
        ([b"z", b"list", b"element"], state, dict_vals, 3, 1, 4),
    ):
        blob, has_dict, data_off = column_chunk(slots, dv, md, mr, v2, rng, page_slots)
        off = len(body)
        body += blob
        md_fields = [(1, 5, ptype), (2, 9, (5, [0, 3, 8])), (3, 9, (8, name)), (4, 5, 1), (5, 6, len(slots)),
                     (6, 6, 0), (7, 6, len(blob)), (9, 6, off + data_off)]
        if has_dict:
            md_fields.append((11, 6, off))
        chunks.append([(2, 6, off), (3, 12, md_fields)])
    schema = [
        [(4, 8, b"schema"), (5, 5, 2)],
        [(1, 5, 1), (3, 5, 1), (4, 8, b"event_id")],
        [(3, 5, 1), (4, 8, b"z"), (5, 5, 1), (6, 5, 3)],
        [(3, 5, 2), (4, 8, b"list"), (5, 5, 1)],
        [(1, 5, 4), (3, 5, 1), (4, 8, b"element")],
    ]
    meta = W.struct([
        (1, 5, 1),
        (2, 9, (12, schema)),
        (3, 6, len(rows)),
        (4, 9, (12, [[(1, 9, (12, chunks)), (2, 6, 0), (3, 6, len(rows))]])),
        (6, 8, b"minipq selftest"),
    ])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body), state, ev


def check_file(blob, state, ev, n_rows, label):
    meta, _ = minipq.read_footer(blob[-65536:], len(blob))
    leaves = minipq.schema_leaves(meta)
    assert leaves["z.list.element"] == {"path": "z.list.element", "type": 4, "max_def": 3, "max_rep": 1}, leaves
    assert leaves["event_id"]["max_def"] == 1 and leaves["event_id"]["max_rep"] == 0
    rg = minipq.row_groups(meta)
    assert len(rg) == 1 and rg[0]["num_rows"] == n_rows
    fh = io.BytesIO(blob)
    stats = {}
    for path, slots in (("z.list.element", state), ("event_id", ev)):
        col = rg[0]["columns"][path]
        md = leaves[path]["max_def"]
        want = (bytes(s[0] for s in slots), bytes(s[1] for s in slots),
                b"".join(s[2] for s in slots if s[1] == md))
        reps, defs, vals = minipq.read_fixed_column(fh, col, leaves[path], stats)
        assert (bytes(reps), bytes(defs), vals) == want, (label, path, "full-file decode")
        # decode again from only the chunk's own byte range (the recipe's storage layout)
        start, length = minipq.chunk_range(col)
        rf = minipq.RangeFile(blob[start : start + length], start)
        walk = minipq.walk_pages(rf, col)
        assert walk["values"] == len(slots), (label, path, walk)
        reps2, defs2, vals2 = minipq.read_fixed_column(rf, col, leaves[path])
        assert (bytes(reps2), bytes(defs2), vals2) == want, (label, path, "range decode")
        # a stored range missing its last byte must not decode silently
        short = minipq.RangeFile(blob[start : start + length - 1], start)
        try:
            minipq.read_fixed_column(short, col, leaves[path])
        except (minipq.ParquetError, minipq.SnappyError, minipq.ThriftError, struct.error, IndexError):
            pass
        else:
            raise AssertionError("truncated range decoded without error")
    assert stats.get("dictionary") == 2, stats
    return stats


def split_rows(reps, vals):
    """Split all-present LIST<FLOAT> values into rows at repetition level 0."""
    starts = [i for i, r in enumerate(reps) if r == 0] + [len(reps)]
    return [vals[4 * a : 4 * b] for a, b in zip(starts, starts[1:])]


def test_columns():
    rng = random.Random(2026)
    for v2 in (False, True):
        for width in (28, 5):
            n_rows = 61
            pool = [struct.pack("<f", rng.uniform(-1.7, 1.7)) for _ in range(90)]
            rows, ids = [], []
            for r in range(n_rows):
                if r < n_rows // 2:
                    rows.append([rng.choice(pool) for _ in range(width)])  # dictionary-friendly
                else:
                    rows.append([struct.pack("<f", rng.uniform(-3.0, 3.0)) for _ in range(width)])
                ids.append(r // 17)
            blob, state, ev = build_file(rows, ids, v2, rng, page_slots=37 if width == 28 else 11)
            stats = check_file(blob, state, ev, n_rows, f"v2={v2} width={width}")
            assert any(k.endswith("_dict") for k in stats) and any(k.endswith("_plain") for k in stats), stats
            print(f"column ok v2={v2} width={width} rows={n_rows} pages={stats}")
        # irregular file: null list, empty list, null element, varying lengths
        rows = [[struct.pack("<f", 0.5)] * 3, None, [], [struct.pack("<f", 1.0), None, struct.pack("<f", 2.0)],
                [struct.pack("<f", float(k)) for k in range(40)], [struct.pack("<f", -1.5)]]
        blob, state, ev = build_file(rows, [0, 0, 1, 1, 2, 2], v2, rng, page_slots=7)
        check_file(blob, state, ev, len(rows), f"irregular v2={v2}")
        print(f"irregular levels ok v2={v2}")
    # ColliderML-shaped file: v1 pages, variable-length hit lists, plane values + runs
    planes = [-2947.5, -2547.5, 2547.5, 2947.5, -1515.6, 325.5]
    rows = []
    for r in range(23):
        n = rng.randint(150, 900)
        row = []
        while len(row) < n:
            v = rng.choice(planes) if rng.random() < 0.3 else round(rng.uniform(-3025.5, 3025.5), 3)
            row += [struct.pack("<f", v)] * (rng.randint(1, 6) if rng.random() < 0.5 else 1)
        rows.append(row[:n])
    ids = list(range(100, 123))
    blob, state, ev = build_file(rows, ids, False, rng, page_slots=1000)
    stats = check_file(blob, state, ev, len(rows), "colliderml-shaped")
    assert set(stats) <= {"dictionary", "v1_dict", "v1_plain"} and "v1_plain" in stats, stats
    meta, _ = minipq.read_footer(blob[-65536:], len(blob))
    leaves = minipq.schema_leaves(meta)
    col = minipq.row_groups(meta)[0]["columns"]["z.list.element"]
    start, length = minipq.chunk_range(col)
    reps, defs, vals = minipq.read_fixed_column(minipq.RangeFile(blob[start : start + length], start), col,
                                                leaves["z.list.element"])
    assert set(defs) == {3}
    assert split_rows(reps, vals) == [b"".join(r) for r in rows]
    print(f"colliderml-shaped ok rows={len(rows)} values={len(defs)} pages={stats}")
    # RangeFile must refuse reads outside the stored range
    rf = minipq.RangeFile(b"abcdef", 100)
    rf.seek(102)
    assert rf.read(3) == b"cde" and rf.read(10) == b"f"
    for bad_pos in (99, 107):
        try:
            rf.seek(bad_pos)
        except minipq.ParquetError:
            pass
        else:
            raise AssertionError("RangeFile seek outside range accepted")
    # corrupted page payload must not decode silently
    rows = [[struct.pack("<f", float(k + r)) for k in range(28)] for r in range(20)]
    blob, state, ev = build_file(rows, [0] * 20, False, rng)
    meta, _ = minipq.read_footer(blob[-65536:], len(blob))
    col = minipq.row_groups(meta)[0]["columns"]["z.list.element"]
    bad = bytearray(blob)
    bad[col["data_page_offset"] + 30] ^= 0xFF
    try:
        minipq.read_fixed_column(io.BytesIO(bytes(bad)), col, minipq.schema_leaves(meta)["z.list.element"])
    except (minipq.ParquetError, minipq.SnappyError, minipq.ThriftError, struct.error, IndexError):
        print("corruption rejected")
    else:
        raise AssertionError("corrupted page decoded without error")


if __name__ == "__main__":
    test_snappy()
    test_hybrid()
    test_columns()
    print("selftest ok")
