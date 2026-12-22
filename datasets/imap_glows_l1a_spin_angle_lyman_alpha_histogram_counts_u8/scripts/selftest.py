#!/usr/bin/env python3
"""In-memory self-test on synthetic GLOWS-L1A-histogram-shaped CDFs.

Builds uncompressed-container CDF v3 files in the little-endian IBMPC data
encoding (6), row-major, with:

* ``histogram`` CDF_UINT2 [3600] per record in FOUR GZIP CVVRs reached through
  a VXRnext chain and a nested VXR (VXR1 -> [CVVR0, VXRn -> [CVVR1, CVVR2]],
  VXR2 -> [CVVR3]), with DEPEND_0/1 and CDF_UINT2 FILLVAL / VALIDMIN / VALIDMAX;
* ``epoch`` CDF_TIME_TT2000 split over two raw VVRs;
* the six per-block support variables (UINT1 / UINT2 / UINT4) in one GZIP
  CVVR each;
* the global attributes glows_hist.py pins.

Each synthetic block is a smooth 3600-bin profile plus scatter. The valid
pointing contains one block for each block-drop reason (ground-generated,
225-bin block with FILLVAL 65535 in the unused bins, 1-spin blocks, HV-test /
PPS-missing / undefined / is_overexposed (16, 80) flag bits, event-sum mismatch,
HV ramp blocks) and kept blocks carrying the allowed flags 32 / 64, a 255 bin, a
few zeros and an HV exactly 8 units off the mode. Checks byte-exact uint8 output
on both paths (glows_hist.decode_pointing and the independent
verify_samples.rederive), the drop counts, and rejections: commissioning HV,
too few blocks, zero fraction, a kept 256, a kept FILLVAL, whole-file
compression, truncation, and (build path) changed Logical_file_id /
Rules_of_use / Acknowledgement / VALIDMAX; plus the MD5 ETag check. Exits
non-zero on any mismatch.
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
import glows_hist  # noqa: E402
import verify_samples  # noqa: E402

RP, DAY, VERSION = "00326", "20260731", "v001.0003"
NB = 3600


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(blocks, sup, version=VERSION, rules=glows_hist.RULES_OF_USE, ack=glows_hist.ACKNOWLEDGEMENT,
             validmax=255) -> bytes:
    """blocks: list of 3600-int lists; sup: dict support-variable name -> per-record ints."""
    n = len(blocks)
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
    specs = [("histogram", 12, [NB], True, [struct.pack(f"<{NB}H", *b) for b in blocks]),
             ("epoch", 33, [], False, [struct.pack("<q", 838791562286815104 + r * 120 * 10**9) for r in range(n)])]
    for name, dtype in glows_hist.SUPPORT_VARS.items():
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
        if name == "histogram":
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

    globals_ = dict(glows_hist.EXPECTED_GLOBALS)
    globals_.update({
        "Logical_file_id": glows_hist.logical_file_id(RP, DAY, version),
        "Start_date": DAY,
        "Data_version": version[1:],
        "Repointing": f"repoint{RP}",
        "Rules_of_use": rules,
        "Acknowledgement": ack,
    })
    # variable-scope attributes of histogram (zVariable number 0)
    var_attrs = {"DEPEND_0": (51, "epoch"), "DEPEND_1": (51, "bins"), "FILLVAL": (12, 65535),
                 "VALIDMIN": (12, 0), "VALIDMAX": (12, validmax)}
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
                pq(adr + 48, aedr(9, attr_num, 12, 0, struct.pack("<H", v), 1))
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


PROFILE = [60 + int(40 * math.sin(2 * math.pi * b / NB)) for b in range(NB)]


def synth(nblk: int, rng: random.Random, specials=True, hv0=1617):
    """Return (blocks, support dict, expected uint8 payload, expected drop counts)."""
    blocks, want = [], bytearray()
    sup = {k: [] for k in glows_hist.SUPPORT_VARS if k != "epoch"}
    drops = dict.fromkeys(glows_hist.DROP_REASONS, 0)
    for r in range(nblk):
        noise = rng.randbytes(NB)
        blk = [PROFILE[b] + (noise[b] % 21) - 10 for b in range(NB)]
        ground, nbins, spins, flag, hv = 0, NB, 8, (64 if r < 30 else 0), hv0 + (r % 3 == 0)
        ev_delta = 0
        reason = None
        if specials:
            if r == 3:
                ground, reason = 1, "generated_on_ground"
            elif r == 5:
                nbins, reason = 225, "bins_not_3600"
                blk = blk[:225] + [65535] * (NB - 225)
            elif r in (7, 8, 9):
                spins, reason = 1, "spins_not_8"
                blk = [0] * NB
            elif r == 11:
                flag, reason = 128, "onboard_flag"
            elif r == 12:
                flag, reason = 1, "onboard_flag"
            elif r == 13:
                flag, reason = 1024, "onboard_flag"
            elif r == 15:
                flag = 64
            elif r == 16:
                flag, reason = 16, "onboard_flag"
                blk[100] = 255
            elif r == 17:
                flag = 32
            elif r == 18:
                flag, reason = 80, "onboard_flag"
            elif r == 19:
                blk[200] = 255
            elif r == 20:
                ev_delta, reason = 1, "event_sum_mismatch"
            elif r == 22:
                hv, reason = 1847, "hv_off_mode"
                blk = [0] * NB
            elif r == 23:
                hv = hv0 + 8
            elif r == 24:
                hv, reason = hv0 - 9, "hv_off_mode"
            elif r == 25:
                for b in (0, 900, 1800, 2700, 3599):
                    blk[b] = 0
        blocks.append(blk)
        sup["is_generated_on_ground"].append(ground)
        sup["number_of_bins_per_histogram"].append(nbins)
        sup["number_of_spins_per_block"].append(spins)
        sup["flags_set_onboard"].append(flag)
        sup["number_of_events"].append(sum(blk) + ev_delta)
        sup["hv_voltage_average"].append(hv)
        if reason:
            drops[reason] += 1
        else:
            want += bytes(blk)
    return blocks, sup, bytes(want), drops


def outcome(raw: bytes, version: str = VERSION):
    try:
        payload, st = glows_hist.decode_pointing(raw, RP, DAY, version)
        a = ("ok", payload)
    except glows_hist.PointingRejected as exc:
        a = ("drop", exc.reason)
    except (cdf3.CDFError, struct.error) as exc:
        a = ("bad", str(exc)[:70])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(raw)
        try:
            b = ("ok", verify_samples.rederive(p))
        except verify_samples.Drop as exc:
            b = ("drop", exc.reason)
        except Exception as exc:  # noqa: BLE001
            b = ("bad", str(exc)[:70])
    return a, b


def run() -> None:
    nblk = 240
    blocks, sup, want, drops = synth(nblk, random.Random(7))
    good = make_cdf(blocks, sup)
    a, b = outcome(good)
    check(a == ("ok", want), f"valid pointing via glows_hist: {a[0]} {a[1] if a[0] != 'ok' else len(a[1])}")
    check(b == ("ok", want), f"valid pointing via verify_samples: {b[0]} {b[1] if b[0] != 'ok' else len(b[1])}")
    _p, st = glows_hist.decode_pointing(good, RP, DAY, VERSION)
    check(st["dropped_blocks"] == drops == {"generated_on_ground": 1, "bins_not_3600": 1, "spins_not_8": 3,
                                            "onboard_flag": 5, "event_sum_mismatch": 1, "hv_off_mode": 2},
          f"drop counts wrong: {st['dropped_blocks']} vs {drops}")
    check(st["kept_blocks"] == nblk - 13 and st["max"] == 255 and st["zero_count"] == 5
          and st["count_255"] >= 1 and st["modal_hv_encoded"] == 1617, f"stats wrong: {st}")
    check(st["kept_flag_words"].get("32") == 1 and "16" not in st["kept_flag_words"]
          and "80" not in st["kept_flag_words"], "flag policy wrong (32 kept, 16/80 overexposed dropped)")
    check(st["cvvr_blocks"] == 4, "histogram should span 4 CVVRs")
    check(cdf3.CDF(good).read_records("epoch")[1]["vvr_blocks"] == 2, "epoch should span 2 VVRs")

    def expect(raw, kind, reason=None):
        a, b = outcome(raw)
        for path, o in (("glows_hist", a), ("verify_samples", b)):
            check(o[0] == kind and (reason is None or o[1] == reason),
                  f"{path}: expected {kind}/{reason}, got {o[0]} {o[1] if o[0] != 'ok' else ''}")

    # Pointing-policy drops.
    bl, sp, _w, _d = synth(nblk, random.Random(3), specials=False, hv0=1426)
    expect(make_cdf(bl, sp), "drop", "commissioning_hv")
    bl, sp, _w, _d = synth(150, random.Random(4), specials=False)
    expect(make_cdf(bl, sp), "drop", "too_few_blocks")
    bz = [list(x) for x in blocks]
    sz = {k: list(v) for k, v in sup.items()}
    for r in (40, 41):
        for i in range(0, NB, 7):
            bz[r][i] = 0
        sz["number_of_events"][r] = sum(bz[r])
    expect(make_cdf(bz, sz), "drop", "zero_fraction")
    # Fatal values inside kept blocks.
    for bad_value in (256, 65535):
        bv = [list(x) for x in blocks]
        sv = {k: list(v) for k, v in sup.items()}
        bv[50][1234] = bad_value
        sv["number_of_events"][50] = sum(bv[50])
        expect(make_cdf(bv, sv), "bad")
    raw = bytearray(good)
    struct.pack_into(">I", raw, 4, 0xCCCC0001)
    expect(bytes(raw), "bad")
    expect(good[: len(good) // 2], "bad")
    for kw in ({"version": "v001.0004"}, {"rules": "Restricted: team use only"},
               {"ack": "Proprietary data; do not redistribute."}, {"validmax": 4095}):
        a, _b = outcome(make_cdf(blocks, sup, **kw), version=VERSION)
        check(a[0] == "bad", f"changed metadata {kw} not rejected by glows_hist")
    fd, tmp = tempfile.mkstemp()
    try:
        os.write(fd, b"imap glows")
        os.close(fd)
        check(glows_hist.md5_ok(tmp, hashlib.md5(b"imap glows").hexdigest()), "md5 accept")
        check(not glows_hist.md5_ok(tmp, "0" * 32), "md5 reject")
    finally:
        os.unlink(tmp)
    print(f"selftest ok: synthetic GLOWS hist CDFs decode byte-exact on both paths ({len(want)} values, "
          f"{nblk - 13}/{nblk} blocks kept, 6 block-drop reasons); 3 pointing drops and 10 rejection cases caught")


if __name__ == "__main__":
    run()
