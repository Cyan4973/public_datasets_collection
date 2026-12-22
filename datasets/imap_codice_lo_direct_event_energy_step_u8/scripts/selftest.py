#!/usr/bin/env python3
"""In-memory self-test on synthetic CoDICE-Lo-L1A-lo-direct-events-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``energy_step`` CDF_UINT1 [8, 10000] per record in FOUR GZIP CVVRs reached
  through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1,
  CVVR2]], VXR2 -> [CVVR3]) -- records spanning several CVVRs;
* ``num_events`` and ``data_quality`` CDF_UINT2 [8] in one GZIP CVVR each;
* the global attributes and energy_step DEPEND_1/DEPEND_2 that codice_lo.py pins.

Exercises codice_lo.decode_day and the independent verify_samples.rederive on
a valid day (byte-exact output in record/priority/slot order, 0 and 127 kept,
one full 10000-event bucket, an empty bucket 7, a suspect bucket dropped) and
on rejections: partial day (record count, span, gap), non-monotonic epoch, day
outside its date, a non-fill value beyond num_events, a fill value inside
num_events, a value of 128 (above the 7-bit field), whole-file compression, a
changed Logical_file_id / Rules_of_use (build path) and a truncated file; plus
the TT2000 midnight arithmetic of both paths and the MD5 ETag check. Exits
non-zero on any mismatch.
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
import codice_lo  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260409"
VERSION = "v001.0006"
NP, NS, FILL = 8, 10000, 255


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, counts, quality, steps: bytes, day=DAY, version=VERSION, rules=codice_lo.RULES_OF_USE) -> bytes:
    """steps: bytes of nrec*8*10000 uint8; counts/quality: flat lists nrec*8."""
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
    rec_s = [bytes(steps[r * NP * NS : (r + 1) * NP * NS]) for r in range(n)]
    rec_n = [struct.pack(f"<{NP}H", *counts[r * NP : (r + 1) * NP]) for r in range(n)]
    rec_q = [struct.pack(f"<{NP}H", *quality[r * NP : (r + 1) * NP]) for r in range(n)]
    # (name, dtype, dims, compressed, records)
    specs = [
        ("epoch", 33, [], False, rec_e),
        ("energy_step", 11, [NP, NS], True, rec_s),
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
        if name == "energy_step":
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

    globals_ = dict(codice_lo.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_codice_l1a_lo-direct-events_{day}_{version}",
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
    mid = codice_lo.tt2000_midnight(DAY)
    epochs = [mid + 42 * 10**9 + r * 239_671_178_112 + rng.randrange(4_000_000) for r in range(nrec)]
    counts, quality = [], []
    steps = bytearray([FILL]) * (nrec * NP * NS)
    want = bytearray()
    level = 90
    for r in range(nrec):
        level = max(40, min(110, level + rng.choice([-1, 0, 0, 1])))
        for p in range(NP):
            if p == 7:
                k = 0                                          # bucket 7 empty, as in the real files
            elif r == 0 and p == 2:
                k = NS                                         # one completely full bucket
            elif r == 5 and p == 0:
                k = 17                                         # carries the 0 and 127 codes
            else:
                k = rng.choice([0, 3, 17, 40, 120, 400])
            ev = bytes(max(0, min(127, level + int(rng.gauss(0, 6)))) for _ in range(k))
            if r == 5 and p == 0:
                ev = b"\x00" + ev[1:-1] + b"\x7f"
            q = 1 if (r == 7 and p == 3) else 0                # one suspect bucket
            counts.append(k)
            quality.append(q)
            base = (r * NP + p) * NS
            steps[base : base + k] = ev
            if not q:
                want += ev
    return epochs, counts, quality, steps, bytes(want)


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        payload, _st = codice_lo.decode_day(raw, day, version)
        a = ("ok", payload)
    except codice_lo.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:60])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            b = ("ok", verify_samples.rederive(p, day))
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:60])
    return a, b


def run() -> None:
    # TT2000 of 2026-04-09T00:00:00 UTC (TAI-UTC 37 s): both paths agree, and
    # are consistent with a real lo-direct-events first record shortly after
    # midnight (CoDICE-Hi file of the same day: 828964906258612480).
    m = codice_lo.tt2000_midnight(DAY)
    check(m == verify_samples.midnight_tt(DAY), "midnight TT2000 differs between paths")
    check(0 < 828964906258612480 - m < 60 * 10**9, f"midnight TT2000 {m} inconsistent with real file")
    check(codice_lo.tt2000_midnight("20170101") == 536500869184000000, "TT2000 2017-01-01")
    rng = random.Random(11)
    nrec = 360
    ep, cn, qu, st_bytes, want = synth_day(nrec, rng)
    good = make_cdf(ep, cn, qu, st_bytes)
    a, b = outcome(good)
    check(a == ("ok", want), f"valid day via codice_lo: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, st = codice_lo.decode_day(good, DAY, VERSION)
    check(st["suspect_buckets_dropped"] == 1 and st["zero_count"] >= 1 and st["max"] == 127
          and st["events_per_priority"][7] == 0 and st["events"] == len(want), f"stats wrong: {st}")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("energy_step")[1]["cvvr_blocks"] == 4, "energy_step should span 4 CVVRs")
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("codice_lo", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    # Day policy drops (decided before the event arrays are walked).
    k = 330
    expect(make_cdf(ep[:k], cn[: k * NP], qu[: k * NP], st_bytes[: k * NP * NS]), "drop", "partial_day_records")
    e2 = list(ep); e2[100] = e2[99]
    expect(make_cdf(e2, cn, qu, st_bytes), "drop", "nonmonotonic_epoch")
    shift = 2 * 86400 * 10**9
    expect(make_cdf([e + shift for e in ep], cn, qu, st_bytes), "drop", "outside_utc_day")
    late = [e + 3000 * 10**9 for e in ep[:-15]]  # starts 00:50, ends before 23:30 -> span
    expect(make_cdf(late, cn[: len(late) * NP], qu[: len(late) * NP], st_bytes[: len(late) * NP * NS]),
           "drop", "partial_day_span")
    gap = [e if i < 200 else e + 700 * 10**9 for i, e in enumerate(ep)]  # one 940 s hole
    expect(make_cdf(gap, cn, qu, st_bytes), "drop", "partial_day_gap")
    # Structural failures.
    b_idx = 10 * NP + 2  # record 10, priority 2
    kk = cn[b_idx]
    check(0 < kk < NS - 10, "test bucket needs a partial fill")
    s3 = bytearray(st_bytes); s3[b_idx * NS + kk + 5] = 123        # non-fill after num_events
    expect(make_cdf(ep, cn, qu, s3), "bad")
    s4 = bytearray(st_bytes); s4[b_idx * NS + 1] = FILL             # fill inside num_events
    expect(make_cdf(ep, cn, qu, s4), "bad")
    s5 = bytearray(st_bytes); s5[b_idx * NS + 2] = 128              # above the 7-bit field
    expect(make_cdf(ep, cn, qu, s5), "bad")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    a, _b = outcome(make_cdf(ep, cn, qu, st_bytes, version="v001.0007"))
    check(a[0] == "bad", "wrong Logical_file_id version not rejected by codice_lo")
    a, _b = outcome(make_cdf(ep, cn, qu, st_bytes, rules="Restricted: team use only"))
    check(a[0] == "bad", "changed Rules_of_use not rejected by codice_lo")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap codice lo")
        os.close(fd)
        check(codice_lo.md5_ok(tmp, hashlib.md5(b"imap codice lo").hexdigest()), "md5 accept")
        check(not codice_lo.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic lo-direct-events CDFs decode byte-exact on both paths; 12 rejection cases caught")


if __name__ == "__main__":
    run()
