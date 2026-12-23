#!/usr/bin/env python3
"""In-memory self-test on synthetic MAVEN-LPW-L0b-HSBM-shaped CDF v3 files.

Builds network-encoded (big-endian) CDFs with a record-varying CDF_FLOAT
``data`` zVariable of dims [4097] (4096 'E12 DN' + 'Orbit mode', LABELS and
L0_DATAFILE attributes as in the real files), a CDF_DOUBLE ``time_unix`` and a
CDF_TIME_TT2000 ``epoch``, in four storage layouts:

* one raw VVR (the layout of every probed real file);
* three raw VVRs reached through a VXRnext chain and a nested VXR;
* two GZIP CVVRs (compressed variable with a CPR);
* time_unix stored in a VVR with records allocated beyond MaxRec.

Checks that lpw_hsbm.decode_day and the independent
verify_samples.rederive both produce the exact expected '<h' bytes (orbit-mode
word stripped from every record), and that both apply the same day policy:
non-integral value, value 8192, value -8193, NaN, non-integral orbit mode,
time outside the UTC day; plus structural failures (wrong LABELS - build
path, burst-count mismatch, truncated file) and the MD5 helper.
Exits non-zero on any mismatch; writes only temporary files.
"""
from __future__ import annotations

import calendar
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
import lpw_hsbm  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20150704"
NE = 4097


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(recs: list[list[float]], times: list[float], layout: str = "single", day: str = DAY,
             labels: str | None = None) -> bytes:
    n = len(recs)
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 6, 1, 3, 0, 0, 3, 3, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    data_recs = [struct.pack(f">{NE}f", *r) for r in recs]
    time_recs = [struct.pack(">d", t) for t in times]
    epoch_recs = [struct.pack(">q", int((t - 946727935.816) * 1e9)) for t in times]
    compressed = layout == "cvvr"
    specs = [("data", 44, [NE], compressed, data_recs),
             ("epoch", 33, [], False, epoch_recs),
             ("time_unix", 45, [], False, time_recs)]
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, rs) in enumerate(specs):
        flags_v = 1 | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if comp else -1
        nd = len(dims)
        rec = struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, len(rs) - 1, 0, 0, flags_v,
                          0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
        rec += struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(rs, first, last, comp, extra_alloc=0):
        data = b"".join(rs[first:last + 1])
        if comp:
            gz = gzip.compress(data, compresslevel=6, mtime=0)
            return add(struct.pack(">qiiq", 24 + len(gz), 13, 0, len(gz)) + gz)
        data += b"\x00" * (len(rs[0]) * extra_alloc)
        return add(struct.pack(">qi", 12 + len(data), 7) + data)

    def vxr(entries, n_entries=None):
        n_entries = n_entries or len(entries)
        pad = n_entries - len(entries)
        return add(struct.pack(">qiqii", 28 + 16 * n_entries, 6, 0, n_entries, len(entries))
                   + struct.pack(f">{n_entries}i", *([e[0] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}i", *([e[1] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}q", *([e[2] for e in entries] + [-1] * pad)))

    for (name, _dt, _dims, comp, rs), vdr in zip(specs, vdrs):
        m = len(rs)
        if name == "data" and layout == "multi":
            a, b = m // 3, (2 * m) // 3
            l0, l1, l2 = leaf(rs, 0, a - 1, False), leaf(rs, a, b - 1, False), leaf(rs, b, m - 1, False)
            nested = vxr([(a, b - 1, l1)], n_entries=2)
            v1 = vxr([(0, a - 1, l0), (a, b - 1, nested)], n_entries=3)
            v2 = vxr([(b, m - 1, l2)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        elif name == "data" and layout == "cvvr":
            h = m // 2
            l0, l1 = leaf(rs, 0, h - 1, True), leaf(rs, h, m - 1, True)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        elif name == "time_unix" and layout == "alloc":
            l0 = leaf(rs, 0, m - 1, False, extra_alloc=37)
            head = tail = vxr([(0, m - 1 + 37, l0)])
        else:
            l0 = leaf(rs, 0, m - 1, False)
            head = tail = vxr([(0, m - 1, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, entry, text):
        vb = text.encode()
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(vb), rtype, 0, attr_num, 51, entry, len(vb),
                               0, 0, 0, 0, 0) + vb)

    lab = labels if labels is not None else "::".join(["E12 DN"] * 4096 + ["Orbit mode"])
    attrs = [("Product_name", 1, "MAVEN LPW RAW HSBM L0b hf"),
             ("Rules_of_use", 1, "http://lasp.colorado.edu/home/maven/science/"),
             ("TEXT", 1, "Geophys. Res. Lett., 42, 8846\u20138853"),
             ("LABELS", 2, lab),
             ("L0_DATAFILE", 2, f"mvn_pfp_all_l0_{day}_v003.dat")]
    prev_adr = None
    for attr_num, (name, scope, value) in enumerate(attrs):
        adr = add(struct.pack(">qiqqiiiiiqiii256s", 324, 4, 0, 0, scope, attr_num, 0, -1, 0, 0, 0, -1, 0,
                              name256(name)))
        if prev_adr is None:
            pq(gdr + 28, adr)
        else:
            pq(prev_adr + 12, adr)
        prev_adr = adr
        if scope == 1:
            pq(adr + 20, aedr(5, attr_num, 0, value))
        else:
            pq(adr + 48, aedr(9, attr_num, 0, value))  # entry 0 = zVariable 'data'
    struct.pack_into(">i", buf, gdr + 48, len(attrs))
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth(nb: int, rng: random.Random):
    recs, times = [], []
    t0 = calendar.timegm((int(DAY[:4]), int(DAY[4:6]), int(DAY[6:]), 0, 0, 0))
    for b in range(nb):
        r = []
        for i in range(4096):
            v = 900 + (40 if i % 2 == 0 else -45) + int(rng.gauss(0, 300 * (1 + b)))
            r.append(float(max(-8192, min(8191, v))))
        r.append(float(rng.choice([0, 1, 13])))
        recs.append(r)
        times.append(t0 + 600.0 + 97.3 * b)
    return recs, times


def outcome(raw: bytes, bursts: int):
    try:
        payload, _st = lpw_hsbm.decode_day(raw, DAY, bursts)
        a = ("ok", payload)
    except lpw_hsbm.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error, UnicodeDecodeError) as exc:
        a = ("bad", str(exc)[:60])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            b = ("ok", verify_samples.rederive(p, DAY, bursts))
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001 - any structural failure counts as 'bad'
            b = ("bad", str(exc)[:60])
    return a, b


def run() -> None:
    rng = random.Random(11)
    nb = 5
    recs, times = synth(nb, rng)
    recs[2][0] = -8192.0
    recs[2][1] = 8191.0
    want = b"".join(struct.pack(f"<{4096}h", *[int(x) for x in r[:4096]]) for r in recs)
    check(len(want) == nb * 4096 * 2, "expected payload size")
    for layout in ("single", "multi", "cvvr", "alloc"):
        a, b = outcome(make_cdf(recs, times, layout), nb)
        check(a == ("ok", want), f"{layout}: lpw_hsbm {a[0]} {a[1] if a[0] != 'ok' else ''}")
        check(b == ("ok", want), f"{layout}: verify_samples {b[0]} {b[1] if b[0] != 'ok' else ''}")
    c = cdf3.CDF(make_cdf(recs, times, "multi"))
    check(c.read_records("data")[1]["vvr_blocks"] == 3, "multi layout should span 3 VVRs")
    c = cdf3.CDF(make_cdf(recs, times, "cvvr"))
    check(c.read_records("data")[1]["cvvr_blocks"] == 2, "cvvr layout should span 2 CVVRs")
    c = cdf3.CDF(make_cdf(recs, times, "alloc"))
    check(c.read_records("time_unix")[1]["allocated_beyond_maxrec"] == 37, "alloc layout")

    def expect(rs, ts, kind, reason=None, bursts=nb, layout="single", raw=None):
        raw = raw if raw is not None else make_cdf(rs, ts, layout)
        a, b = outcome(raw, bursts)
        for path, o in (("lpw_hsbm", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]}/{o[1] if o[0] != 'ok' else ''}")

    def mutate(b, i, v):
        rs = [list(r) for r in recs]
        rs[b][i] = v
        return rs

    expect(mutate(3, 100, 12.5), times, "drop", "non_integral_or_out_of_range")
    expect(mutate(0, 4095, 8192.0), times, "drop", "non_integral_or_out_of_range")
    expect(mutate(4, 0, -8193.0), times, "drop", "non_integral_or_out_of_range", layout="cvvr")
    expect(mutate(1, 7, float("nan")), times, "drop", "non_integral_or_out_of_range", layout="multi")
    expect(mutate(1, 4096, 3.5), times, "drop", "bad_orbit_mode")
    expect(mutate(1, 4096, 4000.0), times, "drop", "bad_orbit_mode")
    ts = list(times)
    ts[-1] += 2 * 86400
    expect(recs, ts, "drop", "time_outside_utc_day")
    expect(recs, times, "bad", bursts=nb + 1)
    full = make_cdf(recs, times)
    expect(recs, times, "bad", raw=full[: len(full) // 2])
    a, _b = outcome(make_cdf(recs, times, labels="::".join(["E12 DN"] * 4097)), nb)
    check(a[0] == "bad", "wrong LABELS not rejected by lpw_hsbm")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"maven lpw hsbm")
        os.close(fd)
        check(lpw_hsbm.md5_ok(tmp, hashlib.md5(b"maven lpw hsbm").hexdigest()), "md5 accept")
        check(not lpw_hsbm.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: 4 synthetic storage layouts decode byte-exact on both paths "
          "(orbit-mode word stripped); 10 rejection cases caught")


if __name__ == "__main__":
    run()
