#!/usr/bin/env python3
"""In-memory self-test on synthetic CoDICE-Hi-L1A-hi-direct-events-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``ssd_energy`` CDF_UINT2 [6, 10000] per record in FOUR GZIP CVVRs reached
  through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1,
  CVVR2]], VXR2 -> [CVVR3]) -- records spanning several CVVRs;
* ``num_events`` and ``data_quality`` CDF_UINT2 [6] in one GZIP CVVR each;
* the global attributes and ssd_energy DEPEND_1/DEPEND_2 that codice_hi.py pins.

Exercises codice_hi.decode_day and the independent verify_samples.rederive on
a valid day (byte-exact little-endian output in record/priority/slot order,
zeros and 2047 kept, a suspect bucket dropped) and on rejections: partial day
(record count, span, gap), non-monotonic epoch, day outside its date, a
non-fill value beyond num_events, a fill value inside num_events, a value
above 2047, whole-file compression, a changed Logical_file_id / Rules_of_use
(build path) and a truncated file; plus the TT2000 midnight arithmetic of both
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
import codice_hi  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260409"
VERSION = "v001.0006"
NP, NS, FILL = 6, 10000, 65535


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, counts, quality, energy, day=DAY, version=VERSION, rules=codice_hi.RULES_OF_USE) -> bytes:
    """energy: flat list nrec*6*10000 uint16; counts/quality: flat nrec*6."""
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
    rec_e = [struct.pack("<q", e) for e in epochs]
    rec_s = [struct.pack(f"<{NP * NS}H", *energy[r * NP * NS : (r + 1) * NP * NS]) for r in range(n)]
    rec_n = [struct.pack(f"<{NP}H", *counts[r * NP : (r + 1) * NP]) for r in range(n)]
    rec_q = [struct.pack(f"<{NP}H", *quality[r * NP : (r + 1) * NP]) for r in range(n)]
    # (name, dtype, dims, compressed, records)
    specs = [
        ("epoch", 33, [], False, rec_e),
        ("ssd_energy", 12, [NP, NS], True, rec_s),
        ("num_events", 12, [NP], True, rec_n),
        ("data_quality", 12, [NP], True, rec_q),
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
        if name == "ssd_energy":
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

    globals_ = dict(codice_hi.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_codice_l1a_hi-direct-events_{day}_{version}",
        "Start_date": day,
        "Data_version": version[1:],
        "Rules_of_use": rules,
    })
    var_attrs = {"DEPEND_1": {1: "priority"}, "DEPEND_2": {1: "event_num"}}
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
            for entry, text in value.items():
                vb = text.encode()
                pq(adr + 48, aedr(9, attr_num, 51, entry, vb, len(vb)))
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth_day(nrec: int, rng: random.Random):
    mid = codice_hi.tt2000_midnight(DAY)
    epochs = [mid + 42 * 10**9 + r * 239_671_178_112 + rng.randrange(4_000_000) for r in range(nrec)]
    counts, quality, energy, want = [], [], [], []
    for r in range(nrec):
        for p in range(NP):
            k = rng.choice([0, 0, 3, 17, 40, 120]) if p != 2 else rng.randrange(50, 300)
            if r == 0 and p == 2:
                k = NS  # one completely full bucket
            if p == 1:
                ev = [0] * k                                   # TOF-only bucket: no SSD energy
            else:
                ev = [min(2047, max(0, int(rng.gauss(420, 250)))) for _ in range(k)]
            if r == 5 and p == 0 and k:
                ev[0] = 2047
            q = 1 if (r == 7 and p == 3) else 0                # one suspect bucket
            counts.append(k)
            quality.append(q)
            energy.extend(ev + [FILL] * (NS - k))
            if not q:
                want.extend(ev)
    return epochs, counts, quality, energy, want


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        payload, _st = codice_hi.decode_day(raw, day, version)
        a = ("ok", payload)
    except codice_hi.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:60])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            vals = verify_samples.rederive(p, day)
            b = ("ok", struct.pack(f"<{len(vals)}H", *vals))
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:60])
    return a, b


def run() -> None:
    # TT2000 of 2026-04-09T00:00:00 UTC (TAI-UTC 37 s): both paths agree, and
    # the real file's first record (00:00:42.07 UTC) is 828964906258612480.
    m = codice_hi.tt2000_midnight(DAY)
    check(m == verify_samples.midnight_tt(DAY), "midnight TT2000 differs between paths")
    check(0 < 828964906258612480 - m < 60 * 10**9, f"midnight TT2000 {m} inconsistent with real file")
    check(codice_hi.tt2000_midnight("20170101") == 536500869184000000, "TT2000 2017-01-01")
    rng = random.Random(11)
    nrec = 360
    ep, cn, qu, en, want = synth_day(nrec, rng)
    want_b = struct.pack(f"<{len(want)}H", *want)
    good = make_cdf(ep, cn, qu, en)
    a, b = outcome(good)
    check(a == ("ok", want_b), f"valid day via codice_hi: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want_b), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, st = codice_hi.decode_day(good, DAY, VERSION)
    check(st["suspect_buckets_dropped"] == 1 and st["code_2047_count"] >= 1 and st["zero_count"] > 0,
          f"stats wrong: {st}")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("ssd_energy")[1]["cvvr_blocks"] == 4, "ssd_energy should span 4 CVVRs")
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("codice_hi", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    # Day policy drops (cheap: decided before the event arrays are walked).
    k = 330
    expect(make_cdf(ep[:k], cn[: k * NP], qu[: k * NP], en[: k * NP * NS]), "drop", "partial_day_records")
    e2 = list(ep); e2[100] = e2[99]
    expect(make_cdf(e2, cn, qu, en), "drop", "nonmonotonic_epoch")
    shift = 2 * 86400 * 10**9
    expect(make_cdf([e + shift for e in ep], cn, qu, en), "drop", "outside_utc_day")
    late = [e + 3000 * 10**9 for e in ep[:-15]]  # starts 00:50, ends before 23:30 -> span
    expect(make_cdf(late, cn[: len(late) * NP], qu[: len(late) * NP], en[: len(late) * NP * NS]),
           "drop", "partial_day_span")
    gap = [e if i < 200 else e + 700 * 10**9 for i, e in enumerate(ep)]  # one 940 s hole
    expect(make_cdf(gap, cn, qu, en), "drop", "partial_day_gap")
    # Structural failures.
    b_idx = 10 * NP + 2  # record 10, priority 2
    e3 = list(en); e3[b_idx * NS + cn[b_idx] + 5] = 123
    expect(make_cdf(ep, cn, qu, e3), "bad")
    e4 = list(en); e4[b_idx * NS + 1] = FILL
    expect(make_cdf(ep, cn, qu, e4), "bad")
    e5 = list(en); e5[b_idx * NS + 2] = 2048
    expect(make_cdf(ep, cn, qu, e5), "bad")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    a, _b = outcome(make_cdf(ep, cn, qu, en, version="v001.0007"))
    check(a[0] == "bad", "wrong Logical_file_id version not rejected by codice_hi")
    a, _b = outcome(make_cdf(ep, cn, qu, en, rules="Restricted: team use only"))
    check(a[0] == "bad", "changed Rules_of_use not rejected by codice_hi")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap codice hi")
        os.close(fd)
        check(codice_hi.md5_ok(tmp, hashlib.md5(b"imap codice hi").hexdigest()), "md5 accept")
        check(not codice_hi.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic hi-direct-events CDFs decode byte-exact on both paths; 12 rejection cases caught")


if __name__ == "__main__":
    run()
