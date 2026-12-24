#!/usr/bin/env python3
"""In-memory self-test on synthetic IMAP-MAG-L1B-burst-mago-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``epoch`` CDF_TIME_TT2000 scalar split over two raw VVRs;
* ``vectors`` CDF_DOUBLE [4] per record (x, y, z, range) in FOUR GZIP CVVRs
  reached through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn ->
  [CVVR1, CVVR2]], VXR2 -> [CVVR3]);
* the global attributes mag_burst.py pins, including a multi-entry ``Parents``
  and ``vectors_per_second``, and vectors DEPEND_0 / DEPEND_1.

The record-count floor is lowered to 3,000 in both modules for the test (real
floor 4,976,640). Exercises mag_burst.decode_day and the independent
verify_samples.rederive on a valid file (byte-exact little-endian float64 of
column 0, y/z/range not emitted, ulp-perturbed lattice values accepted) and on
rejections: range switch, off-lattice value, fill value, NaN, non-monotonic
epoch, 128 vectors/s cadence, too few records, epochs outside the day window,
whole-file compression and truncation (both paths); changed Logical_file_id,
Rules_of_use, calibration parent and vectors_per_second (build path); plus the
TT2000 midnight arithmetic of both paths and the MD5 ETag check.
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
import cdf3  # noqa: E402
import mag_burst  # noqa: E402
import verify_samples  # noqa: E402

DAY = "20260731"
VERSION = "v001.0001"
SC = mag_burst.SCALE_NT
NREC = 4000
TEST_MIN_RECORDS = 3000


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(epochs, vectors, day=DAY, version=VERSION, rules=mag_burst.RULES_OF_USE,
             parents=None, vps=None) -> bytes:
    """vectors: list of (x, y, z, range) tuples, one per epoch."""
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
    rec_v = [struct.pack("<4d", *v) for v in vectors]
    specs = [("epoch", 33, [], False, rec_e), ("vectors", 45, [4], True, rec_v)]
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
        if name == "vectors":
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
        else:
            h = m // 3
            l0 = leaf(recs, 0, h - 1, False)
            l1 = leaf(recs, h, m - 1, False)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    globals_ = {k: [v] for k, v in mag_burst.EXPECTED_GLOBALS.items()}
    globals_.update({
        "Logical_file_id": [f"imap_mag_l1b_burst-mago_{day}_{version}"],
        "Start_date": [day],
        "Data_version": [version[1:]],
        "Rules_of_use": [rules],
        "Parents": parents if parents is not None else [
            f"imap_mag_l1a_burst-mago_{day}_{version}.cdf", mag_burst.CALIBRATION_PARENT,
            "naif0012.tls", "imap_sclk_0217.tsc"],
        "vectors_per_second": vps if vps is not None else [f"{epochs[0]}:64"],
        "ground_software_version": ["selftest"],
    })
    var_attrs = {"DEPEND_0": {1: "epoch"}, "DEPEND_1": {1: "direction"}}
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
            prev_e = None
            for entry, text in enumerate(value):
                vb = text.encode()
                e_off = aedr(5, attr_num, 51, entry, vb, len(vb))
                if prev_e is None:
                    pq(adr + 20, e_off)
                else:
                    pq(prev_e + 12, e_off)
                prev_e = e_off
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


def synth(rng: random.Random, nrec: int = NREC):
    mid = mag_burst.tt2000_midnight(DAY)
    t0 = mid - 1804 * 10**9 - 170_000_000
    epochs, vectors = [], []
    t = t0
    for r in range(nrec):
        epochs.append(t)
        t += 15_625_000 if r % 250 else 15_575_848      # occasional short step, as in real files
        k = int(round(600 * math.sin(2 * math.pi * r / 960) + rng.gauss(0, 40)))
        x = k * SC
        if r % 3 == 1:                                    # +-1 ulp, as in the published L1B doubles
            x = math.nextafter(x, math.inf)
        elif r % 3 == 2:
            x = math.nextafter(x, -math.inf)
        if r == 17:
            x = 0.0
        vectors.append((x, rng.uniform(-5, 5), rng.uniform(-5, 5), 2.0))
    return epochs, vectors


def outcome(raw: bytes, day: str = DAY, version: str = VERSION):
    try:
        payload, _st = mag_burst.decode_day(raw, day, version)
        a = ("ok", payload)
    except mag_burst.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error, IndexError, ValueError) as exc:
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
    mag_burst.MIN_RECORDS = TEST_MIN_RECORDS
    verify_samples.MIN_RECORDS = TEST_MIN_RECORDS
    m = mag_burst.tt2000_midnight(DAY)
    check(m == verify_samples.midnight_tt(DAY), "midnight TT2000 differs between paths")
    # Real 20260731 v001.0001 file: first epoch 838726265012253952 (23:29:56 on
    # 07-30), last 838816268053807448 (00:29:59 on 08-01).
    check(-1805e9 < 838726265012253952 - m < -1800e9, f"midnight TT2000 {m} inconsistent with real file")
    check(88195e9 < 838816268053807448 - m < 88200e9, "real last epoch inconsistent")
    check(mag_burst.tt2000_midnight("20170101") == 536500869184000000, "TT2000 2017-01-01")
    rng = random.Random(7)
    ep, vec = synth(rng)
    want = struct.pack(f"<{len(vec)}d", *[v[0] for v in vec])
    good = make_cdf(ep, vec)
    a, b = outcome(good)
    check(a == ("ok", want), f"valid file via mag_burst: {a[0]} {a[1] if a[0] != 'ok' else ''}")
    check(b == ("ok", want), f"valid file via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else ''}")
    _p, st = mag_burst.decode_day(good, DAY, VERSION)
    check(st["records"] == NREC and st["zero_count"] >= 1 and st["max_lattice_dev_counts"] < 1e-9,
          f"stats wrong: {st}")
    check(st["f32_exact_count"] >= 1 and st["cvvr_blocks"] == 4, f"stats wrong: {st}")
    cdf = cdf3.CDF(good)
    check(cdf.read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")
    check(cdf.global_attributes["Parents"][1] == mag_burst.CALIBRATION_PARENT, "multi-entry Parents")

    def expect(raw, kind, reason=None, paths=("mag_burst", "verify_samples")):
        a, b = outcome(raw)
        for path, o in (("mag_burst", a), ("verify_samples", b)):
            if path not in paths:
                continue
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    def with_row(r, row):
        v = list(vec)
        v[r] = row
        return v

    x0 = vec[1234]
    expect(make_cdf(ep, with_row(1234, (x0[0], x0[1], x0[2], 3.0))), "drop", "range_switch")
    expect(make_cdf(ep, with_row(1234, (x0[0] + 0.001, x0[1], x0[2], 2.0))), "drop", "non_lattice")
    expect(make_cdf(ep, with_row(1234, (9.223372036854776e18, x0[1], x0[2], 2.0))), "drop", "fill_values")
    expect(make_cdf(ep, with_row(1234, (float("nan"), x0[1], x0[2], 2.0))), "drop", "fill_values")
    e2 = list(ep); e2[100] = e2[99]
    expect(make_cdf(e2, vec), "drop", "nonmonotonic_epoch")
    e3 = [ep[0] + i * 7_812_500 for i in range(NREC)]
    expect(make_cdf(e3, vec), "drop", "cadence_not_64")
    k = TEST_MIN_RECORDS - 1
    expect(make_cdf(ep[:k], vec[:k]), "drop", "partial_day_records")
    shift = 2 * 86400 * 10**9
    expect(make_cdf([e + shift for e in ep], vec), "drop", "outside_day_window")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    for kw in ({"version": "v001.0002"}, {"rules": "Restricted: team use only"},
               {"parents": ["imap_mag_l1b-calibration_20250101_v002.cdf"]},
               {"vps": [f"{ep[0]}:64 {ep[2000]}:128"]}):
        if "version" in kw:
            a, _b = outcome(make_cdf(ep, vec, version=kw["version"]))
        else:
            a, _b = outcome(make_cdf(ep, vec, **kw))
        check(a[0] == "bad", f"build path did not reject {kw}: {a[0]}")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap mag burst")
        os.close(fd)
        check(mag_burst.md5_ok(tmp, hashlib.md5(b"imap mag burst").hexdigest()), "md5 accept")
        check(not mag_burst.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    mag_burst.MIN_RECORDS = 4_976_640
    verify_samples.MIN_RECORDS = 4_976_640
    print("selftest ok: synthetic burst-mago CDFs decode byte-exact on both paths; 14 rejection cases caught")


if __name__ == "__main__":
    run()
