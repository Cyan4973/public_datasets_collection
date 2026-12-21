"""Synthetic self-test of cesnet_pq.py / cesnet_ppi.py (no network, no downloaded data).

Builds a tiny parquet file with the CESNET-QUICEXT-25 shapes: an OPTIONAL LIST of
OPTIONAL FLOAT (ppi_ipt: max rep 1, max def 3) and an OPTIONAL INT32 (ppi_len: max
def 1), ZSTD pages with a PLAIN dictionary page, RLE_DICTIONARY data pages whose
levels and indices use both bit-packed and RLE runs, PLAIN fallback pages, DATA_PAGE
v1 and v2. FLOAT leaves are written as binary32 bit patterns (both +0.0 and -0.0
appear). Checks that the reader returns exactly the original bit patterns and flow
boundaries, that the uint16 conversion maps +-0.0 to 0 and integers exactly (0..65535),
and that the validators reject NaN, inf, negative, non-integer and >65535 values (with
and without footer statistics), empty lists, null lists, null elements, ppi_len
mismatches, ppi_len > 30 and corrupted chunks. Exits non-zero on any failure.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cesnet_pq as pq  # noqa: E402
import cesnet_ppi as cp  # noqa: E402
from compression import zstd  # noqa: E402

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


def rle_hybrid(vals, bw, mode) -> bytes:
    """'rle': runs of equal values; 'bp': one bit-packed run; 'mix': bp then rle halves."""
    if mode == "mix":
        h = (len(vals) // 2) // 8 * 8
        return rle_hybrid(vals[:h], bw, "bp") + rle_hybrid(vals[h:], bw, "rle") if h else rle_hybrid(vals, bw, "rle")
    out = bytearray()
    if mode == "rle":
        i = 0
        while i < len(vals):
            j = i
            while j < len(vals) and vals[j] == vals[i]:
                j += 1
            out += uvarint((j - i) << 1) + vals[i].to_bytes((bw + 7) // 8, "little")
            i = j
        return bytes(out)
    padded = list(vals) + [0] * (-len(vals) % 8)
    out += uvarint(((len(padded) // 8) << 1) | 1)
    for g in range(0, len(padded), 8):
        acc = 0
        for k, x in enumerate(padded[g : g + 8]):
            acc |= x << (k * bw)
        out += acc.to_bytes(bw, "little")
    return bytes(out)


def levels_for(rows, max_def):
    """rows: list of lists (None = null list, None element = null element) -> reps, defs, leaves."""
    reps, defs, leaves = [], [], []
    for row in rows:
        if row is None:
            reps.append(0); defs.append(0)
            continue
        if not row:
            reps.append(0); defs.append(1)
            continue
        for k, v in enumerate(row):
            reps.append(0 if k == 0 else 1)
            if v is None:
                defs.append(2)
            else:
                defs.append(max_def)
                leaves.append(v)
    return reps, defs, leaves


def encode_values(leaves, enc, dict_pos, bw, mode, code="i"):
    if enc == 0:
        return struct.pack(f"<{len(leaves)}{code}", *leaves)
    return bytes([bw]) + rle_hybrid([dict_pos[v] for v in leaves], bw, mode)


def page_v1(n, enc, levels_blob, values_blob):
    body = levels_blob + values_blob
    comp = zstd.compress(body)
    hdr = [(1, I32, n), (2, I32, enc), (3, I32, 3), (4, I32, 3)]
    return enc_struct([(1, I32, 0), (2, I32, len(body)), (3, I32, len(comp)), (5, STRUCT, hdr)]) + comp


def page_v2(n, nulls, nrows, enc, rep_blob, def_blob, values_blob):
    comp = zstd.compress(values_blob)
    hdr = [(1, I32, n), (2, I32, nulls), (3, I32, nrows), (4, I32, enc), (5, I32, len(def_blob)),
           (6, I32, len(rep_blob)), (7, "bool", True)]
    unc = len(rep_blob) + len(def_blob) + len(values_blob)
    tot = len(rep_blob) + len(def_blob) + len(comp)
    return enc_struct([(1, I32, 3), (2, I32, unc), (3, I32, tot), (8, STRUCT, hdr)]) + rep_blob + def_blob + comp


def build_chunk(rows, max_rep, max_def, code="i"):
    """Dictionary page, v1 dict (bp), v1 dict (rle), v1 plain, v2 dict (mix), v2 plain pages."""
    if max_rep:
        _, _, all_leaves = levels_for(rows, max_def)
    else:
        all_leaves = [v for v in rows if v is not None]
    dictionary = sorted(set(all_leaves))
    pos = {v: i for i, v in enumerate(dictionary)}
    bw = max(1, (len(dictionary) - 1).bit_length())
    dbody = struct.pack(f"<{len(dictionary)}{code}", *dictionary)
    dcomp = zstd.compress(dbody)
    chunk = enc_struct([(1, I32, 2), (2, I32, len(dbody)), (3, I32, len(dcomp)),
                        (7, STRUCT, [(1, I32, len(dictionary)), (2, I32, 0)])]) + dcomp
    n = len(rows)
    cuts = [0, n // 5, 2 * n // 5, 3 * n // 5, 4 * n // 5, n]
    kinds = [("v1", 8, "bp"), ("v1", 8, "rle"), ("v1", 0, None), ("v2", 8, "mix"), ("v2", 0, None)]
    nlevels = 0
    for (kind, enc, mode), lo, hi in zip(kinds, cuts, cuts[1:]):
        part = rows[lo:hi]
        if max_rep:
            reps, defs, leaves = levels_for(part, max_def)
        else:
            reps = []
            defs = [0 if v is None else 1 for v in part]
            leaves = [v for v in part if v is not None]
        nl = len(defs)
        nlevels += nl
        rmode = mode or "bp"
        rep_blob = rle_hybrid(reps, max_rep.bit_length(), rmode) if max_rep else b""
        def_blob = rle_hybrid(defs, max_def.bit_length(), "rle")
        vals = encode_values(leaves, enc, pos, bw, mode or "bp", code)
        if kind == "v1":
            lv = b""
            if max_rep:
                lv += struct.pack("<I", len(rep_blob)) + rep_blob
            lv += struct.pack("<I", len(def_blob)) + def_blob
            chunk += page_v1(nl, enc, lv, vals)
        else:
            chunk += page_v2(nl, nl - len(leaves), len(part), enc, rep_blob, def_blob, vals)
    return chunk, nlevels


def fbits(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0]


def make_file(flows, ipt_override=None, with_stats=True, len_override=None):
    """flows: lists of binary32 bit patterns; returns parquet bytes with ppi_ipt (FLOAT) + ppi_len."""
    ipt_rows = ipt_override if ipt_override is not None else flows
    len_rows = len_override if len_override is not None else [len(f) for f in flows]
    body = bytearray(b"PAR1")
    metas = []
    for path, rows, mr, md, ptype, code in ((["ppi_ipt", "list", "element"], ipt_rows, 1, 3, 4, "I"),
                                             (["ppi_len"], len_rows, 0, 1, 1, "i")):
        ch, nl = build_chunk(rows, mr, md, code)
        start = len(body)
        body += ch
        st = []
        if mr and with_stats:
            fl = [struct.unpack("<f", struct.pack("<I", v))[0] for r in rows if r for v in r if v is not None]
            st = [(3, I64, 0), (5, BIN, struct.pack("<f", max(fl))), (6, BIN, struct.pack("<f", min(fl)))]
        md_ = [(1, I32, ptype), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [p.encode() for p in path])),
               (4, I32, 6), (5, I64, nl), (6, I64, len(ch) * 3), (7, I64, len(ch)), (9, I64, start + 1),
               (11, I64, start)]
        if st:
            md_.append((12, STRUCT, st))
        metas.append([(2, I64, start), (3, STRUCT, md_)])
    n = len(flows)
    schema = [
        [(4, BIN, b"schema"), (5, I32, 2)],
        [(3, I32, 1), (4, BIN, b"ppi_ipt"), (5, I32, 1), (6, I32, 3)],
        [(3, I32, 2), (4, BIN, b"list"), (5, I32, 1)],
        [(1, I32, 4), (3, I32, 1), (4, BIN, b"element")],
        [(1, I32, 1), (3, I32, 1), (4, BIN, b"ppi_len")],
    ]
    rg = [(1, LIST, (STRUCT, metas)), (2, I64, len(body)), (3, I64, n)]
    meta = enc_struct([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, n), (4, LIST, (STRUCT, [rg]))])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body)


def decode(blob):
    ml = pq.footer_length(blob[-8:])
    meta = pq.parse_footer(blob[-8 - ml :])
    cp.plan(meta, len(blob))
    leaves = pq.leaf_levels(meta)
    rg = pq.row_groups(meta)[0]
    sc, lc = rg["columns"][cp.PPI_COL], rg["columns"][cp.LEN_COL]
    stats: dict = {}
    vals, lens, bits, extra = cp.decode_rowgroup(blob[sc["start"] : sc["start"] + sc["compressed"]],
                                                 blob[lc["start"] : lc["start"] + lc["compressed"]],
                                                 rg, leaves, stats)
    return vals, lens, bits, extra, stats


def expect_fail(label, fn):
    try:
        fn()
    except (cp.CheckError, pq.ParquetError):
        return True
    print(f"selftest FAIL: {label} was accepted", file=sys.stderr)
    return False


def main() -> int:
    rng = random.Random(20261221)
    NZ = fbits(-0.0)
    common = [0, 0, 0, 0, 1, 2, 3, 5, 8, 13, 21, 34, 40, 255, 256, 1000, 30000, 64999, 65535]
    flows = []
    for _ in range(1203):
        k = rng.randrange(1, 31)
        ms = [0] + [rng.choice(common) if rng.random() < 0.7 else rng.randrange(0, 65536) for _ in range(k - 1)]
        flows.append([NZ if (v == 0 and rng.random() < 0.3) else fbits(float(v)) for v in ms])
    flows[5] = [fbits(7.0)] * 30  # long constant row -> RLE runs
    blob = make_file(flows)
    vals, lens, bits, extra, stats = decode(blob)
    want_bits = [v for f in flows for v in f]
    want_ms = [int(struct.unpack("<f", struct.pack("<I", v))[0]) for v in want_bits]
    if list(bits) != want_bits or lens != [len(f) for f in flows]:
        print("selftest FAIL: decoded bit patterns or flow lengths differ", file=sys.stderr)
        return 1
    if list(vals) != want_ms or vals.typecode != "H":
        print("selftest FAIL: uint16 ms conversion differs", file=sys.stderr)
        return 1
    if extra["neg_zero_values"] != want_bits.count(NZ) or extra["neg_zero_values"] == 0:
        print(f"selftest FAIL: -0.0 count {extra['neg_zero_values']} != {want_bits.count(NZ)}", file=sys.stderr)
        return 1
    if extra["first_ipt_nonzero_flows"] != 1:  # only flows[5] starts with 7
        print(f"selftest FAIL: first_ipt_nonzero_flows {extra['first_ipt_nonzero_flows']} != 1", file=sys.stderr)
        return 1
    need = {"dictionary": 2, "v1_dict": 4, "v1_plain": 2, "v2_dict": 2, "v2_plain": 2}
    for k, v in need.items():
        if stats.get(k) != v:
            print(f"selftest FAIL: page kind {k} count {stats.get(k)} != {v}: {stats}", file=sys.stderr)
            return 1
    if cp.u16_bytes(vals) != struct.pack(f"<{len(vals)}H", *vals):
        print("selftest FAIL: u16 little-endian packing", file=sys.stderr)
        return 1
    ok = True
    for label, badbits in (("non-integer 1.5", fbits(1.5)), ("NaN", 0x7FC00000), ("+inf", 0x7F800000),
                           ("negative -1.0", fbits(-1.0)), ("65536.0", fbits(65536.0)),
                           ("tiny denormal", 0x00000001), ("-denormal", 0x80000001)):
        for with_stats in (True, False):
            bad = [list(f) for f in flows]
            bad[10][-1] = badbits
            ok &= expect_fail(f"{label} (stats={with_stats})",
                              lambda b=bad, w=with_stats: decode(make_file(flows, b, w)))
    bad = [list(f) for f in flows]
    bad[12] = []
    ok &= expect_fail("empty PPI list", lambda: decode(make_file(flows, bad)))
    bad = [list(f) for f in flows]
    bad[13] = None
    ok &= expect_fail("null PPI list", lambda: decode(make_file(flows, bad)))
    bad = [list(f) for f in flows]
    bad[14] = bad[14][:1] + [None] + bad[14][1:]
    ok &= expect_fail("null PPI element", lambda: decode(make_file(flows, bad)))
    bad = [list(f) for f in flows]
    if len(bad[15]) > 1:
        bad[16] = bad[16] + [bad[15].pop()]
    else:
        bad[16] = bad[16] + [fbits(100.0)]
        bad[15] = bad[15] + [fbits(100.0)]
        bad[15].pop(0)
    ok &= expect_fail("flow boundary shifted vs ppi_len", lambda: decode(make_file(flows, bad)))
    long_flows = [list(f) for f in flows]
    long_flows[20] = [fbits(1.0)] * 31
    ok &= expect_fail("ppi_len 31", lambda: decode(make_file(long_flows)))
    # Structural corruption must be caught. (A flipped mantissa bit inside a ZSTD literal can turn
    # one integer-valued float into another, so value-level corruption is not detectable in
    # general; transport integrity rests on exact-length 206 range responses and the pinned footer.)
    for off in (5, 6, 7):  # first page header of the ppi_ipt chunk (page type / sizes)
        corrupt = bytearray(blob)
        corrupt[off] ^= 0x5A
        ok &= expect_fail(f"corrupted page header byte {off}", lambda c=corrupt: decode(bytes(c)))
    sc = pq.row_groups(pq.parse_footer(blob[-8 - pq.footer_length(blob[-8:]):]))[0]["columns"][cp.PPI_COL]
    corrupt = bytearray(blob)
    corrupt[sc["start"] + sc["compressed"] - 3] ^= 0xFF  # tail of the last ZSTD frame
    ok &= expect_fail("corrupted last ZSTD frame", lambda: decode(bytes(corrupt)))
    if not ok:
        return 1
    print(f"selftest_cesnet_pq=ok flows={len(flows)} values={len(vals)} neg_zero={extra['neg_zero_values']} "
          f"pages={stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
