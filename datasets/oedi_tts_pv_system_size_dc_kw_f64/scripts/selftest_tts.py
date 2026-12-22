"""Synthetic self-test for ttspq + tts (no network, no data files).

Covers:
  * the raw snappy decompressor against a test-side snappy encoder that emits
    every element kind: short literals, literals with 1-3 extra length bytes
    (tags 60-62), copy-1 (len 4-11, offset < 2048), copy-2, copy-4, and
    overlapping copies (offset < length, RLE-like); plus rejection of a bad
    copy offset, a truncated literal and a wrong length header
  * the RLE/bit-packed hybrid at every bit width 0-32 (including widths that
    are not multiples of 8), mixed RLE / bit-packed runs, padded last groups
  * flat OPTIONAL DOUBLE column chunks (the pv_system_size_dc shape): PLAIN
    dictionary page, PLAIN_DICTIONARY and RLE_DICTIONARY data pages (index bit
    width in the first body byte), PLAIN fallback pages after a dictionary
    overflow, nulls via 1-bit definition levels, multi-page chunks with page
    boundaries at arbitrary rows, DATA_PAGE v1 and DATA_PAGE_V2 (levels
    outside the compressed block, compressed and uncompressed bodies), codecs
    UNCOMPRESSED / SNAPPY / GZIP, with and without page CRC32; output must be
    bit-exact (including -0.0, -1.0 and non-round doubles)
  * an end-to-end synthetic "state file" (footer + one or two row groups,
    Spark-like schema with string/int/double neighbours) driven through
    tts.py: pin -> chunk plan -> decode_state, with the > 0 filter and the
    -1 / other non-positive drop counts checked against an independent
    reference, plus rejection of a wrong footer null_count, a wrong footer
    min, a DOUBLE->INT64 schema change, a non-finite value, a truncated chunk
    and an out-of-range dictionary index

Run: python3 -I scripts/selftest_tts.py
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import os
import random
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tts  # noqa: E402
import ttspq  # noqa: E402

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


# ---------------------------------------------------------- snappy encode --


def snappy_literal(data):
    n = len(data) - 1
    if n < 60:
        return bytes([n << 2]) + data
    nb = (n.bit_length() + 7) // 8
    return bytes([(59 + nb) << 2]) + n.to_bytes(nb, "little") + data


def snappy_copy(offset, length, rng):
    """Emit one copy element, choosing among the kinds legal for (offset, length)."""
    kinds = []
    if 4 <= length <= 11 and offset < 2048:
        kinds.append(1)
    if 1 <= length <= 64 and offset < 65536:
        kinds.append(2)
    if 1 <= length <= 64:
        kinds.append(4)
    k = rng.choice(kinds)
    if k == 1:
        return bytes([1 | ((length - 4) << 2) | ((offset >> 8) << 5), offset & 0xFF])
    if k == 2:
        return bytes([2 | ((length - 1) << 2)]) + offset.to_bytes(2, "little")
    return bytes([3 | ((length - 1) << 2)]) + offset.to_bytes(4, "little")


def snappy_compress(data, rng=None):
    """Greedy test encoder (valid snappy, not optimal): hash-of-4 match finder."""
    rng = rng or random.Random(len(data))
    out = bytearray(uvarint(len(data)))
    table = {}
    i = 0
    lit_start = 0
    n = len(data)
    while i + 4 <= n:
        key = data[i:i + 4]
        cand = table.get(key)
        table[key] = i
        if cand is not None and i - cand < 70000:
            j = 4
            while i + j < n and data[cand + j] == data[i + j] and j < 300:
                j += 1
            if lit_start < i:
                # split long literals at random to exercise every length form
                p = lit_start
                while p < i:
                    step = min(i - p, rng.choice([1, 59, 60, 61, 255, 256, 300, 70000]))
                    out += snappy_literal(data[p:p + step])
                    p += step
            off = i - cand
            rem = j
            while rem > 0:
                ln = min(rem, rng.choice([1, 3, 4, 11, 12, 64]))
                out += snappy_copy(off, ln, rng)
                rem -= ln
            i += j
            lit_start = i
        else:
            i += 1
    if lit_start < n:
        out += snappy_literal(data[lit_start:])
    return bytes(out)


def compress(codec, data):
    if codec == 0:
        return data
    if codec == 1:
        return snappy_compress(data)
    if codec == 2:
        return gzip.compress(data)
    raise ValueError(codec)


def expect_error(fn, label, exc=ttspq.ParquetError):
    try:
        fn()
    except exc:
        return
    except SystemExit:
        if exc is SystemExit:
            return
        raise
    raise AssertionError(f"{label}: corrupt input accepted")


def test_snappy():
    rng = random.Random(3)
    cases = [b"", b"a", b"ab" * 3, bytes(1000), bytes(range(256)) * 300, os.urandom(5000),
             b"abcd" * 5000 + os.urandom(77) + b"abcd" * 9]
    for _ in range(40):
        n = rng.choice([5, 64, 100, 4096, 70000, 200000])
        alphabet = rng.choice([b"ab", b"abcdefgh", bytes(range(256))])
        cases.append(bytes(rng.choice(alphabet) for _ in range(n)))
    doubles = b"".join(struct.pack("<d", rng.choice([9.28116, 12.16782, -1.0, 6.4, 7.2, 8.98174734])) for _ in range(20000))
    cases.append(doubles)
    for data in cases:
        enc = snappy_compress(data, rng)
        assert ttspq.snappy_decompress(enc) == data, len(data)
    # hand-built overlapping copy: literal "ab" then copy-2 offset 2 length 10
    enc = uvarint(12) + bytes([1 << 2]) + b"ab" + bytes([2 | (9 << 2)]) + (2).to_bytes(2, "little")
    assert ttspq.snappy_decompress(enc) == b"ab" * 6
    # copy-1 offset 1 length 11 (RLE)
    enc = uvarint(12) + bytes([0]) + b"z" + bytes([1 | (7 << 2), 1])
    assert ttspq.snappy_decompress(enc) == b"z" * 12
    expect_error(lambda: ttspq.snappy_decompress(uvarint(5) + bytes([1 | (0 << 2), 9])), "bad offset")
    expect_error(lambda: ttspq.snappy_decompress(uvarint(5) + bytes([4 << 2]) + b"ab"), "truncated literal")
    expect_error(lambda: ttspq.snappy_decompress(uvarint(9) + bytes([1 << 2]) + b"ab"), "length header")
    print(f"snappy ok ({len(cases)} round trips)")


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
            chunk = values[i: i + ngroups * 8]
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
        for _trial in range(4):
            n = rng.choice([1, 7, 8, 9, 300, 3000])
            hi = (1 << width) - 1
            vals = [0] * n if width == 0 else [rng.randint(0, hi) if rng.random() < 0.3 else hi // 3 for _ in range(n)]
            enc = hybrid_encode(vals, width, rng)
            assert ttspq.rle_hybrid_ints(enc, 0, len(enc), width, n) == vals, (width, n)
            if width <= 8:
                assert list(ttspq.rle_hybrid_levels(enc, 0, len(enc), width, n)) == vals, (width, n)
    print("rle hybrid ok (bit widths 0-32)")


# ------------------------------------------------------------ column chunk --


def page_header(ptype, unc, comp, crc, sub_fid, sub_fields):
    fields = [(1, I32, ptype), (2, I32, unc), (3, I32, comp)]
    if crc is not None:
        fields.append((4, I32, struct.unpack("<i", struct.pack("<I", crc))[0]))
    fields.append((sub_fid, STRUCT, sub_fields))
    return tstruct(fields)


def build_chunk(values, codec, v2, with_crc, rng, dict_count, page_rows, v2_compressed=True, dict_enc=2, bad_index=False):
    """values: list of float-or-None (None = null). Rows before dict_count use the dictionary."""
    dict_part = [v for v in values[:dict_count] if v is not None]
    distinct = []
    seen = set()
    for v in dict_part:
        b = struct.pack("<d", v)
        if b not in seen:
            seen.add(b)
            distinct.append(b)
    dindex = {b: i for i, b in enumerate(distinct)}
    out = bytearray()
    if distinct:
        dict_raw = b"".join(distinct)
        dict_comp = compress(codec, dict_raw)
        crc = zlib.crc32(dict_comp) if with_crc else None
        out += page_header(2, len(dict_raw), len(dict_comp), crc, 7, [(1, I32, len(distinct)), (2, I32, 2)]) + dict_comp
    i = 0
    while i < len(values):
        stop = min(i + page_rows, len(values))
        if i < dict_count < stop:
            stop = dict_count
        chunk = values[i:stop]
        use_dict = i < dict_count and distinct
        dl = hybrid_encode([0 if v is None else 1 for v in chunk], 1, rng)
        present = [struct.pack("<d", v) for v in chunk if v is not None]
        if use_dict:
            bw = max(1, (len(distinct) - 1).bit_length())
            idx = [dindex[b] for b in present]
            if bad_index and idx:
                bw += 1
                idx[-1] = len(distinct)
            body = bytes([bw]) + hybrid_encode(idx, bw, rng)
            enc = dict_enc
        else:
            body = b"".join(present)
            enc = 0
        if not v2:
            raw = struct.pack("<I", len(dl)) + dl + body
            comp = compress(codec, raw)
            crc = zlib.crc32(comp) if with_crc else None
            out += page_header(0, len(raw), len(comp), crc, 5, [(1, I32, len(chunk)), (2, I32, enc), (3, I32, 3), (4, I32, 4)]) + comp
        else:
            cbody = compress(codec, body) if v2_compressed else body
            payload = dl + cbody
            crc = zlib.crc32(payload) if with_crc else None
            nnull = sum(1 for v in chunk if v is None)
            sub = [(1, I32, len(chunk)), (2, I32, nnull), (3, I32, len(chunk)), (4, I32, enc), (5, I32, len(dl)), (6, I32, 0), (7, BOOL, v2_compressed)]
            out += page_header(3, len(dl) + len(body), len(payload), crc, 8, sub) + payload
        i = stop
    return bytes(out)


def capacity_like(rng, n, null_rate=0.0):
    """Tracking-the-Sun-like kW values: module-count x STC rating, round sizes, -1 sentinel, rare outliers."""
    ratings = [0.24, 0.25, 0.26, 0.285, 0.31, 0.325, 0.33, 0.36, 0.40, 0.2898, 0.31233]
    out = []
    for _ in range(n):
        r = rng.random()
        if rng.random() < null_rate:
            out.append(None)
        elif r < 0.05:
            out.append(-1.0)
        elif r < 0.06:
            out.append(rng.choice([0.0, -0.0, -2.5]))
        elif r < 0.70:
            out.append(rng.randint(8, 60) * rng.choice(ratings))
        elif r < 0.95:
            out.append(rng.choice([4.0, 5.0, 6.4, 7.2, 9.28116, 12.16782, 8.98174734]))
        else:
            out.append(rng.uniform(0.001, 1_100_000.0))
    return out


def plain_bytes(values):
    return b"".join(struct.pack("<d", v) for v in values if v is not None)


def leaf_for(max_def=1, ptype=5):
    return {"path": tts.COLUMN, "type": ptype, "converted_type": None, "logical_type": None, "max_def": max_def, "max_rep": 0}


def col_for(chunk, nvals, codec, start=4):
    return {"path": tts.COLUMN, "type": 5, "encodings": [4, 2, 3], "codec": codec, "num_values": nvals,
            "uncompressed": len(chunk) * 2, "compressed": len(chunk), "data_page_offset": start,
            "dictionary_page_offset": start, "chunk_start": start, "statistics": None}


def test_columns():
    rng = random.Random(11)
    n = 0
    for codec in (0, 1, 2):
        for v2 in (False, True):
            for v2c in ((True, False) if v2 else (True,)):
                for with_crc in (False, True):
                    for null_rate in (0.0, 0.05):
                        for dict_frac in (1.0, 0.6, 0.0):
                            for dict_enc in ((2, 8) if dict_frac else (2,)):
                                vals = capacity_like(rng, rng.choice([1, 9, 700, 3001]), null_rate)
                                dc = int(len(vals) * dict_frac)
                                chunk = build_chunk(vals, codec, v2, with_crc, rng, dc, rng.choice([8, 100, 1000, 5000]), v2c, dict_enc)
                                st = {}
                                _r, d, got = ttspq.read_column_chunk(chunk, col_for(chunk, len(vals), codec), leaf_for(), st)
                                assert got == plain_bytes(vals), (codec, v2, dc)
                                assert list(d) == [0 if v is None else 1 for v in vals]
                                if with_crc:
                                    bad = bytearray(chunk)
                                    bad[-3] ^= 0x40
                                    expect_error(lambda: ttspq.read_column_chunk(bytes(bad), col_for(chunk, len(vals), codec), leaf_for()), "crc")
                                expect_error(lambda: ttspq.read_column_chunk(chunk + b"\0", col_for(chunk, len(vals), codec), leaf_for()), "length")
                                n += 1
    vals = [-0.0, 0.0, -1.0, 5.5] * 50
    chunk = build_chunk(vals, 1, False, False, rng, len(vals), 64)
    _r, _d, got = ttspq.read_column_chunk(chunk, col_for(chunk, len(vals), 1), leaf_for())
    assert got == plain_bytes(vals) and got[:8] == b"\0" * 7 + b"\x80"
    vals = capacity_like(rng, 300)
    chunk = build_chunk(vals, 1, False, False, rng, 300, 300, bad_index=True)
    expect_error(lambda: ttspq.read_column_chunk(chunk, col_for(chunk, 300, 1), leaf_for()), "dictionary index")
    print(f"column chunks ok ({n} codec/layout/dictionary/null combinations)")


# ------------------------------------------------------- end-to-end file --


def stats_struct(vals):
    present = [v for v in vals if v is not None]
    nnull = len(vals) - len(present)
    return [(3, I64, nnull), (5, BIN, struct.pack("<d", max(present))), (6, BIN, struct.pack("<d", min(present)))]


def synthetic_file(rng, row_groups, size_type=5, override_stats=None, inject=None, null_rate=0.0):
    """Return (file_bytes, expected_present_values list). Columns: zip_code (BYTE_ARRAY, unused),
    module_quantity_1 (INT32, unused), pv_system_size_dc (DOUBLE)."""
    body = bytearray(b"PAR1")
    rg_structs = []
    expected = []
    for gi, nrows in enumerate(row_groups):
        cols = []
        for name in ("zip_code", "module_quantity_1", tts.COLUMN):
            if name == "zip_code":
                raw = b"".join(struct.pack("<I", 5) + b"%05d" % rng.randint(0, 99999) for _ in range(nrows))
                ptype, codec_c, enc, st = 6, 0, [0], None
                chunk = page_header(0, len(raw), len(raw), None, 5, [(1, I32, nrows), (2, I32, 0), (3, I32, 3), (4, I32, 4)]) + raw
            elif name == "module_quantity_1":
                raw = struct.pack(f"<{nrows}i", *[rng.randint(1, 60) for _ in range(nrows)])
                ptype, codec_c, enc, st = 1, 0, [0], None
                chunk = page_header(0, len(raw), len(raw), None, 5, [(1, I32, nrows), (2, I32, 0), (3, I32, 3), (4, I32, 4)]) + raw
            else:
                vals = capacity_like(rng, nrows, null_rate)
                if inject is not None and gi == 0:
                    vals[5] = inject
                chunk = build_chunk(vals, 1, gi % 2 == 1, gi == 0, rng, int(nrows * 0.8), 400)
                ptype, codec_c, enc = size_type, 1, [4, 2, 3]
                st = stats_struct(vals)
                if override_stats and gi == 0:
                    st = override_stats
                expected += [v for v in vals if v is not None]
            start = len(body)
            body += chunk
            md = [(1, I32, ptype), (2, LIST, (I32, enc)), (3, LIST, (BIN, [name.encode()])), (4, I32, codec_c),
                  (5, I64, nrows), (6, I64, len(chunk) * 2), (7, I64, len(chunk)), (9, I64, start)]
            if name == tts.COLUMN:
                md.append((11, I64, start))
            if st is not None:
                md.append((12, STRUCT, st))
            cols.append([(2, I64, start), (3, STRUCT, md)])
        rg_structs.append([(1, LIST, (STRUCT, cols)), (2, I64, 1), (3, I64, nrows)])
    schema = [
        [(4, BIN, b"spark_schema"), (5, I32, 3)],
        [(1, I32, 6), (3, I32, 1), (4, BIN, b"zip_code"), (6, I32, 0)],
        [(1, I32, 1), (3, I32, 1), (4, BIN, b"module_quantity_1")],
        [(1, I32, size_type), (3, I32, 1), (4, BIN, tts.COLUMN.encode())],
    ]
    meta = tstruct([(1, I32, 1), (2, LIST, (STRUCT, schema)), (3, I64, sum(row_groups)), (4, LIST, (STRUCT, rg_structs)),
                    (6, BIN, b"parquet-mr version 1.13.1 (build db4183109d5b734ec5930d870cdae161e408ddba)")])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body), expected


def stage_state(tmp, state, data, etag="abc123"):
    """Mimic discover.sh + download.sh: pin, write footer.bin + chunk files, return (res, download_dir)."""
    _meta, flen = ttspq.read_footer(data)
    footer = data[-flen:]
    tail_path = os.path.join(tmp, "tail.bin")
    with open(tail_path, "wb") as fh:
        fh.write(data[-min(len(data), 131072):])
    key = f"tracking-the-sun/2024/state={state}/part-00000-test.c000.snappy.parquet"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tts.cmd_pin(tail_path, state, key, str(len(data)), etag)
    res_path = os.path.join(tmp, "resources.tsv")
    with open(res_path, "w") as fh:
        fh.write("# header\n" + buf.getvalue().strip() + "\n")
    ddir = os.path.join(tmp, "dl", state)
    os.makedirs(ddir, exist_ok=True)
    with open(os.path.join(ddir, "footer.bin"), "wb") as fh:
        fh.write(footer)
    res = tts.load_resources(res_path, expected=None)
    r = res[state]
    assert r["footer_sha256"] == hashlib.sha256(footer).hexdigest() and r["size"] == len(data)
    _m, _l, rgs = tts.load_state_footer(res, os.path.join(tmp, "dl"), state)
    for name, s, e, ln, _i in tts.chunk_plan(rgs, r["size"], r["footer_len"]):
        assert e - s + 1 == ln
        with open(os.path.join(ddir, name), "wb") as fh:
            fh.write(data[s: e + 1])
    return res, os.path.join(tmp, "dl")


def test_end_to_end():
    rng = random.Random(5)
    for groups, null_rate in (([2500], 0.0), ([1500, 777], 0.02)):
        data, present = synthetic_file(rng, groups, null_rate=null_rate)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            res, dl = stage_state(tmp, "XX", data)
            out = tts.decode_state(res, dl, "XX")
            want = b"".join(struct.pack("<d", v) for v in present if v > 0)
            assert out["values"] == want
            assert out["sentinel_minus1_count"] == sum(1 for v in present if v == -1.0)
            assert out["other_nonpositive_count"] == sum(1 for v in present if v <= 0 and v != -1.0)
            assert out["other_nonpositive_count"] > 0 and out["sentinel_minus1_count"] > 0
            assert out["null_count"] == sum(groups) - len(present)
            assert out["stat_checks"] == 2 * len(groups)
            raw, _n, _s = tts.decode_state_raw(res, dl, "XX")
            assert tts.verify_filter(raw) == (want, out["sentinel_minus1_count"], out["other_nonpositive_count"])
            st = tts.sample_stats(want)
            assert st["min"] > 0 and st["distinct_values"] > 50
            p = os.path.join(dl, "XX", f"{tts.COLUMN}.rg0.bin")
            blob = open(p, "rb").read()
            open(p, "wb").write(blob[:-1])
            expect_error(lambda: tts.decode_state(res, dl, "XX"), "truncated chunk", SystemExit)
    for label, override in (
        ("null_count", [(3, I64, 7)]),
        ("min", [(3, I64, 0), (6, BIN, struct.pack("<d", -12345.0))]),
    ):
        data, _ = synthetic_file(rng, [900], override_stats=override)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            res, dl = stage_state(tmp, "YY", data)
            expect_error(lambda: tts.decode_state(res, dl, "YY"), label, SystemExit)
    data, _ = synthetic_file(rng, [300], size_type=2)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        expect_error(lambda: stage_state(tmp, "ZZ", data), "schema type")
    data, _ = synthetic_file(rng, [300], inject=float("inf"))
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        res, dl = stage_state(tmp, "WW", data)
        expect_error(lambda: tts.decode_state(res, dl, "WW"), "non-finite", SystemExit)
    print("end-to-end state decode ok")


if __name__ == "__main__":
    test_snappy()
    test_hybrid()
    test_columns()
    test_end_to_end()
    print("SELFTEST PASS")
