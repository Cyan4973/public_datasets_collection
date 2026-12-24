#!/usr/bin/env python3
"""In-memory self-test on synthetic CoDICE-Lo-L1B-lo-counters-aggregated-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``sta`` CDF_DOUBLE [128, 6] per record in FOUR GZIP CVVRs reached through a
  VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1, CVVR2]],
  VXR2 -> [CVVR3]);
* ``acquisition_time_per_esa_step`` CDF_DOUBLE [128] (GZIP CVVR) with the five
  real acquisition times and 24 fill (-1e31) steps, as in the real files;
* ``quality_flags`` / ``data_quality`` CDF_UINT1 scalars (GZIP CVVR);
* the pinned global attributes and the sta / acquisition-time variable
  attributes (DEPEND_1/2, UNITS, CATDESC, CDF_DOUBLE FILLVAL) checked by
  codice_sta.py.

The sta values are generated exactly as the SDC does (integer count k divided
by acquisition_time * 2 in float64). Exercises codice_sta.decode_day and the
independent verify_samples.rederive on a valid day (byte-exact output in
record/step/pair order; gain-test record qf=1, missing-HK qf=8, fill qf=255 and
data_quality=1 records dropped; fill steps dropped; zeros kept) and on
rejections: an off-lattice value (one ulp), a negative value, a NaN, a value on
a step without acquisition time, non-monotonic epoch, a day with too few
values, whole-file compression magic, a truncated file, and (build path) a
changed Logical_file_id / Rules_of_use / FILLVAL; plus the MD5 ETag check.
Exits non-zero on any mismatch.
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
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import codice_sta  # noqa: E402  (puts the shared cdf3 reader on sys.path)
import cdf3  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260315"
VERSION = "v002.0008"
NST, NPR, FILL = 128, 6, -1e31
TIMES = [0.5787083333333333] * 4 + [0.28935416666666663] * 8 + [0.19290277777777778] * 12 \
    + [0.14467708333333332] * 16 + [0.11574166666666666] * 40 + [0.19290277777777778] * 24 + [FILL] * 24


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, sta, acq, qf, dq, day=DAY, version=VERSION, rules=codice_sta.RULES_OF_USE,
             fillval=FILL) -> bytes:
    """sta: flat floats nrec*128*6; acq: flat floats nrec*128; qf/dq: ints nrec."""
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
    per = NST * NPR
    rec_e = [struct.pack("<q", e) for e in epochs]
    rec_s = [struct.pack(f"<{per}d", *sta[r * per : (r + 1) * per]) for r in range(n)]
    rec_t = [struct.pack(f"<{NST}d", *acq[r * NST : (r + 1) * NST]) for r in range(n)]
    rec_q = [struct.pack("<B", x) for x in qf]
    rec_d = [struct.pack("<B", x) for x in dq]
    specs = [
        ("epoch", 33, [], False, rec_e),
        ("sta", 45, [NST, NPR], True, rec_s),
        ("acquisition_time_per_esa_step", 45, [NST], True, rec_t),
        ("quality_flags", 11, [], True, rec_q),
        ("data_quality", 11, [], True, rec_d),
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
        if name == "sta":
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

    globals_ = dict(codice_sta.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_codice_l1b_lo-counters-aggregated_{day}_{version}",
        "Start_date": day,
        "Data_version": version[1:],
        "Rules_of_use": rules,
    })
    # variable attributes: name -> {var_num: value}; float values are CDF_DOUBLE
    var_attrs = {
        "CATDESC": {1: "Start A"},
        "DEPEND_1": {1: "esa_step", 2: "esa_step"},
        "DEPEND_2": {1: "spin_sector_pairs"},
        "UNITS": {1: "counts/s", 2: "s"},
        "FILLVAL": {1: fillval, 2: FILL},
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
            vb = value.encode()
            pq(adr + 20, aedr(5, attr_num, 51, 0, vb, len(vb)))
        else:
            prev_e = None
            for entry, val in value.items():
                if isinstance(val, float):
                    e_off = aedr(9, attr_num, 45, entry, struct.pack("<d", val), 1)
                else:
                    vb = val.encode()
                    e_off = aedr(9, attr_num, 51, entry, vb, len(vb))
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


def synth_day(nrec: int, rng: random.Random):
    epochs = [827000000000000000 + r * 239_671_178_112 + rng.randrange(4_000_000) for r in range(nrec)]
    qf = [0] * nrec
    dq = [0] * nrec
    qf[3], qf[4], qf[9], dq[12] = 1, 1, 8, 1          # gain test, missing HK, data_quality suspect
    qf[15] = 255                                     # fill quality flag
    sta, acq, want = [], [], []
    level = 12
    for r in range(nrec):
        level = max(2, min(400, level + rng.choice([-2, -1, 0, 1, 2])))
        for s in range(NST):
            t = TIMES[s]
            acq.append(t)
            for p in range(NPR):
                if t == FILL:
                    sta.append(FILL)
                    continue
                k = max(0, int(rng.gauss(level, 3 + level ** 0.5)))
                if r == 1 and s == 5 and p == 0:
                    k = 0
                if r == 2 and s == 7 and p == 1:
                    k = 4000
                v = k / (t * 2.0)
                sta.append(v)
                if qf[r] == 0 and dq[r] == 0:
                    want.append(v)
    return epochs, sta, acq, qf, dq, struct.pack(f"<{len(want)}d", *want)


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        payload, _st = codice_sta.decode_day(raw, day, version)
        a = ("ok", payload)
    except codice_sta.DayRejected as exc:
        a = ("drop", exc.reason)
    except (codice_sta.ContentError, cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:60])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            b = ("ok", verify_samples.rederive(p)[0])
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:60])
    return a, b


def run() -> None:
    rng = random.Random(7)
    nrec = 24
    ep, sta, acq, qf, dq, want = synth_day(nrec, rng)
    good = make_cdf(ep, sta, acq, qf, dq)
    a, b = outcome(good)
    check(a == ("ok", want), f"valid day via codice_sta: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, st = codice_sta.decode_day(good, DAY, VERSION)
    check(st["records_flagged_dropped"] == 5 and st["zero_count"] >= 1 and st["max_count_k"] == 4000
          and st["fill_values_dropped"] == (nrec - 5) * 24 * NPR and st["values"] == len(want) // 8
          and len(st["acquisition_times"]) == 5, f"stats wrong: {st}")
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "x.cdf").write_bytes(good)
        _p2, facts = verify_samples.rederive(Path(td) / "x.cdf")
    check(facts == {"records": nrec, "records_flagged_dropped": 5, "fill_values_dropped": st["fill_values_dropped"],
                    "values_in_kept_records": (nrec - 5) * NST * NPR}, f"verify facts wrong: {facts}")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("sta")[1]["cvvr_blocks"] == 4, "sta should span 4 CVVRs")
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("codice_sta", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    idx = 0 * NST * NPR + 50 * NPR + 2          # record 0 (kept), step 50, pair 2
    check(sta[idx] > 0, "test slot must be a positive kept value")
    s1 = list(sta); s1[idx] = math.nextafter(s1[idx], math.inf)
    expect(make_cdf(ep, s1, acq, qf, dq), "bad")                 # off-lattice by one ulp
    s2 = list(sta); s2[idx] = -s2[idx]
    expect(make_cdf(ep, s2, acq, qf, dq), "bad")                 # negative
    s3 = list(sta); s3[idx] = float("nan")
    expect(make_cdf(ep, s3, acq, qf, dq), "bad")                 # NaN
    s4 = list(sta); s4[0 * NST * NPR + 110 * NPR] = 8.0
    expect(make_cdf(ep, s4, acq, qf, dq), "bad")                 # value on a fill-time step
    e2 = list(ep); e2[10] = e2[9]
    expect(make_cdf(e2, sta, acq, qf, dq), "bad")                # non-monotonic epoch
    s5 = list(sta); s5[idx] = FILL                              # one extra fill value: still ok
    a5, b5 = outcome(make_cdf(ep, s5, acq, qf, dq))
    check(a5[0] == b5[0] == "ok" and a5[1] == b5[1] and len(a5[1]) == len(want) - 8, "extra fill not dropped")
    qf_all = [1] * nrec
    expect(make_cdf(ep, sta, acq, qf_all, dq), "drop", "too_few_values")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    for kw in ({"version": "v002.0009"}, {"rules": "Restricted: team use only"}, {"fillval": -9.0e30}):
        a, _b = outcome(make_cdf(ep, sta, acq, qf, dq, **kw))
        check(a[0] == "bad", f"changed {list(kw)[0]} not rejected by codice_sta")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap codice lo l1b")
        os.close(fd)
        check(codice_sta.md5_ok(tmp, hashlib.md5(b"imap codice lo l1b").hexdigest()), "md5 accept")
        check(not codice_sta.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic lo-counters-aggregated CDFs decode byte-exact on both paths; "
          "12 rejection/policy cases caught")


if __name__ == "__main__":
    run()
