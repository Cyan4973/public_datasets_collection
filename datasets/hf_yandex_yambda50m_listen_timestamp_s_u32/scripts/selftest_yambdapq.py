#!/usr/bin/env python3
"""Synthetic self-test of yambdapq (no network, no downloaded data).

Builds LIST<UINT32> column chunks from scratch with an independent encoder
(Thrift compact writer, RLE/bit-packed hybrid level writer, a greedy pure-Python
LZ4 block encoder, and liblz4 when installed) and checks that yambdapq decodes
them back exactly:

  * LZ4 block decode: literal-only, long literals (>= 15 + 255 extensions),
    overlapping matches (offset < length, incl. offset 1), long matches,
    random and repetitive data; cross-checked against liblz4 both ways
  * levels: RLE runs, bit-packed runs (width 1 and 2), mixed
  * pages: v1 PLAIN, v2 PLAIN (compressed and uncompressed values), dictionary
    page + RLE_DICTIONARY data page; codecs UNCOMPRESSED and LZ4_RAW
  * rows: split at rep == 0; null and empty lists reported (never emitted as
    values); null elements are fatal
  * failures: unknown codec, DELTA_BINARY_PACKED encoding, truncated chunk,
    corrupt LZ4 offset, wrong value count
"""
from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yambdapq as pq  # noqa: E402

# ------------------------------------------------------------ thrift writer --


def _varint(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zz(v):
    return _varint((v << 1) ^ (v >> 63))


def t_struct(fields):
    """fields: list of (fid, kind, value); kind in i32, bool, struct."""
    out = bytearray()
    last = 0
    for fid, kind, val in sorted(fields, key=lambda f: f[0]):
        if kind == "bool":
            t = 1 if val else 2
        elif kind == "i32":
            t = 5
        elif kind == "struct":
            t = 12
        else:
            raise ValueError(kind)
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | t)
        else:
            out.append(t)
            out += _zz(fid)
        if kind == "i32":
            out += _zz(val)
        elif kind == "struct":
            out += t_struct(val)
        last = fid
    out.append(0)
    return bytes(out)


# ------------------------------------------------------- level / rle writer --


def rle_encode(levels, bit_width, mode):
    """Encode levels with the RLE/bit-packed hybrid. mode: rle, packed, mixed."""
    out = bytearray()
    i = 0
    n = len(levels)
    while i < n:
        j = i
        while j < n and levels[j] == levels[i]:
            j += 1
        use_rle = mode == "rle" or (mode == "mixed" and j - i >= 8)
        if use_rle:
            out += _varint((j - i) << 1)
            out += bytes([levels[i]])
            i = j
        else:
            take = levels[i : i + 64]
            groups = (len(take) + 7) // 8
            padded = list(take) + [0] * (groups * 8 - len(take))
            out += _varint((groups << 1) | 1)
            for g in range(groups):
                acc = 0
                for k, v in enumerate(padded[g * 8 : g * 8 + 8]):
                    acc |= v << (k * bit_width)
                out += acc.to_bytes(bit_width, "little")
            i += len(take)
    return bytes(out)


# --------------------------------------------------------- lz4 block writer --


def lz4_encode_py(src: bytes) -> bytes:
    """Greedy LZ4 block encoder (independent of the decoder under test)."""
    n = len(src)
    out = bytearray()
    table = {}
    anchor = 0
    i = 0

    def emit(lit, mlen, off):
        tok_l = min(len(lit), 15)
        tok_m = 0 if mlen is None else min(mlen - 4, 15)
        out.append((tok_l << 4) | tok_m)
        if len(lit) >= 15:
            r = len(lit) - 15
            while r >= 255:
                out.append(255)
                r -= 255
            out.append(r)
        out.extend(lit)
        if mlen is None:
            return
        out.extend(struct.pack("<H", off))
        if mlen - 4 >= 15:
            r = mlen - 4 - 15
            while r >= 255:
                out.append(255)
                r -= 255
            out.append(r)

    limit = n - 12  # last 5 bytes literal, last match starts >= 12 from end
    while i < limit:
        key = src[i : i + 4]
        cand = table.get(key)
        table[key] = i
        if cand is not None and i - cand <= 65535:
            m = 4
            while i + m < n - 5 and src[cand + m] == src[i + m]:
                m += 1
            emit(src[anchor:i], m, i - cand)
            i += m
            anchor = i
        else:
            i += 1
    emit(src[anchor:], None, 0)
    return bytes(out)


# ------------------------------------------------------------ chunk writer --


def make_rows(rng, nrows, with_missing):
    rows = []
    for r in range(nrows):
        if with_missing and r % 7 == 3:
            rows.append(None)
            continue
        if with_missing and r % 7 == 5:
            rows.append([])
            continue
        k = rng.randint(1, 300)
        t = rng.randint(0, 5_000_000) // 5 * 5
        vals = []
        for _ in range(k):
            t += rng.choice([0, 0, 5, 10, 180, 185, 200, 3600 * 5, rng.randint(0, 50000) // 5 * 5])
            vals.append(t)
        rows.append(vals)
    return rows


def levels_of(rows):
    reps, defs, vals = [], [], []
    for row in rows:
        if row is None:
            reps.append(0)
            defs.append(0)
        elif not row:
            reps.append(0)
            defs.append(1)
        else:
            for k, v in enumerate(row):
                reps.append(0 if k == 0 else 1)
                defs.append(3)
                vals.append(v)
    return reps, defs, vals


def compress(codec, raw, encoder):
    if codec == 0:
        return raw
    return encoder(raw)


def build_chunk(rows, page_kind, codec, encoder, level_mode, rows_per_page=13):
    """Return (chunk bytes, col dict, leaf dict)."""
    chunk = bytearray()
    total = 0
    dictionary = None
    if page_kind == "dict":
        allv = sorted({v for row in rows if row for v in row})
        dictionary = {v: i for i, v in enumerate(allv)}
        raw = struct.pack(f"<{len(allv)}I", *allv)
        comp = compress(codec, raw, encoder)
        ph = t_struct([(1, "i32", 2), (2, "i32", len(raw)), (3, "i32", len(comp)),
                       (7, "struct", [(1, "i32", len(allv)), (2, "i32", 2)])])
        chunk += ph + comp
    for p in range(0, len(rows), rows_per_page):
        reps, defs, vals = levels_of(rows[p : p + rows_per_page])
        nv = len(reps)
        total += nv
        rl = rle_encode(reps, 1, level_mode)
        dl = rle_encode(defs, 2, level_mode)
        if dictionary is not None:
            idx = [dictionary[v] for v in vals]
            bw = max(1, (len(dictionary) - 1).bit_length())
            body = bytes([bw]) + rle_encode_ints(idx, bw)
            enc = 8
        else:
            body = struct.pack(f"<{len(vals)}I", *vals)
            enc = 0
        if page_kind in ("v1", "dict"):
            raw = struct.pack("<I", len(rl)) + rl + struct.pack("<I", len(dl)) + dl + body
            comp = compress(codec, raw, encoder)
            ph = t_struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(comp)),
                           (5, "struct", [(1, "i32", nv), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])])
            chunk += ph + comp
        else:
            compressed = page_kind == "v2"
            vb = compress(codec, body, encoder) if compressed else body
            payload = rl + dl + vb
            nulls = sum(1 for d in defs if d != 3)
            ph = t_struct([(1, "i32", 3), (2, "i32", len(rl) + len(dl) + len(body)), (3, "i32", len(payload)),
                           (8, "struct", [(1, "i32", nv), (2, "i32", nulls), (3, "i32", len(rows[p : p + rows_per_page])),
                                          (4, "i32", enc), (5, "i32", len(dl)), (6, "i32", len(rl)),
                                          (7, "bool", compressed)])])
            chunk += ph + payload
    col = {"path": "timestamp.list.element", "type": 1, "codec": codec, "num_values": total,
           "compressed": len(chunk), "data_page_offset": 4, "dictionary_page_offset": None}
    leaf = {"path": "timestamp.list.element", "type": 1, "max_def": 3, "max_rep": 1}
    return bytes(chunk), col, leaf


def rle_encode_ints(vals, bw):
    """Bit-packed-only hybrid encoding of dictionary indices."""
    out = bytearray()
    for i in range(0, len(vals), 64):
        take = vals[i : i + 64]
        groups = (len(take) + 7) // 8
        padded = list(take) + [0] * (groups * 8 - len(take))
        out += _varint((groups << 1) | 1)
        acc = 0
        for k, v in enumerate(padded):
            acc |= v << (k * bw)
        out += acc.to_bytes(groups * bw, "little")
    return bytes(out)


# ------------------------------------------------------------------- tests --


def expect_error(fn, what):
    try:
        fn()
    except pq.ParquetError:
        return
    raise SystemExit(f"selftest FAILED: {what} was not rejected")


def check_rows(rows, chunk, col, leaf, lz4):
    reps, defs, vals = pq.read_u32_list_chunk(chunk, col, leaf, lz4=lz4)
    got = list(pq.split_lists(reps, defs, vals, 3))
    if len(got) != len(rows):
        raise SystemExit(f"selftest FAILED: {len(got)} rows decoded, {len(rows)} written")
    for (ri, kind, b), row in zip(got, rows):
        if row is None:
            ok = kind == "null" and b == b""
        elif not row:
            ok = kind == "empty" and b == b""
        else:
            ok = kind == "values" and b == struct.pack(f"<{len(row)}I", *row)
        if not ok:
            raise SystemExit(f"selftest FAILED: row {ri} mismatch ({kind})")


def main():
    rng = random.Random(20261223)
    lib = pq.liblz4()

    # LZ4 round trips
    samples = [
        b"",
        b"a",
        b"abcdefghijklm",
        bytes(range(256)) * 3,
        b"\x00" * 5000,
        b"ab" * 4000,
        bytes(rng.randrange(256) for _ in range(20000)),
        b"".join(struct.pack("<I", 39420 + 5 * (i // 3)) for i in range(5000)),
    ]
    for s in samples:
        enc = lz4_encode_py(s)
        if pq.lz4_block_decode(enc, len(s)) != s:
            raise SystemExit("selftest FAILED: py-encoder -> py-decoder LZ4 round trip")
        if lib is not None:
            if pq.lz4_block_decode_lib(enc, len(s)) != s:
                raise SystemExit("selftest FAILED: py-encoder -> liblz4 decode")
            if s:
                enc2 = pq.lz4_block_encode_lib(s)
                if pq.lz4_block_decode(enc2, len(s)) != s:
                    raise SystemExit("selftest FAILED: liblz4 encoder -> py-decoder")
    expect_error(lambda: pq.lz4_block_decode(b"\x1fa\x09\x00", 100), "LZ4 offset beyond output")
    expect_error(lambda: pq.lz4_block_decode(lz4_encode_py(b"x" * 100), 99), "LZ4 wrong expected size")

    # levels
    for bw, top in ((1, 1), (2, 3)):
        lv = [rng.randint(0, top) if rng.random() < 0.5 else top for _ in range(1001)]
        for mode in ("rle", "packed", "mixed"):
            enc = rle_encode(lv, bw, mode)
            got = pq.rle_hybrid_levels(enc, 0, len(enc), bw, len(lv))
            if list(got) != lv:
                raise SystemExit(f"selftest FAILED: levels bw={bw} mode={mode}")
            if pq.rle_hybrid_ints(enc, 0, len(enc), bw, len(lv)) != lv:
                raise SystemExit(f"selftest FAILED: rle ints bw={bw} mode={mode}")

    encoders = [("py", lz4_encode_py)]
    if lib is not None:
        encoders.append(("lib", pq.lz4_block_encode_lib))
    decoders = [pq.lz4_block_decode] + ([pq.lz4_block_decode_lib] if lib is not None else [])
    combos = 0
    for with_missing in (False, True):
        rows = make_rows(rng, 61, with_missing)
        for page_kind in ("v1", "v2", "v2u", "dict"):
            for codec in (0, 7):
                for ename, encoder in encoders:
                    for level_mode in ("rle", "packed", "mixed"):
                        chunk, col, leaf = build_chunk(rows, page_kind, codec, encoder, level_mode)
                        pq.walk_pages(chunk, col)
                        for dec in decoders:
                            check_rows(rows, chunk, col, leaf, dec)
                        combos += 1

    rows = make_rows(rng, 30, False)
    chunk, col, leaf = build_chunk(rows, "v1", 7, lz4_encode_py, "mixed")
    expect_error(lambda: pq.read_u32_list_chunk(chunk, dict(col, codec=1), leaf), "snappy codec")
    expect_error(lambda: pq.read_u32_list_chunk(chunk, dict(col, codec=6), leaf), "LZ4 (framed) codec")
    expect_error(lambda: pq.read_u32_list_chunk(chunk[:-3], dict(col, compressed=len(chunk) - 3), leaf), "truncated chunk")
    expect_error(lambda: pq.read_u32_list_chunk(chunk, dict(col, num_values=col["num_values"] + 1), leaf), "wrong count")
    expect_error(lambda: pq.walk_pages(chunk, dict(col, num_values=col["num_values"] - 1)), "walk wrong count")
    expect_error(lambda: pq.read_u32_list_chunk(chunk, dict(col, type=2), leaf), "INT64 column")

    # DELTA_BINARY_PACKED (5) value encoding must be refused
    reps, defs, vals = levels_of(rows[:5])
    rl, dl = rle_encode(reps, 1, "mixed"), rle_encode(defs, 2, "mixed")
    raw = struct.pack("<I", len(rl)) + rl + struct.pack("<I", len(dl)) + dl + b"\x00" * 16
    ph = t_struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(raw)),
                   (5, "struct", [(1, "i32", len(reps)), (2, "i32", 5), (3, "i32", 3), (4, "i32", 3)])])
    bad = ph + raw
    expect_error(lambda: pq.read_u32_list_chunk(bad, dict(col, codec=0, num_values=len(reps), compressed=len(bad)), leaf),
                 "DELTA_BINARY_PACKED encoding")

    # null element inside a list is fatal
    reps = bytearray([0, 1, 1, 0])
    defs = bytearray([3, 2, 3, 3])
    vals = struct.pack("<3I", 5, 10, 15)
    expect_error(lambda: list(pq.split_lists(reps, defs, vals, 3)), "null list element")

    print(f"selftest_yambdapq=ok lz4_samples={len(samples)} chunk_combos={combos} liblz4={'yes' if lib else 'no'}")


if __name__ == "__main__":
    main()
