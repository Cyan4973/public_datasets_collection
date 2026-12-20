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

Extended for canonical_beacon_block_withdrawal (withdrawals_cases()): a file shaped like the
Xatu export (parquet-cpp, ZSTD, encodings [0, 3, 8]) with REQUIRED INT32 (unsigned logical
type) slot and withdrawal_index columns, including values >= 2^31 that the reader returns
signed and the caller masks, and a FIXED_LEN_BYTE_ARRAY(16) withdrawal_amount column
(ClickHouse UInt128, little-endian) whose low 8 bytes carry the uint64 gwei value. The
dictionary + PLAIN fallback page mix seen on real data must round-trip exactly; the
recipe's own uint128 -> uint64 conversion (withdrawals.u128_to_u64) must accept values up to
2^64-1 and reject any non-zero high byte and any non-16-byte value.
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


def withdrawals_cases() -> int:
    """canonical_beacon_block_withdrawal shapes: unsigned INT32 slot/index + FLBA(16) UInt128 amount."""
    import withdrawals as wd  # the recipe module (pure functions only, no I/O at import)

    rng = random.Random(7251)
    n = 1601
    slots, widx, amounts = [], [], []
    base_slot, base_idx = 2**31 - 40, 2**31 - 800  # cross the signed INT32 boundary
    for i in range(n):
        slots.append(base_slot + i // 16)
        widx.append(base_idx + i)
        r = rng.random()
        if r < 0.9:
            amounts.append(rng.randrange(17_000_000, 19_500_000))
        elif r < 0.97:
            amounts.append(rng.randrange(32_000_000_000, 32_100_000_000))
        else:
            amounts.append(rng.choice([1, 61_593, 2**32 - 1, 2**32, 2**63 + 11, 2**64 - 1]))
    # row order inside a slot is shuffled in the real files
    order = list(range(n))
    for s in range(0, n, 16):
        blk = order[s : s + 16]
        rng.shuffle(blk)
        order[s : s + 16] = blk
    s_rows = [slots[i] for i in order]
    w_rows = [widx[i] for i in order]
    a_rows = [amounts[i].to_bytes(16, "little") for i in order]

    def signed32(v):
        return v - 2**32 if v >= 2**31 else v

    cols = [("slot", pq.INT32, [signed32(v) for v in s_rows], None),
            ("withdrawal_index", pq.INT32, [signed32(v) for v in w_rows], None),
            ("withdrawal_amount", pq.FLBA, a_rows, 16)]
    stats: dict = {}
    for name, ptype, vals, tl in cols:
        ch = build_chunk(ptype, vals, rng)
        col = {"path": name, "type": ptype, "codec": 6, "num_values": n, "compressed": len(ch), "null_count": 0}
        el = {1: ptype, 3: 0, 4: name.encode()}
        if tl:
            el[2] = tl
        got = pq.read_chunk(ch, col, el, stats)
        if got != vals:
            print(f"selftest FAIL: withdrawal column {name} decoded differently", file=sys.stderr)
            return 1
        if name == "slot":
            if [v & 0xFFFFFFFF for v in got] != s_rows:
                print("selftest FAIL: unsigned slot mask", file=sys.stderr)
                return 1
        elif name == "withdrawal_index":
            if [v & 0xFFFFFFFF for v in got] != w_rows:
                print("selftest FAIL: unsigned index mask", file=sys.stderr)
                return 1
        else:
            if [wd.u128_to_u64(v) for v in got] != [amounts[i] for i in order]:
                print("selftest FAIL: UInt128 -> uint64 conversion", file=sys.stderr)
                return 1
    # the recipe's ordering: sort by withdrawal_index restores the sweep order
    rows = sorted(zip([v for v in w_rows], s_rows, [wd.u128_to_u64(v) for v in a_rows]))
    if [r[2] for r in rows] != amounts or [r[1] for r in rows] != slots:
        print("selftest FAIL: sort by withdrawal_index does not restore the sweep order", file=sys.stderr)
        return 1
    rejected = 0
    for bad in ((2**64).to_bytes(16, "little"), (1 + (1 << 120)).to_bytes(16, "little"),
                (5).to_bytes(16, "big"), b"\x01" * 15, b"\x01" * 17):
        try:
            wd.u128_to_u64(bad)
        except ValueError:
            rejected += 1
            continue
        print(f"selftest FAIL: bad UInt128 {bad.hex()} accepted", file=sys.stderr)
        return 1
    print(f"selftest_withdrawals=ok rows={n} pages={stats} rejected_u128={rejected}")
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
    return rc or withdrawals_cases()


if __name__ == "__main__":
    raise SystemExit(main())
