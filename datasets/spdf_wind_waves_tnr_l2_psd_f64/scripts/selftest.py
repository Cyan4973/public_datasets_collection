#!/usr/bin/env python3
"""In-memory self-test on synthetic Wind/WAVES-TNR-shaped CDF v3 files.

Builds uncompressed, IBMPC-encoded (little-endian) CDFs with a TT2000 Epoch
(raw VVR), PSD_V2 CDF_DOUBLE [96] split over a VXRnext chain of GZIP CVVRs
plus a nested VXR holding a raw VVR, MODE/ANT/ANT_A/ANT_B CDF_INT2 (GZIP
CVVRs), a non-record-varying compressed FREQUENCY grid, multi-entry global
attributes (MODS) and the variable attributes the recipe checks. Exercises:

* cdf3 decoding of little-endian CDF_DOUBLE payloads byte-exact across the
  CVVR / nested-VXR / VVR mix;
* tnr.decode_day: record policy (fill, zero, negative, NaN, > VALIDMAX),
  byte-exact kept-record output, ANT_B recorded but not gated;
* day gates: MODE mix, ANT_A change, 2.2 s cadence, invalid-record share;
* verify_samples.rederive_day (independent path) agrees on every case;
* rejection of network encoding, wrong MODS, wrong frequency grid, wrong
  UNITS, truncated CVVR, truncated file.
Exits non-zero on any mismatch; writes no files.
"""
from __future__ import annotations

import gzip
import hashlib
import math
import random
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402
import tnr  # noqa: E402
import verify_samples  # noqa: E402

NB = 96
DATE, VERSION = "20200418", "v02"
FREQS = [4087.5885946164667 * 1.044273782427414 ** i for i in range(NB)]
FREQ_SHA = hashlib.sha256(struct.pack(f"<{NB}d", *FREQS)).hexdigest()


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(n_rec: int, psd: list, codes: dict, step_ns: int = 4_415_000_000, encoding: int = 6,
             mods: list | None = None, units: str = "V^2/Hz", truncate: bool = False,
             freqs: list | None = None) -> bytes:
    order = ">" if encoding == 1 else "<"
    mods = tnr.MODS if mods is None else mods
    freqs = FREQS if freqs is None else freqs
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 9, encoding, 2, 0, 0, 0, 3, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    epochs = [640267269184000000 + step_ns * i for i in range(n_rec)]
    # (name, dtype, dims, max_rec, flags, data, struct code)
    specs = [("FREQUENCY", 45, [NB], 0, 4, freqs, "d"),
             ("Epoch", 33, [], n_rec - 1, 1, epochs, "q"),
             ("PSD_V2", 45, [NB], n_rec - 1, 5, psd, "d")]
    for name in ("MODE", "ANT", "ANT_A", "ANT_B"):
        specs.append((name, 2, [], n_rec - 1, 5, codes[name], "h"))
    vdrs = []
    prev = None
    for num, (name, dtype, dims, max_rec, flags, _d, _c) in enumerate(specs):
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if flags & 4 else -1
        nd = len(dims)
        rec = struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, max_rec, 0, 0, flags,
                          0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
        rec += struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(vals, code, per, first, last, compressed):
        data = struct.pack(f"{order}{(last - first + 1) * per}{code}", *vals[first * per:(last + 1) * per])
        if compressed:
            gz = gzip.compress(data, compresslevel=6, mtime=0)
            if truncate:
                gz = gz[: len(gz) // 2]
            return add(struct.pack(">qiiq", 24 + len(gz), 13, 0, len(gz)) + gz)
        return add(struct.pack(">qi", 12 + len(data), 7) + data)

    def vxr(entries, n_entries=None):
        n_entries = n_entries or len(entries)
        pad = n_entries - len(entries)
        return add(struct.pack(">qiqii", 28 + 16 * n_entries, 6, 0, n_entries, len(entries))
                   + struct.pack(f">{n_entries}i", *([e[0] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}i", *([e[1] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}q", *([e[2] for e in entries] + [-1] * pad)))

    for (name, dtype, dims, max_rec, flags, vals, code), vdr in zip(specs, vdrs):
        per = NB if dims else 1
        if name == "PSD_V2":
            a = n_rec // 3
            b = a + 2
            l0 = leaf(vals, code, per, 0, a - 1, True)
            l1 = leaf(vals, code, per, a, a + 1, False)
            l2 = leaf(vals, code, per, b, n_rec // 2, True)
            nested = vxr([(a, a + 1, l1), (b, n_rec // 2, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, n_rec // 2, nested)], n_entries=4)
            l3 = leaf(vals, code, per, n_rec // 2 + 1, n_rec - 1, True)
            v2 = vxr([(n_rec // 2 + 1, n_rec - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        else:
            l0 = leaf(vals, code, per, 0, max_rec, bool(flags & 4))
            head = tail = vxr([(0, max_rec, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    def text(s):
        return (51, s.encode(), len(s.encode()))

    def f64(x):
        return (45, struct.pack(f"{order}d", x), 1)

    globals_ = {
        "Source_name": ["WIND>Wind Interplanetary Plasma Laboratory"],
        "Data_type": ["L2>Level 2"],
        "Descriptor": ["wav_tnr"],
        "Data_version": [VERSION[1:]],
        "Logical_file_id": [f"wi_l2_wav_tnr_{DATE}_{VERSION}"],
        "Logical_source": ["WI_L2_WAV_TNR"],
        "Rules_of_use": ["Data provided are publicly available. If used in presentations ..."],
        "Generated_by": ["NASA/GSFC"],
        "MODS": mods,
    }
    psd_num = 2
    var_attrs = {
        "UNITS": {psd_num: text(units)},
        "FILLVAL": {psd_num: f64(-1e31)},
        "VALIDMIN": {psd_num: f64(0.0)},
        "VALIDMAX": {psd_num: f64(1.0)},
        "DEPEND_0": {psd_num: text("Epoch")},
        "DEPEND_1": {psd_num: text("FREQUENCY")},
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
        entries = [(i, text(v)) for i, v in enumerate(value)] if scope == 1 else list(value.items())
        rtype = 5 if scope == 1 else 9
        last = None
        for entry, (dt_, vb, ne) in entries:
            e = aedr(rtype, attr_num, dt_, entry, vb, ne)
            if last is None:
                pq(adr + (20 if scope == 1 else 48), e)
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


def expect_error(fn, what: str) -> None:
    try:
        fn()
    except (tnr.RecipeError, cdf3.CDFError, verify_samples.VerifyError):
        return
    check(False, f"{what} was not rejected")


def both(raw: bytes):
    res = tnr.decode_day(raw, DATE, VERSION, freq_sha=FREQ_SHA)
    ind = verify_samples.rederive_day(raw, DATE, VERSION, freq_sha=FREQ_SHA)
    check(res["skipped_day"] == ind["skipped_day"], f"skip disagreement {res['skip_reasons']}")
    check(res["kept_records"] == ind["kept_records"], "kept-record disagreement")
    check(res["data"] == ind["data"], "verify bytes disagree")
    return res


def run() -> None:
    rng = random.Random(11)
    n = 200
    psd = [10 ** rng.uniform(-15.8, -9.0) for _ in range(n * NB)]
    codes = {"MODE": [2] * n, "ANT": [0] * n, "ANT_A": [1] * n, "ANT_B": [3] * 150 + [0] * 50}
    bad = {5: -1e31, 9: 0.0, 13: -2e-14, 17: math.nan, 21: 3.5}
    for r, x in bad.items():
        psd[r * NB + (r % NB)] = x
    raw = make_cdf(n, psd, codes)
    cdf = cdf3.CDF(raw)
    check(cdf.encoding == 6 and cdf.byte_order == "<", "IBMPC encoding")
    rec, stats = cdf.read_records("PSD_V2")
    check(rec == struct.pack(f"<{n * NB}d", *psd), "PSD_V2 raw little-endian bytes")
    check(stats["cvvr_blocks"] == 3 and stats["vvr_blocks"] == 1, f"leaf mix {stats}")
    check(cdf.global_attributes["MODS"] == tnr.MODS, "multi-entry global attribute")

    res = both(raw)
    check(not res["skipped_day"], f"day wrongly skipped {res['skip_reasons']}")
    check(res["kept_records"] == n - len(bad), f"kept {res['kept_records']}")
    check(res["fill_values"] == 1 and res["zero_values"] == 1 and res["other_invalid_values"] == 3,
          f"invalid counts {res['fill_values']} {res['zero_values']} {res['other_invalid_values']}")
    check(res["code_counts"]["ANT_B"] == {"0": 50, "3": 150}, "ANT_B counts")
    exp = b"".join(struct.pack(f"<{NB}d", *psd[r * NB:(r + 1) * NB]) for r in range(n) if r not in bad)
    check(res["data"] == exp, "kept-record output differs")
    st = tnr.sample_stats(res["data"])
    good_vals = [x for r in range(n) if r not in bad for x in psd[r * NB:(r + 1) * NB]]
    check(st["min"] == min(good_vals) and st["max"] == max(good_vals), "sample min/max")

    # clean day: output is the raw record bytes unchanged
    clean = [10 ** rng.uniform(-15.8, -9.0) for _ in range(n * NB)]
    res_c = both(make_cdf(n, clean, codes))
    check(res_c["data"] == struct.pack(f"<{n * NB}d", *clean), "clean day bytes")

    # day gates
    mode_mix = dict(codes, MODE=[2] * (n - 1) + [0])
    check(both(make_cdf(n, clean, mode_mix))["skipped_day"], "MODE mix not skipped")
    ant_a = dict(codes, ANT_A=[1] * 100 + [2] * 100)
    check(both(make_cdf(n, clean, ant_a))["skipped_day"], "ANT_A change not skipped")
    check(both(make_cdf(n, clean, codes, step_ns=2_207_500_000))["skipped_day"], "2.2 s cadence not skipped")
    many_bad = list(clean)
    for r in range(0, 20):
        many_bad[r * NB + 7] = -1e31
    check(both(make_cdf(n, many_bad, codes))["skipped_day"], "invalid-dominated day not skipped")

    # width counters: float32-exact, float32 (in 1e-12 units) x 1e-12, and generic doubles
    f4 = struct.Struct("<f")
    scaled = [f4.unpack(f4.pack(10 ** rng.uniform(-4.0, 4.0)))[0] * 1e-12 for _ in range(500)]
    f32_vals = [f4.unpack(f4.pack(10 ** rng.uniform(-15.0, -9.0)))[0] for _ in range(300)]
    plain = [10 ** rng.uniform(-15.0, -9.0) for _ in range(200)]
    e, s = tnr.width_counts(tuple(scaled + f32_vals + plain))
    check(s >= 500 and e >= 300 and e <= 300 + 500 and s <= 500 + 300, f"width_counts {e} {s}")
    e2, s2 = tnr.width_counts(tuple(scaled))
    check(s2 == 500, f"scaled-float32 values not all recognised: {s2}")
    e3, s3 = tnr.width_counts(tuple(plain))
    check(e3 == 0 and s3 <= 2, f"generic doubles look float32-derived: {e3} {s3}")
    check(st["float32_exact_values"] >= 0 and st["float32_x_1e12_exact_values"] >= 0, "sample_stats width keys")

    expect_error(lambda: tnr.decode_day(make_cdf(n, clean, codes, encoding=1), DATE, VERSION, FREQ_SHA),
                 "network encoding")
    expect_error(lambda: tnr.decode_day(make_cdf(n, clean, codes, mods=tnr.MODS[:1]), DATE, VERSION, FREQ_SHA),
                 "wrong MODS")
    expect_error(lambda: verify_samples.rederive_day(make_cdf(n, clean, codes, mods=["x", "y"]), DATE, VERSION,
                                                     FREQ_SHA), "verify wrong MODS")
    expect_error(lambda: tnr.decode_day(make_cdf(n, clean, codes, freqs=[f * 1.0001 for f in FREQS]), DATE,
                                        VERSION, FREQ_SHA), "wrong frequency grid")
    expect_error(lambda: verify_samples.rederive_day(make_cdf(n, clean, codes, freqs=[f * 1.0001 for f in FREQS]),
                                                     DATE, VERSION, FREQ_SHA), "verify wrong frequency grid")
    expect_error(lambda: tnr.decode_day(make_cdf(n, clean, codes, units="V^2/m^2/Hz"), DATE, VERSION, FREQ_SHA),
                 "wrong UNITS")
    expect_error(lambda: tnr.decode_day(make_cdf(n, clean, codes, truncate=True), DATE, VERSION, FREQ_SHA),
                 "truncated CVVR")
    expect_error(lambda: tnr.decode_day(raw[:-500], DATE, VERSION, FREQ_SHA), "truncated file")
    expect_error(lambda: tnr.decode_day(raw, DATE, "v01", FREQ_SHA), "wrong version")
    print("selftest ok: IBMPC CDF_DOUBLE decode (CVVR + nested VXR + VVR), record policy "
          "(fill/zero/negative/NaN/>1), MODE/ANT_A/cadence/invalid-share day gates, independent verify "
          "path agrees, negatives rejected")


if __name__ == "__main__":
    run()
