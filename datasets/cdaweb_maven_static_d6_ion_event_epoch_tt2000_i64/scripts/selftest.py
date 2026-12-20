#!/usr/bin/env python3
"""In-memory self-test on synthetic MAVEN-STATIC-d6-events-shaped CDF v3 files.

Builds uncompressed CDFs in the network (big-endian, encoding 1) data encoding
with:

* ``epoch`` CDF_TIME_TT2000 split over FOUR raw VVRs reached through a VXRnext
  chain and a nested VXR (VXR1 -> [VVR0, VXRn -> [VVR1, VVR2]], VXR2 -> [VVR3]);
* ``time_unix`` CDF_DOUBLE in two GZIP CVVRs (per-variable CPR);
* ``num_dists`` CDF_INT4 and ``apid`` CDF_CHAR[2] non-record-varying variables;
* the global / variable attributes that maven_d6.py checks.

Exercises maven_d6.decode_day and the independent verify_samples.rederive on:
a valid day (byte-exact little-endian output, one tie kept and counted), and
rejections for a compressed epoch, whole-file compression, a backward step,
a FILLVAL, a time_unix disagreement, a day outside its file date, too few
events, a wrong Logical_file_id, a changed Rules_of_use and a truncated file;
plus the TT2000 leap-second arithmetic and the MD5 ETag check.
Exits non-zero on any mismatch; writes only one temporary file.
"""
from __future__ import annotations

import datetime as dt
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
import maven_d6  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20230102"
FILL = -(2**63)


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs: list[int], unix: list[float], day: str = DAY, compress_epoch: bool = False,
             rules: str = "Open Data for Scientific Use") -> bytes:
    n = len(epochs)
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 9, 1, 3, 0, 0, 0, 3, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    # (name, dtype, num_elems, record_varies, compressed, per-record bytes)
    specs = [
        ("epoch", 33, 1, True, compress_epoch, [struct.pack(">q", e) for e in epochs]),
        ("time_unix", 45, 1, True, True, [struct.pack(">d", u) for u in unix]),
        ("num_dists", 4, 1, False, False, [struct.pack(">i", n)]),
        ("apid", 51, 2, False, False, [b"d6"]),
    ]
    vdrs = []
    prev = None
    for num, (name, dtype, ne, varies, comp, _recs) in enumerate(specs):
        flags_v = (1 if varies else 0) | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if comp else -1
        rec = struct.pack(">qiqiiqqiiiiiiiqi256si", 344, 8, 0, dtype, len(_recs) - 1, 0, 0, flags_v,
                          0, 0, 0, -1, ne, num, cpr_off, 0, name256(name), 0)
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(recs, first, last, compressed):
        data = b"".join(recs[first:last + 1])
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

    for (name, _dt, _ne, _v, comp, recs), vdr in zip(specs, vdrs):
        m = len(recs)
        if name == "epoch":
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
        elif name == "time_unix":
            h = m // 3
            l0 = leaf(recs, 0, h - 1, True)
            l1 = leaf(recs, h, m - 1, True)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        else:
            l0 = leaf(recs, 0, m - 1, False)
            head = tail = vxr([(0, m - 1, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    def text(s):
        return (51, s.encode(), len(s.encode()))

    def tt(x):
        return (33, struct.pack(">q", x), 1)

    globals_ = {
        "Logical_source": "mvn_sta_l2_d6-events",
        "Logical_file_id": f"mvn_sta_l2_d6-events_{day}_v02",
        "Project": "MAVEN",
        "Rules_of_use": rules,
        "Generation_date": "2014-04-28",
        "Data_version": "0",
    }
    var_attrs = {
        "UNITS": {0: text("nanosec"), 1: text("sec")},
        "FILLVAL": {0: tt(FILL)},
        "VALIDMIN": {0: tt(438004867184000000)},
        "VALIDMAX": {0: tt(1293883209184000000)},
    }
    prev_adr = None
    attr_num = 0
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
            dt_, vb, ne = text(value)
            pq(adr + 20, aedr(5, attr_num, dt_, 0, vb, ne))
        else:
            last = None
            for entry, (dt_, vb, ne) in value.items():
                e = aedr(9, attr_num, dt_, entry, vb, ne)
                if last is None:
                    pq(adr + 48, e)
                else:
                    pq(last + 12, e)
                last = e
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth_events(n: int, rng: random.Random, day: str = DAY) -> tuple[list[int], list[float]]:
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    t = maven_d6.tt2000_of_utc_midnight(d) + 3600 * 10**9 + 128 * rng.randrange(10**6)
    off = min(maven_d6.unix_offsets_ns(d))
    ep, un = [], []
    for i in range(n):
        r = rng.random()
        t += 61056 if r < 0.7 else 60928 if r < 0.85 else 128 * rng.randrange(15000, 400000)
        ep.append(t)
        un.append((t - off) / 1e9)
    return ep, un


def outcome(raw: bytes, day: str = DAY):
    """Return ('ok', bytes) / ('drop', reason) / ('bad', msg) for both code paths."""
    try:
        payload, st = maven_d6.decode_day(raw, day)
        a = ("ok", payload, st["ties"])
    except maven_d6.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:60])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            ep, ties = verify_samples.rederive(p, day)
            b = ("ok", struct.pack(f"<{len(ep)}q", *ep), ties)
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except (verify_samples.Bad, struct.error, KeyError, Exception) as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:60])
    return a, b


def run() -> None:
    # TT2000 arithmetic: 2017-01-01T00:00:00 UTC is TT2000 536500869184000000 ns.
    check(maven_d6.tt2000_of_utc_midnight(dt.date(2017, 1, 1)) == 536500869184000000, "TT2000 2017-01-01")
    check(maven_d6.tt2000_of_utc_midnight(dt.date(2015, 1, 1)) == 473342467184000000, "TT2000 2015-01-01")
    check(verify_samples.midnight_tt(dt.date(2016, 7, 25)) == maven_d6.tt2000_of_utc_midnight(dt.date(2016, 7, 25)),
          "verify/build midnight mismatch")
    rng = random.Random(7)
    ep, un = synth_events(3000, rng)
    ep[1500] = ep[1499]  # one tie (kept and counted)
    un[1500] = un[1499]
    want = struct.pack(f"<{len(ep)}q", *ep)
    a, b = outcome(make_cdf(ep, un))
    check(a == ("ok", want, 1), f"valid day via maven_d6: {a[:1]} {a[2:] if a[0] == 'ok' else a[1]}")
    check(b == ("ok", want, 1), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else b[2]}")
    cdf = cdf3.CDF(make_cdf(ep, un))
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 4, "epoch should span 4 VVRs")
    check(cdf.read_records("time_unix")[1]["cvvr_blocks"] == 2, "time_unix should span 2 CVVRs")

    def expect(raw, kind, reason=None, day=DAY):
        a, b = outcome(raw, day)
        for path, o in (("maven_d6", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason), f"{path}: expected {kind}/{reason}, got {o[:2] if o[0] != 'ok' else 'ok'}")

    expect(make_cdf(ep, un, compress_epoch=True), "bad")
    raw = bytearray(make_cdf(ep, un))
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    e2 = list(ep); e2[2000] = e2[1998] - 1
    expect(make_cdf(e2, un), "drop", "nonmonotonic")
    e2 = list(ep); e2[10] = FILL
    expect(make_cdf(e2, un), "drop", "fill_value")
    u2 = list(un); u2[2500] += 0.001
    expect(make_cdf(ep, u2), "drop", "time_unix_mismatch")
    shift = 2 * 86400 * 10**9
    expect(make_cdf([e + shift for e in ep], [u + 2 * 86400 for u in un]), "drop", "outside_utc_day")
    expect(make_cdf(ep[:500], un[:500]), "drop", "too_few_events")
    a, _b = outcome(make_cdf(ep, un, day="20230103"))
    check(a[0] == "bad", "wrong Logical_file_id day not rejected by maven_d6")
    a, _b = outcome(make_cdf(ep, un, rules="Research purposes only"))
    check(a[0] == "bad", "changed Rules_of_use not rejected by maven_d6")
    full = make_cdf(ep, un)
    expect(full[: len(full) // 2], "bad")
    # A 2016 day (leap count 4) validates with its own offset.
    ep16, un16 = synth_events(2000, rng, day="20160725")
    a, b = outcome(make_cdf(ep16, un16, day="20160725"), day="20160725")
    check(a[0] == "ok" and b[0] == "ok", "2016 day (4 leap seconds) should validate")
    # MD5 ETag check.
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"maven static d6")
        os.close(fd)
        check(maven_d6.md5_ok(tmp, hashlib.md5(b"maven static d6").hexdigest()), "md5 accept")
        check(not maven_d6.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic d6-events CDFs decode byte-exact on both paths; 11 rejection cases caught")


if __name__ == "__main__":
    run()
