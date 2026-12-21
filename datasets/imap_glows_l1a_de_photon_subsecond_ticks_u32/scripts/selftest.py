#!/usr/bin/env python3
"""In-memory self-test on synthetic GLOWS-L1A-direct-event-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``direct_events`` CDF_DOUBLE [W, 4] per record in FOUR GZIP CVVRs reached
  through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1,
  CVVR2]], VXR2 -> [CVVR3]), with DEPEND_0/1/2 and a CDF_DOUBLE FILLVAL;
* ``glows_sclk_last_pps`` CDF_DOUBLE and four CDF_UINT1 flags in one GZIP
  CVVR each;
* the global attributes glows_de.py pins.

Each synthetic record mimics a real PPS interval: events at seconds P from the
PPS sub-second tick up to 1,999,999, then a reset to seconds P + 1 and ticks
below the next PPS tick, padded with all-zero rows. Exercises
glows_de.decode_pointing and the independent verify_samples.rederive on a
valid pointing (byte-exact uint32 output in stored order; records dropped for
each reason: empty, hv test, pps-invalid, seconds outside the PPS window,
unsorted, zero row inside the events, NaN row), on FILLVAL padding instead of
zeros, and on rejections: low valid-record fraction, too few events, a
subseconds of 2,000,000, a non-integral subseconds, whole-file compression, a
truncated file, and (build path) a changed Logical_file_id / Rules_of_use /
Acknowledgement; plus the MD5 ETag check. Exits non-zero on any mismatch.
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
import glows_de  # noqa: E402
import verify_samples  # noqa: E402

RP, DAY, VERSION = "00326", "20260731", "v001.0003"
W = 60
FILLV = 4294967295.0
NAN = float("nan")


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(recs, pps, flags, version=VERSION, rules=glows_de.RULES_OF_USE, ack=glows_de.ACKNOWLEDGEMENT) -> bytes:
    """recs: list of per-record row lists (each exactly W rows of 4 floats);
    pps: per-record float; flags: dict name -> per-record int."""
    n = len(recs)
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
    rec_e = [struct.pack("<q", 838791562286815104 + r * 10**9) for r in range(n)]
    rec_d = [struct.pack(f"<{4 * W}d", *[v for row in rows for v in row]) for rows in recs]
    rec_p = [struct.pack("<d", p) for p in pps]
    specs = [
        ("epoch", 33, [], False, rec_e),
        ("direct_events", 45, [W, 4], True, rec_d),
        ("glows_sclk_last_pps", 45, [], True, rec_p),
    ]
    for name in glows_de.FLAG_VARS_ZERO + glows_de.FLAG_VARS_ONE:
        specs.append((name, 11, [], True, [struct.pack("<B", v) for v in flags[name]]))
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, recs_b) in enumerate(specs):
        flags_v = 1 | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if comp else -1
        nd = len(dims)
        rec = (struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, len(recs_b) - 1, 0, 0, flags_v,
                           0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
               + struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd)))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(recs_b, first, last, compressed):
        data = b"".join(recs_b[first : last + 1])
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

    for (name, _dt, _dims, comp, recs_b), vdr in zip(specs, vdrs):
        m = len(recs_b)
        if name == "direct_events":
            a, b, c = m // 5, m // 2, (3 * m) // 4
            l0 = leaf(recs_b, 0, a - 1, comp)
            l1 = leaf(recs_b, a, b - 1, comp)
            l2 = leaf(recs_b, b, c - 1, comp)
            l3 = leaf(recs_b, c, m - 1, comp)
            nested = vxr([(a, b - 1, l1), (b, c - 1, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, c - 1, nested)], n_entries=4)
            v2 = vxr([(c, m - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        elif name == "epoch":
            h = m // 3
            l0 = leaf(recs_b, 0, h - 1, False)
            l1 = leaf(recs_b, h, m - 1, False)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        else:
            l0 = leaf(recs_b, 0, m - 1, comp)
            head = tail = vxr([(0, m - 1, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    globals_ = dict(glows_de.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": glows_de.logical_file_id(RP, DAY, version),
        "Start_date": DAY,
        "Data_version": version[1:],
        "Repointing": f"repoint{RP}",
        "Rules_of_use": rules,
        "Acknowledgement": ack,
    })
    # variable-scope attributes of direct_events (zVariable number 1)
    var_attrs = {"DEPEND_0": (51, "epoch"), "DEPEND_1": (51, "within_the_second"),
                 "DEPEND_2": (51, "direct_event_components"), "FILLVAL": (45, FILLV)}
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
            dtype, v = value
            if dtype == 51:
                vb = v.encode()
                pq(adr + 48, aedr(9, attr_num, 51, 1, vb, len(vb)))
            else:
                pq(adr + 48, aedr(9, attr_num, 45, 1, struct.pack("<d", v), 1))
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth(nrec: int, rng: random.Random, pad_row=(0.0, 0.0, 0.0, 0.0), specials=True, lo=40):
    """Return (recs, pps, flags, expected subseconds list)."""
    recs, pps, want = [], [], []
    flags = {n: [0] * nrec for n in glows_de.FLAG_VARS_ZERO}
    flags.update({n: [1] * nrec for n in glows_de.FLAG_VARS_ONE})
    P = 523107455
    pps_tick = 124590
    for r in range(nrec):
        P += 1 if rng.random() > 0.02 else rng.randrange(2, 300)
        next_tick = pps_tick + rng.randrange(-80, 80)
        k = rng.randrange(lo, W + 1)
        n1 = int(k * 0.93)
        t1 = sorted(rng.sample(range(pps_tick, 2_000_000), n1))
        t2 = sorted(rng.sample(range(0, next_tick), k - n1))
        rows = [(float(P), float(t), float(rng.randrange(12)), 0.0) for t in t1]
        rows += [(float(P + 1), float(t), float(rng.randrange(12)), 0.0) for t in t2]
        keep = True
        if specials:
            if r == 3:
                flags["hv_test_in_progress"][r] = 1; keep = False
            elif r == 5:
                flags["glows_time_on_pps_valid"][r] = 0; keep = False
            elif r == 7:
                rows[len(rows) // 2] = (386170966.0, 12345.0, 0.0, 0.0); keep = False
            elif r == 9:
                rows[2], rows[3] = rows[3], rows[2]; keep = False
            elif r == 11:
                rows = []; keep = False
            elif r == 13:
                rows[4] = (0.0, 0.0, 0.0, 0.0); keep = False
            elif r == 15:
                rows[6] = (NAN, NAN, NAN, NAN); keep = False
            elif r == 17 and t2:
                rows[n1] = (float(P + 1), 0.0, 3.0, 0.0)          # first tick after the reset is 0
            elif r == 19 and t1:
                rows[n1 - 1] = (float(P), 1999999.0, 2.0, 0.0)
        if keep:
            want.extend(int(x[1]) for x in rows)
        recs.append(rows + [pad_row] * (W - len(rows)))
        pps.append(float(P))
        pps_tick = next_tick
    return recs, pps, flags, want


def outcome(raw: bytes, version: str = VERSION):
    try:
        payload, st = glows_de.decode_pointing(raw, RP, DAY, version)
        a = ("ok", payload)
    except glows_de.PointingRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:70])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            vals = verify_samples.rederive(p)
            b = ("ok", struct.pack(f"<{len(vals)}I", *vals))
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:70])
    return a, b


def run() -> None:
    rng = random.Random(7)
    nrec = 2400
    recs, pps, flags, want = synth(nrec, rng)
    check(len(want) > glows_de.MIN_EVENTS, f"synthetic pointing too small ({len(want)})")
    want_b = struct.pack(f"<{len(want)}I", *want)
    good = make_cdf(recs, pps, flags)
    a, b = outcome(good)
    check(a == ("ok", want_b), f"valid pointing via glows_de: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want_b), f"valid pointing via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, st = glows_de.decode_pointing(good, RP, DAY, VERSION)
    d = st["dropped_records"]
    check(d == {"empty": 1, "test_or_invalid_flag": 2, "fill_inside_events": 2,
                "seconds_outside_pps_window": 1, "unsorted_events": 1}, f"drop counts wrong: {d}")
    check(st["min"] == 0 and st["max"] == 1999999 and st["kept_records"] == nrec - 7, f"stats wrong: {st}")
    check(st["cvvr_blocks"] == 4, "direct_events should span 4 CVVRs")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    # FILLVAL padding instead of zeros decodes identically.
    rf, pf, ff, wf = synth(nrec, random.Random(7), pad_row=(FILLV,) * 4)
    check(wf == want, "synthetic generator not deterministic")
    a, b = outcome(make_cdf(rf, pf, ff))
    check(a == ("ok", want_b) and b == ("ok", want_b), f"FILLVAL padding: {a[0]} / {b[0]}")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("glows_de", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    # Pointing-policy drops.
    fl = {k: list(v) for k, v in flags.items()}
    for r in range(100, 100 + nrec // 8):
        fl["hv_test_in_progress"][r] = 1
    expect(make_cdf(recs, pps, fl), "drop", "low_valid_record_fraction")
    rs, ps, fs, _w = synth(600, random.Random(3), specials=False)
    expect(make_cdf(rs, ps, fs), "drop", "too_few_events")
    # Fatal value errors inside otherwise valid records.
    r2 = [list(x) for x in recs]
    last_p = max(i for i, x in enumerate(r2[30]) if x[0] == pps[30])
    r2[30][last_p] = (pps[30], 2000000.0, 0.0, 0.0)                # still sorted, out of range
    expect(make_cdf(r2, pps, flags), "bad")
    r3 = [list(x) for x in recs]
    r3[40][2] = (r3[40][2][0], r3[40][2][1] + 0.5, 0.0, 0.0)
    expect(make_cdf(r3, pps, flags), "bad")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    for kw in ({"version": "v001.0004"}, {"rules": "Restricted: team use only"},
               {"ack": "Proprietary data; do not redistribute."}):
        a, _b = outcome(make_cdf(recs, pps, flags, **kw), version=VERSION)
        check(a[0] == "bad", f"changed metadata {kw} not rejected by glows_de")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap glows")
        os.close(fd)
        check(glows_de.md5_ok(tmp, hashlib.md5(b"imap glows").hexdigest()), "md5 accept")
        check(not glows_de.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print(f"selftest ok: synthetic GLOWS DE CDFs decode byte-exact on both paths ({len(want)} events, "
          f"7 record-drop cases, FILLVAL padding); 9 rejection cases caught")


if __name__ == "__main__":
    run()
