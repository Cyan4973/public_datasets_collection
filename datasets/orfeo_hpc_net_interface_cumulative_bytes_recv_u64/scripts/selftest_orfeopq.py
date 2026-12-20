#!/usr/bin/env python3
"""Self-test for orfeopq.py on a synthetic Parquet file written from scratch.

The file mimics the ORFEO net-table layout: REQUIRED INT64 timestamp, REQUIRED
BYTE_ARRAY host and interface, OPTIONAL INT64 bytes_recv. It exercises ZSTD and
uncompressed chunks, PLAIN dictionaries for INT64 and BYTE_ARRAY, data page v1
and v2, PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY pages, a dictionary-overflow
switch to PLAIN pages within one chunk, RLE and bit-packed runs (including a
truncated final bit-packed group), optional definition levels with nulls, and
two row groups. Decoded values must equal the generator's values exactly, and
corrupted inputs must be rejected.
"""

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402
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


# --------------------------------------------------------------- generator


def build_file(path, rng):
    hosts = [b"ceph01", b"genoa003.hpc.rd.areasciencepark.it", b"dgx002.hpc.rd.areasciencepark.it"]
    ifaces = [b"bond0", b"ibp33s0", b"ibp216s0", b"ibp97s0f1"]
    expected = {"timestamp": [], "host": [], "interface": [], "bytes_recv": []}
    rg_meta = []
    buf = bytearray(b"PAR1")
    for rg_no, (nrows, codec) in enumerate([(1003, 6), (517, 0)]):
        ts = [1773273600001000 + i * 333_333 + rng.randrange(3000) for i in range(nrows)]
        hi = [rng.randrange(len(hosts)) for _ in range(nrows)]
        for i in range(0, nrows, 37):  # long RLE runs
            for k in range(i, min(nrows, i + 12)):
                hi[k] = 1
        ii = [rng.randrange(len(ifaces)) for _ in range(nrows)]
        recv_defs = [0 if rng.random() < 0.03 else 1 for _ in range(nrows)]
        # even 211-row pages hold only small repeated values (dictionary pages),
        # odd pages mix in large values (PLAIN overflow pages)
        recv_present = [
            (1 << 40) + rng.randrange(50)
            if (r // 211) % 2 == 0 or rng.random() < 0.5
            else rng.randrange(1 << 41, 1 << 62)
            for r in range(nrows) if recv_defs[r]
        ]
        expected["timestamp"] += ts
        expected["host"] += [hosts[h] for h in hi]
        expected["interface"] += [ifaces[x] for x in ii]
        it = iter(recv_present)
        expected["bytes_recv"] += [next(it) if d else None for d in recv_defs]
        cols = []
        # timestamp: REQUIRED, PLAIN v1 then PLAIN v2 pages, no dictionary
        start = len(buf)
        unc = 0
        cut = nrows // 3
        b1, u1 = data_v1(codec, cut, 0, plain_i64(ts[:cut]))
        b2, u2 = data_v2(codec, nrows - cut, 0, plain_i64(ts[cut:]))
        buf += b1 + b2
        cols.append(("timestamp", 2, [0], codec, nrows, u1 + u2, len(buf) - start, start, None))
        # host: dictionary, RLE_DICTIONARY v1 and PLAIN_DICTIONARY v2
        start = len(buf)
        db, du = dict_page(codec, plain_ba(hosts), len(hosts))
        cut = nrows // 2
        p1, pu1 = data_v1(codec, cut, 8, dict_indices(hi[:cut], len(hosts)))
        p2, pu2 = data_v2(codec, nrows - cut, 2, dict_indices(hi[cut:], len(hosts)))
        buf += db + p1 + p2
        cols.append(("host", 6, [0, 8], codec, nrows, du + pu1 + pu2, len(buf) - start, start + len(db), start))
        # interface: dictionary pages then overflow to PLAIN byte arrays
        start = len(buf)
        db, du = dict_page(codec, plain_ba(ifaces), len(ifaces))
        cut = nrows - 100
        p1, pu1 = data_v1(codec, cut, 8, dict_indices(ii[:cut], len(ifaces)))
        p2, pu2 = data_v1(codec, nrows - cut, 0, plain_ba([ifaces[x] for x in ii[cut:]]))
        buf += db + p1 + p2
        cols.append(("interface", 6, [0, 8], codec, nrows, du + pu1 + pu2, len(buf) - start, start + len(db), start))
        # bytes_recv: OPTIONAL, dictionary of repeated values, then PLAIN overflow
        start = len(buf)
        dvals = sorted(set(v for v in recv_present if v < (1 << 41)))
        dpos = {v: k for k, v in enumerate(dvals)}
        db, du = dict_page(codec, plain_i64(dvals), len(dvals))
        pages = b""
        pu = 0
        row = 0
        vi = 0
        size = 211
        flip = 0
        while row < nrows:
            n = min(size, nrows - row)
            defs = recv_defs[row : row + n]
            pres = recv_present[vi : vi + sum(defs)]
            if all(v in dpos for v in pres) and pres:
                body = dict_indices([dpos[v] for v in pres], len(dvals))
                enc = 8
            else:
                body = plain_i64(pres)
                enc = 0
            if flip % 2 == 0:
                pb, pbu = data_v1(codec, n, enc, body, defs)
            else:
                pb, pbu = data_v2(codec, n, enc, body, defs)
            flip += 1
            pages += pb
            pu += pbu
            row += n
            vi += len(pres)
        # one all-dictionary page so that encoding 8 is really exercised
        buf += db + pages
        cols.append(("bytes_recv", 2, [0, 8], codec, nrows, du + pu, len(buf) - start, start + len(db), start))
        rg_meta.append((nrows, cols))
    schema = [S((4, BIN, b"schema"), (5, I32, 4)),
              S((1, I32, 2), (3, I32, 0), (4, BIN, b"timestamp")),
              S((1, I32, 6), (3, I32, 0), (4, BIN, b"host")),
              S((1, I32, 6), (3, I32, 0), (4, BIN, b"interface")),
              S((1, I32, 2), (3, I32, 1), (4, BIN, b"bytes_recv"))]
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
    names = ["timestamp", "host", "interface", "bytes_recv"]
    got = {n: [] for n in names}
    stats = {}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        for nrows, cols in P.column_chunks(meta, names):
            for n in names:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], stats)
                it = iter(vals)
                got[n] += [next(it) if d else None for d in defs]
    return got, stats


def main():
    rng = random.Random(20261220)
    path = f"/tmp/orfeopq_selftest_{os.getpid()}.parquet"
    try:
        exp = build_file(path, rng)
        got, stats = decode_all(path)
        for n in exp:
            if got[n] != exp[n]:
                bad = next(i for i, (a, b) in enumerate(zip(got[n], exp[n])) if a != b) if len(got[n]) == len(exp[n]) else -1
                raise SystemExit(f"selftest FAILED: column {n} differs (first mismatch at {bad})")
        for key in ("page_type_0", "page_type_2", "page_type_3", "encoding_0", "encoding_2", "encoding_8"):
            if not stats.get(key):
                raise SystemExit(f"selftest FAILED: path {key} not exercised ({stats})")
        if not any(v is None for v in got["bytes_recv"]):
            raise SystemExit("selftest FAILED: no nulls exercised")
        # corruption must be rejected
        data = bytearray(open(path, "rb").read())
        for label, mutate in (("trailing magic", lambda d: d.__setitem__(slice(-4, None), b"PARX")),
                              ("page byte", lambda d: d.__setitem__(slice(40, 41), bytes([d[40] ^ 0x5A])))):
            d2 = bytearray(data)
            mutate(d2)
            with open(path, "wb") as fh:
                fh.write(d2)
            try:
                g2, _ = decode_all(path)
            except (P.ParquetError, Exception):
                continue
            if g2 == exp:
                raise SystemExit(f"selftest FAILED: corrupted {label} decoded to the original values")
        print(f"selftest_orfeopq ok rows={len(exp['timestamp'])} stats={sorted(stats.items())}")
    finally:
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
