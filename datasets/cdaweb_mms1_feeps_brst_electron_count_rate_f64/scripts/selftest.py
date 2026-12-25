#!/usr/bin/env python3
"""In-memory self-test on synthetic MMS1-FEEPS-burst-shaped CDF v3 files.

Builds little-endian (IBMPC, encoding 6), column-major, single-file CDFs with
the CDR checksum + MD5 flags (0b1110) and the 16-byte MD5 trailer, holding:

* ``epoch`` CDF_TIME_TT2000 over two VVRs, FILLVAL int64 min;
* 18 ``..._quality_indicator_sensorid_N`` CDF_INT4 scalars;
* a decoy CDF_DOUBLE [16] intensity variable between the groups;
* 18 ``..._count_rate_sensorid_N`` CDF_DOUBLE [16] (FILLVAL -1e31, UNITS
  counts/s, DEPEND_0 epoch).  Top sensor 3 is per-variable GZIP compressed
  with its records over a VXRnext chain and a nested VXR mixing CVVRs and a
  plain VVR; the rest are single VVRs;
* the global attributes feeps.py pins.

Checks byte-exact float64 output on both paths (feeps.decode_file and the
independent verify_samples.rederive) against bytes assembled here, the drop
accounting (epoch fill, count_rate fill, NaN, negative), the file policy
(zero-heavy, short, few-distinct bursts) and rejections: corrupt MD5 trailer,
CDF_REAL4 rates, sensor order swapped, sparse records, pad records beyond the
last block, non-GZIP CPR, and (build path) changed Logical_file_id / FILLVAL /
UNITS and a first epoch too far from the file start; plus the S3 ETag check
(single and multipart).  Exits non-zero on any mismatch.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import math
import os
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402
import feeps as F  # noqa: E402
import verify_samples as V  # noqa: E402

START = "20151010062234"
NCH = 16
C = 3.3132769634479287


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def tt2000(start: str, offset_s: float = 0.18) -> int:
    t = dt.datetime.strptime(start, "%Y%m%d%H%M%S") + dt.timedelta(seconds=offset_s)
    us = (t - F.J2000_UTC) // dt.timedelta(microseconds=1)
    return (us + F.LEAP_SECONDS_SINCE_J2000 * 1_000_000) * 1000


def make_cdf(rates, epochs, *, rate_dtype=45, swap_order=False, srecords=0, maxrec_extra=0, ctype=5,
             lfid=None, fillval=-1e31, units="counts/s", corrupt_md5=False) -> bytes:
    """rates: list of 18 lists of records (each a 16-tuple of floats)."""
    nrec = len(epochs)
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 7, 6, 0b1110, 0, 0, 2, 1, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    rcode = "d" if rate_dtype == 45 else "f"
    names = list(F.RATE_VARS)
    if swap_order:
        names[2], names[3] = names[3], names[2]
    specs = [("epoch", 33, [], False, [struct.pack("<q", t) for t in epochs])]
    for qn in F.QUAL_VARS:
        specs.append((qn, 4, [], False, [struct.pack("<i", (r * 7) % 2) for r in range(nrec)]))
    specs.append((F.PREFIX + "_top_intensity_sensorid_1", 45, [NCH], False,
                  [struct.pack(f"<{NCH}d", *([1.5] * NCH)) for _ in range(nrec)]))
    for k, name in enumerate(names):
        src = rates[F.RATE_VARS.index(name)]
        comp = k == 2
        specs.append((name, rate_dtype, [NCH], comp, [struct.pack(f"<{NCH}{rcode}", *rec) for rec in src]))
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, recs_b) in enumerate(specs):
        flags_v = 1 | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, ctype, 0, 1, 6)) if comp else -1
        nd = len(dims)
        is_rate = name in F.RATE_VARS
        rec = (struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype,
                           len(recs_b) - 1 + (maxrec_extra if is_rate else 0), 0, 0, flags_v,
                           srecords if is_rate else 0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
               + struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd)))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(recs_b, first, last, compressed):
        data = b"".join(recs_b[first:last + 1])
        if compressed:
            gz = gzip.compress(data, compresslevel=6, mtime=0)
            return add(struct.pack(">qiiq", 24 + len(gz), 13, 0, len(gz)) + gz)
        return add(struct.pack(">qi", 12 + len(data), 7) + data)

    def vxr(entries, n_entries=None):
        n_entries = n_entries or len(entries)
        pad = n_entries - len(entries)
        return add(struct.pack(">qiqii", 28 + 16 * n_entries, 6, 0, n_entries, len(entries))
                   + struct.pack(f">{n_entries}i", *([e[0] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}i", *([e[1] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}q", *([e[2] for e in entries] + [-1] * pad)))

    for (name, _dt, _dims, comp, recs_b), vdr in zip(specs, vdrs):
        m = len(recs_b)
        if comp:
            a, b, c = m // 5, m // 2, (3 * m) // 4
            l0 = leaf(recs_b, 0, a - 1, True)
            l1 = leaf(recs_b, a, b - 1, False)
            l2 = leaf(recs_b, b, c - 1, True)
            l3 = leaf(recs_b, c, m - 1, True)
            nested = vxr([(a, b - 1, l1), (b, c - 1, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, c - 1, nested)], n_entries=4)
            v2 = vxr([(c, m - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        elif name == "epoch":
            h = m // 3
            head = tail = vxr([(0, h - 1, leaf(recs_b, 0, h - 1, False)), (h, m - 1, leaf(recs_b, h, m - 1, False))])
        else:
            head = tail = vxr([(0, m - 1, leaf(recs_b, 0, m - 1, False))])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    globals_ = {
        "Logical_file_id": lfid or f"mms1_feeps_burst_level 2_{START[:8]}_v7.1.1",
        "Logical_source": "mms1_feeps_brst_l1B",
        "Data_version": "7.1",
        "Data_type": "Burst_Level 2",
        "Descriptor": "FEEPS",
        "Mission_group": "MMS",
        "Source_name": "mms1",
        "Data_Mode": "Burst",
        "MODS": "Generated at LASP \xe9",  # non-ASCII byte: exercises the latin-1 decode
    }
    rate_nums = [i for i, s in enumerate(specs) if s[0] in F.RATE_VARS]
    fill_bytes = struct.pack("<d" if rate_dtype == 45 else "<f", fillval)
    var_attrs = {
        "FILLVAL": [(0, 33, struct.pack("<q", F.EPOCH_FILL), 1)] + [(n, rate_dtype, fill_bytes, 1) for n in rate_nums],
        "UNITS": [(n, 51, units.encode(), len(units)) for n in rate_nums],
        "DEPEND_0": [(n, 51, b"epoch", 5) for n in rate_nums],
    }
    prev_adr, attr_num = None, 0
    for name, value in list(globals_.items()) + list(var_attrs.items()):
        scope = 1 if name in globals_ else 2
        adr = add(struct.pack(">qiqqiiiiiqiii256s", 324, 4, 0, 0, scope, attr_num, 0, -1, 0, 0, 0, -1, 0,
                              name256(name)))
        if prev_adr is None:
            pq(gdr + 28, adr)
        else:
            pq(prev_adr + 12, adr)
        prev_adr = adr
        if scope == 1:
            vb = value.encode("latin-1")
            pq(adr + 20, aedr(5, attr_num, 51, 0, vb, len(vb)))
        else:
            prev_e = None
            for varnum, dtype, vb, nel in value:
                e = aedr(9, attr_num, dtype, varnum, vb, nel)
                if prev_e is None:
                    pq(adr + 48, e)
                else:
                    pq(prev_e + 12, e)
                prev_e = e
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    digest = hashlib.md5(bytes(buf)).digest()
    if corrupt_md5:
        digest = bytes([digest[0] ^ 1]) + digest[1:]
    return bytes(buf) + digest


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth(nrec: int, rng: random.Random, specials=True, zero_heavy=False, few_levels=False):
    rates = [[None] * nrec for _ in range(18)]
    t0 = tt2000(START)
    epochs = [t0 + r * 302_000_000 for r in range(nrec)]
    reasons = {}
    for s in range(18):
        for r in range(nrec):
            rec = []
            for ch in range(NCH):
                p_zero = 0.97 if zero_heavy else 0.45 + 0.03 * ch
                if rng.random() < p_zero:
                    rec.append(0.0)
                else:
                    k = 1 + int(rng.expovariate(0.3 + 0.05 * ch))
                    corr = 1.0 if few_levels else 1.0 + 0.0017 * rng.randrange(40)
                    rec.append(k * C * corr)
            rates[s][r] = tuple(rec)
    if specials:
        epochs[4] = F.EPOCH_FILL
        reasons[4] = "epoch_fill"
        r = list(rates[0][7]); r[3] = -1e31; rates[0][7] = tuple(r); reasons[7] = "count_rate_fill"
        r = list(rates[5][11]); r[0] = math.nan; rates[5][11] = tuple(r); reasons[11] = "count_rate_invalid"
        r = list(rates[17][13]); r[15] = -2.0; rates[17][13] = tuple(r); reasons[13] = "count_rate_invalid"
        r = list(rates[2][4]); r[1] = -1e31; rates[2][4] = tuple(r)  # epoch_fill wins
        r = list(rates[9][20]); r[2] = -5.0; r[9] = -1e31; rates[9][20] = tuple(r); reasons[20] = "count_rate_fill"
    keep = [r for r in range(nrec) if r not in reasons]
    want = b"".join(struct.pack(f"<{NCH}d", *rates[s][r]) for s in range(18) for r in keep)
    drops = {k: sum(1 for v in reasons.values() if v == k) for k in F.REASONS}
    return rates, epochs, want, drops


def outcome_build(raw: bytes, start: str = START):
    try:
        out, st = F.decode_file(raw, start)
        return ("ok", out, st)
    except (F.RecipeError, cdf3.CDFError, struct.error) as exc:
        return ("error", str(exc), None)


def outcome_verify(raw: bytes):
    try:
        kept, drops, _ep, _n, _k = V.rederive(raw)
        return ("ok", kept, drops)
    except (V.VerifyError, OSError, ValueError, gzip.BadGzipFile, EOFError, IndexError, struct.error) as exc:
        return ("error", str(exc), None)


def main() -> None:
    rng = random.Random(20151010)
    n = 260
    rates, epochs, want, drops = synth(n, rng)
    raw = make_cdf(rates, epochs)

    st, out, info = outcome_build(raw)
    check(st == "ok", f"build path rejected the valid file: {out}")
    check(info["skip_reason"] is None, f"valid file skipped: {info['skip_reason']}")
    check(out == want, "build path payload differs from expected bytes")
    check(info["records_dropped"] == drops, f"build drops {info['records_dropped']} != {drops}")
    check(info["cvvr_blocks"] == 3 and info["vvr_blocks"] == 18, f"leaf counts {info}")
    check(info["min"] >= 0.0 and info["records_kept"] == n - 5, "fill/invalid survived in build path")
    st, kept, vdrops = outcome_verify(raw)
    check(st == "ok", f"verify path rejected the valid file: {kept}")
    check(kept == want, "verify path payload differs from expected bytes")
    check(vdrops == drops, f"verify drops {vdrops} != {drops}")

    # file policy
    r2, e2, w2, _ = synth(n, rng, specials=False, zero_heavy=True)
    st, out, info = outcome_build(make_cdf(r2, e2))
    check(st == "ok" and out is None and info["skip_reason"] == "zero_fraction_ge_0.80", "zero-heavy burst not skipped")
    check(outcome_verify(make_cdf(r2, e2))[1] == w2, "verify path differs on zero-heavy burst")
    r3, e3, _, _ = synth(80, rng, specials=False)
    st, out, info = outcome_build(make_cdf(r3, e3))
    check(st == "ok" and out is None and info["skip_reason"] == "too_few_records", "short burst not skipped")
    r4, e4, _, _ = synth(n, rng, specials=False, few_levels=True)
    for s in range(18):
        r4[s] = [tuple(min(x, 3 * C) for x in rec) for rec in r4[s]]
    st, out, info = outcome_build(make_cdf(r4, e4))
    check(st == "ok" and out is None and info["skip_reason"] == "too_few_distinct_values", "few-level burst not skipped")

    both = {
        "corrupt MD5 trailer": make_cdf(rates, epochs, corrupt_md5=True),
        "CDF_REAL4 count rates": make_cdf(rates, epochs, rate_dtype=44),
        "sensor order swapped": make_cdf(rates, epochs, swap_order=True),
        "sparse records": make_cdf(rates, epochs, srecords=1),
        "pad records beyond last block": make_cdf(rates, epochs, maxrec_extra=3),
        "non-GZIP CPR (RLE)": make_cdf(rates, epochs, ctype=1),
    }
    for label, bad in both.items():
        sb, sv = outcome_build(bad), outcome_verify(bad)
        check(sb[0] == "error", f"build path accepted: {label}")
        check(sv[0] == "error", f"verify path accepted: {label}")
        print(f"selftest: rejected ({label}): build={sb[1][:60]!r} verify={sv[1][:60]!r}")
    build_only = {
        "changed Logical_file_id": (make_cdf(rates, epochs, lfid="mms1_feeps_burst_level 2_20151010_v7.5.1"), START),
        "count_rate FILLVAL 0": (make_cdf(rates, epochs, fillval=0.0), START),
        "UNITS changed": (make_cdf(rates, epochs, units="1/(cm^2 s sr keV)"), START),
        "first epoch 1 h from file start": (raw, "20151010052234"),
    }
    for label, (bad, start) in build_only.items():
        sb = outcome_build(bad, start)
        check(sb[0] == "error", f"build path accepted: {label}")
        print(f"selftest: rejected ({label}): {sb[1][:70]!r}")

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "blob"
        data = os.urandom(17 * 1024 * 1024 + 123)
        p.write_bytes(data)
        parts = [data[i:i + 8 * 1024 * 1024] for i in range(0, len(data), 8 * 1024 * 1024)]
        multi = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + f"-{len(parts)}"
        check(F.s3_etag_ok(p, multi) and V.etag_ok(data, multi), "multipart ETag not accepted")
        check(not F.s3_etag_ok(p, multi[:-1] + "4") and not V.etag_ok(data, multi[:-1] + "4"), "wrong part count accepted")
        single = hashlib.md5(data).hexdigest()
        check(F.s3_etag_ok(p, single) and V.etag_ok(data, single), "single-part ETag not accepted")
        check(not F.s3_etag_ok(p, "0" * 32) and not V.etag_ok(data, "0" * 32), "wrong single-part ETag accepted")
    print(f"selftest OK: {n} synthetic records x 18 sensors, {len(want)} expected bytes, drops {drops}; "
          f"3 skip rules; {len(both)} two-path and {len(build_only)} build-path rejections; ETag checks")


if __name__ == "__main__":
    main()
