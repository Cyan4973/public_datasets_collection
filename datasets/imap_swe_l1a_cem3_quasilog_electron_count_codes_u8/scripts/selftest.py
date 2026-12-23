#!/usr/bin/env python3
"""In-memory self-test on synthetic SWE-L1A-science-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``raw_science_data`` CDF_UINT1 [180, 7] per record in FOUR GZIP CVVRs
  reached through a VXRnext chain and a nested VXR (VXR1 -> [CVVR0,
  VXRn -> [CVVR1, CVVR2]], VXR2 -> [CVVR3]), with DEPEND_0/1/2 and CDF_UINT1
  FILLVAL / VALIDMIN / VALIDMAX;
* ``epoch`` CDF_TIME_TT2000 split over two raw VVRs;
* the thirteen per-record support variables (UINT1 / UINT2 / UINT4) in one
  GZIP CVVR each;
* the global attributes swe_cem3.py pins.

Each synthetic record gives every CEM a different 12-periodic code pattern
(so a wrong CEM index or a transposed [cem, sector] layout fails the byte
comparison), with zeros and 255 codes. The valid day contains records for each
record-drop reason (ESA table 1, stim on, CEM not nominal, three spin-validity
cases, three off-nominal configuration cases, an ESA-table-1 + stim record that
must count as esa_table_not_0) and kept records carrying repoint_warning /
high_count. Checks byte-exact uint8 output on both paths
(swe_cem3.decode_day and the independent verify_samples.rederive), the drop
counts, and rejections: too few records, low kept share, whole-file
compression, truncation, [180, 8] and CDF_UINT2 layouts, and (build path)
changed Logical_file_id / Rules_of_use / Acknowledgement / VALIDMAX; plus the
MD5 ETag check. Exits non-zero on any mismatch.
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
import swe_cem3  # noqa: E402
import verify_samples  # noqa: E402

DAY, VERSION = "20260415", "v001.0004"
NS, NC = 180, 7


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(records, sup, version=VERSION, rules=swe_cem3.RULES_OF_USE, ack=swe_cem3.ACKNOWLEDGEMENT,
             validmax=255, ncem=NC, dtype_raw=11) -> bytes:
    """records: list of bytes (NS*ncem codes each); sup: dict support-variable name -> per-record ints."""
    n = len(records)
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
    codes = {11: "B", 12: "H", 14: "I", 33: "q"}
    if dtype_raw == 11:
        raw_recs = list(records)
    else:
        raw_recs = [struct.pack(f"<{len(rec)}H", *rec) for rec in records]
    specs = [("raw_science_data", dtype_raw, [NS, ncem], True, raw_recs),
             ("epoch", 33, [], False, [struct.pack("<q", 829483269184000000 + r * 15 * 10**9) for r in range(n)])]
    for name, dtype in swe_cem3.SUPPORT_VARS.items():
        if name != "epoch":
            specs.append((name, dtype, [], True, [struct.pack("<" + codes[dtype], v) for v in sup[name]]))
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
        if name == "raw_science_data":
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

    globals_ = dict(swe_cem3.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": swe_cem3.logical_file_id(DAY, version),
        "Start_date": DAY,
        "Data_version": version[1:],
        "Rules_of_use": rules,
        "Acknowledgement": ack,
    })
    # variable-scope attributes of raw_science_data (zVariable number 0)
    var_attrs = {"DEPEND_0": (51, "epoch"), "DEPEND_1": (51, "spin_sector"), "DEPEND_2": (51, "cem_id"),
                 "FILLVAL": (11, 0), "VALIDMIN": (11, 0), "VALIDMAX": (11, validmax)}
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
                pq(adr + 48, aedr(9, attr_num, 51, 0, vb, len(vb)))
            else:
                pq(adr + 48, aedr(9, attr_num, 11, 0, struct.pack("<B", v), 1))
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


NOMINAL_SUP = {"esa_table_num": 0, "stim_enabled": 0, "cem_nominal_only": 1, "spin_period_validity": 1,
               "spin_phase_validity": 1, "spin_period_source": 0, "threshold_dac": 3500, "settle_duration": 3333,
               "esa_acq_cfg": 0, "repoint_warning": 0, "high_count": 0, "acq_duration": 82150}
SPECIALS = {  # record -> (support overrides, expected drop reason or None)
    3: ({"esa_table_num": 1}, "esa_table_not_0"),
    5: ({"stim_enabled": 1}, "stim_enabled"),
    7: ({"cem_nominal_only": 0}, "cem_not_nominal"),
    8: ({"cem_nominal_only": 0, "high_count": 1}, "cem_not_nominal"),
    10: ({"spin_period_validity": 0}, "spin_invalid"),
    11: ({"spin_phase_validity": 0}, "spin_invalid"),
    12: ({"spin_period_source": 1}, "spin_invalid"),
    14: ({"threshold_dac": 3400}, "config_off_nominal"),
    15: ({"settle_duration": 1000}, "config_off_nominal"),
    16: ({"esa_acq_cfg": 1}, "config_off_nominal"),
    17: ({"esa_table_num": 1, "stim_enabled": 1}, "esa_table_not_0"),
    20: ({"repoint_warning": 1}, None),
    21: ({"high_count": 1}, None),
    22: ({"acq_duration": 81000}, None),
}


def synth(nrec: int, rng: random.Random, specials=True, extra_esa1=0, ncem=NC, collapse3=False):
    """Return (records, support dict, expected uint8 payload, expected drop counts)."""
    records, want = [], bytearray()
    sup = {k: [] for k in swe_cem3.SUPPORT_VARS if k != "epoch"}
    drops = dict.fromkeys(swe_cem3.DROP_REASONS, 0)
    for r in range(nrec):
        rec = bytearray(NS * ncem)
        for s in range(NS):
            step = s % 12
            level = (6 - abs(step - 6)) * 30   # triangular log-count sweep, 0 at step 0
            for c in range(ncem):
                v = level + 7 * c + (rng.randrange(9) if level else 0)
                rec[s * ncem + c] = 0 if level == 0 and c != 3 else min(255, v if level else (c * 11 + s) % 3)
        if r == 30:
            rec[4 * ncem + 3] = 255
        if collapse3:   # CEM 3 alone nearly silent (2026-01/02-like anomaly)
            for s in range(NS):
                rec[s * ncem + 3] //= 40
        records.append(bytes(rec))
        over, reason = (SPECIALS.get(r, ({}, None)) if specials else ({}, None))
        if r < extra_esa1:
            over, reason = {"esa_table_num": 1}, "esa_table_not_0"
        vals = dict(NOMINAL_SUP, **over)
        vals["quarter_cycle"] = r % 4
        for k in sup:
            sup[k].append(vals[k])
        if reason:
            drops[reason] += 1
        else:
            want += bytes(rec[s * ncem + 3] for s in range(NS))
    return records, sup, bytes(want), drops


def outcome(raw: bytes, version: str = VERSION):
    try:
        payload, st = swe_cem3.decode_day(raw, DAY, version)
        a = ("ok", payload)
    except swe_cem3.DayRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:70])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            b = ("ok", verify_samples.rederive(p)[0])
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:70])
    return a, b


def run() -> None:
    nrec = 600
    records, sup, want, drops = synth(nrec, random.Random(7))
    good = make_cdf(records, sup)
    a, b = outcome(good)
    check(a == ("ok", want), f"valid day via swe_cem3: {a[0]} {a[1] if a[0] != 'ok' else len(a[1])}")
    check(b == ("ok", want), f"valid day via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else len(b[1])}")
    _p, st = swe_cem3.decode_day(good, DAY, VERSION)
    check(st["dropped_records"] == drops == {"esa_table_not_0": 2, "stim_enabled": 1, "cem_not_nominal": 2,
                                             "spin_invalid": 3, "config_off_nominal": 3},
          f"drop counts wrong: {st['dropped_records']} vs {drops}")
    check(st["kept_records"] == nrec - 11 and len(want) == (nrec - 11) * NS and st["max"] == 255
          and st["zero_count"] > 0 and st["count_255"] == 1, f"stats wrong: {st}")
    check(st["kept_repoint_warning_records"] == 1 and st["kept_high_count_records"] == 1
          and st["kept_acq_duration_us"] == {"81000": 1, "82150": nrec - 12}, f"kept flag counts wrong: {st}")
    check(st["cvvr_blocks"] == 4, "raw_science_data should span 4 CVVRs")
    check(cdf3.CDF(good).read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(good)
        _vb, vinfo = verify_samples.rederive(p)
    check(vinfo["drops"] == {k: v for k, v in drops.items() if v}, f"verify drop counts wrong: {vinfo}")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("swe_cem3", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    # Day-policy drops.
    rr, ss, _w, _d = synth(400, random.Random(3), specials=False)
    expect(make_cdf(rr, ss), "drop", "too_few_records")
    rr, ss, _w, _d = synth(1200, random.Random(4), specials=False, extra_esa1=650)
    expect(make_cdf(rr, ss), "drop", "low_kept_share")
    rr, ss, w, _d = synth(1000, random.Random(5), specials=False, extra_esa1=500)
    expect(make_cdf(rr, ss), "ok")   # exactly 50% kept and 500 records: emitted
    rr, ss, _w, _d = synth(600, random.Random(8), specials=False, collapse3=True)
    expect(make_cdf(rr, ss), "drop", "cem3_degenerate")
    # Structural rejections.
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    rr, ss, _w, _d = synth(600, random.Random(6), ncem=8)
    expect(make_cdf(rr, ss, ncem=8), "bad")
    expect(make_cdf(records, sup, dtype_raw=12), "bad")
    for kw in ({"version": "v001.0005"}, {"rules": "Restricted: team use only"},
               {"ack": "Proprietary data; do not redistribute."}, {"validmax": 254}):
        a, _b = outcome(make_cdf(records, sup, **kw), version=VERSION)
        check(a[0] == "bad", f"changed metadata {kw} not rejected by swe_cem3")
    a, _b = outcome(make_cdf(records, sup, ack=swe_cem3.ACKNOWLEDGEMENT_SHORT))
    check(a == ("ok", want), "short acknowledgement variant of older ground software should be accepted")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap swe")
        os.close(fd)
        check(swe_cem3.md5_ok(tmp, hashlib.md5(b"imap swe").hexdigest()), "md5 accept")
        check(not swe_cem3.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print(f"selftest ok: synthetic SWE L1A sci CDFs decode byte-exact on both paths ({len(want)} CEM-3 values, "
          f"{nrec - 11}/{nrec} records kept, 5 record-drop reasons); 3 day drops, 1 boundary keep and "
          f"8 rejection cases caught")


if __name__ == "__main__":
    run()
