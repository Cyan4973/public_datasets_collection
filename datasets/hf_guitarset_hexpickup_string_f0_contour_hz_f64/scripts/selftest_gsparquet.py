"""Synthetic self-test of gsparquet.py (no downloaded data needed).

1. RLE/bit-packed hybrid: random level / index streams at bit widths 1..12,
   encoded with mixed RLE and bit-packed runs, must decode back exactly
   (including the final padded bit-packed group).
2. Nested list<list<struct{hz}>> column chunk: synthetic rows (including empty
   inner lists and +0.0 values) are shredded into repetition / definition
   levels by an independent shredder, written as a ZSTD-compressed PLAIN
   dictionary page + DATA_PAGE v1 (RLE_DICTIONARY) with a hand-written Thrift
   compact PageHeader, then decoded and re-assembled; the rows must
   round-trip exactly, both with ZSTD and UNCOMPRESSED codecs, and with the
   data split over two data pages.
3. Flat optional BYTE_ARRAY column (track_id) round trip.
4. Thrift compact footer with a nested schema: leaf max rep/def levels.
"""

from __future__ import annotations

import os
import random
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsparquet as g  # noqa: E402

# ------------------------------------------------------- thrift writer --


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _zz(n):
    return (n << 1) ^ (n >> 63)


def t_struct(fields):
    """fields: list of (fid, kind, value); kind in i32, bool, struct, binary, list_struct."""
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        tcode = {"i32": 5, "i64": 6, "struct": 12, "binary": 8, "list_struct": 9}.get(kind)
        if kind == "bool":
            tcode = 1 if val else 2
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | tcode)
        else:
            out.append(tcode)
            out += _varint(_zz(fid))
        last = fid
        if kind in ("i32", "i64"):
            out += _varint(_zz(val))
        elif kind == "struct":
            out += t_struct(val)
        elif kind == "binary":
            out += _varint(len(val)) + val
        elif kind == "list_struct":
            n = len(val)
            out.append(((n if n < 15 else 15) << 4) | 12)
            if n >= 15:
                out += _varint(n)
            for item in val:
                out += t_struct(item)
    out.append(0)
    return bytes(out)


def zstd_compress(raw):
    proc = subprocess.run([shutil.which("zstd"), "-q", "-c", "-3"], input=raw, stdout=subprocess.PIPE, check=True)
    return proc.stdout


# ---------------------------------------------------- reference shredder --


def shred(rows):
    """Shred rows (list of 6-ish inner lists of floats) into (reps, defs, values)."""
    reps, defs, vals = [], [], []
    for row in rows:
        first_in_row = True
        for inner in row:
            r_outer = 0 if first_in_row else 1
            first_in_row = False
            if not inner:
                reps.append(r_outer)
                defs.append(3)
                continue
            for k, v in enumerate(inner):
                reps.append(r_outer if k == 0 else 2)
                defs.append(6)
                vals.append(v)
    return reps, defs, vals


def data_page_v1(reps, defs, values, dictionary, codec, rep_bw=2, def_bw=3, bitpack_from=None):
    index = {v: i for i, v in enumerate(dictionary)}
    idx = [index[v] for v in values]
    rb = g.rle_hybrid_encode(reps, rep_bw, bitpack_from)
    db = g.rle_hybrid_encode(defs, def_bw)
    bw = max(1, (len(dictionary) - 1).bit_length())
    ib = g.rle_hybrid_encode(idx, bw) if idx else b""
    raw = struct.pack("<I", len(rb)) + rb + struct.pack("<I", len(db)) + db + bytes([bw]) + ib
    body = zstd_compress(raw) if codec == 6 else raw
    hdr = t_struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(body)),
                    (5, "struct", [(1, "i32", len(reps)), (2, "i32", 8), (3, "i32", 3), (4, "i32", 3)])])
    return hdr + body


def dict_page(dictionary, ptype, codec):
    if ptype == 5:
        raw = struct.pack(f"<{len(dictionary)}d", *dictionary)
    else:
        raw = b"".join(struct.pack("<I", len(b)) + b for b in dictionary)
    body = zstd_compress(raw) if codec == 6 else raw
    hdr = t_struct([(1, "i32", 2), (2, "i32", len(raw)), (3, "i32", len(body)),
                    (7, "struct", [(1, "i32", len(dictionary)), (2, "i32", 0), (3, "bool", False)])])
    return hdr + body


# ------------------------------------------------------------------ tests --


def test_rle(rng):
    for bw in range(1, 13):
        for trial in range(20):
            n = rng.randint(1, 400)
            mode = trial % 3
            if mode == 0:
                vals = [rng.randrange(1 << bw) for _ in range(n)]
            elif mode == 1:
                vals = []
                while len(vals) < n:
                    vals += [rng.randrange(1 << bw)] * rng.randint(1, 60)
                vals = vals[:n]
            else:
                vals = [rng.choice([0, (1 << bw) - 1]) for _ in range(n)]
            enc = g.rle_hybrid_encode(vals, bw, bitpack_from=None if trial % 2 else n // 2)
            dec, pos = g.rle_hybrid(enc, 0, len(enc), bw, n)
            assert dec == vals, (bw, trial)
            assert pos == len(enc), (bw, trial, pos, len(enc))
    # hand-built vector: RLE run of 5 x value 3 (bw 2) then one bit-packed group 0..7 (bw 3)
    assert g.rle_hybrid(bytes([10, 3]), 0, 2, 2, 5)[0] == [3] * 5
    packed = sum(v << (3 * v) for v in range(8)).to_bytes(3, "little")
    assert g.rle_hybrid(bytes([3]) + packed, 0, 4, 3, 8)[0] == list(range(8))
    print("selftest rle_hybrid ok")


def make_rows(rng, nrows):
    lattice = [round(80.0 + 0.001 * k, 3) for k in range(0, 600000, 37)]
    rows = []
    for _ in range(nrows):
        row = []
        for s in range(6):
            n = rng.choice([0, 0, 1, rng.randint(2, 700)])
            inner = [rng.choice(lattice) for _ in range(n)]
            if n > 3 and rng.random() < 0.5:
                inner[rng.randrange(n)] = 0.0
            row.append(inner)
        rows.append(row)
    if all(not inner for inner in rows[0]):
        rows[0][0] = [123.456]
    return rows


def test_nested(rng):
    for codec in (6, 0):
        for split in (False, True):
            rows = make_rows(rng, 4)
            reps, defs, vals = shred(rows)
            dictionary = sorted(set(vals), key=lambda v: (rng.random(), v))
            chunk = dict_page(dictionary, 5, codec)
            if split:
                # split between rows: second page starts at a rep-level-0 slot
                cut = [i for i, r in enumerate(reps) if r == 0][2]
                nv1 = sum(1 for d in defs[:cut] if d == 6)
                chunk += data_page_v1(reps[:cut], defs[:cut], vals[:nv1], dictionary, codec)
                chunk += data_page_v1(reps[cut:], defs[cut:], vals[nv1:], dictionary, codec, bitpack_from=5)
            else:
                chunk += data_page_v1(reps, defs, vals, dictionary, codec)
            stats = {}
            r2, d2, v2 = g.decode_chunk(chunk, 5, codec, len(reps), 2, 6, stats)
            assert (r2, d2) == (reps, defs)
            assert [struct.pack("<d", x) for x in v2] == [struct.pack("<d", x) for x in vals]
            out, anomalies = g.assemble_list_of_lists(r2, d2, v2)
            assert not anomalies
            assert out == rows, "nested round trip mismatch"
            assert all(len(r) == 6 for r in out)
            assert stats["data_v1"] == (2 if split else 1) and stats["dictionary"] == 1
            # a truncated chunk and a wrong num_values must be rejected
            for bad in (lambda: g.decode_chunk(chunk[:-3], 5, codec, len(reps), 2, 6),
                        lambda: g.decode_chunk(chunk, 5, codec, len(reps) + 1, 2, 6)):
                try:
                    bad()
                except (g.ParquetError, struct.error):
                    pass
                else:
                    raise AssertionError("corrupt chunk accepted")
    # anomaly detection: a null hz (def 5) and a null inner element (def 4)
    out, anomalies = g.assemble_list_of_lists([0, 2, 1, 1, 1, 1, 1], [6, 5, 4, 3, 3, 3, 3], [1.5])
    assert anomalies == {"def5": 1, "def4": 1}, anomalies
    print("selftest nested list<list<struct>> ok")


def test_flat(rng):
    names = [f"{p:02d}_BN{k}-1{k}9-Eb_{s}".encode() for p in range(2) for k in range(1, 3) for s in ("comp", "solo")]
    dictionary = names[:]
    rng.shuffle(dictionary)
    index = {v: i for i, v in enumerate(dictionary)}
    defs = [1] * len(names)
    db = g.rle_hybrid_encode(defs, 1)
    bw = (len(dictionary) - 1).bit_length()
    raw = struct.pack("<I", len(db)) + db + bytes([bw]) + g.rle_hybrid_encode([index[n] for n in names], bw)
    body = zstd_compress(raw)
    page = t_struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(body)),
                     (5, "struct", [(1, "i32", len(names)), (2, "i32", 8), (3, "i32", 3), (4, "i32", 3)])]) + body
    chunk = dict_page(dictionary, 6, 6) + page
    r, d, v = g.decode_chunk(chunk, 6, 6, len(names), 0, 1)
    assert g.assemble_flat(r, d, v, 1) == names
    print("selftest flat BYTE_ARRAY ok")


def test_footer():
    def el(name, rep, nchild=None, ptype=None):
        f = []
        if ptype is not None:
            f.append((1, "i32", ptype))
        f.append((3, "i32", rep))
        f.append((4, "binary", name.encode()))
        if nchild is not None:
            f.append((5, "i32", nchild))
        return f

    schema = [
        [(4, "binary", b"schema"), (5, "i32", 2)],
        el("track_id", 1, ptype=6),
        el("f0_by_string", 1, 1), el("list", 2, 1), el("element", 1, 1),
        el("list", 2, 1), el("element", 1, 2), el("t", 1, ptype=5), el("hz", 1, ptype=5),
    ]
    meta = t_struct([(1, "i32", 2), (2, "list_struct", schema), (3, "i64", 4), (4, "list_struct", [])])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m, ln = g.read_footer(tail)
    assert ln == len(meta) and m[3] == 4
    lv = g.leaf_levels(m[2])
    assert lv == {"track_id": (6, 0, 1), "f0_by_string.list.element.list.element.t": (5, 2, 6),
                  "f0_by_string.list.element.list.element.hz": (5, 2, 6)}, lv
    print("selftest footer/schema levels ok")


def main():
    rng = random.Random(20261222)
    test_rle(rng)
    test_nested(rng)
    test_flat(rng)
    test_footer()
    print("selftest all ok")


if __name__ == "__main__":
    main()
