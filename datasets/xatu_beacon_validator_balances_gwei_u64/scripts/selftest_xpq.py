#!/usr/bin/env python3
"""Synthetic self-test of xpq.py and of the build/verify extraction (no network, no data).

Writes a small parquet file with an independent Thrift-compact / RLE-hybrid writer:
  * 2 row groups; the target epoch spans both and row group 1 mixes two epochs
  * epoch  INT32 UINT_32 REQUIRED: dictionary page + RLE_DICTIONARY page (long RLE runs)
  * index  INT32 UINT_32 REQUIRED: dictionary page + RLE_DICTIONARY page (bit-packed
           indices, wide bit width) followed by a PLAIN fallback page; rows shuffled
  * balance INT64 UINT_64 OPTIONAL: NULLs and explicit zeros, definition levels with
           both RLE and bit-packed runs, dictionary + RLE_DICTIONARY, PLAIN fallback,
           and one DATA_PAGE_V2 page
  * every page ZSTD-compressed (codec 6) through compression.zstd, plus one
    UNCOMPRESSED chunk
then checks that the decoder, the footer planner, the fast build path and the slow
verify path all reproduce the generator's values exactly, and that corruptions fail.
"""

from __future__ import annotations

import array
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xatu_balances as xb  # noqa: E402
import xpq  # noqa: E402
from compression import zstd  # noqa: E402

# ------------------------------------------------------------ thrift writer --
I32, I64, BIN, LIST, STRUCT, BOOL = 5, 6, 8, 9, 12, 1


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
    return uvarint((n << 1) ^ (n >> 63))


def enc_value(t, v):
    if t in (I32, I64):
        return zz(v)
    if t == BIN:
        return uvarint(len(v)) + v
    if t == STRUCT:
        return enc_struct(v)
    if t == LIST:
        et, items = v
        n = len(items)
        head = bytes([(n << 4) | et]) if n < 15 else bytes([0xF0 | et]) + uvarint(n)
        return head + b"".join(enc_value(et, x) for x in items)
    raise ValueError(t)


def enc_struct(fields):
    """fields: list of (field_id, type, value) in increasing id order."""
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        wire_t = t
        if t == BOOL:
            wire_t = 1 if v else 2
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | wire_t)
        else:
            out.append(wire_t)
            out += zz(fid)
        if t != BOOL:
            out += enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


# ------------------------------------------------------- RLE hybrid writer --


def hybrid(values, bit_width):
    out = bytearray()
    i, n = 0, len(values)
    bw_bytes = (bit_width + 7) // 8
    pending = []

    def flush():
        if not pending:
            return
        vals = list(pending)
        while len(vals) % 8:
            vals.append(0)
        out.extend(uvarint(((len(vals) // 8) << 1) | 1))
        acc = 0
        for k, v in enumerate(vals):
            acc |= v << (k * bit_width)
        out.extend(acc.to_bytes(len(vals) * bit_width // 8, "little"))
        pending.clear()

    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8 and len(pending) % 8 == 0:
            flush()
            out.extend(uvarint((j - i) << 1))
            out.extend(values[i].to_bytes(bw_bytes, "little"))
            i = j
        else:
            pending.append(values[i])
            i += 1
    flush()
    return bytes(out)


# ------------------------------------------------------------ page writer --


def page(header_fields, payload):
    return enc_struct(header_fields) + payload


def comp(codec, raw):
    return zstd.compress(raw, level=3) if codec == 6 else raw


def write_chunk(values, ptype, optional, codec, layout):
    """layout: list of (kind, n_rows) with kind in dict / plain / v2plain / v2dict.

    Returns (chunk_bytes, data_page_rel_offset, dict_page_present, encodings).
    `values` are ints or None (optional only).
    """
    fmt = "<i" if ptype == 1 else "<q"
    fmt = fmt[0] + ("I" if ptype == 1 else "Q")
    present_all = [v for v in values if v is not None]
    dict_vals = sorted(set(present_all))
    dict_pos = {v: k for k, v in enumerate(dict_vals)}
    chunk = bytearray()
    raw = b"".join(struct.pack(fmt, v) for v in dict_vals)
    c = comp(codec, raw)
    chunk += page([(1, I32, 2), (2, I32, len(raw)), (3, I32, len(c)),
                   (7, STRUCT, [(1, I32, len(dict_vals)), (2, I32, 0), (3, BOOL, False)])], c)
    data_off = len(chunk)
    pos = 0
    for kind, nrows in layout:
        rows = values[pos : pos + nrows]
        pos += nrows
        present = [v for v in rows if v is not None]
        defs = [0 if v is None else 1 for v in rows]
        if kind.endswith("dict"):
            idx = [dict_pos[v] for v in present]
            bw = max(1, max(idx).bit_length()) if idx else 1
            body = bytes([bw]) + hybrid(idx, bw)
            enc = 8
        else:
            body = b"".join(struct.pack(fmt, v) for v in present)
            enc = 0
        if kind.startswith("v2"):
            dl = hybrid(defs, 1) if optional else b""
            cb = comp(codec, body)
            chunk += page([(1, I32, 3), (2, I32, len(dl) + len(body)), (3, I32, len(dl) + len(cb)),
                           (8, STRUCT, [(1, I32, nrows), (2, I32, nrows - len(present)), (3, I32, nrows),
                                        (4, I32, enc), (5, I32, len(dl)), (6, I32, 0), (7, BOOL, True)])],
                          dl + cb)
        else:
            lv = b""
            if optional:
                h = hybrid(defs, 1)
                lv = struct.pack("<I", len(h)) + h
            rawp = lv + body
            cp = comp(codec, rawp)
            chunk += page([(1, I32, 0), (2, I32, len(rawp)), (3, I32, len(cp)),
                           (5, STRUCT, [(1, I32, nrows), (2, I32, enc), (3, I32, 3), (4, I32, 3)])], cp)
    assert pos == len(values)
    return bytes(chunk), data_off


def build_file(groups, codecs):
    """groups: list of dicts column -> (values, layout). Returns file bytes."""
    width = {"epoch": 4, "index": 4, "balance": 8}
    ptypes = {"epoch": 1, "index": 1, "balance": 2}
    out = bytearray(b"PAR1")
    rg_structs = []
    total_rows = 0
    for g in groups:
        nrows = len(g["epoch"][0])
        total_rows += nrows
        cols = []
        for name in ("epoch", "index", "balance"):
            vals, layout = g[name]
            optional = name == "balance"
            codec = codecs[name]
            chunk, data_off = write_chunk(vals, ptypes[name], optional, codec, layout)
            start = len(out)
            out += chunk
            present = [v for v in vals if v is not None]
            stats = [(3, I64, len(vals) - len(present)),
                     (5, BIN, max(present).to_bytes(width[name], "little")),
                     (6, BIN, min(present).to_bytes(width[name], "little"))]
            md = [(1, I32, ptypes[name]), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [name.encode()])),
                  (4, I32, codec), (5, I64, len(vals)), (6, I64, len(chunk)), (7, I64, len(chunk)),
                  (9, I64, start + data_off), (11, I64, start), (12, STRUCT, stats)]
            cols.append([(2, I64, start), (3, STRUCT, md)])
        rg_structs.append([(1, LIST, (STRUCT, cols)), (2, I64, 0), (3, I64, nrows)])
    schema = [
        [(4, BIN, b"schema"), (5, I32, 4)],
        [(1, I32, 1), (3, I32, 0), (4, BIN, b"epoch"), (6, I32, 13)],
        [(1, I32, 1), (3, I32, 0), (4, BIN, b"index"), (6, I32, 13)],
        [(1, I32, 2), (3, I32, 1), (4, BIN, b"balance"), (6, I32, 14)],
    ]
    schema[0] = [(4, BIN, b"schema"), (5, I32, 3)]
    meta = enc_struct([(1, I32, 1), (2, LIST, (STRUCT, schema)), (3, I64, total_rows),
                       (4, LIST, (STRUCT, rg_structs)), (6, BIN, b"selftest")])
    out += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(out), len(meta) + 8


def expect(cond, msg):
    if not cond:
        raise SystemExit("selftest FAILED: " + msg)


def main():
    rnd = random.Random(20261215)
    # hybrid writer/reader round trip over many widths and run shapes
    for bw in (1, 2, 3, 7, 8, 13, 17, 21, 32):
        vals = []
        while len(vals) < 3000:
            if rnd.random() < 0.3:
                vals += [rnd.getrandbits(bw)] * rnd.randint(8, 40)
            else:
                vals += [rnd.getrandbits(bw) for _ in range(rnd.randint(1, 30))]
        enc = hybrid(vals, bw)
        expect(xpq.rle_hybrid_ints(enc, 0, len(enc), bw, len(vals)) == vals, f"hybrid width {bw}")
    lv = [rnd.random() < 0.7 for _ in range(5000)] + [1] * 300 + [0] * 77
    lv = [int(x) for x in lv]
    enc = hybrid(lv, 1)
    expect(list(xpq.def_levels_1bit(enc, 0, len(enc), len(lv))) == lv, "1-bit levels")

    # synthetic epoch file: target epoch T has N validators (rg0 + head of rg1); T+1 follows
    T, N = 495563, 9000
    rows = []
    for e in (T, T + 1):
        for i in range(N):
            r = rnd.random()
            if r < 0.15:
                b = None
            elif r < 0.30:
                b = 0
            elif r < 0.33:
                b = rnd.randint(32, 2048) * 10**9 + rnd.getrandbits(30)
            else:
                b = 32 * 10**9 + rnd.getrandbits(24)
            rows.append((e, i, b))
    # partially sorted indices inside each epoch (blocks shuffled)
    out_rows = []
    for e in (T, T + 1):
        block = [r for r in rows if r[0] == e]
        chunks = [block[k : k + 500] for k in range(0, len(block), 500)]
        rnd.shuffle(chunks)
        for ch in chunks:
            out_rows += ch
    split = 6000  # rg0 = 6000 rows of T, rg1 = remaining 3000 of T + all of T+1
    g0, g1 = out_rows[:split], out_rows[split:]

    def cols(g, lay_e, lay_i, lay_b):
        return {
            "epoch": ([r[0] for r in g], lay_e),
            "index": ([r[1] for r in g], lay_i),
            "balance": ([r[2] for r in g], lay_b),
        }

    groups = [
        cols(g0, [("dict", 6000)], [("dict", 2500), ("plain", 3500)],
             [("dict", 2000), ("plain", 2500), ("v2plain", 1500)]),
        cols(g1, [("dict", 4000), ("dict", len(g1) - 4000)], [("plain", len(g1))],
             [("v2dict", 5000), ("plain", len(g1) - 5000)]),
    ]
    fbytes, flen = build_file(groups, {"epoch": 0, "index": 6, "balance": 6})
    footer = fbytes[-flen:]
    plan = xb.plan_from_footer(footer, len(fbytes))
    expect(plan["target_epoch"] == T and plan["row_groups"] == [0, 1], f"plan {plan['target_epoch']} {plan['row_groups']}")
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, "footer.bin"), "wb") as fh:
            fh.write(footer)
        for r in plan["ranges"]:
            with open(xb.chunk_path(td, r["rg"], r["column"]), "wb") as fh:
                fh.write(fbytes[r["start"] : r["end"]])
        for r in plan["ranges"]:
            xb.check_chunk(td, plan, r["rg"], r["column"])
        # column-level exactness
        st = {}
        for gi, g in enumerate((g0, g1)):
            for ci, name in enumerate(("epoch", "index", "balance")):
                defs, arr = xb.decode_column(td, plan, gi, name, st)
                want = [r[ci] for r in g]
                expect(list(defs) == [0 if v is None else 1 for v in want], f"defs rg{gi} {name}")
                expect(list(arr) == [v for v in want if v is not None], f"values rg{gi} {name}")
        expect({"dictionary", "v1_dict", "v1_plain", "v2_dict", "v2_plain"} <= set(st), f"page kinds {st}")
        want = [b for (e, i, b) in sorted(r for r in rows if r[0] == T) if b]
        fast, counts = xb.extract_month(td, plan, {})
        expect(list(fast) == want, "fast extraction differs from generator")
        slow, n, nulls, zeros = xb.rederive_month(td, plan)
        expect(slow == want, "slow re-derivation differs from generator")
        expect(n == N and counts["epoch_rows"] == N, "registry size")
        expect(nulls == counts["null_balance"] and zeros == counts["zero_balance"], "null/zero accounting")
        expect(xb.to_le_bytes(fast) == b"".join(struct.pack("<Q", v) for v in want), "LE bytes")
        # corruption: flip a byte inside a ZSTD balance page -> must fail
        p = xb.chunk_path(td, 0, "balance")
        data = bytearray(open(p, "rb").read())
        data[len(data) // 2] ^= 0xFF
        open(p, "wb").write(data)
        try:
            xb.check_chunk(td, plan, 0, "balance")
        except (xpq.ParquetError, SystemExit, Exception):
            pass
        else:
            raise SystemExit("selftest FAILED: corrupted chunk was accepted")
        # duplicate index -> extraction must fail
        g0d = list(g0)
        g0d[1] = (g0d[1][0], g0d[0][1], g0d[1][2])
        groups_d = [cols(g0d, [("dict", 6000)], [("plain", 6000)], [("plain", 6000)]), groups[1]]
        fb2, fl2 = build_file(groups_d, {"epoch": 6, "index": 6, "balance": 6})
        plan2 = xb.plan_from_footer(fb2[-fl2:], len(fb2))
        for r in plan2["ranges"]:
            with open(xb.chunk_path(td, r["rg"], r["column"]), "wb") as fh:
                fh.write(fb2[r["start"] : r["end"]])
        try:
            xb.extract_month(td, plan2, {})
        except SystemExit as exc:
            expect("duplicate" in str(exc), f"unexpected failure {exc}")
        else:
            raise SystemExit("selftest FAILED: duplicate validator index accepted")
    print(f"selftest_xpq ok: hybrid widths, 1-bit levels, ZSTD v1/v2 dict+plain pages, "
          f"{N} validators, kept {len(want)}, nulls {nulls}, zeros {zeros}")


if __name__ == "__main__":
    main()
