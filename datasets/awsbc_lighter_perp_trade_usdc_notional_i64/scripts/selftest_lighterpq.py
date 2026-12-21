"""Synthetic self-test of lighterpq (no data, no network; needs the zstd CLI).

Covers: RLE/bit-packed hybrid with mixed runs, long bit-packed runs and a
truncated final group; Thrift compact footer parsing (incl. long list headers
and dictionary_page_offset); INT64, INT32 and BYTE_ARRAY column chunks with a
PLAIN dictionary page, RLE_DICTIONARY / PLAIN_DICTIONARY v1 pages, a
dictionary-overflow fallback to PLAIN pages, DATA_PAGE_V2 pages (levels outside
the compressed block, compressed and uncompressed bodies), nulls, codecs
UNCOMPRESSED and ZSTD (frames produced by the zstd CLI), and corrupted inputs
that must raise.
"""

from __future__ import annotations

import os
import random
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lighterpq as pq  # noqa: E402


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


def zstd_compress(data):
    return subprocess.run(["zstd", "-q", "-c", "-3"], input=data, capture_output=True, check=True).stdout


# --------------------------------------------------------------- RLE enc ----


def rle_encode(values, bw, plan):
    """plan: list of ('rle', n) or ('bp', groups) covering len(values)."""
    out = bytearray()
    i = 0
    byte_width = (bw + 7) // 8
    for kind, n in plan:
        if kind == "rle":
            v = values[i]
            assert all(x == v for x in values[i : i + n])
            out += uvarint(n << 1) + v.to_bytes(byte_width, "little")
            i += n
        else:
            vals = values[i : i + 8 * n] + [0] * max(0, 8 * n - len(values[i:]))
            acc = 0
            for k, v in enumerate(vals):
                acc |= v << (k * bw)
            out += uvarint((n << 1) | 1) + acc.to_bytes((8 * n * bw + 7) // 8, "little")
            i += 8 * n
    assert i >= len(values)
    return bytes(out)


def auto_rle(values, bw, max_groups=4):
    plan = []
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8:
            plan.append(("rle", j - i))
            i = j
        else:
            g = min(max_groups, (n - i + 7) // 8)
            plan.append(("bp", g))
            i += 8 * g
    return rle_encode(values, bw, plan)


def test_rle():
    rnd = random.Random(3)
    for bw in (1, 3, 7, 12, 20):
        vals = []
        for _ in range(40):
            if rnd.random() < 0.4:
                vals += [rnd.randrange(1 << bw)] * rnd.randrange(8, 40)
            else:
                vals += [rnd.randrange(1 << bw) for _ in range(rnd.randrange(1, 30))]
        enc = auto_rle(vals, bw)
        assert pq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"rle bw={bw}"
        # one long bit-packed run (as arrow writes for high-cardinality indices)
        enc = rle_encode(vals, bw, [("bp", (len(vals) + 7) // 8)])
        assert pq.rle_hybrid(enc, 0, len(enc), bw, len(vals)) == vals, f"long bp bw={bw}"
    # final bit-packed group truncated to the bytes actually needed (3 values, bw 1)
    enc = uvarint(3) + bytes([0b101])
    assert pq.rle_hybrid(enc, 0, len(enc), 1, 3) == [1, 0, 1]
    for bad in ((uvarint(8 << 1), 8, 8), (uvarint(3), 4, 16)):
        try:
            pq.rle_hybrid(bad[0], 0, len(bad[0]), bad[1], bad[2])
        except pq.ParquetError:
            pass
        else:
            raise AssertionError("rle accepted a truncated run")


# ------------------------------------------------------------ thrift enc ----


def t_struct(fields):
    out = bytearray()
    last = 0
    for fid, typ, val in fields:
        if typ == "bool":
            tcode = 1 if val else 2
        else:
            tcode = {"i32": 5, "i64": 6, "bin": 8, "list": 9, "struct": 12}[typ]
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | tcode)
        else:
            out.append(tcode)
            out += uvarint(zz(fid))
        last = fid
        if typ in ("i32", "i64"):
            out += uvarint(zz(val))
        elif typ == "bin":
            out += uvarint(len(val)) + val
        elif typ == "struct":
            out += t_struct(val)
        elif typ == "list":
            etype, items = val
            ecode = {"i32": 5, "bin": 8, "struct": 12}[etype]
            out.append((len(items) << 4) | ecode if len(items) < 15 else 0xF0 | ecode)
            if len(items) >= 15:
                out += uvarint(len(items))
            for it in items:
                if etype == "i32":
                    out += uvarint(zz(it))
                elif etype == "bin":
                    out += uvarint(len(it)) + it
                else:
                    out += t_struct(it)
    out.append(0)
    return bytes(out)


# ------------------------------------------------------- chunk building ----


def plain(ptype, values):
    if ptype == pq.INT64:
        return struct.pack(f"<{len(values)}q", *values)
    if ptype == pq.INT32:
        return struct.pack(f"<{len(values)}i", *values)
    return b"".join(struct.pack("<I", len(v)) + v for v in values)


def page(ptype, unc, body, sub_fid, sub_fields):
    hdr = t_struct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", len(body)), (sub_fid, "struct", sub_fields)])
    return hdr, body


def build_chunk(rows, ptype, codec, layout):
    """rows: list of values or None. layout: list of page specs; returns (buf, info)."""
    comp = zstd_compress if codec == pq.CODEC_ZSTD else (lambda b: b)
    parts = []
    distinct = sorted({v for v in rows if v is not None})
    dindex = {v: i for i, v in enumerate(distinct)}
    bw = max(1, (len(distinct) - 1).bit_length())
    if any(spec[0] in ("v1dict", "v2dict") for spec in layout):
        raw = plain(ptype, distinct)
        parts.append(page(2, len(raw), comp(raw), 7, [(1, "i32", len(distinct)), (2, "i32", 0)]))
    pos = 0
    for kind, n in layout:
        chunk = rows[pos : pos + n]
        pos += n
        defs = [0 if v is None else 1 for v in chunk]
        present = [v for v in chunk if v is not None]
        if kind.endswith("dict"):
            vals = bytes([bw]) + (auto_rle([dindex[v] for v in present], bw, 64) if present else b"")
            enc = 8 if kind == "v2dict" else 2
        else:
            vals = plain(ptype, present)
            enc = 0
        if kind.startswith("v1"):
            lv = auto_rle(defs, 1)
            raw = struct.pack("<I", len(lv)) + lv + vals
            parts.append(page(0, len(raw), comp(raw), 5, [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)]))
        else:
            lv = auto_rle(defs, 1)
            compressed = kind != "v2plain_raw"
            body = comp(vals) if compressed else vals
            sub = [
                (1, "i32", n),
                (2, "i32", n - len(present)),
                (3, "i32", n),
                (4, "i32", enc),
                (5, "i32", len(lv)),
                (6, "i32", 0),
                (7, "bool", compressed),
            ]
            parts.append(page(3, len(lv) + len(vals), lv + body, 8, sub))
    assert pos == len(rows)
    buf = b"".join(h + b for h, b in parts)
    unc = 0
    for h, _ in parts:
        ph = pq.CompactReader(h).struct()
        unc += len(h) + ph[2]
    info = {"type": ptype, "codec": codec, "num_values": len(rows), "uncompressed": unc, "start": 0, "length": len(buf)}
    return buf, info


def expand(defs, vals):
    it = iter(vals)
    return [next(it) if d else None for d in defs]


LAYOUTS = [
    [("v1plain", 3000)],
    [("v1dict", 1000), ("v1dict", 1000), ("v1dict", 1000)],
    [("v1dict", 1200), ("v1plain", 900), ("v1plain", 900)],  # dictionary overflow fallback
    [("v2dict", 1500), ("v2plain", 1000), ("v2plain_raw", 500)],
    [("v1dict", 700), ("v2dict", 800), ("v1plain", 750), ("v2plain", 750)],
]


def make_rows(rnd, ptype, null_rate):
    rows = []
    for _ in range(3000):
        r = rnd.random()
        if r < null_rate:
            rows.append(None)
        elif ptype == pq.INT64:
            rows.append(rnd.choice([505860, 10**8, 99999920]) if r < 0.5 else rnd.randrange(-(10**3), 6 * 10**11))
        elif ptype == pq.INT32:
            rows.append(rnd.choice([0, 1, 2, 2049]) if r < 0.7 else rnd.randrange(0, 4096))
        else:
            rows.append(rnd.choice([b"trade", b"liquidation", b"deleverage", b"market-settlement", b""]))
    return rows


def test_chunks():
    rnd = random.Random(11)
    for ptype in (pq.INT64, pq.INT32, pq.BYTE_ARRAY):
        for null_rate in (0.0, 0.1):
            rows = make_rows(rnd, ptype, null_rate)
            for codec in (pq.CODEC_UNCOMPRESSED, pq.CODEC_ZSTD):
                for layout in LAYOUTS:
                    buf, info = build_chunk(rows, ptype, codec, layout)
                    defs, vals = pq.decode_chunk(buf, info, 1, {})
                    assert expand(defs, vals) == rows, f"chunk type={ptype} codec={codec} layout={layout}"
    # required column (max_def 0): v2 page without levels
    req = make_rows(rnd, pq.INT64, 0.0)
    vals = plain(pq.INT64, req)
    body = zstd_compress(vals)
    hdr = t_struct([(1, "i32", 3), (2, "i32", len(vals)), (3, "i32", len(body)),
                    (8, "struct", [(1, "i32", 3000), (2, "i32", 0), (3, "i32", 3000), (4, "i32", 0), (5, "i32", 0), (6, "i32", 0)])])
    buf = hdr + body
    info = {"type": pq.INT64, "codec": pq.CODEC_ZSTD, "num_values": 3000, "uncompressed": len(hdr) + len(vals), "start": 0, "length": len(buf)}
    defs, got = pq.decode_chunk(buf, info, 0)
    assert got == req and all(defs)
    # negative cases
    rows = make_rows(rnd, pq.INT64, 0.1)
    buf, info = build_chunk(rows, pq.INT64, pq.CODEC_ZSTD, LAYOUTS[2])
    corrupt = bytearray(buf)
    corrupt[len(buf) // 2] ^= 0xFF  # flips a byte inside a zstd frame (checksum / size check)
    for mb, mi in (
        (buf[:-1], dict(info, length=len(buf) - 1)),  # truncated chunk
        (buf + b"\x00", dict(info, length=len(buf) + 1)),  # trailing bytes
        (buf, dict(info, num_values=info["num_values"] + 1)),  # wrong count
        (buf, dict(info, uncompressed=info["uncompressed"] + 1)),  # wrong total size
        (buf, dict(info, type=5)),  # unsupported physical type
        (buf, dict(info, codec=1)),  # snappy is not supported here
        (buf, dict(info, length=info["length"] + 5)),  # buffer/length mismatch
    ):
        try:
            pq.decode_chunk(mb, mi, 1)
        except pq.ParquetError:
            pass
        else:
            raise AssertionError("decoder accepted a corrupted chunk")
    try:
        got = pq.decode_chunk(bytes(corrupt), info, 1)
    except (pq.ParquetError, KeyError, IndexError, struct.error):
        pass
    else:
        if expand(*got) == rows:
            raise AssertionError("a flipped byte went unnoticed and decoded identically")


def test_footer():
    def col(name, ptype, start, length, unc, dico=None):
        md = [
            (1, "i32", ptype),
            (2, "list", ("i32", [0, 3, 8])),
            (3, "list", ("bin", [name])),
            (4, "i32", 6),
            (5, "i64", 1000),
            (6, "i64", unc),
            (7, "i64", length),
            (9, "i64", start + (100 if dico is not None else 0)),
        ]
        if dico is not None:
            md.append((11, "i64", start))
        return [(2, "i64", start), (3, "struct", md)]

    names = [(b"usdc_amount", 2), (b"tx_hash", 6), (b"market_id", 1), (b"trade_type", 6)]
    schema = [[(4, "bin", b"schema"), (5, "i32", len(names))]]
    schema += [[(1, "i32", t), (3, "i32", 1), (4, "bin", n)] for n, t in names]
    rgs = []
    for k in range(20):  # >= 15 list elements uses the long list header
        rgs.append([(1, "list", ("struct", [col(n, t, 4 + 4000 * k + 1000 * j, 900, 1200, dico=(j != 1)) for j, (n, t) in enumerate(names)])),
                    (2, "i64", 4000), (3, "i64", 1000)])
    meta = t_struct([(1, "i32", 2), (2, "list", ("struct", schema)), (3, "i64", 20000), (4, "list", ("struct", rgs)),
                     (6, "bin", b"selftest")])
    tail = b"junk" + meta + struct.pack("<I", len(meta)) + b"PAR1"
    m = pq.read_footer(tail)
    assert pq.footer_length(tail[-8:]) == len(meta)
    leaves = pq.schema_leaves(m)
    assert leaves["usdc_amount"] == (2, 1) and leaves["market_id"] == (1, 1) and leaves["trade_type"] == (6, 1)
    plan = pq.column_chunks(m, ["usdc_amount", "trade_type"])
    assert len(plan) == 20 and plan[19][0] == 1000
    assert plan[19][1]["trade_type"]["start"] == 4 + 4000 * 19 + 3000  # dictionary page offset wins
    assert plan[0][1]["usdc_amount"]["length"] == 900 and plan[0][1]["usdc_amount"]["codec"] == 6
    try:
        pq.read_footer(tail[:-1] + b"X")
    except pq.ParquetError:
        pass
    else:
        raise AssertionError("footer without magic accepted")
    try:
        pq.column_chunks(m, ["usdc_amount", "size"])
    except pq.ParquetError:
        pass
    else:
        raise AssertionError("missing column accepted")


def main():
    test_rle()
    test_chunks()
    test_footer()
    print("selftest_lighterpq=ok")


if __name__ == "__main__":
    main()
