#!/usr/bin/env python3
"""In-memory self-test on synthetic MSL-RAD-obs-l2-shaped CDF v3 files.

Builds uncompressed CDFs in the IBMPC (little-endian, encoding 6) data
encoding with a raw-VVR CDF_TIME_TT2000 EPOCH, CDF_DOUBLE LET_A1A2 [52] and
HISTOGRAM_NEUTRAL_D [96] split over a VXRnext chain of GZIP CVVRs plus a
nested VXR holding a raw VVR, record-varying bin grids (LET_BIN_ENERGY,
HISTOGRAM_BIN_ENERGY_D, the exact pinned values), a CDF_CHAR [80]
FLAGGED_DATA, and the global / variable attributes the recipe checks.
Exercises:

* cdf3 decoding of little-endian CDF_DOUBLE payloads byte-exact across
  CVVR + VVR leaves, nested VXR and VXRnext;
* msl_rad.decode_day: joint record mask (FLAGGED_DATA non-empty, FILLVAL,
  NaN, negative, > VALIDMAX), exact-duplicate dedup (adjacent and
  non-adjacent copies dropped, same-EPOCH distinct data kept, copy of a
  flagged record kept), byte-exact kept output, day drops for a
  grid change, a foreign processing generation and too few kept records;
* verify_samples.rederive_day (independent path) agrees on all of these;
* the single-part MD5 ETag check;
* rejection of big-endian encoding, wrong Data_version, wrong UNITS,
  truncated CVVR and truncated file.
Writes only a temporary file for the MD5 test; exits non-zero on mismatch.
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
import msl_rad  # noqa: E402
import verify_samples  # noqa: E402

DAY = "2020001"
LET_GRID = (0.15333333333333332, 0.18, 0.21333333333333332, 0.26, 0.30666666666666664, 0.36,
            0.42666666666666664, 0.52, 0.6133333333333333, 0.72, 0.8533333333333333, 1.04,
            1.2266666666666666, 1.44, 1.7066666666666666, 2.08, 2.453333333333333, 2.88,
            3.413333333333333, 4.16, 4.906666666666666, 5.76, 6.826666666666666, 8.32,
            9.813333333333333, 11.52, 13.653333333333332, 16.64, 19.626666666666665, 23.04,
            27.306666666666665, 33.28, 39.25333333333333, 46.08, 54.61333333333333, 66.56,
            78.50666666666666, 92.16, 109.22666666666666, 133.12, 157.01333333333332, 184.32,
            218.45333333333332, 266.24, 314.02666666666664, 368.64, 436.90666666666664, 532.48,
            628.0533333333333, 737.28, 873.8133333333333, 1064.96)
D_GRID = (0.216, 0.236, 0.256, 0.27999999999999997, 0.312, 0.33599999999999997, 0.368,
          0.39999999999999997, 0.432, 0.472, 0.512, 0.5599999999999999, 0.624, 0.6719999999999999,
          0.736, 0.7999999999999999, 0.864, 0.944, 1.024, 1.1199999999999999, 1.248,
          1.3439999999999999, 1.472, 1.5999999999999999, 1.728, 1.888, 2.048, 2.2399999999999998,
          2.496, 2.6879999999999997, 2.944, 3.1999999999999997, 3.456, 3.776, 4.096,
          4.4799999999999995, 4.992, 5.3759999999999994, 5.888, 6.3999999999999995, 6.912, 7.552,
          8.192, 8.959999999999999, 9.984, 10.751999999999999, 11.776, 12.799999999999999, 13.824,
          15.104, 16.384, 17.919999999999998, 19.968, 21.503999999999998, 23.552,
          25.599999999999998, 27.648, 30.208, 32.768, 35.839999999999996, 39.936,
          43.007999999999996, 47.104, 51.199999999999996, 55.296, 60.416, 65.536,
          71.67999999999999, 79.872, 86.01599999999999, 94.208, 102.39999999999999, 110.592,
          120.832, 131.072, 143.35999999999999, 159.744, 172.03199999999998, 188.416,
          204.79999999999998, 221.184, 241.664, 262.144, 286.71999999999997, 319.488,
          344.06399999999996, 376.832, 409.59999999999997, 442.368, 483.328, 524.288,
          573.4399999999999, 638.976, 688.1279999999999, 753.664, 819.1999999999999)
FLAG_W = 80


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(n_rec: int, let: list, neu: list, flags: list, encoding: int = 6, version: str = "03",
             commit: str = msl_rad.GIT_COMMIT, units: str = "counts", truncate: bool = False,
             grid_override: dict | None = None, epochs: list | None = None) -> bytes:
    order = "<" if encoding == 6 else ">"
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 7, encoding, 2, 0, 0, 0, 3, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)

    def dbl_records(values, nb):
        return [struct.pack(f"{order}{nb}d", *values[r * nb:(r + 1) * nb]) for r in range(n_rec)]

    let_grid = [LET_GRID] * n_rec
    d_grid = [D_GRID] * n_rec
    for r, g in (grid_override or {}).items():
        d_grid[r] = g
    if epochs is None:
        epochs = [631152069184000000 + 960_000_000_000 * i for i in range(n_rec)]
    # (name, dtype, dims, num_elems, compressed, split, per-record bytes)
    specs = [
        ("EPOCH", 33, [], 1, False, False, [struct.pack(f"{order}q", e) for e in epochs]),
        ("LET_A1A2", 45, [52], 1, True, True, dbl_records(let, 52)),
        ("LET_BIN_ENERGY", 45, [52], 1, True, False, [struct.pack(f"{order}52d", *g) for g in let_grid]),
        ("HISTOGRAM_NEUTRAL_D", 45, [96], 1, True, True, dbl_records(neu, 96)),
        ("HISTOGRAM_BIN_ENERGY_D", 45, [96], 1, True, False, [struct.pack(f"{order}96d", *g) for g in d_grid]),
        ("FLAGGED_DATA", 51, [], FLAG_W, True, False, [f.encode().ljust(FLAG_W, b"\x00") for f in flags]),
    ]
    vdrs = []
    prev = None
    for num, (name, dtype, dims, ne, comp, _split, _recs) in enumerate(specs):
        flags_v = 1 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, 5, 0, 1, 6)) if comp else -1
        nd = len(dims)
        rec = struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, n_rec - 1, 0, 0, flags_v,
                          0, 0, 0, -1, ne, num, cpr_off, 0, name256(name), nd)
        rec += struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd))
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

    for (name, _dt, _dims, _ne, comp, split, recs), vdr in zip(specs, vdrs):
        if split:
            a = n_rec // 3
            b = a + 2
            l0 = leaf(recs, 0, a - 1, True)
            l1 = leaf(recs, a, a + 1, False)
            l2 = leaf(recs, b, n_rec // 2, True)
            nested = vxr([(a, a + 1, l1), (b, n_rec // 2, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, n_rec // 2, nested)], n_entries=4)
            l3 = leaf(recs, n_rec // 2 + 1, n_rec - 1, True)
            v2 = vxr([(n_rec // 2 + 1, n_rec - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        else:
            l0 = leaf(recs, 0, n_rec - 1, comp)
            head = tail = vxr([(0, n_rec - 1, l0)])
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
        "Logical_file_id": f"msl_rad_obs-l2_{DAY}",
        "Logical_source": "msl_rad_obs-l2",
        "Data_type": "obs-l2",
        "Data_version": version,
        "Instrument_id": "RAD",
        "Instrument_host_id": "MSL",
        "Git_commit": commit,
        "Software_version": "CDFwrite version:3.7.0",
        "Start_sol": "2632",
    }
    # variable numbers: 1 LET_A1A2, 3 HISTOGRAM_NEUTRAL_D
    var_attrs = {
        "UNITS": {1: text(units), 3: text("counts")},
        "FILLVAL": {1: f64(-1e31), 3: f64(-1e31)},
        "VALIDMIN": {1: f64(0.0), 3: f64(0.0)},
        "VALIDMAX": {1: f64(1e6), 3: f64(1e7)},
        "DEPEND_0": {1: text("EPOCH"), 3: text("EPOCH")},
        "DEPEND_1": {1: text("LET_BIN_ENERGY"), 3: text("HISTOGRAM_BIN_ENERGY_D")},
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


def expect_error(fn, what: str) -> None:
    try:
        fn()
    except (msl_rad.RecipeError, cdf3.CDFError, verify_samples.VerifyError):
        return
    check(False, f"{what} was not rejected")


def synth(rng: random.Random, n_rec: int, nb: int) -> list:
    out = []
    for _r in range(n_rec):
        factor = 1.0 + rng.random() * 0.07
        for _b in range(nb):
            c = 0 if rng.random() < 0.55 else int(rng.expovariate(0.1)) + 1
            out.append(c * factor)
    return out


def run() -> None:
    check(hashlib.sha256(struct.pack("<52d", *LET_GRID)).hexdigest() == msl_rad.GRID_SHA256["LET_BIN_ENERGY"],
          "embedded LET grid does not match the pinned hash")
    check(hashlib.sha256(struct.pack("<96d", *D_GRID)).hexdigest() == msl_rad.GRID_SHA256["HISTOGRAM_BIN_ENERGY_D"],
          "embedded D grid does not match the pinned hash")
    rng = random.Random(11)
    n_rec = 40
    let = synth(rng, n_rec, 52)
    neu = synth(rng, n_rec, 96)
    flags = [""] * n_rec
    flags[5] = "Cmds"
    flags[9] = "DAN"
    let[12 * 52 + 7] = -1e31
    neu[15 * 96 + 50] = math.nan
    neu[18 * 96 + 3] = -2.0
    let[21 * 52 + 0] = 2e6
    bad = {5, 9, 12, 15, 18, 21}
    raw = make_cdf(n_rec, let, neu, flags)
    cdf = cdf3.CDF(raw)
    check(cdf.encoding == 6 and cdf.byte_order == "<", "IBMPC encoding")
    rec, stats = cdf.read_records("LET_A1A2")
    check(rec == struct.pack(f"<{n_rec * 52}d", *let), "LET raw little-endian bytes")
    check(stats["cvvr_blocks"] == 3 and stats["vvr_blocks"] == 1, f"leaf mix {stats}")
    erec, estats = cdf.read_records("EPOCH")
    check(estats["vvr_blocks"] == 1 and len(erec) == 8 * n_rec, "EPOCH VVR")

    res = msl_rad.decode_day(raw, DAY, "v03")
    check(res["drop_reason"] == "", f"day wrongly dropped: {res['drop_reason']}")
    check(res["kept_records"] == n_rec - len(bad), f"kept {res['kept_records']}")
    check(res["flagged_records"] == 2 and res["flag_counts"] == {"Cmds": 1, "DAN": 1}, f"flags {res['flag_counts']}")
    check(res["invalid_records"] == 4 and res["fill_values"] == 1 and res["other_invalid_values"] == 3,
          f"invalid {res['invalid_records']} {res['fill_values']} {res['other_invalid_values']}")
    check(res["start_sol"] == "2632", "start_sol")
    for vals, nb, sid in ((let, 52, "let_a1a2_f64"), (neu, 96, "neutral_d_f64")):
        exp = b"".join(struct.pack(f"<{nb}d", *vals[r * nb:(r + 1) * nb]) for r in range(n_rec) if r not in bad)
        check(res["series"][sid] == exp, f"{sid} output differs")
    ind = verify_samples.rederive_day(raw, DAY, "v03")
    check(not ind["dropped"] and ind["kept_records"] == res["kept_records"], "verify mask disagrees")
    for sid in ("let_a1a2_f64", "neutral_d_f64"):
        check(ind["series"][sid] == res["series"][sid], f"verify bytes disagree for {sid}")

    # exact duplicate observations: copy record 25 -> 30 (adjacent-irrelevant),
    # record 22 -> 32 (non-adjacent earlier kept record): both dropped; record
    # 31 reuses record 26's EPOCH with different data: kept; record 33 copies
    # flagged record 5 (not a surviving record): kept.
    ep = [631152069184000000 + 960_000_000_000 * i for i in range(n_rec)]
    let_d, neu_d = list(let), list(neu)
    for dst, srcr in ((30, 25), (32, 22), (33, 5)):
        ep[dst] = ep[srcr]
        let_d[dst * 52:(dst + 1) * 52] = let[srcr * 52:(srcr + 1) * 52]
        neu_d[dst * 96:(dst + 1) * 96] = neu[srcr * 96:(srcr + 1) * 96]
    ep[31] = ep[26]
    check(let_d[31 * 52:32 * 52] != let_d[26 * 52:27 * 52], "synthetic same-EPOCH record must differ")
    raw_d = make_cdf(n_rec, let_d, neu_d, flags, epochs=ep)
    rd = msl_rad.decode_day(raw_d, DAY, "v03")
    bad_d = bad | {30, 32}
    check(rd["drop_reason"] == "" and rd["duplicate_records_dropped"] == 2, f"dedup count {rd['duplicate_records_dropped']}")
    check(rd["kept_records"] == n_rec - len(bad_d), f"dedup kept {rd['kept_records']}")
    check(rd["nonmonotonic_epoch"], "non-monotonic EPOCH not reported")
    for vals, nb, sid in ((let_d, 52, "let_a1a2_f64"), (neu_d, 96, "neutral_d_f64")):
        exp = b"".join(struct.pack(f"<{nb}d", *vals[r * nb:(r + 1) * nb]) for r in range(n_rec) if r not in bad_d)
        check(rd["series"][sid] == exp, f"dedup {sid} output differs")
    vd = verify_samples.rederive_day(raw_d, DAY, "v03")
    check(not vd["dropped"] and vd["duplicates"] == 2 and vd["kept_records"] == rd["kept_records"], "verify dedup disagrees")
    check(vd["epochs"] == [ep[r] for r in range(n_rec) if r not in bad_d], "verify kept epochs")
    for sid in ("let_a1a2_f64", "neutral_d_f64"):
        check(vd["series"][sid] == rd["series"][sid], f"verify dedup bytes disagree for {sid}")
    check(res["duplicate_records_dropped"] == 0 and not res["nonmonotonic_epoch"], "clean file reports duplicates")

    # day drops: grid change in one record, foreign generation, too few kept records
    alt = list(D_GRID)
    alt[1] = 0.256
    raw_g = make_cdf(n_rec, let, neu, flags, grid_override={30: tuple(alt)})
    check("differs from pinned grid" in msl_rad.decode_day(raw_g, DAY, "v03")["drop_reason"], "grid change not dropped")
    check(verify_samples.rederive_day(raw_g, DAY, "v03")["dropped"], "verify: grid change not dropped")
    raw_c = make_cdf(n_rec, let, neu, flags, commit="782ee1f69941dd0d86600cc613204813e3584127")
    check(msl_rad.decode_day(raw_c, DAY, "v03")["drop_reason"].startswith("generation"), "old generation not dropped")
    check(verify_samples.rederive_day(raw_c, DAY, "v03")["dropped"], "verify: old generation not dropped")
    n2 = 25
    flags2 = [""] * n2
    for r in range(6):  # flags 0,3,6,9,12,15 + invalid 12,15,18,21 -> 8 dropped, 17 kept
        flags2[r * 3] = "Cmds"
    raw_s = make_cdf(n2, let[: n2 * 52], neu[: n2 * 96], flags2)
    rs = msl_rad.decode_day(raw_s, DAY, "v03")
    check(rs["kept_records"] == 17 and "kept records" in rs["drop_reason"], f"short day {rs['drop_reason']}")
    check(verify_samples.rederive_day(raw_s, DAY, "v03")["dropped"], "verify: short day not dropped")

    expect_error(lambda: msl_rad.decode_day(make_cdf(n_rec, let, neu, flags, encoding=1), DAY, "v03"), "big-endian encoding")
    expect_error(lambda: msl_rad.decode_day(raw, DAY, "v04"), "wrong Data_version")
    expect_error(lambda: msl_rad.decode_day(make_cdf(n_rec, let, neu, flags, units="counts/s"), DAY, "v03"), "wrong UNITS")
    expect_error(lambda: msl_rad.decode_day(make_cdf(n_rec, let, neu, flags, truncate=True), DAY, "v03"), "truncated CVVR")
    expect_error(lambda: msl_rad.decode_day(raw[:-500], DAY, "v03"), "truncated file")
    expect_error(lambda: msl_rad.decode_day(raw, "2020002", "v03"), "wrong Logical_file_id")

    fd, tmp = tempfile.mkstemp(prefix="msl_rad_selftest_")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        check(msl_rad.md5_matches(Path(tmp), hashlib.md5(raw).hexdigest()), "MD5 match")
        check(not msl_rad.md5_matches(Path(tmp), "0" * 32), "wrong MD5 accepted")
    finally:
        os.unlink(tmp)
    print("selftest ok: IBMPC CDF_DOUBLE decode (CVVR+VVR, nested VXR, VXRnext), joint flag/fill/NaN/negative/"
          "over-max record mask, exact-duplicate dedup (same-EPOCH distinct data kept), grid/generation/short-day drops, independent verify path, MD5, negatives")


if __name__ == "__main__":
    run()
