#!/usr/bin/env python3
"""Self-test for sprpq.py on a synthetic Parquet file written from scratch.

The file mimics the Sapphire Rapids *_core.parquet layout: OPTIONAL INT32
round_id and core, OPTIONAL DOUBLE t, OPTIONAL INT64 (UINT64 logical) C1 and
aperf with nulls. Row group 0 follows the parquet-cpp-arrow 17 style of
waves_core/idle-era files (PLAIN dictionaries, RLE_DICTIONARY and
PLAIN_DICTIONARY pages, dictionary overflow to PLAIN pages, data pages v1 and
v2, ZSTD). Row group 1 follows the parquet-cpp-arrow 21 style of idle_core
(DELTA_BINARY_PACKED integers with several blocks, a partial last block,
unneeded miniblocks with arbitrary width bytes, negative and large deltas,
values above 2**47; BYTE_STREAM_SPLIT doubles; uncompressed and ZSTD pages).
Decoded values must equal the generator's values exactly, and corrupted
inputs must be rejected.

The Thrift writer and RLE/bit-packed encoder are copied from the accepted
datasets/orfeo_hpc_net_interface_cumulative_bytes_recv_u64/scripts/
selftest_orfeopq.py.
"""

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sprpq as P  # noqa: E402
from compression import zstd  # noqa: E402

# ------------------------------------------------------ thrift compact writer


def _uv(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zz(n):
    return _uv((n << 1) ^ (n >> 63))


class S:
    """Thrift struct: list of (field_id, type, value)."""

    def __init__(self, *fields):
        self.fields = fields


I32, I64, BIN, LST, STR, BOOL = 5, 6, 8, 9, 12, 1


def _enc_value(t, v):
    if t in (I32, I64):
        return _zz(v)
    if t == BIN:
        return _uv(len(v)) + v
    if t == STR:
        return _enc_struct(v)
    if t == LST:
        et, items = v
        n = len(items)
        head = bytes([(n << 4) | et]) if n < 15 else bytes([0xF0 | et]) + _uv(n)
        return head + b"".join(_enc_value(et, x) for x in items)
    raise ValueError(t)


def _enc_struct(s):
    out = bytearray()
    last = 0
    for fid, t, v in s.fields:
        if v is None:
            continue
        if t == BOOL:
            tt = 1 if v else 2
            out.append(((fid - last) << 4) | tt)
        else:
            out.append(((fid - last) << 4) | t)
            out += _enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


# ----------------------------------------------------------- level encoding


def rle_encode(values, bw):
    """Mixed encoder: runs of >= 8 equal values become RLE runs, the rest are
    bit-packed in groups of 8 (the last group zero-padded and truncated)."""
    out = bytearray()
    i = 0
    n = len(values)
    bwb = (bw + 7) // 8
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8:
            out += _uv((j - i) << 1)
            out += values[i].to_bytes(bwb, "little") if bwb else b""
            i = j
            continue
        k = i
        while k < n:
            m = k
            while m < n and values[m] == values[k]:
                m += 1
            if m - k >= 8:
                break
            k = m
        # only the final bit-packed run may be padded: round up to whole groups
        k = min(n, i + ((k - i + 7) // 8) * 8)
        chunk = values[i:k]
        groups = (len(chunk) + 7) // 8
        padded = chunk + [0] * (groups * 8 - len(chunk))
        acc = 0
        for idx, v in enumerate(padded):
            acc |= v << (idx * bw)
        out += _uv((groups << 1) | 1)
        nbytes = groups * bw
        raw = acc.to_bytes(nbytes, "little") if nbytes else b""
        if k == n:  # truncate the final group to the bytes actually needed
            raw = raw[: (len(chunk) * bw + 7) // 8]
        out += raw
        i = k
    return bytes(out)


# ------------------------------------------------------------- page writers


def compress(codec, data):
    return zstd.compress(data) if codec == 6 else data


def plain_i64(vals):
    return struct.pack(f"<{len(vals)}q", *vals)


def plain_ba(vals):
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def page(ptype, unc_len, payload, sub_fid, sub):
    hdr = _enc_struct(S((1, I32, ptype), (2, I32, unc_len), (3, I32, len(payload)), (sub_fid, STR, sub)))
    return hdr, hdr + payload


def dict_page(codec, plain_bytes, n):
    payload = compress(codec, plain_bytes)
    hdr, b = page(2, len(plain_bytes), payload, 7, S((1, I32, n), (2, I32, 0)))
    return b, len(hdr) + len(plain_bytes)


def data_v1(codec, rows, enc, body, defs=None):
    levels = b""
    if defs is not None:
        r = rle_encode(defs, 1)
        levels = struct.pack("<I", len(r)) + r
    raw = levels + body
    payload = compress(codec, raw)
    hdr, b = page(0, len(raw), payload, 5, S((1, I32, rows), (2, I32, enc), (3, I32, 3), (4, I32, 3)))
    return b, len(hdr) + len(raw)


def data_v2(codec, rows, enc, body, defs=None):
    levels = rle_encode(defs, 1) if defs is not None else b""
    nulls = (len(defs) - sum(defs)) if defs is not None else 0
    payload = levels + compress(codec, body)
    unc = len(levels) + len(body)
    hdr, b = page(3, unc, payload, 8, S((1, I32, rows), (2, I32, nulls), (3, I32, rows), (4, I32, enc),
                                         (5, I32, len(levels)), (6, I32, 0), (7, BOOL, True)))
    return b, len(hdr) + unc


def dict_indices(idx, nd):
    bw = max(1, (nd - 1).bit_length())
    return bytes([bw]) + rle_encode(idx, bw)


# ------------------------------------------------------- arrow-21 encodings


def plain_i32(vals):
    return struct.pack(f"<{len(vals)}i", *vals)


def plain_f64(vals):
    return struct.pack(f"<{len(vals)}d", *vals)


def dbp_encode(vals, bits, rng, block=128, nmini=4):
    """DELTA_BINARY_PACKED encoder (spec reference layout)."""
    wrap = 1 << bits
    half = 1 << (bits - 1)

    def signed(x):
        x %= wrap
        return x - wrap if x >= half else x

    out = bytearray(_uv(block) + _uv(nmini) + _uv(len(vals)))
    out += _zz(vals[0] if vals else 0)
    deltas = [signed(b - a) for a, b in zip(vals, vals[1:])]
    per = block // nmini
    for b0 in range(0, len(deltas), block):
        bd = deltas[b0 : b0 + block]
        md = min(bd)
        adj = [d - md for d in bd]
        out += _zz(md)
        widths = []
        bodies = []
        for m in range(nmini):
            mv = adj[m * per : (m + 1) * per]
            if not mv:
                widths.append(rng.randrange(256))  # unneeded: arbitrary width byte
                continue
            bw = max(mv).bit_length()
            widths.append(bw)
            mv = mv + [0] * (per - len(mv))
            acc = 0
            for k, v in enumerate(mv):
                acc |= v << (k * bw)
            bodies.append(acc.to_bytes(per * bw // 8, "little") if bw else b"")
        out += bytes(widths) + b"".join(bodies)
    return bytes(out)


def bss_encode(raw, width):
    n = len(raw) // width
    return b"".join(raw[k::width] for k in range(width))


# --------------------------------------------------------------- generator

NAMES = ["round_id", "t", "core", "C1", "aperf"]
TYPES = {"round_id": 1, "t": 5, "core": 1, "C1": 2, "aperf": 2}


def gen_rows(rng, nrows, rid0, t0):
    """Round-major, core-major, time-ordered rows with monotone counters."""
    rows = {n: [] for n in NAMES}
    rid = rid0
    while len(rows["core"]) < nrows:
        for core in range(0, 112, 37):
            c1 = rng.randrange(1 << 46, 1 << 48)
            ap = rng.randrange(1 << 40, 1 << 45)
            for k in range(rng.randrange(20, 90)):
                rows["round_id"].append(rid)
                rows["core"].append(core)
                rows["t"].append(t0 + 0.5 * k + rng.random() * 1e-3)
                c1 += rng.choice([0, 0, rng.randrange(1, 1 << 31)])
                ap += rng.randrange(0, 1 << 33)
                rows["C1"].append(None if rng.random() < 0.02 else c1)
                rows["aperf"].append(None if rng.random() < 0.02 else ap)
        rid += 1
        t0 += 1000.0
    return {n: v[:nrows] for n, v in rows.items()}


def chunk_arrow17(codec, name, vals, rng):
    """Dictionary chunk: dictionary page, RLE_DICTIONARY v1 / PLAIN_DICTIONARY
    v2 pages, then overflow to PLAIN pages; definition levels always present."""
    typ = TYPES[name]
    plain = {1: plain_i32, 2: plain_i64, 5: plain_f64}[typ]
    defs = [0 if v is None else 1 for v in vals]
    pres = [v for v in vals if v is not None]
    nd_limit = 300
    dvals = []
    seen = {}
    for v in pres:
        if v not in seen and len(dvals) < nd_limit:
            seen[v] = len(dvals)
            dvals.append(v)
    db, du = dict_page(codec, plain(dvals), len(dvals))
    out = bytearray(db)
    unc = du
    row = vi = 0
    size = 173
    flip = 0
    while row < len(vals):
        n = min(size, len(vals) - row)
        d = defs[row : row + n]
        p = pres[vi : vi + sum(d)]
        if p and all(v in seen for v in p):
            body = dict_indices([seen[v] for v in p], len(dvals))
            enc = 8 if flip % 3 else 2
        else:
            body = plain(p)
            enc = 0
        pb, pu = (data_v1 if flip % 2 == 0 else data_v2)(codec, n, enc, body, d)
        flip += 1
        out += pb
        unc += pu
        row += n
        vi += len(p)
    return bytes(out), unc, len(db), [0, 3, 8]


def chunk_arrow21(codec, name, vals, rng):
    """No dictionary: DELTA_BINARY_PACKED ints / BYTE_STREAM_SPLIT doubles."""
    typ = TYPES[name]
    defs = [0 if v is None else 1 for v in vals]
    pres = [v for v in vals if v is not None]
    out = bytearray()
    unc = 0
    row = vi = 0
    flip = 0
    while row < len(vals):
        n = min(rng.randrange(150, 700), len(vals) - row)
        d = defs[row : row + n]
        p = pres[vi : vi + sum(d)]
        if typ == 5:
            body, enc = bss_encode(plain_f64(p), 8), 9
        elif typ == 2 and flip % 4 == 3:
            body, enc = bss_encode(plain_i64(p), 8), 9
        else:
            body, enc = dbp_encode(p, 32 if typ == 1 else 64, rng), 5
        pb, pu = (data_v1 if flip % 2 == 0 else data_v2)(codec, n, enc, body, d)
        flip += 1
        out += pb
        unc += pu
        row += n
        vi += len(p)
    return bytes(out), unc, 0, [3, 5, 9]


def build_file(path, rng):
    expected = {n: [] for n in NAMES}
    buf = bytearray(b"PAR1")
    rg_meta = []
    specs = [(1500, 6, chunk_arrow17, 2012, 1.75e9), (1300, 0, chunk_arrow21, 3832, 1.76e9),
             (900, 6, chunk_arrow21, 3840, 1.77e9)]
    for nrows, codec, writer, rid0, t0 in specs:
        rows = gen_rows(rng, nrows, rid0, t0)
        if writer is chunk_arrow21:  # exercise extreme deltas in the C1 column
            rows["C1"][5] = (1 << 63) - 7
            rows["C1"][6] = 3
        cols = []
        for name in NAMES:
            vals = rows[name]
            expected[name] += vals
            start = len(buf)
            body, unc, dlen, encs = writer(codec, name, vals, rng)
            buf += body
            cols.append((name, TYPES[name], encs, codec, nrows, unc, len(body), start + dlen,
                         start if dlen else None))
        rg_meta.append((nrows, cols))
    schema = [S((4, BIN, b"schema"), (5, I32, len(NAMES)))]
    for name in NAMES:
        schema.append(S((1, I32, TYPES[name]), (3, I32, 1), (4, BIN, name.encode())))
    rgs = []
    for nrows, cols in rg_meta:
        ccs = []
        for name, typ, encs, codec, nv, unc, comp, dpo, dico in cols:
            md = S((1, I32, typ), (2, LST, (I32, encs)), (3, LST, (BIN, [name.encode()])), (4, I32, codec),
                   (5, I64, nv), (6, I64, unc), (7, I64, comp), (9, I64, dpo), (11, I64, dico))
            ccs.append(S((2, I64, dpo), (3, STR, md)))
        rgs.append(S((1, LST, (STR, ccs)), (2, I64, 0), (3, I64, nrows)))
    meta = _enc_struct(S((1, I32, 2), (2, LST, (STR, schema)), (3, I64, sum(r[0] for r in rg_meta)),
                         (4, LST, (STR, rgs))))
    buf += meta + struct.pack("<I", len(meta)) + b"PAR1"
    with open(path, "wb") as fh:
        fh.write(buf)
    return expected


def decode_all(path):
    got = {n: [] for n in NAMES}
    stats = {}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        for nrows, cols in P.column_chunks(meta, NAMES):
            for n in NAMES:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], stats)
                it = iter(vals)
                got[n] += [next(it) if d else None for d in defs]
    return got, stats


def unit_delta():
    """Spec example-style checks of the DELTA_BINARY_PACKED decoder alone."""
    rng = random.Random(7)
    cases = [[], [5], [1, 2, 3, 4, 5], [7, 5, 3, 1, 2, 3, 4, 5], list(range(0, 1000, 3)),
             [rng.randrange(-(1 << 63), 1 << 63) for _ in range(300)],
             [rng.randrange(-(1 << 31), 1 << 31) for _ in range(257)]]
    for i, vals in enumerate(cases):
        bits = 32 if i == 6 else 64
        enc = dbp_encode(vals, bits, rng)
        got, end = P.delta_binary_packed(enc, 0, len(vals), bits)
        if got != vals or end != len(enc):
            raise SystemExit(f"selftest FAILED: delta case {i} mismatch")
    raw = plain_f64([1.5, -2.25, 1e300])
    back, _ = P.byte_stream_split(bss_encode(raw, 8), 0, 3, 8)
    if back != raw:
        raise SystemExit("selftest FAILED: BYTE_STREAM_SPLIT roundtrip")


def main():
    unit_delta()
    rng = random.Random(20261222)
    os.makedirs("/tmp/autocollect", exist_ok=True)
    path = f"/tmp/autocollect/sprpq_selftest_{os.getpid()}.parquet"
    try:
        exp = build_file(path, rng)
        got, stats = decode_all(path)
        for n in exp:
            if got[n] != exp[n]:
                bad = next((i for i, (a, b) in enumerate(zip(got[n], exp[n])) if a != b), -1)
                raise SystemExit(f"selftest FAILED: column {n} differs (first mismatch at {bad})")
        for key in ("page_type_0", "page_type_2", "page_type_3", "encoding_0", "encoding_2",
                    "encoding_5", "encoding_8", "encoding_9"):
            if not stats.get(key):
                raise SystemExit(f"selftest FAILED: path {key} not exercised ({stats})")
        if not any(v is None for v in got["C1"]):
            raise SystemExit("selftest FAILED: no nulls exercised")
        data = bytearray(open(path, "rb").read())
        for label, mutate in (("trailing magic", lambda d: d.__setitem__(slice(-4, None), b"PARX")),
                              ("page byte", lambda d: d.__setitem__(slice(40, 41), bytes([d[40] ^ 0x5A])))):
            d2 = bytearray(data)
            mutate(d2)
            with open(path, "wb") as fh:
                fh.write(d2)
            try:
                g2, _ = decode_all(path)
            except Exception:
                continue
            if g2 == exp:
                raise SystemExit(f"selftest FAILED: corrupted {label} decoded to the original values")
        print(f"selftest_sprpq ok rows={len(exp['core'])} stats={sorted(stats.items())}")
    finally:
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
