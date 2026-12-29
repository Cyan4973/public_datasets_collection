#!/usr/bin/env python3
"""In-memory self-test on synthetic HIT-L2-standard-intensity-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``h_standard_intensity`` CDF_DOUBLE [12] per record in FOUR GZIP CVVRs
  reached through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn ->
  [CVVR1, CVVR2]], VXR2 -> [CVVR3]) -- records spanning several CVVRs;
* ``h_energy_mean`` CDF_FLOAT [12] non-record-varying (one GZIP CVVR),
  ``dynamic_threshold_state`` CDF_UINT1 scalar (one GZIP CVVR) and
  ``h_stat_uncert_plus`` CDF_DOUBLE [12] per record (one GZIP CVVR);
* the global attributes and the h_standard_intensity attributes that
  hit_l2.py pins (DEPEND_0/1, UNITS, FILLVAL/VALIDMIN/VALIDMAX doubles).

Exercises hit_l2.decode_day and the independent verify_samples.rederive:
byte-exact little-endian float64 output in [minute, energy] order with the
source double bits preserved (zeros, subnormal and full-mantissa values
kept), the int64 epoch auxiliary, the whole-record drop policy (FILLVAL,
NaN, negative, +inf, > VALIDMAX each drop exactly one record, both paths
agree), the reduced-livetime / non-collection rule (all-zero record with
elevated zero-count uncertainty dropped, active record with an elevated
zero-bin uncertainty dropped, all-zero record with nominal uncertainty kept,
record without zero bins kept even with large uncertainties, all-elevated
day -> no valid record in both paths), an all-fill day (empty payload in
both paths), the secondary all-zero-day guard in both paths, and rejections:
changed Logical_file_id / Rules_of_use / FILLVAL / dims, non-monotonic epoch,
epoch outside the day, unequal record counts, truncated file, whole-file
compression; plus the TT2000 midnight arithmetic of both paths and the MD5
ETag check. Exits non-zero on any mismatch.
"""
from __future__ import annotations

import gzip
import hashlib
import math
import os
import random
import struct
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402
import hit_l2  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260731"
VERSION = "v001.0004"
NREC = 1440
EMEAN = [1.99, 2.437, 2.939, 3.394, 3.795, 4.243, 4.743, 5.477, 6.928, 8.944, 10.954, 13.416]


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def nominal_unc(hsi, hdims=12):
    """Synthetic h_stat_uncert_plus: nominal zero-count value on zero bins,
    a count-dependent value (always > 1.5x nominal) on nonzero bins."""
    out = []
    for i, x in enumerate(hsi):
        z = hit_l2.NOMINAL_ZERO_UNC[(i % hdims) % 12]
        out.append(z if x == 0.0 else 2.0 * z + 0.5 * abs(x) if math.isfinite(x) else z)
    return out


def make_cdf(epochs, hsi, dts, day=DAY, version=VERSION, rules=hit_l2.RULES_OF_USE,
             fillval=hit_l2.FILLVAL, hdims=12, h_nrec=None, unc=None, u_nrec=None) -> bytes:
    """hsi: flat nrec*hdims float64; dts: nrec uint8; unc: flat h_stat_uncert_plus."""
    n = len(epochs)
    h_nrec = n if h_nrec is None else h_nrec
    u_nrec = n if u_nrec is None else u_nrec
    unc = nominal_unc(hsi, hdims) if unc is None else unc
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 9, 6, 3, 0, 0, 0, 1, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    specs = [  # (name, dtype, dims, compressed, record_varies, records)
        ("epoch", 33, [], False, True, [struct.pack("<q", e) for e in epochs]),
        ("h_standard_intensity", 45, [hdims], True, True,
         [struct.pack(f"<{hdims}d", *hsi[r * hdims : (r + 1) * hdims]) for r in range(h_nrec)]),
        ("h_energy_mean", 44, [12], True, False, [struct.pack("<12f", *EMEAN)]),
        ("dynamic_threshold_state", 11, [], True, True, [struct.pack("<B", d) for d in dts]),
        ("h_stat_uncert_plus", 45, [hdims], True, True,
         [struct.pack(f"<{hdims}d", *unc[r * hdims : (r + 1) * hdims]) for r in range(u_nrec)]),
    ]
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, rv, recs) in enumerate(specs):
        flags_v = (1 if rv else 0) | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if comp else -1
        nd = len(dims)
        rec = (struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, len(recs) - 1, 0, 0, flags_v,
                           0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
               + struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd)))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(recs, first, last, compressed):
        data = b"".join(recs[first : last + 1])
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

    for (name, _dt, _dims, comp, _rv, recs), vdr in zip(specs, vdrs):
        m = len(recs)
        if name == "h_standard_intensity":
            a, b, c = m // 5, m // 2, (3 * m) // 4
            l0 = leaf(recs, 0, a - 1, comp)
            l1 = leaf(recs, a, b - 1, comp)
            l2 = leaf(recs, b, c - 1, comp)
            l3 = leaf(recs, c, m - 1, comp)
            nested = vxr([(a, b - 1, l1), (b, c - 1, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, c - 1, nested)], n_entries=4)
            v2 = vxr([(c, m - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        elif name == "epoch":
            h = m // 3
            l0 = leaf(recs, 0, h - 1, False)
            l1 = leaf(recs, h, m - 1, False)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        else:
            l0 = leaf(recs, 0, m - 1, comp)
            head = tail = vxr([(0, m - 1, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    globals_ = dict(hit_l2.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_hit_l2_standard-intensity_{day}_{version}",
        "Start_date": day,
        "Data_version": version[1:],
        "Rules_of_use": rules,
    })
    # variable attributes: name -> {var_num: value}; var 1 = h_standard_intensity
    var_attrs = {"DEPEND_0": {1: "epoch", 3: "epoch", 4: "epoch"}, "DEPEND_1": {1: "h_energy_mean", 4: "h_energy_mean"},
                 "UNITS": {1: hit_l2.UNITS, 2: "MeV/nuc", 4: hit_l2.UNITS},
                 "FILLVAL": {0: -(2**63), 1: fillval, 3: 255, 4: -1e31},
                 "VALIDMIN": {1: 0.0, 4: 0.0}, "VALIDMAX": {1: 1e10, 4: 1e10}}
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
            vb = value.encode()
            pq(adr + 20, aedr(5, attr_num, 51, 0, vb, len(vb)))
        else:
            prev_e = None
            for entry, v in value.items():
                if isinstance(v, str):
                    e_off = aedr(9, attr_num, 51, entry, v.encode(), len(v.encode()))
                elif isinstance(v, float):
                    e_off = aedr(9, attr_num, 45, entry, struct.pack("<d", v), 1)
                elif entry == 3:
                    e_off = aedr(9, attr_num, 11, entry, struct.pack("<B", v), 1)
                else:
                    e_off = aedr(9, attr_num, 8, entry, struct.pack("<q", v), 1)
                if prev_e is None:
                    pq(adr + 48, e_off)
                else:
                    pq(prev_e + 12, e_off)
                prev_e = e_off
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth_day(rng: random.Random, nrec: int = NREC, start_s: int = 30):
    mid = hit_l2.tt2000_midnight(DAY)
    epochs = [mid + (start_s + 60 * r) * 10**9 + rng.randint(-400, 400) * 10**6 for r in range(nrec)]
    factors = [0.0096 * (1 + 0.1 * j) / 3.0 for j in range(12)]
    hsi = []
    for r in range(nrec):
        for j in range(12):
            k = rng.choice([0, 0, 0, 1, 1, 2, 3, 5, 40])
            hsi.append(k * factors[j])
    hsi[5] = 5e-324                       # subnormal double must survive
    hsi[17] = 0.1234567890123456789       # full-mantissa double
    hsi[30] = 9.999e9                     # just below VALIDMAX, kept
    dts = [1 if 100 <= r < 140 else 0 for r in range(nrec)]
    return epochs, hsi, dts


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        p, a, st = hit_l2.decode_day(raw, day, version)
        build = ("ok", p, a, st)
    except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
        build = ("bad", str(exc))
    try:
        v, e = verify_samples.rederive(raw, day, [Counter() for _ in range(12)])
        ver = ("ok", struct.pack(f"<{len(v)}d", *v), struct.pack(f"<{len(e)}q", *e))
    except (verify_samples.Bad, struct.error, ValueError, EOFError, OSError) as exc:
        ver = ("bad", str(exc))
    return build, ver


def run() -> None:
    rng = random.Random(20261229)
    ep, hsi, dts = synth_day(rng)
    raw = make_cdf(ep, hsi, dts)
    b, v = outcome(raw)
    check(b[0] == "ok", f"valid day rejected by build: {b}")
    check(v[0] == "ok", f"valid day rejected by verify: {v}")
    want = struct.pack(f"<{len(hsi)}d", *hsi)
    check(b[1] == want and v[1] == want, "valid-day float64 payload not byte-exact")
    check(b[2] == struct.pack(f"<{len(ep)}q", *ep) == v[2], "epoch aux payload mismatch")
    st = b[3]
    check(st["kept_records"] == NREC and st["dropped_records"] == 0, "valid day dropped records")
    check(st["zero_count"] == hsi.count(0.0) and st["min"] == 0.0, "zero statistics wrong")
    check(st["cvvr_blocks"] == 4, f"expected 4 CVVRs, got {st['cvvr_blocks']}")
    check(st["dynamic_threshold_state_counts"] == {"0": NREC - 40, "1": 40}, "dts counts wrong")
    check(st["h_energy_mean"][0] == 1.99, "energy table not decoded")
    check(struct.unpack("<d", b[1][40:48])[0] == 5e-324, "subnormal not preserved")

    # Whole-record drop policy: one bad value in five different records.
    bad = list(hsi)
    bad[12 * 10 + 3] = hit_l2.FILLVAL
    bad[12 * 20 + 0] = float("nan")
    bad[12 * 30 + 11] = -0.0096
    bad[12 * 40 + 5] = float("inf")
    bad[12 * 50 + 7] = 2e10
    raw_bad = make_cdf(ep, bad, dts)
    b, v = outcome(raw_bad)
    check(b[0] == "ok" and v[0] == "ok", f"day with bad records rejected: {b[:2]} {v[:2]}")
    drop = {10, 20, 30, 40, 50}
    keep_vals = [x for r in range(NREC) if r not in drop for x in bad[12 * r : 12 * r + 12]]
    keep_ep = [e for r, e in enumerate(ep) if r not in drop]
    check(b[1] == struct.pack(f"<{len(keep_vals)}d", *keep_vals) == v[1], "drop policy payload mismatch")
    check(b[2] == struct.pack(f"<{len(keep_ep)}q", *keep_ep) == v[2], "drop policy epoch mismatch")
    check(b[3]["drop_reasons"] == {"above_validmax_or_inf": 2, "fill": 1, "nan": 1, "negative": 1},
          f"drop reasons {b[3]['drop_reasons']}")
    # -0.0 is not negative (>= 0 holds); it is kept bit-exactly.
    neg0 = list(hsi)
    neg0[12 * 7] = -0.0
    b, v = outcome(make_cdf(ep, neg0, dts))
    check(b[0] == v[0] == "ok" and b[1] == v[1] and b[3]["kept_records"] == NREC, "-0.0 handling differs")

    # Reduced-livetime / non-collection rule (h_stat_uncert_plus on zero bins).
    lt = list(hsi)
    for j in range(12):
        lt[12 * 60 + j] = 0.0            # record 60: all-zero
        lt[12 * 61 + j] = 0.0            # record 61: all-zero
        lt[12 * 63 + j] = 0.01 * (j + 1)  # record 63: no zero bins
    lt[12 * 62 + 4] = 0.0                 # record 62: active with a zero bin
    lt[12 * 62 + 0] = 0.05
    unc = nominal_unc(lt)
    unc[12 * 60 + 0] = 7.14 * hit_l2.NOMINAL_ZERO_UNC[0]     # elevated -> drop 60
    unc[12 * 62 + 4] = 5e4 * hit_l2.NOMINAL_ZERO_UNC[4]      # elevated zero bin -> drop 62
    unc[12 * 61 + 7] = 1.49 * hit_l2.NOMINAL_ZERO_UNC[7]     # just below limit -> keep 61
    for j in range(12):
        unc[12 * 63 + j] = 1e3                                  # no zero bins -> keep 63
    b, v = outcome(make_cdf(ep, lt, dts, unc=unc))
    check(b[0] == v[0] == "ok", f"livetime day rejected: {b[:2]} {v[:2]}")
    drop = {60, 62}
    keep_vals = [x for r in range(NREC) if r not in drop for x in lt[12 * r : 12 * r + 12]]
    keep_ep = [e for r, e in enumerate(ep) if r not in drop]
    check(b[1] == struct.pack(f"<{len(keep_vals)}d", *keep_vals) == v[1], "livetime rule payload mismatch")
    check(b[2] == struct.pack(f"<{len(keep_ep)}q", *keep_ep) == v[2], "livetime rule epoch mismatch")
    check(b[3]["drop_reasons"] == {"reduced_livetime_or_noncollection": 2}, f"livetime reasons {b[3]['drop_reasons']}")
    check(b[3]["_zero_unc"][0][hit_l2.NOMINAL_ZERO_UNC[0]] > 0, "zero-count histogram missing")
    hit_l2.check_nominal(b[3]["_zero_unc"])   # nominal guard passes on nominal data
    off = [Counter({1.01 * hit_l2.NOMINAL_ZERO_UNC[j]: 5}) for j in range(12)]
    try:
        hit_l2.check_nominal(off)
        check(False, "nominal guard accepted a 1% offset")
    except SystemExit as exc:
        check("nominal guard" in str(exc), f"unexpected guard error {exc}")
    # Non-collection day: every minute all-zero with ~7.14x uncertainty -> no valid record.
    nc = [0.0] * len(hsi)
    nc_unc = [7.14 * hit_l2.NOMINAL_ZERO_UNC[i % 12] for i in range(len(hsi))]
    b, v = outcome(make_cdf(ep, nc, dts, unc=nc_unc))
    check(b[0] == v[0] == "ok" and b[1] == b"" and v[1] == b"", "non-collection day should give empty payloads")
    check(b[3]["drop_reasons"] == {"reduced_livetime_or_noncollection": NREC}, "non-collection drop reasons")
    # A fill record is reported as fill, not livetime, even with elevated uncertainty.
    fl = list(lt)
    fl[12 * 60 + 3] = hit_l2.FILLVAL
    b, v = outcome(make_cdf(ep, fl, dts, unc=unc))
    check(b[3]["drop_reasons"] == {"fill": 1, "reduced_livetime_or_noncollection": 1} and b[1] == v[1],
          f"fill-vs-livetime precedence {b[3]['drop_reasons']}")

    # Short day (fewer records) is a valid natural record.
    eps, hs, ds = synth_day(rng, nrec=105, start_s=10800)
    b, v = outcome(make_cdf(eps, hs, ds))
    check(b[0] == v[0] == "ok" and b[1] == v[1] and len(b[1]) == 105 * 96, "short day mismatch")

    # All-fill day: no sample in either path.
    allfill = [hit_l2.FILLVAL] * len(hsi)
    b, v = outcome(make_cdf(ep, allfill, dts))
    check(b[0] == v[0] == "ok" and b[1] == b"" and v[1] == b"", "all-fill day should give empty payloads")

    # All-zero day: decoded as valid records in both paths, then excluded as a
    # whole day by both rules (also with a -0.0 mixed in); one nonzero keeps it.
    allzero = [0.0] * len(hsi)
    allzero[12 * 3 + 2] = -0.0
    b, v = outcome(make_cdf(ep, allzero, dts))
    check(b[0] == v[0] == "ok" and b[1] == v[1] and len(b[1]) == len(hsi) * 8, "all-zero day decode differs")
    check(hit_l2.all_zero_day(b[1]) and verify_samples.zero_only(struct.unpack(f"<{len(hsi)}d", v[1])),
          "all-zero day not excluded by both rules")
    allzero[12 * 9 + 4] = 5e-324
    b, v = outcome(make_cdf(ep, allzero, dts))
    check(not hit_l2.all_zero_day(b[1]) and not verify_samples.zero_only(struct.unpack(f"<{len(hsi)}d", v[1])),
          "day with one nonzero value wrongly excluded")
    check(not hit_l2.all_zero_day(b"") and not verify_samples.zero_only([]), "empty payload is not an all-zero day")

    def expect_bad(raw_, what, build_only=False):
        b_, v_ = outcome(raw_)
        check(b_[0] == "bad", f"build accepted {what}")
        if not build_only:
            check(v_[0] == "bad", f"verify accepted {what}")

    expect_bad(make_cdf(ep, hsi, dts, day="20260730"), "wrong day / Logical_file_id", build_only=True)
    expect_bad(make_cdf(ep, hsi, dts, version="v001.0005"), "wrong version", build_only=True)
    expect_bad(make_cdf(ep, hsi, dts, rules="Restricted"), "changed Rules_of_use", build_only=True)
    expect_bad(make_cdf(ep, hsi, dts, fillval=-1e30), "changed FILLVAL", build_only=True)
    expect_bad(make_cdf(ep, [x for r in range(NREC) for x in hsi[12 * r : 12 * r + 11]], dts, hdims=11),
               "dims [11]")
    swapped = list(ep)
    swapped[500], swapped[501] = swapped[501], swapped[500]
    expect_bad(make_cdf(swapped, hsi, dts), "non-monotonic epoch")
    shifted = [e + 2 * 86400 * 10**9 for e in ep]
    expect_bad(make_cdf(shifted, hsi, dts), "epoch outside the day")
    expect_bad(make_cdf(ep, hsi[: 12 * (NREC - 1)], dts, h_nrec=NREC - 1, unc=nominal_unc(hsi)),
               "unequal record counts")
    expect_bad(make_cdf(ep, hsi, dts, u_nrec=NREC - 1), "h_stat_uncert_plus record count differs")
    expect_bad(raw[: len(raw) // 2], "truncated file")
    expect_bad(raw[:4] + bytes.fromhex("cccc0001") + raw[8:], "whole-file compression magic")

    # TT2000 midnight arithmetic agrees between paths and with a known value
    # (2026-01-01T00:00:00 UTC = 820497669184000000 ns TT2000).
    check(hit_l2.tt2000_midnight("20260101") == 820497669184000000, "build TT2000 midnight wrong")
    for d in ("20260201", "20260731", "20261031"):
        check(hit_l2.tt2000_midnight(d) == verify_samples.midnight_tt(d), f"midnight differs on {d}")

    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "x.cdf")
        with open(p, "wb") as fh:
            fh.write(raw)
        check(hit_l2.md5_ok(p, hashlib.md5(raw).hexdigest()), "md5 check failed on a match")
        check(not hit_l2.md5_ok(p, "0" * 32), "md5 check passed on a mismatch")
    print("selftest ok: synthetic HIT L2 CDFs (4 CVVRs via nested VXR + VXRnext), drop policy, "
          "livetime rule, 11 rejections")


if __name__ == "__main__":
    run()
