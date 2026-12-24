"""Synthetic self-test of xatu_pq.py and mempool_gp.py (no network, no downloaded data).

Writes a tiny Thrift-compact FileMetaData plus ZSTD-compressed column chunks with
the page shapes seen in the Xatu exports (PLAIN dictionary page, RLE_DICTIONARY
data pages with bit-packed and RLE runs, PLAIN fallback pages, DATA_PAGE v1 and
v2) for INT32, BYTE_ARRAY (sentry names) and FIXED_LEN_BYTE_ARRAY(16) (UInt128
gas_price, little-endian, including one value with a nonzero upper half), then
checks that the reader returns exactly the original values and that the build
and verify keep-paths of mempool_gp.py select the same Amsterdam-sentry values.
Exits non-zero on any mismatch.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402
from compression import zstd  # noqa: E402

# ----------------------------------------------------- thrift compact writer --

I32, I64, BIN, LIST, STRUCT, TRUE, FALSE = 5, 6, 8, 9, 12, 1, 2


def uvarint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n: int) -> bytes:
    return uvarint((n << 1) ^ (n >> 63))


def enc_value(t, v) -> bytes:
    if t in (I32, I64):
        return zz(v)
    if t == BIN:
        return uvarint(len(v)) + v
    if t == STRUCT:
        return enc_struct(v)
    if t == LIST:
        et, items = v
        n = len(items)
        head = bytes([(n << 4) | et]) if n < 15 else bytes([0xF0 | et]) + uvarint(n)
        return head + b"".join(enc_value(et, x) for x in items)
    raise AssertionError(t)


def enc_struct(fields) -> bytes:
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        if t == "bool":
            t, v = (TRUE if v else FALSE), None
        delta = fid - last
        assert 0 < delta < 16
        out.append((delta << 4) | t)
        if v is not None:
            out += enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


# ------------------------------------------------------------ page writers --


def plain(ptype, vals) -> bytes:
    if ptype == pq.INT32:
        return struct.pack(f"<{len(vals)}i", *vals)
    if ptype == pq.INT64:
        return struct.pack(f"<{len(vals)}q", *vals)
    if ptype == pq.FLBA:
        return b"".join(vals)
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def rle_hybrid(idx, bw, mode) -> bytes:
    """Encode indices with either all bit-packed groups or RLE runs (mode 'bp' / 'rle')."""
    out = bytearray()
    if mode == "rle":
        i = 0
        while i < len(idx):
            j = i
            while j < len(idx) and idx[j] == idx[i]:
                j += 1
            out += uvarint((j - i) << 1) + idx[i].to_bytes((bw + 7) // 8, "little")
            i = j
        return bytes(out)
    padded = idx + [0] * (-len(idx) % 8)
    out += uvarint(((len(padded) // 8) << 1) | 1)
    for g in range(0, len(padded), 8):
        acc = 0
        for k, x in enumerate(padded[g : g + 8]):
            acc |= x << (k * bw)
        out += acc.to_bytes(bw, "little")
    return bytes(out)


def page(ptype_code, body, header_field, header):
    comp = zstd.compress(body)
    ph = enc_struct([(1, I32, ptype_code), (2, I32, len(body)), (3, I32, len(comp)), (header_field, STRUCT, header)])
    return ph + comp


def data_page_v2(nvals, enc, body):
    comp = zstd.compress(body)
    hdr = [(1, I32, nvals), (2, I32, 0), (3, I32, nvals), (4, I32, enc), (5, I32, 0), (6, I32, 0), (7, "bool", True)]
    ph = enc_struct([(1, I32, 3), (2, I32, len(body)), (3, I32, len(comp)), (8, STRUCT, hdr)])
    return ph + comp


def build_chunk(ptype, vals, rng):
    """Dictionary page + dict pages (bit-packed, RLE, v2) + PLAIN fallback pages (v1, v2)."""
    n = len(vals)
    a, b, c, d = n // 5, 2 * n // 5, 3 * n // 5, 4 * n // 5
    dict_part = vals[:c]
    dictionary = sorted(set(dict_part), key=dict_part.index)
    pos = {v: i for i, v in enumerate(dictionary)}
    bw = max(1, (len(dictionary) - 1).bit_length())
    chunk = page(2, plain(ptype, dictionary), 7, [(1, I32, len(dictionary)), (2, I32, 0)])
    for lo, hi, mode, v2 in ((0, a, "bp", False), (a, b, "rle", False), (b, c, "bp", True)):
        idx = [pos[v] for v in vals[lo:hi]]
        body = bytes([bw]) + rle_hybrid(idx, bw, mode)
        if v2:
            chunk += data_page_v2(hi - lo, 8, body)
        else:
            chunk += page(0, body, 5, [(1, I32, hi - lo), (2, I32, 8), (3, I32, 3), (4, I32, 3)])
    chunk += page(0, plain(ptype, vals[c:d]), 5, [(1, I32, d - c), (2, I32, 0), (3, I32, 3), (4, I32, 3)])
    chunk += data_page_v2(n - d, 0, plain(ptype, vals[d:]))
    return chunk


def main() -> int:
    rng = random.Random(20261224)
    n = 997
    names = [b"xatu-sentry-ams3-xatu-mimicry", b"xatu-sentry-sfo3-xatu-mimicry", b"xatu-sentry-syd1-xatu-mimicry"]
    clients = [rng.choice(names) for _ in range(n)]
    values = [rng.choice([0, 1, 10**9, 12 * 10**9, 5_234_301_699, 2**32 - 1, 2**32, 2**64 - 1,
                          rng.randrange(10**9, 2 * 10**11)]) for _ in range(n)]
    values[7] = 2**64 + 3  # one UInt128 value with a nonzero upper half
    clients[7] = names[0]
    flba = [v.to_bytes(16, "little") for v in values]
    slots = sorted(rng.randrange(0, 40) for _ in range(n))  # INT32 column exercising the statistics path
    columns = [("slot", pq.INT32, slots, None), ("meta_client_name", pq.BYTE_ARRAY, clients, None),
               ("gas_price", pq.FLBA, flba, 16)]

    body = bytearray(b"PAR1")
    chunk_meta = []
    for name, ptype, vals, tl in columns:
        ch = build_chunk(ptype, vals, rng)
        start = len(body)
        body += ch
        chunk_meta.append((name, ptype, start, len(ch), tl))
    schema = [[(4, BIN, b"schema"), (5, I32, len(columns))]]
    for name, ptype, _, _, tl in chunk_meta:
        el = [(1, I32, ptype)]
        if tl:
            el.append((2, I32, tl))
        el += [(3, I32, 0), (4, BIN, name.encode())]
        schema.append(el)
    cc = []
    for name, ptype, start, length, _ in chunk_meta:
        md = [(1, I32, ptype), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [name.encode()])), (4, I32, 6),
              (5, I64, n), (6, I64, length * 3), (7, I64, length), (9, I64, start + 1), (11, I64, start)]
        if name == "slot":
            md.append((12, STRUCT, [(5, BIN, struct.pack("<i", max(slots))), (6, BIN, struct.pack("<i", min(slots)))]))
        cc.append([(2, I64, start), (3, STRUCT, md)])
    rg = [(1, LIST, (STRUCT, cc)), (2, I64, len(body)), (3, I64, n)]
    meta = enc_struct([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, n), (4, LIST, (STRUCT, [rg]))])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    blob = bytes(body)

    ml = pq.footer_length(blob[-8:])
    fmeta = pq.parse_footer(blob[-8 - ml :])
    sch = pq.top_level_schema(fmeta)
    rgs = pq.row_groups(fmeta)
    assert len(rgs) == 1 and rgs[0]["num_rows"] == n, "row group count/rows"
    scol = rgs[0]["columns"]["slot"]
    assert struct.unpack("<i", scol["stat_min"])[0] == min(slots) and struct.unpack("<i", scol["stat_max"])[0] == max(slots)
    stats: dict = {}
    for name, _, vals, _ in columns:
        col = rgs[0]["columns"][name]
        got = pq.read_chunk(blob[col["start"] : col["start"] + col["compressed"]], col, sch[name], stats)
        if got != vals:
            print(f"selftest FAIL: column {name} decoded differently", file=sys.stderr)
            return 1
    decoded = [int.from_bytes(v, "little") for v in flba]
    assert decoded == values and sum(1 for v in flba if any(v[8:])) == 1, "UInt128 round trip"
    # the recipe's two keep-paths (build: int.from_bytes < 2^64; verify: '<QQ' upper half == 0) agree
    import mempool_gp as mg
    groups = [(flba[:500], clients[:500]), (flba[500:], clients[500:])]
    bvals, bover, brows = mg.derive_build(groups, names[0])
    target, vvals, vover = mg.derive_verify(groups)
    want = [v for v, c in zip(values, clients) if c == names[0] and v < 2**64]
    assert target == names[0] and bvals == vvals == want and bover == vover == 1 and brows == n, "keep paths"
    expect = {"dictionary": 1, "v1_dict": 2, "v2_dict": 1, "v1_plain": 1, "v2_plain": 1}
    for need, per_col in expect.items():
        assert stats.get(need, 0) == per_col * len(columns), f"page kind {need} not exercised: {stats}"
    # corrupted chunk must be rejected
    col = rgs[0]["columns"]["gas_price"]
    bad = bytearray(blob[col["start"] : col["start"] + col["compressed"]])
    bad[-3] ^= 0xFF
    try:
        pq.read_chunk(bytes(bad), col, sch["gas_price"])
    except Exception:
        pass
    else:
        print("selftest FAIL: corrupted chunk accepted", file=sys.stderr)
        return 1
    print(f"selftest_xatu_pq=ok columns={len(columns)} rows={n} pages={stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
