#!/usr/bin/env python3
"""Synthetic self-test for nso_pq.py: snappy, thrift compact, RLE/bit-packed hybrid,
dictionary/PLAIN DOUBLE pages (v1 and v2) with nulls and NaN, and footer parsing.

Every encoder here is written independently from the decoder under test.
Run: python3 -I selftest_nso_pq.py   (exit 0 on success)
"""

from __future__ import annotations

import math
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nso_pq as P  # noqa: E402

# ------------------------------------------------------------ encoders ------


def uvarint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(v: int) -> int:
    return (v << 1) ^ (v >> 63)


class TW:
    """Tiny thrift compact writer: struct = list of (fid, type, value)."""

    @staticmethod
    def struct(fields) -> bytes:
        out = bytearray()
        last = 0
        for fid, t, v in fields:
            delta = fid - last
            if t == "bool":
                ct = 1 if v else 2
            else:
                ct = {"i32": 5, "i64": 6, "bin": 8, "list": 9, "struct": 12, "dbl": 7}[t]
            if 0 < delta <= 15:
                out.append((delta << 4) | ct)
            else:
                out.append(ct)
                out += uvarint(zz(fid))
            last = fid
            if t == "bool":
                continue
            out += TW.value(t, v)
        out.append(0)
        return bytes(out)

    @staticmethod
    def value(t, v) -> bytes:
        if t in ("i32", "i64"):
            return uvarint(zz(v))
        if t == "bin":
            return uvarint(len(v)) + v
        if t == "dbl":
            return struct.pack("<d", v)
        if t == "struct":
            return TW.struct(v)
        if t == "list":
            et, items = v
            ct = {"i32": 5, "bin": 8, "struct": 12}[et]
            head = bytes([(len(items) << 4) | ct]) if len(items) < 15 else bytes([0xF0 | ct]) + uvarint(len(items))
            return head + b"".join(TW.value(et, x) for x in items)
        raise ValueError(t)


def snappy_compress(data: bytes, rng: random.Random) -> bytes:
    """Greedy snappy encoder exercising every element kind (incl. overlapping copies)."""
    out = bytearray(uvarint(len(data)))
    i = 0
    lit_start = 0
    n = len(data)

    def emit_literal(a, b):
        while a < b:
            ln = min(b - a, rng.choice([1, 7, 60, 61, 300, 70000]))
            L = ln - 1
            if L < 60:
                out.append(L << 2)
            elif L < 256:
                out.append(60 << 2)
                out.append(L)
            elif L < 65536:
                out.append(61 << 2)
                out.extend(L.to_bytes(2, "little"))
            else:
                out.append(62 << 2)
                out.extend(L.to_bytes(3, "little"))
            out.extend(data[a : a + ln])
            a += ln

    while i < n:
        best_len = 0
        best_off = 0
        for off in (1, 2, 3, 8, 13, 100, 1000, 3000, 70000):
            if off > i:
                break
            ln = 0
            while i + ln < n and ln < 64 and data[i + ln] == data[i + ln - off]:
                ln += 1
            if ln > best_len:
                best_len, best_off = ln, off
        if best_len >= 4:
            emit_literal(lit_start, i)
            ln, off = best_len, best_off
            kind = rng.random()
            if off < 2048 and ln <= 11 and kind < 0.4:
                out.append(((off >> 8) << 5) | ((ln - 4) << 2) | 1)
                out.append(off & 0xFF)
            elif off < 65536 and kind < 0.8:
                out.append(((ln - 1) << 2) | 2)
                out += off.to_bytes(2, "little")
            else:
                out.append(((ln - 1) << 2) | 3)
                out += off.to_bytes(4, "little")
            i += ln
            lit_start = i
        else:
            i += 1
    emit_literal(lit_start, n)
    return bytes(out)


def rle_hybrid_encode(vals, bw: int, rng: random.Random) -> bytes:
    """Mix RLE runs (for repeats) and bit-packed groups, LSB-first."""
    out = bytearray()
    i = 0
    n = len(vals)
    byte_width = (bw + 7) // 8
    while i < n:
        j = i
        while j < n and vals[j] == vals[i]:
            j += 1
        run = j - i
        if run >= 8 or (j == n and rng.random() < 0.5):
            out += uvarint(run << 1)
            out += vals[i].to_bytes(byte_width, "little")
            i = j
            continue
        groups = rng.choice([1, 2, 5, 63, 64, 200])
        chunk = list(vals[i : i + groups * 8])
        groups = (len(chunk) + 7) // 8
        padded = chunk + [0] * (groups * 8 - len(chunk))
        out += uvarint((groups << 1) | 1)
        acc = 0
        for k, v in enumerate(padded):
            acc |= v << (k * bw)
        out += acc.to_bytes(groups * bw, "little")
        i += len(chunk)
    return bytes(out)


def page(ptype, unc, comp, hdr_field, hdr_struct) -> bytes:
    return TW.struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", comp), (hdr_field, "struct", hdr_struct)])


def build_chunk(rows, codec, rng, kinds, optional=True):
    """rows: list of float|None. kinds: list of page kinds per data page."""
    dic = []
    seen = {}
    for v in rows:
        if v is None:
            continue
        key = struct.pack("<d", v)
        if key not in seen:
            seen[key] = len(dic)
            dic.append(v)
    comp = (lambda b: snappy_compress(b, rng)) if codec == 1 else (lambda b: b)
    out = bytearray()
    raw = struct.pack(f"<{len(dic)}d", *dic)
    c = comp(raw)
    out += page(2, len(raw), len(c), 7, [(1, "i32", len(dic)), (2, "i32", 0)]) + c
    bounds = sorted(rng.sample(range(1, len(rows)), len(kinds) - 1)) if len(kinds) > 1 else []
    bounds = [0] + bounds + [len(rows)]
    for k, kind in enumerate(kinds):
        part = rows[bounds[k] : bounds[k + 1]]
        defs = [0 if v is None else 1 for v in part]
        present = [v for v in part if v is not None]
        if kind.endswith("plain"):
            enc = 0
            body = struct.pack(f"<{len(present)}d", *present)
        else:
            enc = 8 if rng.random() < 0.5 else 2
            idx = [seen[struct.pack("<d", v)] for v in present]
            bw = max(1, max(idx).bit_length()) if idx else 0
            bw = max(bw, rng.choice([0, 0, 3]) + bw)  # sometimes wider than needed
            body = bytes([bw]) + (rle_hybrid_encode(idx, bw, rng) if idx else b"")
        if kind.startswith("v1"):
            if optional:
                d = rle_hybrid_encode(defs, 1, rng)
                data = struct.pack("<I", len(d)) + d + body
            else:
                data = body
            c = comp(data)
            out += page(0, len(data), len(c), 5, [(1, "i32", len(part)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]) + c
        else:
            d = rle_hybrid_encode(defs, 1, rng) if optional else b""
            c = comp(body)
            hdr = [(1, "i32", len(part)), (2, "i32", defs.count(0)), (3, "i32", len(part)), (4, "i32", enc),
                   (5, "i32", len(d)), (6, "i32", 0), (7, "bool", codec != 0)]
            if codec == 0:
                c = body
            out += page(3, len(d) + len(body), len(d) + len(c), 8, hdr) + d + c
    return bytes(out)


def make_rows(rng, n, null_rate, nan_rate):
    rows = []
    x = 0.0
    for _ in range(n):
        x += rng.gauss(0, 0.01)
        r = rng.random()
        if r < null_rate:
            rows.append(None)
        elif r < null_rate + nan_rate:
            rows.append(float("nan"))
        elif rng.random() < 0.3 and rows and rows[-1] is not None:
            rows.append(rows[-1])  # create repeats for RLE runs
        else:
            rows.append(round(x, 3))
    return rows


def same(a, b):
    if a is None or b is None:
        return a is b
    return struct.pack("<d", a) == struct.pack("<d", b)


def test_chunks():
    rng = random.Random(20261223)
    cases = [
        (["v1dict"], 1, True),
        (["v1dict", "v1dict", "v1plain"], 1, True),
        (["v2dict", "v1dict", "v2plain"], 1, True),
        (["v1dict", "v2dict"], 0, True),
        (["v1dict", "v1plain"], 1, False),
    ]
    for kinds, codec, optional in cases:
        for n in (1, 9, 1000, 25000):
            if len(kinds) > n:
                continue
            rows = make_rows(rng, n, 0.05 if optional else 0.0, 0.01)
            chunk = build_chunk(rows, codec, rng, kinds, optional)
            info = {"physical_type": 5, "repetition": 1 if optional else 0, "codec": codec,
                    "num_values": n, "chunk_len": len(chunk)}
            vals, st = P.decode_double_chunk(chunk, info)
            assert len(vals) == n, (kinds, n)
            assert all(same(a, b) for a, b in zip(vals, rows)), (kinds, codec, n)
            arr, nnull, nnan = P.kept_values(vals)
            exp = [v for v in rows if v is not None and v == v]
            assert list(arr) == exp and nnull == rows.count(None)
            assert nnan == sum(1 for v in rows if v is not None and v != v)
            # corruption must be detected (truncation)
            try:
                P.decode_double_chunk(chunk[:-1], dict(info, chunk_len=len(chunk) - 1))
            except (P.DecodeError, struct.error, IndexError):
                pass
            else:
                raise AssertionError("truncated chunk not rejected")
    print("chunk decode: ok")


def test_rle_widths():
    rng = random.Random(7)
    for bw in range(1, 25):
        vals = [rng.randrange(1 << bw) if rng.random() < 0.7 else 5 % (1 << bw) for _ in range(rng.randrange(1, 3000))]
        enc = rle_hybrid_encode(vals, bw, rng)
        got, _ = P.rle_hybrid(enc, 0, len(enc), bw, len(vals))
        assert got == vals, bw
    print("rle hybrid widths 1..24: ok")


def test_snappy():
    rng = random.Random(3)
    for n in (0, 1, 5, 100, 5000, 200000):
        data = bytes(rng.choice(b"abcab\x00\x01") for _ in range(n))
        assert P.snappy_decompress(snappy_compress(data, rng)) == data
    data = bytes(rng.randrange(256) for _ in range(80000)) * 2  # copy-4 offsets
    assert P.snappy_decompress(snappy_compress(data, rng)) == data
    print("snappy: ok")


def test_footer():
    rng = random.Random(11)
    rows = make_rows(rng, 5000, 0.02, 0.0)
    chunk = build_chunk(rows, 1, rng, ["v1dict", "v1dict"], True)
    lead = b"PAR1" + b"\x00" * 37
    other = b"\x11" * 123
    start = len(lead) + len(other)
    dict_off = start
    data_off = start + 10  # only the minimum matters for chunk_start
    stats = [(3, "i64", rows.count(None)), (5, "bin", struct.pack("<d", 1.5)), (6, "bin", struct.pack("<d", -2.25))]
    cmd = [(1, "i32", 5), (2, "list", ("i32", [8, 0, 3])), (3, "list", ("bin", [b"R1_DO_Torque"])), (4, "i32", 1),
           (5, "i64", 5000), (6, "i64", 99), (7, "i64", len(chunk)), (9, "i64", data_off), (11, "i64", dict_off),
           (12, "struct", stats)]
    cmd_other = [(1, "i32", 5), (2, "list", ("i32", [0])), (3, "list", ("bin", [b"Other"])), (4, "i32", 1),
                 (5, "i64", 5000), (6, "i64", 1), (7, "i64", len(other)), (9, "i64", len(lead))]
    schema = [[(4, "bin", b"schema"), (5, "i32", 2)],
              [(1, "i32", 5), (3, "i32", 1), (4, "bin", b"Other")],
              [(1, "i32", 5), (3, "i32", 1), (4, "bin", b"R1_DO_Torque")]]
    rg = [(1, "list", ("struct", [[(2, "i64", len(lead)), (3, "struct", cmd_other)],
                                  [(2, "i64", start), (3, "struct", cmd)]])),
          (2, "i64", 1), (3, "i64", 5000)]
    fmd = TW.struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", 5000),
                     (4, "list", ("struct", [rg])), (6, "bin", b"synthetic-writer")])
    body = lead + other + chunk
    file = body + fmd + struct.pack("<I", len(fmd)) + b"PAR1"
    meta = P.parse_footer(file[-(len(fmd) + 8 + 50):], len(file))
    info = P.column_info(meta, "R1_DO_Torque")
    assert info["chunk_start"] == start and info["chunk_len"] == len(chunk)
    assert info["stat_min"] == -2.25 and info["stat_max"] == 1.5 and info["stat_null_count"] == rows.count(None)
    vals, _ = P.decode_double_chunk(file[start : start + len(chunk)], info)
    assert all(same(a, b) for a, b in zip(vals, rows))
    print("footer + column_info: ok")


if __name__ == "__main__":
    test_snappy()
    test_rle_widths()
    test_chunks()
    test_footer()
    print("selftest_nso_pq: all ok")
