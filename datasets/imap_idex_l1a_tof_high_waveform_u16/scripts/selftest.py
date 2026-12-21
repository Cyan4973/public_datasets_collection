#!/usr/bin/env python3
"""In-memory self-test on synthetic IDEX-L1A-sci-10days-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``TOF_High`` CDF_INT8 [8189] per record in FOUR GZIP CVVRs reached through a
  VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1, CVVR2]],
  VXR2 -> [CVVR3]), with FILLVAL (int64 min), UNITS and VAR_NOTES attributes;
* the five CDF_UINT1 flags science_event_flag, pulser_flag,
  noise_capture_flag, dust_hit_flag, tof_high_saturation_flag (one GZIP CVVR
  each);
* the global attributes that idex.py pins.

Exercises idex.decode_file and the independent verify_samples.rederive on a
valid file (byte-exact little-endian uint16 output in record order; pulser,
noise-capture and science+pulser records excluded; a constant waveform and an
out-of-window event dropped and counted; 0 and 1023 kept) and on rejections: a
value 1024 or FILLVAL inside a kept waveform, a flag value 255, whole-file
compression, a truncated file, and (build path) a changed Logical_file_id /
Rules_of_use / FILLVAL; plus the TT2000 midnight arithmetic of both paths and
the MD5 ETag check. Exits non-zero on any mismatch.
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
import idex  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260301"
VERSION = "v002.0003"
W = idex.N_SAMPLES
FILL = idex.INT64_FILL
FLAGS = idex.FLAG_VARS


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, flags, tof, day=DAY, version=VERSION, rules=idex.RULES_OF_USE, fillval=FILL) -> bytes:
    """epochs: list; flags: dict name -> list of 0/1; tof: flat list nrec*8189 int64."""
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
    rec_t = [struct.pack(f"<{W}q", *tof[r * W : (r + 1) * W]) for r in range(n)]
    specs = [("epoch", 33, [], False, rec_e), ("TOF_High", 8, [W], True, rec_t)]
    for name in FLAGS:
        specs.append((name, 11, [], True, [struct.pack("<B", x) for x in flags[name]]))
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
        if name == "TOF_High":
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

    globals_ = dict(idex.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": f"imap_idex_l1a_sci-10days_{day}_{version}",
        "Start_date": day,
        "Data_version": version[1:],
        "Rules_of_use": rules,
    })
    var_attrs = {
        "FILLVAL": {1: fillval},
        "UNITS": {1: "dN"},
        "VAR_NOTES": {1: "High gain channel of the time-of-flight signal. " + idex.TOF_NOTES_KEY},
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
            for entry, val in value.items():
                if isinstance(val, int):
                    pq(adr + 48, aedr(9, attr_num, 8, entry, struct.pack("<q", val), 1))
                else:
                    vb = val.encode()
                    pq(adr + 48, aedr(9, attr_num, 51, entry, vb, len(vb)))
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


# (science, pulser, noise, dust_hit, tof_high_saturation, kind)
LAYOUT = [
    (1, 0, 0, 0, 0, "noise_baseline"),
    (1, 0, 0, 1, 1, "impact_saturated"),
    (0, 1, 0, 0, 1, "pulser"),
    (0, 0, 1, 0, 0, "noise_capture"),
    (1, 0, 0, 0, 0, "constant"),
    (1, 1, 0, 0, 0, "science_and_pulser"),
    (1, 0, 0, 0, 0, "noise_baseline"),
    (1, 0, 0, 0, 1, "impact_saturated"),
    (1, 0, 0, 0, 0, "noise_baseline"),
    (1, 0, 0, 1, 0, "impact"),
    (1, 0, 0, 0, 0, "noise_baseline"),
    (1, 0, 0, 0, 0, "late"),            # epoch after the 10-day window
]


def synth(rng: random.Random):
    mid = idex.tt2000_midnight(DAY)
    n = len(LAYOUT)
    epochs = [mid + 3577 * 10**9 + r * 61_000 * 10**9 + rng.randrange(10**9) for r in range(n)]
    epochs[-1] = mid + idex.WINDOW_NS + 5 * 10**9
    flags = {name: [row[i] for row in LAYOUT] for i, name in enumerate(FLAGS)}
    tof, want = [], []
    for r, row in enumerate(LAYOUT):
        kind = row[5]
        w = [min(1023, max(0, int(rng.gauss(511.5, 2.0)))) for _ in range(W)]
        if kind == "constant":
            w = [512] * W
        elif kind.startswith("impact"):
            t0 = rng.randrange(1000, 3000)
            for k in range(400):
                w[t0 + k] = min(1023, w[t0 + k] + int(900 * (0.99 ** k)))
            if kind == "impact_saturated":
                for k in range(30):
                    w[t0 + k] = 1023
        elif kind == "pulser":
            for k in range(200):
                w[4000 + k] = 1023 if k < 50 else 327
        if r == 0:
            w[17] = 0
        tof.extend(w)
        if row[0] == 1 and row[1] == 0 and row[2] == 0 and kind not in ("constant", "late"):
            want.append((r, struct.pack(f"<{W}H", *w)))
    return epochs, flags, tof, want


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        events, st = idex.decode_file(raw, day, version)
        a = ("ok", [(e["record"], e["payload"]) for e in events], st)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:80], None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            evs, counts = verify_samples.rederive(p, day)
            b = ("ok", [(e[0], struct.pack(f"<{W}H", *e[4])) for e in evs], counts)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:80], None)
    return a, b


def run() -> None:
    # TT2000 of 2026-03-01T00:00:00 UTC (TAI-UTC 37 s): both paths agree, and
    # the real file's first event (00:59:37.354 UTC) lies 3577 s later.
    m = idex.tt2000_midnight(DAY)
    check(m == verify_samples.midnight_tt(DAY), "midnight TT2000 differs between paths")
    check(idex.tt2000_midnight("20170101") == 536500869184000000, "TT2000 2017-01-01")
    rng = random.Random(7)
    ep, fl, tof, want = synth(rng)
    good = make_cdf(ep, fl, tof)
    a, b = outcome(good)
    check(a[0] == "ok" and a[1] == want, f"valid file via idex: {a[0]} {a[1] if a[0] != 'ok' else len(a[1])}")
    check(b[0] == "ok" and b[1] == want, f"valid file via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    check(len(want) == 7, f"expected 7 kept events, got {len(want)}")
    st = a[2]
    check(st["records"] == 12 and st["kept"] == 7 and st["dropped_constant"] == 1
          and st["dropped_outside_window"] == 1 and st["not_science_event"] == 3, f"idex stats wrong: {st}")
    for k in ("records", "kept", "dropped_constant", "dropped_outside_window"):
        check(b[2].get(k, 0) == st[k], f"verify count {k} {b[2].get(k)} != idex {st[k]}")
    kept_vals = b"".join(p for _r, p in want)
    check(struct.pack("<H", 1023) in kept_vals and struct.pack("<H", 0) in kept_vals, "0 / 1023 must be kept")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("TOF_High")[1]["cvvr_blocks"] == 4, "TOF_High should span 4 CVVRs")
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect_bad(raw, label, both=True):
        a, b = outcome(raw)
        check(a[0] == "bad", f"{label}: idex did not reject")
        if both:
            check(b[0] == "bad", f"{label}: verify_samples did not reject")

    t1 = list(tof); t1[6 * W + 100] = 1024                  # kept record 6
    expect_bad(make_cdf(ep, fl, t1), "value 1024 in kept waveform")
    t2 = list(tof); t2[8 * W + 5] = FILL                    # kept record 8
    expect_bad(make_cdf(ep, fl, t2), "FILLVAL in kept waveform")
    f3 = {k: list(v) for k, v in fl.items()}; f3["pulser_flag"][4] = 255
    expect_bad(make_cdf(ep, f3, tof), "flag value 255")
    raw = bytearray(good); struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect_bad(bytes(raw), "whole-file compression magic")
    expect_bad(good[: len(good) // 2], "truncated file")
    expect_bad(make_cdf(ep, fl, tof, version="v002.0004"), "Logical_file_id version", both=False)
    expect_bad(make_cdf(ep, fl, tof, rules="Restricted: team use only"), "Rules_of_use", both=False)
    expect_bad(make_cdf(ep, fl, tof, fillval=-1), "FILLVAL attribute", both=False)
    # Pulser records are never range-checked or emitted: an out-of-range value there is ignored.
    t4 = list(tof); t4[2 * W + 10] = 2000
    a, b = outcome(make_cdf(ep, fl, t4))
    check(a[1] == want and b[1] == want, "pulser record content leaked into output")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap idex")
        os.close(fd)
        check(idex.md5_ok(tmp, hashlib.md5(b"imap idex").hexdigest()), "md5 accept")
        check(not idex.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print("selftest ok: synthetic sci-10days CDFs decode byte-exact on both paths; 8 rejection cases caught")


if __name__ == "__main__":
    run()
