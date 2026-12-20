"""Synthetic self-test of xatu_pq.py (no network, no downloaded data).

Writes a tiny Thrift-compact FileMetaData plus ZSTD-compressed column chunks with
the page shapes seen in the Xatu exports (PLAIN dictionary page, RLE_DICTIONARY
data pages with bit-packed and RLE runs, PLAIN fallback pages, DATA_PAGE v1 and
v2) for INT32, INT64, BYTE_ARRAY and FIXED_LEN_BYTE_ARRAY(32), then checks that
the reader returns exactly the original values. Exits non-zero on any mismatch.

Copied from datasets/xatu_mev_relay_builder_bid_value_wei_u64 and extended for the
OPTIONAL (Nullable) columns of canonical_execution_block (base_fee_per_gas):
an OPTIONAL INT64 chunk shaped like ClickHouse's output (PLAIN dictionary page,
DATA_PAGE v1 with a length-prefixed RLE definition-level section, encodings [3, 0, 8])
plus a v2 page with a header-sized definition-level section, using both bit-packed
and RLE level runs, must decode exactly; any null (definition level 0 in a v1 RLE,
v1 bit-packed or v2 level section, or a non-zero footer null_count) and a REPEATED
column must be rejected.

Copied (with xatu_pq.py unchanged) from datasets/xatu_beacon_withdrawal_amount_gwei_u64, whose
withdrawal-specific cases are replaced here by usdc_cases() for canonical_execution_erc20_transfers:
a ClickHouse-v24.2-shaped file (encodings [0, 8], ZSTD) with an unsigned INT32 updated_date_time,
INT64 block_number / log_index, a dictionary-encoded BYTE_ARRAY erc20 address and a
FIXED_LEN_BYTE_ARRAY(32) value (ClickHouse UInt256, little-endian, values up to 2^200 for other
tokens) must round-trip exactly. The recipe's usdc.select_usdc must then de-duplicate on
(block_number, log_index) keeping the newest updated_date_time (an older row with a different value,
an identical duplicate and an older non-USDC row are planted), keep only the exact lowercase USDC
address, and restore (block_number, log_index) order from shuffled rows; usdc.derive_verify must
agree. usdc.u256_to_u64 must accept 2^64-1 and reject 2^64, any non-zero high byte, big-endian
encodings and non-32-byte values; a USDC value >= 2^64, a case-variant USDC address and conflicting
duplicates with the same updated_date_time must abort.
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


def def_levels(levels, mode) -> bytes:
    return rle_hybrid(levels, 1, mode)


def build_optional_chunk(vals, levels_v1a, levels_v1b, levels_v2):
    """OPTIONAL INT64: dictionary page + v1 dict pages with def levels (RLE / bit-packed) + v2 page."""
    n = len(vals)
    a, b = n // 3, 2 * n // 3
    dictionary = sorted(set(vals), key=vals.index)
    pos = {v: i for i, v in enumerate(dictionary)}
    bw = max(1, (len(dictionary) - 1).bit_length())
    chunk = page(2, plain(pq.INT64, dictionary), 7, [(1, I32, len(dictionary)), (2, I32, 0)])
    for lo, hi, lv, mode in ((0, a, levels_v1a, "rle"), (a, b, levels_v1b, "bp")):
        dl = def_levels(lv, mode)
        nonnull = [v for v, lev in zip(vals[lo:hi], lv) if lev == 1]
        body = struct.pack("<I", len(dl)) + dl + bytes([bw]) + rle_hybrid([pos[v] for v in nonnull], bw, "bp")
        chunk += page(0, body, 5, [(1, I32, hi - lo), (2, I32, 8), (3, I32, 3), (4, I32, 3)])
    # v2: levels are stored uncompressed before the compressed values
    dl = def_levels(levels_v2, "bp")
    nonnull = [v for v, lev in zip(vals[b:], levels_v2) if lev == 1]
    vbody = bytes([bw]) + rle_hybrid([pos[v] for v in nonnull], bw, "rle")
    comp = zstd.compress(vbody)
    nn = sum(1 for lev in levels_v2 if lev == 0)
    hdr = [(1, I32, n - b), (2, I32, nn), (3, I32, n - b), (4, I32, 8), (5, I32, len(dl)), (6, I32, 0),
           (7, "bool", True)]
    ph = enc_struct([(1, I32, 3), (2, I32, len(dl) + len(vbody)), (3, I32, len(dl) + len(comp)), (8, STRUCT, hdr)])
    chunk += ph + dl + comp
    return chunk


def optional_cases() -> int:
    rng = random.Random(1559)
    n = 1000
    vals = [1_000_000_000]
    for _ in range(n - 1):
        vals.append(max(8, vals[-1] + rng.randint(-vals[-1] // 8, vals[-1] // 8)))
    a, b = n // 3, 2 * n // 3
    el = {1: pq.INT64, 3: 1, 4: b"base_fee_per_gas"}

    def col_for(ch, null_count=0):
        return {"path": "base_fee_per_gas", "type": pq.INT64, "codec": 6, "num_values": n,
                "compressed": len(ch), "null_count": null_count}

    good = build_optional_chunk(vals, [1] * a, [1] * (b - a), [1] * (n - b))
    st: dict = {}
    got = pq.read_chunk(good, col_for(good), el, st)
    if got != vals:
        print("selftest FAIL: OPTIONAL column decoded differently", file=sys.stderr)
        return 1
    if st != {"dictionary": 1, "v1_dict": 2, "v2_dict": 1}:
        print(f"selftest FAIL: OPTIONAL page kinds not exercised: {st}", file=sys.stderr)
        return 1
    rejected = 0
    for where in ("v1_rle", "v1_bp", "v2"):
        la, lb, lc = [1] * a, [1] * (b - a), [1] * (n - b)
        {"v1_rle": la, "v1_bp": lb, "v2": lc}[where][17] = 0
        bad = build_optional_chunk(vals, la, lb, lc)
        try:
            pq.read_chunk(bad, col_for(bad), el)
        except pq.ParquetError:
            rejected += 1
            continue
        print(f"selftest FAIL: null in {where} page accepted", file=sys.stderr)
        return 1
    try:
        pq.read_chunk(good, col_for(good, null_count=3), el)
    except pq.ParquetError:
        rejected += 1
    else:
        print("selftest FAIL: footer null_count > 0 accepted", file=sys.stderr)
        return 1
    try:
        pq.read_chunk(good, col_for(good), {1: pq.INT64, 3: 2, 4: b"x"})
    except pq.ParquetError:
        rejected += 1
    else:
        print("selftest FAIL: REPEATED column accepted", file=sys.stderr)
        return 1
    print(f"selftest_optional=ok rows={n} pages={st} rejected_cases={rejected}")
    return 0


def usdc_cases() -> int:
    """canonical_execution_erc20_transfers shapes + the recipe's selection / narrowing / dedup."""
    import usdc  # the recipe module (pure functions only, no I/O at import)

    rng = random.Random(20261220)
    chunk = 21_000_000
    usdc_addr = usdc.USDC
    others = [b"0xdac17f958d2ee523a2206206994597c13d831ec7", b"0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"]
    rows = []  # (updated_seconds, block, log_index, erc20, value_int)
    for b in range(chunk, chunk + 1000):
        nlog = rng.randrange(1, 6)
        for li in sorted(rng.sample(range(400), nlog)):
            if rng.random() < 0.4:
                r = rng.random()
                v = (rng.choice([1, 5, 10, 100, 2500]) * 1_000_000 if r < 0.3 else
                     rng.choice([0, 1, 2**32, 2**64 - 1]) if r < 0.33 else rng.randrange(1, 10**14))
                rows.append((1_729_475_602, b, li, usdc_addr, v))
            else:
                rows.append((1_729_475_602, b, li, rng.choice(others), rng.randrange(0, 2**200)))
    expected = [(b, li, v) for _, b, li, e, v in rows if e == usdc_addr]
    # duplicates as a ReplacingMergeTree export may hold them: an older row with a different value
    # (must lose), an identical duplicate (dropped), and an older non-USDC row under a USDC key
    usdc_idx = [i for i, r in enumerate(rows) if r[3] == usdc_addr]
    i1, i2, i3 = usdc_idx[3], usdc_idx[10], usdc_idx[20]
    rows.append((rows[i1][0] - 60, rows[i1][1], rows[i1][2], usdc_addr, 123_456_789))
    rows.append(rows[i2])
    rows.append((rows[i3][0] - 5, rows[i3][1], rows[i3][2], others[0], 2**100))
    rng.shuffle(rows)  # file order inside a chunk is not (block, log_index) order
    n = len(rows)

    def u32s(v):
        return v - 2**32 if v >= 2**31 else v

    cols_src = [("updated_date_time", pq.INT32, [u32s(r[0]) for r in rows], None),
                ("block_number", pq.INT64, [r[1] for r in rows], None),
                ("log_index", pq.INT64, [r[2] for r in rows], None),
                ("erc20", pq.BYTE_ARRAY, [r[3] for r in rows], None),
                ("value", pq.FLBA, [r[4].to_bytes(32, "little") for r in rows], 32)]
    stats: dict = {}
    decoded = {}
    for name, ptype, vals, tl in cols_src:
        ch = build_chunk(ptype, vals, rng)
        col = {"path": name, "type": ptype, "codec": 6, "num_values": n, "compressed": len(ch), "null_count": 0}
        el = {1: ptype, 3: 0, 4: name.encode()}
        if tl:
            el[2] = tl
        got = pq.read_chunk(ch, col, el, stats)
        if got != vals:
            print(f"selftest FAIL: erc20 column {name} decoded differently", file=sys.stderr)
            return 1
        decoded[name] = got
    decoded["updated_date_time"] = [(v & 0xFFFFFFFF) * 1000 for v in decoded["updated_date_time"]]
    sel, st = usdc.select_usdc(decoded, chunk)
    if sel != expected:
        print("selftest FAIL: select_usdc does not restore the deduplicated (block, log_index) USDC sequence",
              file=sys.stderr)
        return 1
    if (st["duplicate_keys"], st["duplicate_rows_dropped"], st["duplicate_usdc_rows_dropped"],
            st["duplicate_keys_with_differing_content"]) != (3, 3, 2, 2):
        print(f"selftest FAIL: dedup counters {st}", file=sys.stderr)
        return 1
    vv, dup = usdc.derive_verify(decoded, chunk)
    if vv != [v for _, _, v in expected] or dup != 3:
        print("selftest FAIL: verify path disagrees with build path", file=sys.stderr)
        return 1
    rejected = 0
    for bad in ((2**64).to_bytes(32, "little"), (5 + (1 << 255)).to_bytes(32, "little"),
                (5).to_bytes(32, "big"), b"\x01" * 31, b"\x01" * 33):
        try:
            usdc.u256_to_u64(bad)
        except ValueError:
            rejected += 1
            continue
        print(f"selftest FAIL: bad UInt256 {bad.hex()} accepted", file=sys.stderr)
        return 1
    if usdc.u256_to_u64((2**64 - 1).to_bytes(32, "little")) != 2**64 - 1:
        print("selftest FAIL: 2^64-1 not accepted", file=sys.stderr)
        return 1
    # fatal cases: a USDC value >= 2^64, a case-variant USDC address, conflicting same-time duplicates
    j = decoded["erc20"].index(usdc_addr)
    for mutate in ("overflow", "case", "conflict"):
        d = {k: list(v) for k, v in decoded.items()}
        if mutate == "overflow":
            d["value"][j] = (2**64).to_bytes(32, "little")
        elif mutate == "case":
            d["erc20"][j] = usdc_addr.upper().replace(b"0X", b"0x")
        else:
            for k in d:
                d[k].append(d[k][j])
            d["value"][-1] = (7).to_bytes(32, "little")
        try:
            usdc.select_usdc(d, chunk)
        except SystemExit:
            rejected += 1
            continue
        print(f"selftest FAIL: {mutate} case accepted", file=sys.stderr)
        return 1
    print(f"selftest_usdc=ok rows={n} usdc={len(sel)} pages={stats} rejected_cases={rejected}")
    return 0


def main() -> int:
    rng = random.Random(20261215)
    n = 997
    slots = sorted(rng.randrange(11_000_000, 11_000_040) for _ in range(n))
    ts = [1_748_781_995_000 + rng.randrange(0, 12_000) for _ in range(n)]
    relays = [rng.choice([b"Aestus", b"Titan Relay", b"BloXroute Max Profit", b"Flashbots"]) for _ in range(n)]
    values = [rng.choice([0, 1, 2**63 + 5, 2**64 - 1, rng.randrange(10**15, 10**17)]) for _ in range(n)]
    values[7] = 2**64  # one out-of-range UInt256
    flba = [v.to_bytes(32, "little") for v in values]
    columns = [("slot", pq.INT32, slots, None), ("relay_name", pq.BYTE_ARRAY, relays, None),
               ("timestamp_ms", pq.INT64, ts, None), ("value", pq.FLBA, flba, 32)]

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
    assert decoded == values and sum(1 for v in flba if any(v[8:])) == 1, "UInt256 round trip"
    expect = {"dictionary": 1, "v1_dict": 2, "v2_dict": 1, "v1_plain": 1, "v2_plain": 1}
    for need, per_col in expect.items():
        assert stats.get(need, 0) == per_col * len(columns), f"page kind {need} not exercised: {stats}"
    # corrupted chunk must be rejected
    col = rgs[0]["columns"]["value"]
    bad = bytearray(blob[col["start"] : col["start"] + col["compressed"]])
    bad[-3] ^= 0xFF
    try:
        pq.read_chunk(bytes(bad), col, sch["value"])
    except Exception:
        pass
    else:
        print("selftest FAIL: corrupted chunk accepted", file=sys.stderr)
        return 1
    print(f"selftest_xatu_pq=ok columns={len(columns)} rows={n} pages={stats}")
    rc = optional_cases()
    return rc or usdc_cases()


if __name__ == "__main__":
    raise SystemExit(main())
