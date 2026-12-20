#!/usr/bin/env python3
"""Self-test of both Parquet decode paths on a synthetic ipmi_sensor file.

The file is written from scratch with the ORFEO ipmi_sensor schema (REQUIRED
INT64 TIMESTAMP(MICROS) timestamp, REQUIRED BYTE_ARRAY host/name/unit,
OPTIONAL DOUBLE value) and exercises: ZSTD and uncompressed chunks, PLAIN
dictionaries for INT64/DOUBLE/BYTE_ARRAY, several data pages (v1) per chunk,
RLE_DICTIONARY and PLAIN_DICTIONARY pages, a dictionary-overflow switch to
PLAIN pages (timestamp and value), RLE and bit-packed runs including a
truncated final group, nulls in the value column (including a null on a
target row), an 8-bit name index (fast path) in one row group and a 7-bit one
(generic path) in the other, a second unit on the target name, an
unsorted/duplicate timestamp pair, and a host lacking the target sensor.

Checks:
  * orfeopq.decode_chunk (verify path) reproduces every column exactly;
  * ipmisel.find_rows/select_values (build path) reproduce the target rows;
  * orfeo_ipmi.decode_day and verify_samples.rederive_day yield identical
    per-host series after ordering/deduplication, equal to the generator's;
  * corrupted inputs are rejected or do not decode to the original values.
"""

import os
import random
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402
import ipmisel as SEL  # noqa: E402
import orfeo_ipmi as B  # noqa: E402
import verify_samples as V  # noqa: E402
from compression import zstd  # noqa: E402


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
            out.append(((fid - last) << 4) | (1 if v else 2))
        else:
            out.append(((fid - last) << 4) | t)
            out += _enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


def rle_encode(values, bw):
    """Runs of >= 8 equal values become RLE runs, the rest bit-packed groups
    (the final group zero-padded and truncated to the bytes needed)."""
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


def compress(codec, data):
    return zstd.compress(data) if codec == 6 else data


def plain(kind, vals):
    if kind == "q":
        return struct.pack(f"<{len(vals)}q", *vals)
    if kind == "d":
        return struct.pack(f"<{len(vals)}d", *vals)
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def page(ptype, unc_len, payload, sub_fid, sub):
    hdr = _enc_struct(S((1, I32, ptype), (2, I32, unc_len), (3, I32, len(payload)), (sub_fid, STR, sub)))
    return hdr, hdr + payload


def dict_page(codec, plain_bytes, n):
    hdr, b = page(2, len(plain_bytes), compress(codec, plain_bytes), 7, S((1, I32, n), (2, I32, 0)))
    return b, len(hdr) + len(plain_bytes)


def data_v1(codec, rows, enc, body, defs=None):
    levels = b""
    if defs is not None:
        r = rle_encode(defs, 1)
        levels = struct.pack("<I", len(r)) + r
    raw = levels + body
    hdr, b = page(0, len(raw), compress(codec, raw), 5, S((1, I32, rows), (2, I32, enc), (3, I32, 3), (4, I32, 3)))
    return b, len(hdr) + len(raw)


def dict_indices(idx, nd, bw=None):
    bw = bw if bw is not None else max(1, (nd - 1).bit_length())
    return bytes([bw]) + rle_encode(idx, bw)


def write_chunk(buf, codec, kind, values, page_rows, defs=None, dict_limit=None, force_plain_from=None,
                name_bw=None, enc_cycle=(8, 2)):
    """Write one column chunk. values: present values (or all rows if defs is None)."""
    start = len(buf)
    nrows = len(defs) if defs is not None else len(values)
    distinct = []
    seen = set()
    for v in values:
        if v not in seen and (dict_limit is None or len(distinct) < dict_limit):
            seen.add(v)
            distinct.append(v)
    dpos = {v: k for k, v in enumerate(distinct)}
    db, du = dict_page(codec, plain(kind, distinct), len(distinct))
    buf += db
    unc = du
    row = 0
    vi = 0
    pno = 0
    while row < nrows:
        n = min(page_rows, nrows - row)
        pd = defs[row:row + n] if defs is not None else None
        npres = sum(pd) if pd is not None else n
        pres = values[vi:vi + npres]
        use_plain = (force_plain_from is not None and row >= force_plain_from) or any(v not in dpos for v in pres)
        if use_plain:
            body, enc = plain(kind, pres), 0
        else:
            body = dict_indices([dpos[v] for v in pres], len(distinct), name_bw) if pres else b""
            enc = enc_cycle[pno % len(enc_cycle)]
        pb, pu = data_v1(codec, n, enc, body, pd)
        buf += pb
        unc += pu
        row += n
        vi += npres
        pno += 1
    return {"start": start, "dpo": start + len(db), "unc": unc, "comp": len(buf) - start, "nrows": nrows}


DAY = "2026-03-10"
LO = B.day_start_us(DAY)


def gen_rowgroup(rng, nrows, n_names, rg_no):
    hosts = [b"ceph16", b"genoa003.hpc.rd.areasciencepark.it", b"dgx002.hpc.rd.areasciencepark.it",
             b"thin008.hpc.rd.areasciencepark.it"]
    names = [B.TARGET_NAME] + [f"Sensor_{k}_Temp".encode() for k in range(n_names - 1)]
    rng.shuffle(names)
    others = [x for x in names if x != B.TARGET_NAME]
    units = [b"C", b"RPM", b"V", b"W", b"A"]
    T, H, N, U, Vv, D = [], [], [], [], [], []
    t0 = LO + rg_no * 50_000_000 + 1000
    for r in range(nrows):
        sec = r // 40
        h = (r // 10) % len(hosts)
        T.append(t0 + sec * 1_000_000 + h * 7000)
        H.append(hosts[h])
        if hosts[h].startswith(b"dgx002"):
            nm = rng.choice(others)
        else:
            nm = B.TARGET_NAME if r % 10 < 3 else names[rng.randrange(n_names)]
        N.append(nm)
        if nm == B.TARGET_NAME:
            U.append(b"C" if rng.random() > 0.02 else b"V")
            v = float(40 + (r // 200) % 20 + rng.choice((0, 0, 0, 1)))
        else:
            U.append(units[rng.randrange(len(units))])
            v = rng.choice((12.5, 3.3, 9000.0, 0.0, 230.0, 17.0))
        D.append(0 if rng.random() < 0.02 else 1)
        Vv.append(v)
    # one exact duplicate timestamp and one out-of-order pair on the target
    tgt = [i for i in range(nrows) if N[i] == B.TARGET_NAME and U[i] == b"C" and D[i] and H[i] == hosts[0]]
    a, b = tgt[5], tgt[9]
    T[b] = T[a]
    c, d = tgt[20], tgt[30]
    T[c], T[d] = T[d], T[c]
    return T, H, N, U, Vv, D


def build_file(path, rng):
    truth = {"timestamp": [], "host": [], "name": [], "unit": [], "value": []}
    rgs = []
    buf = bytearray(b"PAR1")
    for rg_no, (nrows, codec, n_names) in enumerate([(2603, 6, 200), (1517, 0, 100)]):
        T, H, N, U, Vv, D = gen_rowgroup(rng, nrows, n_names, rg_no)
        truth["timestamp"] += T
        truth["host"] += H
        truth["name"] += N
        truth["unit"] += U
        truth["value"] += [v if d else None for v, d in zip(Vv, D)]
        present = [v for v, d in zip(Vv, D) if d]
        cols = []
        cols.append(("timestamp", 2, write_chunk(buf, codec, "q", T, 700, force_plain_from=2100), T))
        cols.append(("host", 6, write_chunk(buf, codec, "b", H, 900), None))
        # name: one page, 8-bit index (200 names) or 7-bit (100 names)
        cols.append(("name", 6, write_chunk(buf, codec, "b", N, 4000), None))
        cols.append(("unit", 6, write_chunk(buf, codec, "b", U, 1000, enc_cycle=(2, 8)), None))
        cols.append(("value", 5, write_chunk(buf, codec, "d", present, 600, defs=D, dict_limit=14), None))
        rgs.append((nrows, codec, cols))
    schema = [S((4, BIN, b"schema"), (5, I32, 5)),
              S((1, I32, 2), (3, I32, 0), (4, BIN, b"timestamp"),
                (10, STR, S((8, STR, S((1, BOOL, True), (2, STR, S((2, STR, S())))))))),
              S((1, I32, 6), (3, I32, 0), (4, BIN, b"host")),
              S((1, I32, 6), (3, I32, 0), (4, BIN, b"name")),
              S((1, I32, 6), (3, I32, 0), (4, BIN, b"unit")),
              S((1, I32, 5), (3, I32, 1), (4, BIN, b"value"))]
    rg_structs = []
    for nrows, codec, cols in rgs:
        ccs = []
        for name, typ, info, tvals in cols:
            stats = None
            if tvals is not None:
                stats = S((5, BIN, struct.pack("<q", max(tvals))), (6, BIN, struct.pack("<q", min(tvals))))
            md = S((1, I32, typ), (2, LST, (I32, [0, 3, 8])), (3, LST, (BIN, [name.encode()])), (4, I32, codec),
                   (5, I64, info["nrows"]), (6, I64, info["unc"]), (7, I64, info["comp"]),
                   (9, I64, info["dpo"]), (11, I64, info["start"]), (12, STR, stats))
            ccs.append(S((2, I64, info["dpo"]), (3, STR, md)))
        rg_structs.append(S((1, LST, (STR, ccs)), (2, I64, 0), (3, I64, nrows)))
    meta = _enc_struct(S((1, I32, 2), (2, LST, (STR, schema)), (3, I64, sum(r[0] for r in rgs)),
                         (4, LST, (STR, rg_structs)), (6, BIN, b"parquet-cpp-arrow version 17.0.0")))
    buf += meta + struct.pack("<I", len(meta)) + b"PAR1"
    with open(path, "wb") as fh:
        fh.write(buf)
    return truth


def expected_series(truth):
    groups = {}
    for i, (t, h, n, u, v) in enumerate(zip(*(truth[k] for k in ("timestamp", "host", "name", "unit", "value")))):
        if n == B.TARGET_NAME and u == B.TARGET_UNIT and v is not None:
            groups.setdefault(h.decode(), []).append((t, i, int(v)))
    out = {}
    for h, recs in groups.items():
        recs.sort()
        ts, vs = [], []
        for t, _i, v in recs:
            if ts and ts[-1] == t:
                continue
            ts.append(t)
            vs.append(v)
        out[h] = (ts, bytes(vs))
    return out


def main():
    rng = random.Random(20261220)
    path = f"/tmp/ipmi_selftest_{os.getpid()}.parquet"
    try:
        truth = build_file(path, rng)
        names = ["timestamp", "host", "name", "unit", "value"]
        # 1. full decoder (verify path)
        got = {n: [] for n in names}
        stats = {}
        with open(path, "rb") as fh:
            meta = P.read_file_footer(fh)
            leaves = P.schema_leaves(meta)
            chunks = P.column_chunks(meta, names)
            for nrows, cols in chunks:
                for n in names:
                    defs, vals = P.decode_chunk(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], stats)
                    it = iter(vals)
                    got[n] += [next(it) if d else None for d in defs]
            for n in names:
                if got[n] != truth[n] or any(
                        (a is not None and isinstance(a, float) and struct.pack("<d", a) != struct.pack("<d", b))
                        for a, b in zip(got[n], truth[n])):
                    raise SystemExit(f"selftest FAILED: full decode of {n} differs")
            for key in ("page_type_0", "page_type_2", "encoding_0", "encoding_2", "encoding_8"):
                if not stats.get(key):
                    raise SystemExit(f"selftest FAILED: full-decode path {key} not exercised ({stats})")
            # 2. selective decoder (build path) on every row group
            sel_stats = {}
            off = 0
            n_null_target = 0
            for nrows, cols in chunks:
                rows, _ = SEL.find_rows(P.read_chunk(fh, cols["name"]), cols["name"], B.TARGET_NAME, sel_stats)
                exp_rows = [i for i in range(nrows) if truth["name"][off + i] == B.TARGET_NAME]
                if list(rows) != exp_rows:
                    raise SystemExit("selftest FAILED: find_rows differs")
                for n in ("timestamp", "host", "unit", "value"):
                    vals, _ = SEL.select_values(P.read_chunk(fh, cols[n]), cols[n], leaves[n][1], rows)
                    if vals != [truth[n][off + i] for i in exp_rows]:
                        raise SystemExit(f"selftest FAILED: select_values of {n} differs")
                n_null_target += sum(1 for i in exp_rows if truth["value"][off + i] is None)
                off += nrows
            if not (sel_stats.get("name_pages_bw8") and sel_stats.get("name_pages_generic")):
                raise SystemExit(f"selftest FAILED: name fast/generic paths not both exercised {sel_stats}")
            if not n_null_target:
                raise SystemExit("selftest FAILED: no null on a target row")
        # 3. end-to-end grouping: build decode_day vs verify rederive_day vs truth
        exp = expected_series(truth)
        if "dgx002.hpc.rd.areasciencepark.it" in exp:
            raise SystemExit("selftest FAILED: generator gave the excluded host the target sensor")
        per, c, without = B.decode_day(path, DAY, {})
        if without != ["dgx002.hpc.rd.areasciencepark.it"]:
            raise SystemExit(f"selftest FAILED: hosts_without_target {without}")
        if not c["name_rows_other_unit"] or not c["null_values_dropped"]:
            raise SystemExit(f"selftest FAILED: unit/null drops not exercised {dict(c)}")
        _day, vgroups, vnulls, vother = V.rederive_day((DAY, path))
        if (vnulls, vother) != (c["null_values_dropped"], c["name_rows_other_unit"]):
            raise SystemExit("selftest FAILED: build and verify drop counters differ")
        dups_total = resorted_total = 0
        for host, (ts, vals) in exp.items():
            bts, bvals, resorted, dups, _conf = B.order_dedupe(*per[host])
            vts, vpayload, vdups = vgroups[host]
            if list(bts) != ts or bvals.tobytes() != vals or vts != ts or vpayload != vals or dups != vdups:
                raise SystemExit(f"selftest FAILED: end-to-end series differ for {host}")
            dups_total += dups
            resorted_total += int(resorted)
        if set(per) != set(exp) or set(vgroups) != set(exp):
            raise SystemExit("selftest FAILED: host sets differ")
        if not dups_total or not resorted_total:
            raise SystemExit("selftest FAILED: duplicate/resort handling not exercised")
        # 4. corruption must be rejected
        data = bytearray(open(path, "rb").read())
        for label, mutate in (("trailing magic", lambda d: d.__setitem__(slice(-4, None), b"PARX")),
                              ("page byte", lambda d: d.__setitem__(slice(40, 41), bytes([d[40] ^ 0x5A])))):
            d2 = bytearray(data)
            mutate(d2)
            with open(path, "wb") as fh:
                fh.write(d2)
            try:
                per2, _c, _w = B.decode_day(path, DAY, {})
            except Exception:
                continue
            if {h: (list(a[0]), a[1].tobytes()) for h, a in per2.items()} == \
                    {h: (list(a[0]), a[1].tobytes()) for h, a in per.items()}:
                raise SystemExit(f"selftest FAILED: corrupted {label} decoded to the original values")
        print(f"selftest_ipmi ok rows={len(truth['timestamp'])} target_hosts={len(exp)} "
              f"dups={dups_total} resorted_hosts={resorted_total} drops={dict(c)} "
              f"full_stats={sorted(stats.items())} sel_stats={sorted(sel_stats.items())}")
    finally:
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
