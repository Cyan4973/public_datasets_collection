#!/usr/bin/env python3
"""In-memory self-test on synthetic HIT-L1A-counts-sectored-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``h_sectored_counts`` CDF_INT8 [3, 15, 8] per record in FOUR GZIP CVVRs
  reached through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn ->
  [CVVR1, CVVR2]], VXR2 -> [CVVR3]) -- records spanning several CVVRs;
* ``sectorates`` CDF_INT8 [15, 8], ``hdr_minute_cnt`` CDF_INT8 scalar and
  ``hdr_dynamic_threshold_state`` CDF_UINT1 scalar, one GZIP CVVR each;
* the global attributes and the h_sectored_counts DEPEND_1/2/3 and CDF_INT8
  FILLVAL that hit_sectored.py pins.

Exercises hit_sectored.decode_day and the independent
verify_samples.rederive on a valid day and on valid days with telemetry gaps
(a 20-minute mid-day gap, a short day, a day starting off-cycle) (byte-exact little-endian uint16 output
in record / azimuth / zenith order and the aux dynamic-threshold bytes, zeros
and 8191 kept) and on rejections: partial H block, non-fill in a foreign slot,
value 8192 (beyond the 16->32 identity range), negative value, H block !=
sectorates, minute-counter skip without an epoch gap, an epoch gap without
the matching minute-counter jump, a non-whole-minute epoch step, a day with
no H block, non-monotonic epoch, day outside its date, dynamic-threshold
fill, whole-file compression, truncated file, and (build path) a changed
Logical_file_id / Rules_of_use; plus the TT2000 midnight arithmetic of both
paths and the MD5 ETag check. Exits non-zero on any mismatch.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402
import hit_sectored  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260801"
VERSION = "v001.0006"
FILL = -(2**63)
NREC = 1440


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, minutes, dts, hsc, sect, day=DAY, version=VERSION, rules=hit_sectored.RULES_OF_USE) -> bytes:
    """hsc: flat nrec*360 int64; sect: flat nrec*120 int64; minutes/dts: flat nrec."""
    n = len(epochs)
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
    specs = [  # (name, dtype, dims, compressed, records)
        ("epoch", 33, [], False, [struct.pack("<q", e) for e in epochs]),
        ("h_sectored_counts", 8, [3, 15, 8], True,
         [struct.pack("<360q", *hsc[r * 360 : (r + 1) * 360]) for r in range(n)]),
        ("sectorates", 8, [15, 8], True, [struct.pack("<120q", *sect[r * 120 : (r + 1) * 120]) for r in range(n)]),
        ("hdr_minute_cnt", 8, [], True, [struct.pack("<q", m) for m in minutes]),
        ("hdr_dynamic_threshold_state", 11, [], True, [struct.pack("<B", d) for d in dts]),
    ]
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, recs) in enumerate(specs):
        flags_v = 1 | 2 | (4 if comp else 0)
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
            gz = gzip.compress(data, compresslevel=1, mtime=0)
            return add(struct.pack(">qiiq", 24 + len(gz), 13, 0, len(gz)) + gz)
        return add(struct.pack(">qi", 12 + len(data), 7) + data)

    def vxr(entries, n_entries=None):
        n_entries = n_entries or len(entries)
        pad = n_entries - len(entries)
        return add(struct.pack(">qiqii", 28 + 16 * n_entries, 6, 0, n_entries, len(entries))
                   + struct.pack(f">{n_entries}i", *([e[0] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}i", *([e[1] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}q", *([e[2] for e in entries] + [-1] * pad)))

    for (name, _dt, _dims, comp, recs), vdr in zip(specs, vdrs):
        m = len(recs)
        if name == "h_sectored_counts":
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

    globals_ = dict(hit_sectored.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_hit_l1a_counts-sectored_{day}_{version}",
        "Start_date": day,
        "Data_version": version[1:],
        "Rules_of_use": rules,
    })
    # variable attributes: name -> {var_num: value}; var 1 = h_sectored_counts
    var_attrs = {"DEPEND_1": {1: "h_energy_mean"}, "DEPEND_2": {1: "azimuth", 2: "azimuth"},
                 "DEPEND_3": {1: "zenith"}, "FILLVAL": {1: FILL, 2: FILL, 3: FILL, 4: 255}}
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
                elif entry == 4:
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


def synth_day(rng: random.Random, nrec: int = NREC, start_minute: int = 50):
    mid = hit_sectored.tt2000_midnight(DAY)
    epochs = [mid + 155 * 10**9 + r * 60 * 10**9 + rng.randrange(-500_000_000, 500_000_000) for r in range(nrec)]
    minutes = [(start_minute + r) % 240 for r in range(nrec)]
    dts, hsc, sect, want, aux = [], [], [], [], bytearray()
    for r in range(nrec):
        k = minutes[r] % 10
        if r % 7 == 0:
            block = [0] * 120                                       # quiet minute
        else:
            block = [rng.choice([0, 0, 1, 2, 7, 300, 4543]) for _ in range(120)]
        if r == 60:
            block[5] = 8191                                         # top of the identity range
        d = 1 if 400 <= r < 900 else 0
        if k >= 3:
            d = rng.choice([0, 1, 255]) if r % 5 else 255           # fill state allowed outside H minutes
        dts.append(d)
        sect.extend(block)
        for j in range(3):
            hsc.extend(block if j == k else [FILL] * 120)
        if k < 3:
            want.extend(block)
            aux.append(d)
    return epochs, minutes, dts, hsc, sect, want, bytes(aux)


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        payload, aux, _st = hit_sectored.decode_day(raw, day, version)
        a = ("ok", payload, aux)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:70], b"")
    try:
        vals, aux = verify_samples.rederive(raw, day)
        b = ("ok", struct.pack(f"<{len(vals)}H", *vals), aux)
    except Exception as exc:  # noqa: BLE001
        b = ("bad", str(exc)[:70], b"")
    return a, b


def run() -> None:
    m = hit_sectored.tt2000_midnight(DAY)
    check(m == verify_samples.midnight_tt(DAY), "midnight TT2000 differs between paths")
    # real 2026-08-01 file: first epoch 838814624767206784 (~155.6 s after midnight)
    check(0 < 838814624767206784 - m < 300 * 10**9, f"midnight TT2000 {m} inconsistent with real file")
    check(hit_sectored.tt2000_midnight("20170101") == 536500869184000000, "TT2000 2017-01-01")
    rng = random.Random(7)
    ep, mn, dts, hsc, sect, want, want_aux = synth_day(rng)
    check(len(want) == 432 * 120 and len(want_aux) == 432, "synthetic day has wrong block count")
    want_b = struct.pack(f"<{len(want)}H", *want)
    good = make_cdf(ep, mn, dts, hsc, sect)
    a, b = outcome(good)
    check(a == ("ok", want_b, want_aux), f"valid day via hit_sectored: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want_b, want_aux), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, _x, st = hit_sectored.decode_day(good, DAY, VERSION)
    check(st["max"] == 8191 and st["min"] == 0 and st["zero_count"] > 0 and st["h_blocks"] == 432,
          f"stats wrong: {st}")
    check(set(st["dynamic_threshold_state_counts"]) == {"0", "1"}, f"dts counts wrong: {st}")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("h_sectored_counts")[1]["cvvr_blocks"] == 4, "h_sectored_counts should span 4 CVVRs")
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect_bad(raw, what):
        a, b = outcome(raw)
        check(a[0] == "bad", f"hit_sectored accepted: {what}")
        check(b[0] == "bad", f"verify_samples accepted: {what}")

    h_rec = next(r for r in range(NREC) if mn[r] % 10 == 1)       # an H minute, slot 1
    o_rec = next(r for r in range(NREC) if mn[r] % 10 == 5)       # a non-H minute
    k = mn[h_rec] % 10
    base = h_rec * 360 + k * 120
    h2 = list(hsc); h2[base + 3] = FILL
    expect_bad(make_cdf(ep, mn, dts, h2, sect), "partial H block")
    h3 = list(hsc); h3[o_rec * 360 + 7] = 4
    expect_bad(make_cdf(ep, mn, dts, h3, sect), "non-fill in a non-H minute")
    h4 = list(hsc); h4[h_rec * 360 + 0 * 120 + 9] = 0
    expect_bad(make_cdf(ep, mn, dts, h4, sect), "non-fill in a foreign H slot")
    for bad_v in (8192, -1):
        h5 = list(hsc); s5 = list(sect)
        h5[base + 11] = bad_v; s5[h_rec * 120 + 11] = bad_v
        expect_bad(make_cdf(ep, mn, dts, h5, s5), f"value {bad_v}")
    s6 = list(sect); s6[h_rec * 120 + 2] += 1
    expect_bad(make_cdf(ep, mn, dts, hsc, s6), "H block != sectorates")
    def subset(keep, e_=ep, m_=mn, d_=dts, h_=hsc, s_=sect):
        w, x = [], bytearray()
        for r in keep:
            if m_[r] % 10 < 3:
                w.extend(s_[r * 120 : (r + 1) * 120]); x.append(d_[r])
        return ([e_[r] for r in keep], [m_[r] for r in keep], [d_[r] for r in keep],
                [v for r in keep for v in h_[r * 360 : (r + 1) * 360]],
                [v for r in keep for v in s_[r * 120 : (r + 1) * 120]],
                struct.pack(f"<{len(w)}H", *w), bytes(x))

    # valid telemetry gaps: kept as gaps, fewer blocks, nothing filled in
    gap_cases = (("20-minute mid-day gap", [r for r in range(NREC) if not 800 <= r < 820]),
                 ("short day", list(range(NREC - 10))),
                 ("day starting off-cycle", list(range(1, NREC))))
    for what, keep in gap_cases:
        e_, m_, d_, h_, s_, wb, wa = subset(keep)
        a, b = outcome(make_cdf(e_, m_, d_, h_, s_))
        check(a == ("ok", wb, wa), f"{what} via hit_sectored: {a[0]} {a[1] if a[0] != 'ok' else ''}")
        check(b == ("ok", wb, wa), f"{what} via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
        check(len(wa) < 432, f"{what}: block count should drop")
    _p, _x, stg = hit_sectored.decode_day(make_cdf(*subset(gap_cases[0][1])[:5]), DAY, VERSION)
    check(stg["gaps"] == 1 and stg["missing_minutes"] == 20, f"gap stats wrong: {stg}")
    m7 = list(mn); m7[500] = (m7[500] + 1) % 240
    expect_bad(make_cdf(ep, m7, dts, hsc, sect), "minute counter skip without an epoch gap")
    e_, m_, d_, h_, s_, _wb, _wa = subset([r for r in range(NREC) if not 800 <= r < 820])
    m_ = [(m_[0] + i) % 240 for i in range(len(m_))]
    expect_bad(make_cdf(e_, m_, d_, h_, s_), "epoch gap without minute-counter jump")
    e8 = list(ep); e8[700] += 20 * 10**9
    expect_bad(make_cdf(e8, mn, dts, hsc, sect), "epoch step not a whole number of minutes")
    nonh = [r for r in range(NREC) if mn[r] % 10 >= 3][:5]
    expect_bad(make_cdf(*subset(nonh)[:5]), "day without any H block")
    e10 = list(ep); e10[100] = e10[99]
    expect_bad(make_cdf(e10, mn, dts, hsc, sect), "non-monotonic epoch")
    shift = 2 * 86400 * 10**9
    expect_bad(make_cdf([e + shift for e in ep], mn, dts, hsc, sect), "day outside its date")
    d11 = list(dts); d11[h_rec] = 255
    expect_bad(make_cdf(ep, mn, d11, hsc, sect), "dynamic threshold fill in an H minute")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect_bad(bytes(raw), "whole-file compression magic")
    expect_bad(good[: len(good) // 2], "truncated file")
    a, _b = outcome(make_cdf(ep, mn, dts, hsc, sect, version="v001.0007"))
    check(a[0] == "bad", "wrong Logical_file_id version not rejected by hit_sectored")
    a, _b = outcome(make_cdf(ep, mn, dts, hsc, sect, rules="Restricted: team use only"))
    check(a[0] == "bad", "changed Rules_of_use not rejected by hit_sectored")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap hit sectored")
        os.close(fd)
        check(hit_sectored.md5_ok(tmp, hashlib.md5(b"imap hit sectored").hexdigest()), "md5 accept")
        check(not hit_sectored.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic counts-sectored CDFs decode byte-exact on both paths; 3 gap layouts kept; 18 rejection cases caught")


if __name__ == "__main__":
    run()
