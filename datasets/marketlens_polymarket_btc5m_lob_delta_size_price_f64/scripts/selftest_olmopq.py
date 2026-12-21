#!/usr/bin/env python3
"""Self-test for olmopq.py on a synthetic Parquet file written from scratch.

Verbatim copy of datasets/hf_olmo_power_telemetry_nvml_gpu_power_mw_u32/
scripts/selftest_olmopq.py (it covers the OPTIONAL DOUBLE / INT64 /
BYTE_ARRAY, ZSTD, dictionary + PLAIN-overflow paths that deltas.parquet uses).

Copied from the accepted hf_olmo_power_telemetry_phase_start_mono_ns_i64 recipe
and extended with an OPTIONAL DOUBLE power_w column (exact-milliwatt watt
values, dictionary pages that overflow to PLAIN pages) for the gpu_power_50hz
reader.

The file mimics the OLMo phases layout: OPTIONAL BYTE_ARRAY node and phase
columns, OPTIONAL INT64 rank and start_mono_ns columns (pyarrow writes every
column OPTIONAL even with zero nulls). It exercises ZSTD and uncompressed
chunks, PLAIN dictionaries for INT64 and BYTE_ARRAY, data page v1 and v2,
PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY pages, a dictionary-overflow switch
to PLAIN pages within one INT64 chunk (the start_mono_ns pattern of the real
files), many data pages per chunk, RLE and bit-packed runs (including a
truncated final bit-packed group), definition levels with nulls, and two row
groups. Decoded values must equal the generator's values exactly, both with
compression.zstd and with the zstd CLI fallback, and corrupted inputs must be
rejected.

The thrift/page writer follows datasets/orfeo_hpc_net_interface_cumulative_
bytes_recv_u64/scripts/selftest_orfeopq.py.
"""

import os
import random
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import olmopq as P  # noqa: E402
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
        if k == n:
            raw = raw[: (len(chunk) * bw + 7) // 8]
        out += raw
        i = k
    return bytes(out)


# ------------------------------------------------------------- page writers


def compress(codec, data):
    return zstd.compress(data) if codec == 6 else data


def plain_i64(vals):
    return struct.pack(f"<{len(vals)}q", *vals)


def plain_f64(vals):
    return struct.pack(f"<{len(vals)}d", *vals)


def plain_ba(vals):
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def page(ptype, unc_len, payload, sub_fid, sub):
    hdr = _enc_struct(S((1, I32, ptype), (2, I32, unc_len), (3, I32, len(payload)), (sub_fid, STR, sub)))
    return hdr, hdr + payload


def dict_page(codec, plain_bytes, n):
    payload = compress(codec, plain_bytes)
    hdr, b = page(2, len(plain_bytes), payload, 7, S((1, I32, n), (2, I32, 0)))
    return b, len(hdr) + len(plain_bytes)


def data_v1(codec, rows, enc, body, defs):
    r = rle_encode(defs, 1)
    raw = struct.pack("<I", len(r)) + r + body
    payload = compress(codec, raw)
    hdr, b = page(0, len(raw), payload, 5, S((1, I32, rows), (2, I32, enc), (3, I32, 3), (4, I32, 3)))
    return b, len(hdr) + len(raw)


def data_v2(codec, rows, enc, body, defs):
    levels = rle_encode(defs, 1)
    nulls = len(defs) - sum(defs)
    payload = levels + compress(codec, body)
    unc = len(levels) + len(body)
    hdr, b = page(3, unc, payload, 8, S((1, I32, rows), (2, I32, nulls), (3, I32, rows), (4, I32, enc),
                                         (5, I32, len(levels)), (6, I32, 0), (7, BOOL, True)))
    return b, len(hdr) + unc


def dict_indices(idx, nd):
    bw = max(1, (nd - 1).bit_length())
    return bytes([bw]) + rle_encode(idx, bw)


def paged_column(codec, typ, present_rows, defs, dvals, page_rows, use_v2_odd):
    """Dictionary page + data pages of page_rows rows; a page whose present
    values are all in the dictionary is RLE_DICTIONARY, otherwise PLAIN."""
    plain = {2: plain_i64, 5: plain_f64, 6: plain_ba}[typ]
    dpos = {v: k for k, v in enumerate(dvals)}
    db, du = dict_page(codec, plain(dvals), len(dvals))
    out = bytearray(db)
    unc = du
    row = 0
    vi = 0
    flip = 0
    nrows = len(defs)
    while row < nrows:
        n = min(page_rows, nrows - row)
        d = defs[row : row + n]
        pres = present_rows[vi : vi + sum(d)]
        if pres and all(v in dpos for v in pres):
            body = dict_indices([dpos[v] for v in pres], len(dvals))
            enc = 8 if flip % 3 else 2
        else:
            body = plain(pres)
            enc = 0
        writer = data_v2 if (use_v2_odd and flip % 2) else data_v1
        pb, pu = writer(codec, n, enc, body, d)
        out += pb
        unc += pu
        flip += 1
        row += n
        vi += len(pres)
    return bytes(out), unc, len(db)


# --------------------------------------------------------------- generator


def build_file(path, rng):
    nodes = [b"holmes-cs-aus-500.reviz.ai2.in", b"jupiter-cs-aus-124.reviz.ai2.in"]
    phases = [b"mb_fwd", b"lm_head_fwd", b"lm_head_bwd", b"mb_bwd", b"optim_kernel", b"data_load_wait"]
    names = ["node", "phase", "rank", "start_mono_ns", "power_w"]
    types = {"node": 6, "phase": 6, "rank": 2, "start_mono_ns": 2, "power_w": 5}
    expected = {n: [] for n in names}
    rg_meta = []
    buf = bytearray(b"PAR1")
    t = 1068863628006991
    for rg_no, (nrows, codec) in enumerate([(1203, 6), (517, 0)]):
        ni = [0 if r < nrows // 2 else 1 for r in range(nrows)]
        rk = [(r * 8) // nrows for r in range(nrows)]
        ph = [rng.randrange(len(phases)) for _ in range(nrows)]
        starts = []
        for r in range(nrows):
            t += rng.choice([1953, 3906, 238990235, 79345703, 1953 * rng.randrange(1, 5000), rng.randrange(1, 10**9)])
            starts.append(t)
        # a few repeated start values so the dictionary path carries int64 data
        for r in range(0, nrows, 9):
            starts[r] = starts[0]
        pw = [rng.choice([175450, 229883, 1049477, 1491592, rng.randrange(170000, 1500000)]) / 1000.0
              for _ in range(nrows)]
        cols_rows = {"node": [nodes[x] for x in ni], "phase": [phases[x] for x in ph], "rank": rk,
                     "start_mono_ns": starts, "power_w": pw}
        cols = []
        for name in names:
            rows = cols_rows[name]
            defs = [0 if (name == "start_mono_ns" and rng.random() < 0.02) else 1 for _ in range(nrows)]
            present = [v for v, d in zip(rows, defs) if d]
            expected[name] += [v if d else None for v, d in zip(rows, defs)]
            if name == "start_mono_ns":
                dvals = [starts[0]] + sorted(set(present[1:40]) - {starts[0]})
                page_rows = 97
            elif name == "power_w":
                dvals = sorted(set(present[:300]))  # later pages overflow to PLAIN
                page_rows = 53
            else:
                dvals = sorted(set(present))
                page_rows = 211
            start = len(buf)
            body, unc, dlen = paged_column(codec, types[name], present, defs, dvals, page_rows, rg_no == 0)
            buf += body
            cols.append((name, types[name], [0, 3, 8], codec, nrows, unc, len(body), start + dlen, start))
        rg_meta.append((nrows, cols))
    schema = [S((4, BIN, b"schema"), (5, I32, len(names)))]
    for name in names:
        schema.append(S((1, I32, types[name]), (3, I32, 1), (4, BIN, name.encode())))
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
    names = ["node", "phase", "rank", "start_mono_ns", "power_w"]
    got = {n: [] for n in names}
    stats = {}
    pw_stats = {}
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        for nrows, cols in P.column_chunks(meta, names):
            for n in names:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], stats)
                if n == "power_w":
                    P.decode_chunk(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], pw_stats)
                    if not isinstance(vals, P.array) or vals.typecode != "d":
                        raise SystemExit("selftest FAILED: DOUBLE column not decoded to array('d')")
                it = iter(vals)
                got[n] += [next(it) if d else None for d in defs]
    for key in ("encoding_0", "page_type_2"):
        if not pw_stats.get(key) or not (pw_stats.get("encoding_2") or pw_stats.get("encoding_8")):
            raise SystemExit(f"selftest FAILED: DOUBLE dictionary/PLAIN paths not exercised ({pw_stats})")
    return got, stats


def check(exp, got, stats, label):
    for n in exp:
        if got[n] != exp[n]:
            bad = next((i for i, (a, b) in enumerate(zip(got[n], exp[n])) if a != b), -1)
            raise SystemExit(f"selftest FAILED ({label}): column {n} differs (first mismatch at {bad})")
    for key in ("page_type_0", "page_type_2", "page_type_3", "encoding_0", "encoding_2", "encoding_8"):
        if not stats.get(key):
            raise SystemExit(f"selftest FAILED ({label}): path {key} not exercised ({stats})")


def main():
    rng = random.Random(20261220)
    tmpdir = tempfile.mkdtemp(prefix="olmopq_selftest_")
    path = os.path.join(tmpdir, "synthetic.parquet")
    try:
        exp = build_file(path, rng)
        got, stats = decode_all(path)
        check(exp, got, stats, "compression.zstd")
        if not any(v is None for v in got["start_mono_ns"]):
            raise SystemExit("selftest FAILED: no nulls exercised")
        cli = "skipped (no zstd CLI)"
        if shutil.which("zstd"):
            P.FORCE_ZSTD_CLI = True
            try:
                got2, stats2 = decode_all(path)
            finally:
                P.FORCE_ZSTD_CLI = False
            check(exp, got2, stats2, "zstd CLI")
            cli = "ok"
        data = bytearray(open(path, "rb").read())
        for label, mutate in (("trailing magic", lambda d: d.__setitem__(slice(-4, None), b"PARX")),
                              ("page byte", lambda d: d.__setitem__(slice(40, 41), bytes([d[40] ^ 0x5A]))),
                              ("truncation", lambda d: d.__delitem__(slice(len(d) // 2, len(d) // 2 + 64)))):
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
        print(f"selftest_olmopq ok rows={len(exp['start_mono_ns'])} zstd_cli={cli} stats={sorted(stats.items())}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
