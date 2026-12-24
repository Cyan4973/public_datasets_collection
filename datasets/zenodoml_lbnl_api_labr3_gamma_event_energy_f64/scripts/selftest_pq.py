"""Self-test of lbnlpq.py / lbnl.py on synthetic Parquet column chunks.

Builds, with an independent Thrift-compact writer, RLE/bit-packed encoder and
snappy encoder, column chunks shaped like the LBNL run files (OPTIONAL leaves;
ZSTD or SNAPPY; one PLAIN DICTIONARY_PAGE then RLE_DICTIONARY v1 data pages
mixing RLE and bit-packed index runs, then a PLAIN fallback page; BOOLEAN
columns with PLAIN and RLE value encodings) and checks that the reader returns
the exact values (bit patterns), that the zstd CLI fallback agrees with the
stdlib codec, that the calibration and energy checks accept and reject what
they should, and that malformed chunks fail.
"""

import os
import random
import shutil
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lbnl  # noqa: E402
import lbnlpq as pq  # noqa: E402
try:
    from compression import zstd as _zstd_mod  # Python >= 3.14
except ImportError:
    _zstd_mod = None


def zstd_compress(raw):
    """Compress with compression.zstd, or with the zstd CLI on older Pythons."""
    if _zstd_mod is not None:
        return _zstd_mod.compress(raw)
    import subprocess
    if shutil.which("zstd") is None:
        raise SystemExit("selftest needs Python >= 3.14 (compression.zstd) or the zstd CLI")
    return subprocess.run(["zstd", "-q", "-c"], input=bytes(raw), capture_output=True, check=True).stdout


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


# ----------------------------------------------------------- snappy encode --


def snappy_encode(data, rng):
    """Valid raw snappy block: literals mixed with back-references of all kinds."""
    out = bytearray(uvarint(len(data)))
    i = 0
    n = len(data)

    def literal(chunk):
        ln = len(chunk) - 1
        if ln < 60:
            out.append(ln << 2)
        elif ln < 256:
            out.extend(bytes([60 << 2, ln]))
        elif ln < 65536:
            out.append(61 << 2)
            out.extend(ln.to_bytes(2, "little"))
        else:
            out.append(62 << 2)
            out.extend(ln.to_bytes(3, "little"))
        out.extend(chunk)

    while i < n:
        best = None
        if i >= 4:
            # look for a match at a few random earlier offsets (incl. overlap)
            for off in {1, 2, 8, rng.randint(1, min(i, 70000))}:
                if off > i:
                    continue
                ln = 0
                while i + ln < n and ln < 64 and data[i + ln] == data[i + ln - off]:
                    ln += 1
                if ln >= 4 and (best is None or ln > best[1]):
                    best = (off, ln)
        if best:
            off, ln = best
            if ln <= 11 and off < 2048 and rng.random() < 0.5:
                out.append(((off >> 8) << 5) | ((ln - 4) << 2) | 1)
                out.append(off & 0xFF)
            elif off < 65536 and rng.random() < 0.7:
                out.append(((ln - 1) << 2) | 2)
                out += off.to_bytes(2, "little")
            else:
                out.append(((ln - 1) << 2) | 3)
                out += off.to_bytes(4, "little")
            i += ln
        else:
            ln = min(n - i, rng.choice([1, 5, 59, 60, 200, 300]))
            literal(data[i:i + ln])
            i += ln
    return bytes(out)


def test_snappy(rng):
    cases = [b"", b"a", b"abcabcabcabcabcabcabc" * 50, bytes(rng.randrange(256) for _ in range(5000)),
             bytes(70000) + b"xyz" * 1000]
    for c in cases:
        enc = snappy_encode(c, rng)
        got = pq.snappy_decompress(enc)
        assert got == c, "snappy roundtrip mismatch"
    bad = bytearray(snappy_encode(b"hello hello hello hello", rng))
    bad[0] += 1  # wrong header length
    for b in (bytes(bad), b"\x05\x01\x00\x00"):
        try:
            pq.snappy_decompress(b)
        except pq.ParquetError:
            continue
        raise AssertionError("corrupt snappy accepted")
    print(f"snappy ok cases={len(cases)}")


# ------------------------------------------------------------ chunk build --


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


def hybrid(payload, bw):
    enc = bytearray()
    n = len(payload)
    i = 0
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
            enc += bitpack(grp, bw)
            i += real
    return bytes(enc)


def def_levels_all_present(n):
    body = rle_run(1, n, 1)
    return struct.pack("<I", len(body)) + body


def compress(codec, raw, rng):
    if codec == 6:
        return zstd_compress(raw)
    if codec == 1:
        return snappy_encode(raw, rng)
    return raw


def page(codec, ptype, raw, extra, rng):
    comp = compress(codec, raw, rng)
    hdr = tstruct([(1, "i32", ptype), (2, "i32", len(raw)), (3, "i32", len(comp))] + extra)
    return hdr + comp, len(hdr) + len(raw)


def build_double_chunk(codec, dictionary, pages, rng):
    """pages: list of ('dict', indices) or ('plain', values)."""
    buf = bytearray()
    raw = array("d", dictionary).tobytes()
    b, unc = page(codec, 2, raw, [(7, "struct", [(1, "i32", len(dictionary)), (2, "i32", 0)])], rng)
    buf += b
    expected = []
    for kind, payload in pages:
        n = len(payload)
        if kind == "dict":
            bw = max(1, (len(dictionary) - 1).bit_length())
            raw = def_levels_all_present(n) + bytes([bw]) + hybrid(payload, bw)
            enc = 8
            expected.extend(dictionary[k] for k in payload)
        else:
            raw = def_levels_all_present(n) + array("d", payload).tobytes()
            enc = 0
            expected.extend(payload)
        b, u = page(codec, 0, raw, [(5, "struct", [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])], rng)
        buf += b
        unc += u
    return bytes(buf), unc, expected


def build_bool_chunk(codec, pages, rng):
    """pages: list of ('plain'|'rle', list of 0/1)."""
    buf = bytearray()
    unc = 0
    expected = []
    for kind, vals in pages:
        n = len(vals)
        if kind == "plain":
            body = bytearray((n + 7) // 8)
            for i, v in enumerate(vals):
                body[i >> 3] |= v << (i & 7)
            enc = 0
        else:
            h = hybrid(vals, 1)
            body = struct.pack("<I", len(h)) + h
            enc = 3
        raw = def_levels_all_present(n) + bytes(body)
        b, u = page(codec, 0, raw, [(5, "struct", [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])], rng)
        buf += b
        unc += u
        expected.extend(vals)
    return bytes(buf), unc, expected


def info(ptype, codec, buf, unc, n):
    return {"type": ptype, "codec": codec, "num_values": n, "uncompressed": unc, "length": len(buf)}


def expect_fail(fn, what):
    try:
        fn()
    except (pq.ParquetError, lbnl.LbnlError):
        return
    raise AssertionError(f"{what} was accepted")


def test_double_chunks(rng):
    for codec in (6, 1):
        # quadratic calibration of integer channels, like energy(energy_orig)
        dictionary = [0.0336 + 1.3e-4 * k + 1.1e-9 * k * k for k in rng.sample(range(66000), 3000)]
        dictionary += [5e-324, 12.878203458564387]
        pages = []
        for _ in range(4):
            idx = [rng.randrange(len(dictionary)) for _ in range(rng.randint(100, 3000))]
            idx += [idx[-1]] * rng.randint(0, 40)  # RLE run
            pages.append(("dict", idx))
        pages.append(("plain", [rng.uniform(0.03, 12.9) for _ in range(777)] + [-0.0]))
        buf, unc, expected = build_double_chunk(codec, dictionary, pages, rng)
        st = {}
        defs, vals = pq.decode_chunk(buf, info(pq.DOUBLE, codec, buf, unc, len(expected)), 1, st)
        assert vals.typecode == "d" and len(vals) == len(expected)
        assert vals.tobytes() == array("d", expected).tobytes(), "double values differ"
        assert defs.count(1) == len(expected)
        assert st["encoding_8"] == 4 and st["encoding_0"] == 1 and st["dictionary_size"] == len(dictionary)
        # rejections: truncated chunk, wrong uncompressed size, wrong count
        expect_fail(lambda: pq.decode_chunk(buf[:-3], info(pq.DOUBLE, codec, buf[:-3], unc, len(expected)), 1),
                    "truncated chunk")
        expect_fail(lambda: pq.decode_chunk(buf, info(pq.DOUBLE, codec, buf, unc + 1, len(expected)), 1),
                    "uncompressed size mismatch")
        expect_fail(lambda: pq.decode_chunk(buf, info(pq.DOUBLE, codec, buf, unc, len(expected) + 1), 1),
                    "value count mismatch")
        expect_fail(lambda: pq.decode_chunk(buf + b"\x00", info(pq.DOUBLE, codec, buf + b"\x00", unc, len(expected)), 1),
                    "trailing bytes")
        print(f"double chunk ok codec={codec} values={len(expected)} bytes={len(buf)}")


def test_bool_chunks(rng):
    for codec in (6, 1):
        pages = [("plain", [1] * 1001), ("rle", [1] * 5000), ("plain", [rng.randrange(2) for _ in range(333)]),
                 ("rle", [rng.randrange(2) for _ in range(77)] + [1] * 50)]
        buf, unc, expected = build_bool_chunk(codec, pages, rng)
        defs, vals = pq.decode_chunk(buf, info(pq.BOOLEAN, codec, buf, unc, len(expected)), 1)
        assert list(vals) == expected, "boolean values differ"
        print(f"bool chunk ok codec={codec} values={len(expected)}")


def test_zstd_cli_fallback(rng):
    if shutil.which("zstd") is None:
        print("zstd CLI fallback skipped (no zstd binary)")
        return
    raw = bytes(rng.randrange(7) for _ in range(20000))
    saved = pq._zstd
    try:
        pq._zstd = None
        got = pq.zstd_decompress(zstd_compress(raw))
    finally:
        pq._zstd = saved
    assert got == raw
    print("zstd CLI fallback ok")


def test_segments(rng):
    saved = (lbnl.MIN_SEG_ROWS, lbnl.MIN_SHARED)
    lbnl.MIN_SEG_ROWS, lbnl.MIN_SHARED = 2000, 500

    def f(ch):
        return 0.03 + 1.3e-4 * ch + 1.0e-9 * ch * ch

    def seg(n, shift, lo=0, hi=2000, keep_below=None):
        o, e = array("d"), array("d")
        for _ in range(n):
            c = float(rng.randrange(lo, hi))
            o.append(c)
            e.append(f(c) if keep_below is not None and c < keep_below else f(c - shift))
        return o, e

    try:
        o1, e1 = seg(6000, 0)
        segs = lbnl.calibration_segments(o1, e1, "t")
        assert [(s, t, off) for s, t, _, off in segs] == [(0, 6000, None)]
        o2, e2 = seg(5000, 37, 37, 2037)
        o, e = o1 + o2, e1 + e2
        segs = lbnl.calibration_segments(o, e, "t")
        assert [(s, t, off) for s, t, _, off in segs] == [(0, 6000, None), (6000, 11000, 37)], segs
        # partial switch: low channels keep their energy -> not global
        o3, e3 = seg(5000, 37, 0, 2000, keep_below=1000)
        expect_fail(lambda: lbnl.calibration_segments(o1 + o3, e1 + e3, "t"), "partial calibration switch")
        # different curve (gain change, not a rigid channel shift)
        o4 = array("d", (float(rng.randrange(2000)) for _ in range(5000)))
        e4 = array("d", (0.03 + 1.4e-4 * c for c in o4))
        expect_fail(lambda: lbnl.calibration_segments(o1 + o4, e1 + e4, "t"), "non-rigid recalibration")
        # short trailing segment
        o5, e5 = seg(300, 37, 37, 2037)
        expect_fail(lambda: lbnl.calibration_segments(o1 + o5, e1 + e5, "t"), "short calibration segment")
    finally:
        lbnl.MIN_SEG_ROWS, lbnl.MIN_SHARED = saved
    print("calibration segmentation ok")


def test_checks():
    lbnl.check_energy_chunk(array("d", [0.05, 3.0, 12.8]), "t", struct.pack("<d", 0.05), struct.pack("<d", 12.8))
    expect_fail(lambda: lbnl.check_energy_chunk(array("d", [0.05, 3.0]), "t", struct.pack("<d", 0.04), None),
                "footer min mismatch")
    expect_fail(lambda: lbnl.check_energy_chunk(array("d", [0.05, float("nan")]), "t"), "NaN energy")
    expect_fail(lambda: lbnl.check_energy_chunk(array("d", [-0.5, 3.0]), "t"), "negative energy")
    expect_fail(lambda: lbnl.check_orig_chunk(array("d", [1.0, 2.5]), "t"), "non-integer energy_orig")
    lbnl.check_orig_chunk(array("d", [-0.0, -47.0, 65845.0]), "t")

    import json

    def meta(run, created_by, start=0, stop=1000, step=1, dtype="float64", creator="16.1.0"):
        pandas = {"creator": {"library": "pyarrow", "version": creator}, "pandas_version": "2.2.2",
                  "index_columns": [{"kind": "range", "name": None, "start": start, "stop": stop, "step": step}],
                  "columns": [{"name": "energy", "pandas_type": dtype, "numpy_type": dtype}]}
        return ({6: created_by.encode(), 5: [{1: b"pandas", 2: json.dumps(pandas).encode()},
                                             {1: b"ARROW:schema", 2: b"x"}]},
                {"run": run, "num_rows": 1000})

    lbnl.check_provenance(*meta("00010", "parquet-cpp-arrow version 26.0.1"))
    lbnl.check_provenance(*meta("00020", "parquet-cpp-arrow version 16.1.0"))
    expect_fail(lambda: lbnl.check_provenance(*meta("00020", "parquet-cpp-arrow version 26.0.1")), "created_by pin")
    expect_fail(lambda: lbnl.check_provenance(*meta("00010", "parquet-cpp-arrow version 26.0.1", stop=999)),
                "RangeIndex stop")
    expect_fail(lambda: lbnl.check_provenance(*meta("00010", "parquet-cpp-arrow version 26.0.1", step=2)),
                "RangeIndex step")
    expect_fail(lambda: lbnl.check_provenance(*meta("00010", "parquet-cpp-arrow version 26.0.1", dtype="float32")),
                "energy dtype")
    expect_fail(lambda: lbnl.check_provenance(*meta("00010", "parquet-cpp-arrow version 26.0.1", creator="26.0.1")),
                "pandas creator")
    print("check functions ok")


def main():
    rng = random.Random(16755967)
    test_snappy(rng)
    test_double_chunks(rng)
    test_bool_chunks(rng)
    test_zstd_cli_fallback(rng)
    test_checks()
    test_segments(rng)
    print("selftest ok")


if __name__ == "__main__":
    main()
