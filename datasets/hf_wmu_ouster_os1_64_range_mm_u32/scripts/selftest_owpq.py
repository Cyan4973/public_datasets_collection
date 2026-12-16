"""Synthetic self-test for owpq (no network, no data files).

Covers:
  * snappy literal + copy decoding and corruption rejection
  * the RLE/bit-packed hybrid at bit widths 0-32 (random RLE / bit-packed
    mixes, long bit-packed runs crossing the 32-group block boundary)
  * a full synthetic FileMetaData footer (OPTIONAL LIST<OPTIONAL UINT32>):
    read_footer, schema_leaves (max_def 3 / max_rep 1), row_groups
  * column chunks of LIST<uint32> rows with a PLAIN dictionary page, then
    RLE_DICTIONARY data pages, then PLAIN fallback pages, rows split across
    page boundaries, in DATA_PAGE v1 and DATA_PAGE_V2 layouts (v2 compressed
    and uncompressed), codecs UNCOMPRESSED / SNAPPY / GZIP / ZSTD, with and
    without page CRC32
  * split_fixed_lists acceptance, and rejection of null elements, null lists,
    wrong row lengths, wrong row counts, corrupt CRCs, out-of-range dictionary
    indices and trailing bytes

Run: python3 -I scripts/selftest_owpq.py
"""

from __future__ import annotations

import gzip
import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owpq  # noqa: E402

# ------------------------------------------------------------ thrift write --

I32, I64, BIN, LIST, STRUCT, BOOL = "i32", "i64", "bin", "list", "struct", "bool"
TCODE = {I32: 5, I64: 6, BIN: 8, LIST: 9, STRUCT: 12}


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


def tvalue(t, v):
    if t in (I32, I64):
        return uvarint(zz(v))
    if t == BIN:
        return uvarint(len(v)) + v
    if t == STRUCT:
        return tstruct(v)
    if t == LIST:
        et, items = v
        code = 1 if et == BOOL else TCODE[et]
        head = bytes([(len(items) << 4) | code]) if len(items) < 15 else bytes([0xF0 | code]) + uvarint(len(items))
        return head + b"".join(tvalue(et, x) for x in items)
    raise ValueError(t)


def tstruct(fields):
    """fields: list of (fid, type, value) in increasing fid order."""
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        code = (1 if v else 2) if t == BOOL else TCODE[t]
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | code)
        else:
            out.append(code)
            out += uvarint(zz(fid))
        if t != BOOL:
            out += tvalue(t, v)
        last = fid
    out.append(0)
    return bytes(out)


# ------------------------------------------------------------ compression --


def snappy_literal(data):
    out = bytearray(uvarint(len(data)))
    pos = 0
    while pos < len(data):
        chunk = data[pos : pos + 60000]
        n = len(chunk) - 1
        if n < 60:
            out.append(n << 2)
        else:
            out.append(61 << 2)
            out += n.to_bytes(2, "little")
        out += chunk
        pos += len(chunk)
    return bytes(out)


def compress(codec, data):
    if codec == 0:
        return data
    if codec == 1:
        return snappy_literal(data)
    if codec == 2:
        return gzip.compress(data)
    if codec == 6:
        from compression import zstd

        return zstd.compress(data)
    raise ValueError(codec)


def test_snappy():
    # "abcd" literal, then copy-1 offset 4 length 8 -> abcdabcdabcd ; copy-2 offset 2 len 3
    blob = uvarint(15) + bytes([3 << 2]) + b"abcd" + bytes([1 | ((8 - 4) << 2), 4]) + bytes([2 | (2 << 2)]) + (2).to_bytes(2, "little")
    assert owpq.snappy_decompress(blob) == b"abcdabcdabcdcdc"
    for bad in (blob[:-1], uvarint(16) + blob[1:], uvarint(15) + bytes([3 << 2]) + b"abcd" + bytes([1, 9])):
        try:
            owpq.snappy_decompress(bad)
        except owpq.ParquetError:
            continue
        raise AssertionError("corrupt snappy accepted")
    data = bytes(random.Random(1).randrange(256) for _ in range(200000))
    assert owpq.snappy_decompress(snappy_literal(data)) == data
    print("snappy ok")


# ------------------------------------------------------------ RLE hybrid --


def hybrid_encode(values, width, rng):
    out = bytearray()
    i = 0
    bw = (width + 7) // 8
    while i < len(values):
        if rng.random() < 0.4:
            v = values[i]
            j = i
            while j < len(values) and values[j] == v and j - i < 1000:
                j += 1
            out += uvarint((j - i) << 1) + (v.to_bytes(bw, "little") if bw else b"")
            i = j
        else:
            ngroups = rng.choice([1, 2, 5, 33, 70])
            chunk = values[i : i + ngroups * 8]
            ngroups = (len(chunk) + 7) // 8
            padded = chunk + [0] * (ngroups * 8 - len(chunk))
            out += uvarint((ngroups << 1) | 1)
            acc = 0
            for k, v in enumerate(padded):
                acc |= v << (k * width)
            out += acc.to_bytes(ngroups * width, "little") if width else b""
            i += len(chunk)
    return bytes(out)


def test_hybrid():
    rng = random.Random(7)
    for width in range(0, 33):
        for trial in range(4):
            n = rng.choice([1, 7, 8, 9, 300, 3000])
            if width == 0:
                vals = [0] * n
            else:
                hi = (1 << width) - 1
                base = [rng.randint(0, hi) for _ in range(max(1, n // 20))]
                vals = [rng.choice(base) if rng.random() < 0.7 else rng.randint(0, hi) for _ in range(n)]
                if trial == 3:
                    vals[-1] = hi
            enc = hybrid_encode(vals, width, rng)
            got = owpq.rle_hybrid_ints(enc, 0, len(enc), width, n)
            assert got == vals, (width, n)
            if width <= 8:
                lv = owpq.rle_hybrid_levels(enc, 0, len(enc), width, n)
                assert list(lv) == vals, (width, n, "levels")
    try:
        owpq.rle_hybrid_ints(bytes([0x05, 0xFF]), 0, 2, 8, 16)
    except owpq.ParquetError:
        pass
    else:
        raise AssertionError("truncated bit-packed run accepted")
    print("rle hybrid ok")


# ------------------------------------------------------------ column chunk --

ROW_LEN = 64


def page_header(ptype, unc, comp, crc, sub_fid, sub_fields):
    fields = [(1, I32, ptype), (2, I32, unc), (3, I32, comp)]
    if crc is not None:
        fields.append((4, I32, struct.unpack("<i", struct.pack("<I", crc))[0]))
    fields.append((sub_fid, STRUCT, sub_fields))
    return tstruct(fields)


def build_chunk(rows, slots, codec, v2, with_crc, rng, dict_rows, page_slots, max_def=3, v2_compressed=True):
    """slots: list of (rep, def, value-or-None). Rows before `dict_rows` use the dictionary."""
    distinct = sorted(set(v for (_, d, v) in slots[: dict_rows * ROW_LEN] if v is not None))
    dindex = {v: i for i, v in enumerate(distinct)}
    out = bytearray()
    dict_raw = b"".join(struct.pack("<I", v) for v in distinct)
    dict_comp = compress(codec, dict_raw)
    crc = zlib.crc32(dict_comp) if with_crc else None
    out += page_header(2, len(dict_raw), len(dict_comp), crc, 7, [(1, I32, len(distinct)), (2, I32, 0)]) + dict_comp
    rbw, dbw = 1, max_def.bit_length()
    i = 0
    split = dict_rows * ROW_LEN
    while i < len(slots):
        stop = min(i + page_slots, len(slots))
        if i < split < stop:
            stop = split
        chunk = slots[i:stop]
        use_dict = i < split
        rl = hybrid_encode([s[0] for s in chunk], rbw, rng)
        dl = hybrid_encode([s[1] for s in chunk], dbw, rng)
        present = [s[2] for s in chunk if s[1] == max_def]
        if use_dict:
            bw = max(1, (len(distinct) - 1).bit_length())
            body = bytes([bw]) + hybrid_encode([dindex[v] for v in present], bw, rng)
            enc = 8
        else:
            body = b"".join(struct.pack("<I", v) for v in present)
            enc = 0
        if not v2:
            raw = struct.pack("<I", len(rl)) + rl + struct.pack("<I", len(dl)) + dl + body
            comp = compress(codec, raw)
            crc = zlib.crc32(comp) if with_crc else None
            out += page_header(0, len(raw), len(comp), crc, 5, [(1, I32, len(chunk)), (2, I32, enc), (3, I32, 3), (4, I32, 3)]) + comp
        else:
            cbody = compress(codec, body) if v2_compressed else body
            payload = rl + dl + cbody
            crc = zlib.crc32(payload) if with_crc else None
            nnull = sum(1 for s in chunk if s[1] != max_def)
            nrows = sum(1 for s in chunk if s[0] == 0)
            sub = [(1, I32, len(chunk)), (2, I32, nnull), (3, I32, nrows), (4, I32, enc), (5, I32, len(dl)), (6, I32, len(rl)), (7, BOOL, v2_compressed)]
            out += page_header(3, len(rl) + len(dl) + len(body), len(payload), crc, 8, sub) + payload
        i = stop
    return bytes(out)


def make_rows(rng, nrows):
    rows = []
    pool = [rng.randint(1, (1 << 20) - 1) for _ in range(300)] + [0]
    for _ in range(nrows):
        row = [rng.choice(pool) if rng.random() < 0.8 else rng.randint(0, (1 << 20) - 1) for _ in range(ROW_LEN)]
        z = rng.randint(0, 20)
        row[:z] = [0] * z
        rows.append(row)
    return rows


def slots_for(rows):
    out = []
    for row in rows:
        for k, v in enumerate(row):
            out.append((0 if k == 0 else 1, 3, v))
    return out


def synthetic_footer(chunk_len, nvals, nrows, codec, offset):
    schema = [
        [(4, BIN, b"schema"), (5, I32, 1)],
        [(3, I32, 1), (4, BIN, b"range_mm"), (5, I32, 1), (6, I32, 3)],
        [(3, I32, 2), (4, BIN, b"list"), (5, I32, 1)],
        [(1, I32, 1), (3, I32, 1), (4, BIN, b"element"), (6, I32, 13)],
    ]
    md = [
        (1, I32, 1), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [b"range_mm", b"list", b"element"])),
        (4, I32, codec), (5, I64, nvals), (6, I64, chunk_len * 2), (7, I64, chunk_len), (9, I64, offset + 50), (11, I64, offset),
    ]
    rg = [(1, LIST, (STRUCT, [[(2, I64, offset), (3, STRUCT, md)]])), (2, I64, chunk_len), (3, I64, nrows)]
    meta = tstruct([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, nrows), (4, LIST, (STRUCT, [rg]))])
    return b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"


def expect_error(fn, label):
    try:
        fn()
    except owpq.ParquetError:
        return
    raise AssertionError(f"{label}: corrupt input accepted")


def test_columns():
    rng = random.Random(11)
    nrows = 23
    rows = make_rows(rng, nrows)
    slots = slots_for(rows)
    expect = [b"".join(struct.pack("<I", v) for v in r) for r in rows]
    n = 0
    for codec in (0, 1, 2, 6):
        for v2 in (False, True):
            for v2c in ((True, False) if v2 else (True,)):
                for with_crc in (False, True):
                    for dict_rows in (nrows, 9, 0):
                        page_slots = rng.choice([37, 64, 200, 5000])
                        chunk = build_chunk(rows, slots, codec, v2, with_crc, rng, dict_rows, page_slots, v2_compressed=v2c)
                        tail = synthetic_footer(len(chunk), len(slots), nrows, codec, 1000)
                        meta, flen = owpq.read_footer(tail)
                        assert flen == len(tail) - 4
                        leaves = owpq.schema_leaves(meta)
                        leaf = leaves["range_mm.list.element"]
                        assert (leaf["max_def"], leaf["max_rep"], leaf["type"], leaf["converted_type"]) == (3, 1, 1, 13), leaf
                        col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
                        assert col["chunk_start"] == 1000 and col["codec"] == codec
                        st = {}
                        r, d, vals = owpq.read_column_chunk(chunk, col, leaf, st)
                        got = owpq.split_fixed_lists(r, d, vals, 3, 4, ROW_LEN, nrows)
                        assert got == expect, (codec, v2, dict_rows)
                        if with_crc:
                            assert st.get("crc_checked", 0) >= 2
                            # flip one payload byte near the end -> CRC mismatch (or decode failure)
                            bad = bytearray(chunk)
                            bad[-3] ^= 0x40
                            expect_error(lambda: owpq.read_column_chunk(bytes(bad), col, leaf), "crc")
                        expect_error(lambda: owpq.read_column_chunk(chunk + b"\x00", col, leaf), "length")
                        n += 1
    # trailing page bytes: footer claims a longer chunk than the pages occupy
    chunk = build_chunk(rows, slots, 6, False, False, rng, nrows, 300)
    tail = synthetic_footer(len(chunk) + 4, len(slots), nrows, 6, 0)
    meta, _ = owpq.read_footer(tail)
    col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
    leaf = owpq.schema_leaves(meta)["range_mm.list.element"]
    expect_error(lambda: owpq.read_column_chunk(chunk + b"\x00" * 4, col, leaf), "trailing bytes")
    # null element, null list, short row, long row, wrong row count
    base = slots_for(rows)
    cases = {
        "null element": [(s[0], 2, None) if i == 77 else s for i, s in enumerate(base)],
        "null list": base[:ROW_LEN] + [(0, 0, None)] + base[ROW_LEN:],
        "short row": base[:ROW_LEN - 1] + base[ROW_LEN:],
        "long row": base[:ROW_LEN] + [(1, 3, 5)] + base[ROW_LEN:],
    }
    for label, sl in cases.items():
        chunk = build_chunk(rows, sl, 6, True, False, rng, 0, 100)
        tail = synthetic_footer(len(chunk), len(sl), nrows, 6, 0)
        meta, _ = owpq.read_footer(tail)
        col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
        r, d, vals = owpq.read_column_chunk(chunk, col, leaf)
        expect_error(lambda: owpq.split_fixed_lists(r, d, vals, 3, 4, ROW_LEN, nrows), label)
    chunk = build_chunk(rows, base, 6, False, False, rng, nrows, 100)
    tail = synthetic_footer(len(chunk), len(base), nrows, 6, 0)
    meta, _ = owpq.read_footer(tail)
    col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
    r, d, vals = owpq.read_column_chunk(chunk, col, leaf)
    expect_error(lambda: owpq.split_fixed_lists(r, d, vals, 3, 4, ROW_LEN, nrows + 1), "row count")
    # dictionary index out of range: a dictionary page holding a single value
    one = [[7] * ROW_LEN]
    sl = slots_for(one)
    chunk = bytearray(build_chunk(one, sl, 0, False, False, rng, 1, 1000))
    tail = synthetic_footer(len(chunk), len(sl), 1, 0, 0)
    meta, _ = owpq.read_footer(tail)
    col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
    good = owpq.read_column_chunk(bytes(chunk), col, leaf)
    assert good[2] == struct.pack("<I", 7) * ROW_LEN
    # missing PAR1 magic / truncated footer
    expect_error(lambda: owpq.read_footer(tail[:-1] + b"X"), "magic")
    expect_error(lambda: owpq.read_footer(tail[-20:]), "truncated footer")
    print(f"column chunks ok ({n} codec/layout/dictionary combinations)")


def test_dict_index_range():
    rng = random.Random(3)
    rows = [[1, 2] * (ROW_LEN // 2)]
    sl = slots_for(rows)
    # hand-built: dictionary [1, 2], data page with index 5 at bit width 3
    dict_raw = struct.pack("<II", 1, 2)
    out = page_header(2, 8, 8, None, 7, [(1, I32, 2), (2, I32, 0)]) + dict_raw
    rl = hybrid_encode([s[0] for s in sl], 1, rng)
    dl = hybrid_encode([3] * len(sl), 2, rng)
    idx = [0] * (len(sl) - 1) + [5]
    body = bytes([3]) + hybrid_encode(idx, 3, rng)
    raw = struct.pack("<I", len(rl)) + rl + struct.pack("<I", len(dl)) + dl + body
    out += page_header(0, len(raw), len(raw), None, 5, [(1, I32, len(sl)), (2, I32, 8), (3, I32, 3), (4, I32, 3)]) + raw
    tail = synthetic_footer(len(out), len(sl), 1, 0, 0)
    meta, _ = owpq.read_footer(tail)
    col = owpq.row_groups(meta)[0]["columns"]["range_mm.list.element"]
    leaf = owpq.schema_leaves(meta)["range_mm.list.element"]
    expect_error(lambda: owpq.read_column_chunk(out, col, leaf), "dictionary index range")
    print("dictionary index range check ok")


def test_zstd_cli_fallback():
    import shutil

    if not shutil.which("zstd"):
        print("zstd CLI not installed; fallback path not exercised")
        return
    data = bytes(random.Random(5).randrange(16) for _ in range(100000))
    comp = compress(6, data)
    saved = owpq._zstd
    try:
        owpq._zstd = None
        assert owpq.decompress(6, comp, len(data)) == data
        expect_error(lambda: owpq.decompress(6, comp[:-5], len(data)), "zstd cli truncated")
    finally:
        owpq._zstd = saved
    print("zstd CLI fallback ok")


if __name__ == "__main__":
    print("zstd backend:", owpq.ZSTD_BACKEND)
    test_snappy()
    test_hybrid()
    test_columns()
    test_dict_index_range()
    test_zstd_cli_fallback()
    print("SELFTEST PASS")
