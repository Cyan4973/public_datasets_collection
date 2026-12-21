"""Synthetic self-test for glmpq.py (pure stdlib, no network, no files).

Builds column chunks shaped like the DistillKit `compressed_logprobs`
(list<list<uint8>>, max_def 5, max_rep 2, PLAIN INT32 dictionary + RLE_DICTIONARY
indices) and an `input_ids` list<int64> chunk, encoded with an independent
writer (Thrift compact page headers, RLE/bit-packed hybrid levels with
bit-packed tail padding, a snappy encoder that emits literals and all three
copy kinds including overlapping copies), then checks that the reader returns
exactly the original rows, and that malformed inputs are rejected.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import glmpq  # noqa: E402

# ------------------------------------------------------------- writers ----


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


def t_struct(fields):
    """fields: list of (fid, kind, value); kind in i32/bool/struct."""
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        if kind == "bool":
            t = 1 if val else 2
        elif kind == "i32":
            t = 5
        elif kind == "struct":
            t = 12
        else:
            raise ValueError(kind)
        delta = fid - last
        assert 0 < delta <= 15
        out.append((delta << 4) | t)
        if kind == "i32":
            out += zz(val)
        elif kind == "struct":
            out += t_struct(val)
        last = fid
    out.append(0)
    return bytes(out)


def snappy_compress(data, rng):
    """Valid but naive snappy: random mix of literals and back-references."""
    out = bytearray(uvarint(len(data)))
    i = 0
    n = len(data)

    def literal(chunk):
        ln = len(chunk) - 1
        if ln < 60:
            out.append(ln << 2)
        elif ln < 256:
            out.append(60 << 2)
            out.append(ln)
        else:
            out.append(61 << 2)
            out.extend(ln.to_bytes(2, "little"))
        out.extend(chunk)

    while i < n:
        best = None
        if i >= 1 and rng.random() < 0.7:
            for off in (1, 2, 3, 7, 256, 300, 2048, 70000):
                if off > i:
                    continue
                ln = 0
                while i + ln < n and ln < 64 and data[i + ln] == data[i + ln - off]:
                    ln += 1
                if ln >= 4 and (best is None or ln > best[1]):
                    best = (off, ln)
        if best:
            off, ln = best
            if off < 2048 and 4 <= ln <= 11 and rng.random() < 0.5:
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
            ln = min(n - i, rng.choice((1, 5, 59, 60, 200, 300)))
            literal(data[i : i + ln])
            i += ln
    return bytes(out)


def rle_hybrid_encode(vals, bw, rng):
    """Mix of RLE runs and bit-packed groups; the last bit-packed group is padded."""
    out = bytearray()
    i = 0
    n = len(vals)
    bwb = (bw + 7) // 8
    while i < n:
        run = 1
        while i + run < n and vals[i + run] == vals[i]:
            run += 1
        if run >= 8 and rng.random() < 0.8:
            out += uvarint(run << 1)
            out += vals[i].to_bytes(bwb, "little") if bwb else b""
            i += run
            continue
        groups = rng.randint(1, 4)
        chunk = list(vals[i : i + 8 * groups])
        groups = (len(chunk) + 7) // 8
        chunk += [0] * (8 * groups - len(chunk))  # tail padding past num_values
        acc = 0
        for k, v in enumerate(chunk):
            acc |= v << (k * bw)
        out += uvarint((groups << 1) | 1)
        out += acc.to_bytes(groups * bw, "little")
        i += 8 * groups
    return bytes(out)


def page_v1(rep, dfl, values_section, max_rep, max_def, enc, codec, rng):
    body = bytearray()
    if max_rep:
        r = rle_hybrid_encode(rep, max_rep.bit_length(), rng)
        body += struct.pack("<I", len(r)) + r
    if max_def:
        d = rle_hybrid_encode(dfl, max_def.bit_length(), rng)
        body += struct.pack("<I", len(d)) + d
    body += values_section
    comp = snappy_compress(bytes(body), rng) if codec == 1 else bytes(body)
    hdr = t_struct(
        [
            (1, "i32", 0),
            (2, "i32", len(body)),
            (3, "i32", len(comp)),
            (5, "struct", [(1, "i32", len(rep)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]),
        ]
    )
    return hdr + comp


def page_v2(rep, dfl, values_section, max_rep, max_def, enc, codec, rng, nrows):
    r = rle_hybrid_encode(rep, max_rep.bit_length(), rng) if max_rep else b""
    d = rle_hybrid_encode(dfl, max_def.bit_length(), rng) if max_def else b""
    comp = snappy_compress(bytes(values_section), rng) if codec == 1 else bytes(values_section)
    hdr = t_struct(
        [
            (1, "i32", 3),
            (2, "i32", len(r) + len(d) + len(values_section)),
            (3, "i32", len(r) + len(d) + len(comp)),
            (
                8,
                "struct",
                [
                    (1, "i32", len(rep)),
                    (2, "i32", 0),
                    (3, "i32", nrows),
                    (4, "i32", enc),
                    (5, "i32", len(d)),
                    (6, "i32", len(r)),
                    (7, "bool", codec == 1),
                ],
            ),
        ]
    )
    return hdr + r + d + comp


def dict_page(entries, codec, rng):
    body = b"".join(struct.pack("<i", e) for e in entries)
    comp = snappy_compress(body, rng) if codec == 1 else body
    hdr = t_struct(
        [
            (1, "i32", 2),
            (2, "i32", len(body)),
            (3, "i32", len(comp)),
            (7, "struct", [(1, "i32", len(entries)), (2, "i32", 0), (3, "bool", False)]),
        ]
    )
    return hdr + comp


# --------------------------------------------------------- test builder ----


def make_rows(rng, nrows, inner):
    rows = []
    for _ in range(nrows):
        npos = rng.choice((1, 2, 3, 7, 20))
        row = bytearray()
        for _ in range(npos):
            # monotone bf16-like ramps (little-endian words) plus noise bytes
            base = rng.randint(0xC000, 0xC100)
            for k in range(inner // 2):
                w = min(0xFFFF, base + k * rng.randint(0, 3))
                row += w.to_bytes(2, "little")
        rows.append(row)
    return rows


def flatten(rows, inner):
    rep, dfl, vals = [], [], bytearray()
    for row in rows:
        for j in range(0, len(row), inner):
            for k in range(len(row[j : j + inner])):
                rep.append(0 if (j == 0 and k == 0) else (1 if k == 0 else 2))
                dfl.append(5)
            vals += row[j : j + inner]
    return rep, dfl, vals


def build_chunk(rows, inner, codec, rng, use_v2_every=0, plain_every=0, page_size=None):
    rep, dfl, vals = flatten(rows, inner)
    dictionary = sorted(set(vals))
    rng.shuffle(dictionary)
    pos_of = {b: i for i, b in enumerate(dictionary)}
    out = bytearray(dict_page(dictionary, codec, rng))
    n = len(rep)
    i = 0
    pages = 0
    while i < n:
        size = page_size or rng.randint(50, 900)
        j = min(n, i + size)
        r, d, v = rep[i:j], dfl[i:j], vals[i:j]
        if plain_every and pages % plain_every == plain_every - 1:
            enc = 0
            section = b"".join(struct.pack("<i", x) for x in v)
        else:
            enc = 8
            idx = [pos_of[x] for x in v]
            bw = max(1, (len(dictionary) - 1).bit_length())
            section = bytes([bw]) + rle_hybrid_encode(idx, bw, rng)
        if use_v2_every and pages % use_v2_every == use_v2_every - 1:
            out += page_v2(r, d, section, 2, 5, enc, codec, rng, r.count(0))
        else:
            out += page_v1(r, d, section, 2, 5, enc, codec, rng)
        pages += 1
        i = j
    col = {
        "path": "compressed_logprobs.list.element.list.element",
        "type": 1,
        "codec": codec,
        "num_values": n,
        "compressed": len(out),
        "data_page_offset": 100,
        "dictionary_page_offset": 100,
    }
    return bytes(100) + bytes(out), col, pages


def decode(buf, col, inner):
    stats = {}
    got = [bytes(r) for _, r in glmpq.iter_list_list_u8_rows(buf, col, 0, 5, 2, inner, stats)]
    return got, stats


def expect_fail(fn, label):
    try:
        fn()
    except (glmpq.ParquetError, glmpq.SnappyError, glmpq.ThriftError):
        print(f"ok   reject {label}")
        return
    raise SystemExit(f"FAIL: {label} was not rejected")


def main():
    rng = random.Random(20261221)
    # 1. snappy round trips, including long literals and overlapping copies
    for size in (0, 1, 17, 1000, 70001, 200000):
        data = bytes(rng.choice(b"aaaabbc\x00\xff") for _ in range(size))
        assert glmpq.snappy_decompress(snappy_compress(data, rng)) == data, size
    print("ok   snappy round trips")
    # 2. RLE hybrid round trips with padding truncation
    for bw in (1, 2, 3, 5, 7, 8):
        for n in (1, 7, 8, 9, 63, 1000):
            vals = [rng.randrange(1 << bw) if rng.random() < 0.5 else 0 for _ in range(n)]
            enc = rle_hybrid_encode(vals, bw, rng)
            assert list(glmpq.rle_hybrid_u8(enc, 0, len(enc), bw, n)) == vals, (bw, n)
    print("ok   RLE/bit-packed hybrid round trips")
    # 3. full column chunks: v1 only, mixed v1/v2, plain pages, uncompressed
    for inner in (256, 16):
        rows = make_rows(rng, 30, inner)
        for codec, v2, plain in ((1, 0, 0), (1, 3, 0), (1, 0, 4), (0, 2, 5)):
            buf, col, pages = build_chunk(rows, inner, codec, rng, v2, plain)
            got, stats = decode(buf, col, inner)
            assert got == [bytes(r) for r in rows], (inner, codec, v2, plain)
            print(f"ok   inner={inner} codec={codec} v2_every={v2} plain_every={plain} pages={pages} rows={len(got)} stats={stats}")
    # 4. list_lengths on a list<int64> chunk (levels only)
    lens = [rng.randint(1, 50) for _ in range(40)]
    rep, dfl = [], []
    for ln in lens:
        rep += [0] + [1] * (ln - 1)
        dfl += [3] * ln
    vals = b"".join(struct.pack("<q", rng.randrange(1 << 40)) for _ in rep)
    out = bytearray()
    i = 0
    while i < len(rep):
        j = min(len(rep), i + rng.randint(10, 200))
        section = b"".join(vals[8 * k : 8 * k + 8] for k in range(i, j))
        out += page_v1(rep[i:j], dfl[i:j], section, 1, 3, 0, 1, rng)
        i = j
    icol = {"path": "input_ids.list.element", "type": 2, "codec": 1, "num_values": len(rep),
            "compressed": len(out), "data_page_offset": 0, "dictionary_page_offset": None}
    assert glmpq.list_lengths(bytes(out), icol, 0, 3, 1) == lens
    print("ok   list_lengths")
    # 5. negative cases
    rows = make_rows(rng, 10, 256)
    bad = [bytes(r) for r in rows]
    bad[3] = bad[3][:-1]  # one inner list of 255 values
    buf, col, _ = build_chunk(bad, 256, 1, rng)  # flatten() still marks 256-strides
    expect_fail(lambda: decode(buf, col, 256), "short inner list (value count not multiple)")
    rep, dfl, vals = flatten(rows, 256)
    rep[300] = 1  # a position starting in the middle of an inner list
    dictionary = sorted(set(vals))
    pos_of = {b: i for i, b in enumerate(dictionary)}
    section = bytes([8]) + rle_hybrid_encode([pos_of[x] for x in vals], 8, rng)
    chunk = dict_page(dictionary, 1, rng) + page_v1(rep, dfl, section, 2, 5, 8, 1, rng)
    col2 = {"path": "x", "type": 1, "codec": 1, "num_values": len(rep), "compressed": len(chunk),
            "data_page_offset": 0, "dictionary_page_offset": 0}
    expect_fail(lambda: decode(chunk, col2, 256), "misaligned inner-list start")
    rep, dfl, vals = flatten(rows, 256)
    dfl[1000] = 4  # null element
    chunk = dict_page(dictionary, 1, rng) + page_v1(rep, dfl, section, 2, 5, 8, 1, rng)
    expect_fail(lambda: decode(chunk, col2, 256), "null element (def < max)")
    buf, col, _ = build_chunk(rows, 256, 1, rng)
    col3 = dict(col, num_values=col["num_values"] + 1)
    expect_fail(lambda: decode(buf, col3, 256), "num_values larger than pages")
    col4 = dict(col, compressed=col["compressed"] + 5)
    expect_fail(lambda: decode(buf + bytes(5), col4, 256), "trailing bytes in chunk")
    corrupt = bytearray(buf)
    corrupt[150] ^= 0xFF
    try:
        got, _ = decode(bytes(corrupt), col, 256)
        if got == [bytes(r) for r in rows]:
            raise SystemExit("FAIL: corrupted chunk decoded to the original rows")
        print("ok   corruption changes output (caught downstream by hashes)")
    except (glmpq.ParquetError, glmpq.SnappyError, glmpq.ThriftError, struct.error, IndexError):
        print("ok   reject corrupted chunk")
    print("selftest_glmpq: PASS")


if __name__ == "__main__":
    main()
