"""Self-test of qlkpq.py / qlk.py on synthetic ZSTD Parquet column chunks.

Builds, with an independent Thrift-compact writer and RLE/bit-packed encoder,
column chunks shaped like the QuaLiKiz file (OPTIONAL leaves, ZSTD, one PLAIN
DICTIONARY_PAGE, RLE_DICTIONARY data pages v1 mixing RLE and bit-packed index
runs, then PLAIN fallback data pages) and checks that the reader returns the
exact values (bit patterns, including -0.0), that the evaluation-alignment
check accepts and rejects what it should, and that malformed chunks fail.
"""

import os
import random
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qlk  # noqa: E402
import qlkpq as pq  # noqa: E402
from compression import zstd  # noqa: E402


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


def tstruct(fields):
    """fields: list of (fid, kind, value); kind 'i32' or 'struct'."""
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        t = {"i32": 5, "struct": 12}[kind]
        out.append(((fid - last) << 4) | t)
        last = fid
        out += zz(val) if kind == "i32" else tstruct(val)
    out.append(0)
    return bytes(out)


def rle_run(value, count, bw):
    return uvarint(count << 1) + value.to_bytes((bw + 7) // 8, "little")


def bitpack(values, bw):
    assert len(values) % 8 == 0
    out = bytearray(uvarint(((len(values) // 8) << 1) | 1))
    for g in range(0, len(values), 8):
        acc = 0
        for k, v in enumerate(values[g:g + 8]):
            acc |= v << (k * bw)
        out += acc.to_bytes(bw, "little")
    return bytes(out)


def def_levels_all_present(n):
    body = rle_run(1, n, 1)
    return struct.pack("<I", len(body)) + body


def page(ptype, raw, extra):
    comp = zstd.compress(raw)
    fields = [(1, "i32", ptype), (2, "i32", len(raw)), (3, "i32", len(comp))] + extra
    hdr = tstruct(fields)
    return hdr + comp, len(hdr) + len(raw)


def build_chunk(dictionary, pages, typecode):
    """pages: list of ('dict', indices) or ('plain', values)."""
    buf = bytearray()
    unc = 0
    dict_raw = array(typecode, dictionary).tobytes()
    b, u = page(2, dict_raw, [(7, "struct", [(1, "i32", len(dictionary)), (2, "i32", 0)])])
    buf += b
    unc += u
    expected = []
    for kind, payload in pages:
        n = len(payload)
        if kind == "dict":
            bw = max(1, (len(dictionary) - 1).bit_length())
            enc = bytearray([bw])
            i = 0
            # alternate RLE runs and bit-packed groups, as Arrow does
            while i < n:
                j = i
                while j < n and payload[j] == payload[i]:
                    j += 1
                if j - i >= 8:
                    enc += rle_run(payload[i], j - i, bw)
                    i = j
                else:
                    grp = list(payload[i:i + 8])
                    real = len(grp)
                    grp += [0] * (8 - real)
                    if real < 8:
                        assert i + real == n
                    enc += bitpack(grp, bw)
                    i += real
            raw = def_levels_all_present(n) + bytes(enc)
            encoding = 8
            expected.extend(dictionary[k] for k in payload)
        else:
            raw = def_levels_all_present(n) + array(typecode, payload).tobytes()
            encoding = 0
            expected.extend(payload)
        b, u = page(0, raw, [(5, "struct", [(1, "i32", n), (2, "i32", encoding), (3, "i32", 3), (4, "i32", 3)])])
        buf += b
        unc += u
    return bytes(buf), unc, expected


def check(cond, msg):
    if not cond:
        raise SystemExit(f"SELFTEST FAILED: {msg}")


def main():
    rng = random.Random(17)
    # DOUBLE chunk: zeros (+0.0 and -0.0), repeated motifs, full-mantissa values
    dictionary = [0.0, -0.0, 0.0448123456789, 111.80000000000001, 3.0e-4, -182.31390289219874, 1e-300]
    idx1 = [0] * 40 + [rng.randrange(len(dictionary)) for _ in range(203)] + [1] * 9
    idx2 = [rng.randrange(len(dictionary)) for _ in range(77)]
    plain1 = [rng.uniform(-200, 200) for _ in range(100)] + [0.0, -0.0, 5e-324]
    plain2 = [rng.random() for _ in range(18)]
    buf, unc, expected = build_chunk(dictionary, [("dict", idx1), ("dict", idx2), ("plain", plain1), ("plain", plain2)], "d")
    n = len(expected)
    info = {"type": pq.DOUBLE, "codec": 6, "num_values": n, "uncompressed": unc, "start": 0, "length": len(buf)}
    stats = {}
    defs, vals = pq.decode_chunk(buf, info, 1, stats)
    check(len(defs) == n and defs.count(1) == n, "definition levels")
    check(array("d", vals).tobytes() == array("d", expected).tobytes(), "DOUBLE values differ bitwise")
    check(stats == {"page_type_2": 1, "page_type_0": 4, "encoding_8": 2, "encoding_0": 2}, f"page stats {stats}")
    st = qlk.double_stats(vals)
    check(st["negative_zero_count"] == sum(1 for x in expected if x == 0 and str(x) == "-0.0"), "negative zero count")

    # malformed variants must fail
    for bad, why in ((buf[:-1], "truncated"), (buf + b"\x00", "trailing")):
        info_b = dict(info, length=len(bad))
        try:
            pq.decode_chunk(bad, info_b, 1)
        except pq.ParquetError:
            pass
        else:
            raise SystemExit(f"SELFTEST FAILED: {why} chunk accepted")
    try:
        pq.decode_chunk(buf, dict(info, uncompressed=unc + 1), 1)
    except pq.ParquetError:
        pass
    else:
        raise SystemExit("SELFTEST FAILED: uncompressed-size mismatch accepted")

    # INT64 evaluation index chunk: row group 2 of a toy layout, 18 rows per evaluation
    rg = 2
    first = rg * qlk.EVALS_PER_FULL_RG
    nev = 37
    evals = list(range(first, first + nev))
    idx = [k for k in range(nev) for _ in range(qlk.NK)]
    buf_i, unc_i, exp_i = build_chunk(evals, [("dict", idx[:300]), ("dict", idx[300:])], "q")
    info_i = {"type": pq.INT64, "codec": 6, "num_values": len(exp_i), "uncompressed": unc_i, "start": 0, "length": len(buf_i)}
    _, ivals = pq.decode_chunk(buf_i, info_i, 1)
    check(list(ivals) == exp_i, "INT64 values")
    check(qlk.check_alignment(ivals, rg) == (first, nev), "alignment accepted")
    for broken in (array("q", list(ivals)[1:] + [ivals[-1]]), array("q", list(ivals)[:-1])):
        try:
            qlk.check_alignment(broken, rg)
        except qlk.QlkError:
            pass
        else:
            raise SystemExit("SELFTEST FAILED: misaligned evaluation index accepted")
    try:
        qlk.check_alignment(ivals, rg + 1)
    except qlk.QlkError:
        pass
    else:
        raise SystemExit("SELFTEST FAILED: wrong row-group base accepted")

    # series value policy
    try:
        qlk.check_series_values("growth_rate_norm_0_f64", None, qlk.double_stats(array("d", [0.0, 1.0, -0.5])))
    except qlk.QlkError:
        pass
    else:
        raise SystemExit("SELFTEST FAILED: negative growth rate accepted")
    try:
        qlk.check_series_values("frequency_norm_0_f64", None, qlk.double_stats(array("d", [0.0] * 10)))
    except qlk.QlkError:
        pass
    else:
        raise SystemExit("SELFTEST FAILED: constant sample accepted")
    try:
        qlk.check_series_values("frequency_norm_0_f64", None, qlk.double_stats(array("d", [1.0, float("nan")])))
    except qlk.QlkError:
        pass
    else:
        raise SystemExit("SELFTEST FAILED: NaN accepted")
    print(f"selftest ok double_values={n} int64_values={len(exp_i)}")


if __name__ == "__main__":
    main()
