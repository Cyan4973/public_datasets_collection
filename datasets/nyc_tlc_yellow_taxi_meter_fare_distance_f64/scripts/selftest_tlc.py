"""Synthetic self-test for tlcpq + tlc (no network, no data files).

Covers:
  * the RLE/bit-packed hybrid at bit widths 0-32
  * flat OPTIONAL DOUBLE column chunks (the TLC fare_amount / trip_distance
    shape): PLAIN dictionary page, RLE_DICTIONARY and PLAIN_DICTIONARY data
    pages (index bit width in the first body byte), PLAIN fallback pages after
    a dictionary overflow, nulls via 1-bit definition levels, DATA_PAGE v1 and
    DATA_PAGE_V2 (levels outside the compressed block, compressed and
    uncompressed bodies), codecs UNCOMPRESSED / GZIP / ZSTD, with and without
    page CRC32; output must be bit-exact (including -0.0 and negative values)
  * an end-to-end synthetic "monthly file" (footer + two row groups x two
    columns, with and without footer statistics) driven through tlc.py:
    pin -> chunk plan -> decode_month, plus rejection of a wrong footer
    null_count, a wrong footer min, a REQUIRED->INT64 schema change, a
    non-finite value, a truncated chunk and an out-of-range dictionary index

Run: python3 -I scripts/selftest_tlc.py
"""

from __future__ import annotations

import gzip
import hashlib
import os
import random
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlc  # noqa: E402
import tlcpq  # noqa: E402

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


def compress(codec, data):
    if codec == 0:
        return data
    if codec == 2:
        return gzip.compress(data)
    if codec == 6:
        from compression import zstd

        return zstd.compress(data)
    raise ValueError(codec)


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
            hi = (1 << width) - 1
            vals = [0] * n if width == 0 else [rng.randint(0, hi) if rng.random() < 0.3 else hi // 3 for _ in range(n)]
            enc = hybrid_encode(vals, width, rng)
            assert tlcpq.rle_hybrid_ints(enc, 0, len(enc), width, n) == vals, (width, n)
            if width <= 8:
                assert list(tlcpq.rle_hybrid_levels(enc, 0, len(enc), width, n)) == vals, (width, n)
    print("rle hybrid ok")


# ------------------------------------------------------------ column chunk --


def page_header(ptype, unc, comp, crc, sub_fid, sub_fields):
    fields = [(1, I32, ptype), (2, I32, unc), (3, I32, comp)]
    if crc is not None:
        fields.append((4, I32, struct.unpack("<i", struct.pack("<I", crc))[0]))
    fields.append((sub_fid, STRUCT, sub_fields))
    return tstruct(fields)


def build_chunk(values, codec, v2, with_crc, rng, dict_count, page_rows, v2_compressed=True, dict_enc=8, bad_index=False):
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
        out += page_header(2, len(dict_raw), len(dict_comp), crc, 7, [(1, I32, len(distinct)), (2, I32, 0)]) + dict_comp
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
            out += page_header(0, len(raw), len(comp), crc, 5, [(1, I32, len(chunk)), (2, I32, enc), (3, I32, 3), (4, I32, 3)]) + comp
        else:
            cbody = compress(codec, body) if v2_compressed else body
            payload = dl + cbody
            crc = zlib.crc32(payload) if with_crc else None
            nnull = sum(1 for v in chunk if v is None)
            sub = [(1, I32, len(chunk)), (2, I32, nnull), (3, I32, len(chunk)), (4, I32, enc), (5, I32, len(dl)), (6, I32, 0), (7, BOOL, v2_compressed)]
            out += page_header(3, len(dl) + len(body), len(payload), crc, 8, sub) + payload
        i = stop
    return bytes(out)


def fare_like(rng, n, null_rate=0.0):
    lattice = [round(3.0 + 0.7 * k, 2) for k in range(120)] + [70.0, 0.0, -0.0, -3.7, -70.0, 1616.5, 0.01]
    out = []
    for _ in range(n):
        if rng.random() < null_rate:
            out.append(None)
        elif rng.random() < 0.9:
            out.append(rng.choice(lattice))
        else:
            out.append(rng.randint(-50000, 400000) / 100.0)
    return out


def plain_bytes(values):
    return b"".join(struct.pack("<d", v) for v in values if v is not None)


def leaf_for(max_def=1, ptype=5):
    return {"path": "fare_amount", "type": ptype, "converted_type": None, "logical_type": None, "max_def": max_def, "max_rep": 0}


def col_for(chunk, nvals, codec, start=4):
    return {"path": "fare_amount", "type": 5, "encodings": [0, 3, 8], "codec": codec, "num_values": nvals,
            "uncompressed": len(chunk) * 2, "compressed": len(chunk), "data_page_offset": start,
            "dictionary_page_offset": start, "chunk_start": start, "statistics": None}


def expect_error(fn, label, exc=tlcpq.ParquetError):
    try:
        fn()
    except exc:
        return
    except SystemExit:
        if exc is SystemExit:
            return
        raise
    raise AssertionError(f"{label}: corrupt input accepted")


def test_columns():
    rng = random.Random(11)
    n = 0
    for codec in (0, 2, 6):
        for v2 in (False, True):
            for v2c in ((True, False) if v2 else (True,)):
                for with_crc in (False, True):
                    for null_rate in (0.0, 0.05):
                        for dict_frac in (1.0, 0.6, 0.0):
                            for dict_enc in ((8, 2) if dict_frac else (8,)):
                                vals = fare_like(rng, rng.choice([1, 9, 700, 3001]), null_rate)
                                dc = int(len(vals) * dict_frac)
                                chunk = build_chunk(vals, codec, v2, with_crc, rng, dc, rng.choice([8, 100, 1000, 5000]), v2c, dict_enc)
                                st = {}
                                r, d, got = tlcpq.read_column_chunk(chunk, col_for(chunk, len(vals), codec), leaf_for(), st)
                                assert got == plain_bytes(vals), (codec, v2, dc)
                                assert list(d) == [0 if v is None else 1 for v in vals]
                                if with_crc:
                                    bad = bytearray(chunk)
                                    bad[-3] ^= 0x40
                                    expect_error(lambda: tlcpq.read_column_chunk(bytes(bad), col_for(chunk, len(vals), codec), leaf_for()), "crc")
                                expect_error(lambda: tlcpq.read_column_chunk(chunk + b"\0", col_for(chunk, len(vals), codec), leaf_for()), "length")
                                n += 1
    # -0.0 must survive bit-exactly
    vals = [-0.0, 0.0, -0.0, 5.5] * 50
    chunk = build_chunk(vals, 6, False, False, rng, len(vals), 64)
    _r, _d, got = tlcpq.read_column_chunk(chunk, col_for(chunk, len(vals), 6), leaf_for())
    assert got == plain_bytes(vals) and got[:8] == b"\0" * 7 + b"\x80"
    # out-of-range dictionary index
    vals = fare_like(rng, 300)
    chunk = build_chunk(vals, 6, False, False, rng, 300, 300, bad_index=True)
    expect_error(lambda: tlcpq.read_column_chunk(chunk, col_for(chunk, 300, 6), leaf_for()), "dictionary index")
    print(f"column chunks ok ({n} codec/layout/dictionary/null combinations)")


# ------------------------------------------------------- end-to-end file --


def stats_struct(vals, with_stats):
    if not with_stats:
        return None
    present = [v for v in vals if v is not None]
    nnull = len(vals) - len(present)
    return [(3, I64, nnull), (5, BIN, struct.pack("<d", max(present))), (6, BIN, struct.pack("<d", min(present)))]


def synthetic_file(rng, row_groups, with_stats, codec=6, fare_type=5, override_stats=None, inject=None):
    """Return (file_bytes, expected {col: (plain_bytes, nulls)}).

    row_groups: list of row counts. Columns: VendorID (INT32, unused), fare_amount, trip_distance.
    """
    body = bytearray(b"PAR1")
    rg_structs = []
    expected = {c: [b"", 0] for c in tlc.COLUMNS}
    for gi, nrows in enumerate(row_groups):
        cols = []
        for name in ("VendorID", "fare_amount", "trip_distance"):
            if name == "VendorID":
                raw = struct.pack(f"<{nrows}i", *[rng.randint(1, 2) for _ in range(nrows)])
                hdr = page_header(0, len(raw), len(raw), None, 5, [(1, I32, nrows), (2, I32, 0), (3, I32, 3), (4, I32, 3)])
                chunk = hdr + raw
                ptype, codec_c, enc = 1, 0, [0]
                st = None
            else:
                vals = fare_like(rng, nrows, 0.01 if name == "trip_distance" else 0.0)
                if name == "trip_distance":
                    vals = [None if v is None else abs(v) / 3 // 0.01 * 0.01 for v in vals]
                if inject is not None and name == "fare_amount" and gi == 0:
                    vals[5] = inject
                chunk = build_chunk(vals, codec, gi % 2 == 1, False, rng, int(nrows * 0.7), 400)
                ptype, codec_c, enc = (fare_type if name == "fare_amount" else 5), codec, [0, 3, 8]
                st = stats_struct(vals, with_stats)
                if override_stats and name in override_stats and gi == 0:
                    st = override_stats[name]
                e = expected[name]
                e[0] += plain_bytes(vals)
                e[1] += sum(1 for v in vals if v is None)
            start = len(body)
            body += chunk
            md = [(1, I32, ptype), (2, LIST, (I32, enc)), (3, LIST, (BIN, [name.encode()])), (4, I32, codec_c),
                  (5, I64, nrows), (6, I64, len(chunk) * 2), (7, I64, len(chunk)), (9, I64, start)]
            if name != "VendorID":
                md.append((11, I64, start))
            if st is not None:
                md.append((12, STRUCT, st))
            cols.append([(2, I64, start), (3, STRUCT, md)])
        rg_structs.append([(1, LIST, (STRUCT, cols)), (2, I64, 1), (3, I64, nrows)])
    schema = [
        [(4, BIN, b"schema"), (5, I32, 3)],
        [(1, I32, 1), (3, I32, 1), (4, BIN, b"VendorID")],
        [(1, I32, fare_type), (3, I32, 1), (4, BIN, b"fare_amount")],
        [(1, I32, 5), (3, I32, 1), (4, BIN, b"trip_distance")],
    ]
    meta = tstruct([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, sum(row_groups)), (4, LIST, (STRUCT, rg_structs)),
                    (6, BIN, b"parquet-cpp-arrow version 14.0.2")])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body), {c: (bytes(v[0]), v[1]) for c, v in expected.items()}


def stage_month(tmp, month, data, etag="abc-3"):
    """Mimic download.sh: write footer.bin + chunk files, return resources.tsv path."""
    meta, flen = tlcpq.read_footer(data)
    footer = data[-flen:]
    hdr_path = os.path.join(tmp, "hdr.txt")
    tail_path = os.path.join(tmp, "tail.bin")
    with open(tail_path, "wb") as fh:
        fh.write(data[-min(len(data), 4096):])
    with open(hdr_path, "w") as fh:
        fh.write(f"HTTP/2 206\r\ncontent-range: bytes 0-1/{len(data)}\r\netag: \"{etag}\"\r\n")
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tlc.cmd_pin(tail_path, hdr_path, month)
    row = buf.getvalue().strip()
    res_path = os.path.join(tmp, "resources.tsv")
    with open(res_path, "w") as fh:
        fh.write("# header\n" + row + "\n")
    ddir = os.path.join(tmp, "dl", month)
    os.makedirs(ddir, exist_ok=True)
    with open(os.path.join(ddir, "footer.bin"), "wb") as fh:
        fh.write(footer)
    res = tlc.load_resources(res_path)
    r = res[month]
    assert r["footer_sha256"] == hashlib.sha256(footer).hexdigest() and r["size"] == len(data)
    _m, _l, rgs = tlc.load_month_footer(res, os.path.join(tmp, "dl"), month)
    for name, s, e, ln, _i, _c in tlc.chunk_plan(rgs, r["size"], r["footer_len"]):
        assert e - s + 1 == ln
        with open(os.path.join(ddir, name), "wb") as fh:
            fh.write(data[s : e + 1])
    return res, os.path.join(tmp, "dl")


def test_end_to_end():
    rng = random.Random(5)
    for with_stats in (False, True):
        for codec in (2, 6):
            data, expected = synthetic_file(rng, [1500, 1500, 777], with_stats, codec)
            with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                res, dl = stage_month(tmp, "2024-01", data)
                out = tlc.decode_month(res, dl, "2024-01")
                for c in tlc.COLUMNS:
                    assert out[c][0] == expected[c][0], c
                    assert out[c][1] == expected[c][1], c
                    if with_stats:
                        assert out[c][2] == 6, out[c][2]  # 3 row groups x (null_count + min/max)
                st = tlc.sample_stats(out["fare_amount"][0])
                assert st["cent_lattice_share"] > 0.99 and st["distinct_values"] > 100
                # truncated chunk file -> fatal
                p = os.path.join(dl, "2024-01", "trip_distance.rg1.bin")
                blob = open(p, "rb").read()
                open(p, "wb").write(blob[:-1])
                expect_error(lambda: tlc.decode_month(res, dl, "2024-01"), "truncated chunk", SystemExit)
    # wrong footer null_count / min -> fatal
    for label, override in (
        ("null_count", {"fare_amount": [(3, I64, 7)]}),
        ("min", {"fare_amount": [(3, I64, 0), (6, BIN, struct.pack("<d", -12345.0))]}),
    ):
        data, _ = synthetic_file(rng, [900, 400], True, 6, override_stats=override)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            res, dl = stage_month(tmp, "2024-02", data)
            expect_error(lambda: tlc.decode_month(res, dl, "2024-02"), label, SystemExit)
    # schema change: fare_amount becomes INT64
    data, _ = synthetic_file(rng, [300], False, 6, fare_type=2)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        expect_error(lambda: stage_month(tmp, "2024-03", data), "schema type")
    # non-finite value -> fatal
    data, _ = synthetic_file(rng, [300], False, 6, inject=float("inf"))
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        res, dl = stage_month(tmp, "2024-04", data)
        expect_error(lambda: tlc.decode_month(res, dl, "2024-04"), "non-finite", SystemExit)
    print("end-to-end month decode ok")


if __name__ == "__main__":
    print("zstd backend:", tlcpq.ZSTD_BACKEND)
    test_hybrid()
    test_columns()
    test_end_to_end()
    print("SELFTEST PASS")
