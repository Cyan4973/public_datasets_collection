#!/usr/bin/env python3
"""In-memory self-test on synthetic EMFISIS-shaped CDF v3 files.

Builds uncompressed, NETWORK-encoded (big-endian) CDFs with a TT2000 Epoch
(VVR), BuBu/BvBv/BwBw CDF_REAL4 [65] split over a VXRnext chain of GZIP
CVVRs plus a nested VXR with a raw VVR, a non-record-varying
WFR_frequencies grid, and the global / variable attributes the recipe
checks. Exercises:

* cdf3 decoding of big-endian REAL4 payloads byte-exact;
* emfisis.decode_day: big-endian -> little-endian float32 conversion,
  joint (three-axis) record mask for FILLVAL, NaN, zero and negative values,
  and the fill-dominated-day drop;
* verify_samples.rederive_day (independent struct-based path) agrees;
* the S3 multipart ETag routine on a synthetic multi-part file;
* rejection of little-endian encodings, wrong Data_version, wrong UNITS,
  truncated CVVRs.
Writes only a temporary file for the ETag test; exits non-zero on mismatch.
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
import emfisis  # noqa: E402
import verify_samples  # noqa: E402

NB = 65
DATE = "20170101"


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(n_rec: int, values: dict, encoding: int = 1, version: str = "1.6.4",
             units: str = "nT^2/Hz", truncate: bool = False) -> bytes:
    order = ">" if encoding == 1 else "<"
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 6, encoding, 3, 0, 0, 3, 3, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    freqs = [2.1362305 * ((11240.0 / 2.1362305) ** (i / (NB - 1))) for i in range(NB)]
    epochs = [567950469184000000 + 6_000_000_000 * i for i in range(n_rec)]
    # (name, dtype, dims, max_rec, flags, data list, code)
    var_specs = [("Epoch", 33, [], n_rec - 1, 1, epochs, "q")]
    for name in ("BuBu", "BvBv", "BwBw"):
        var_specs.append((name, 21, [NB], n_rec - 1, 5, values[name], "f"))
    var_specs.append(("WFR_frequencies", 21, [NB], 0, 4, freqs, "f"))
    vdrs = []
    prev = None
    for num, (name, dtype, dims, max_rec, flags, _d, _c) in enumerate(var_specs):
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

    def leaf(data_vals, code, per, first, last, compressed):
        data = struct.pack(f"{order}{(last - first + 1) * per}{code}", *data_vals[first * per:(last + 1) * per])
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

    for (name, dtype, dims, max_rec, flags, data_vals, code), vdr in zip(var_specs, vdrs):
        per = NB if dims else 1
        if name in ("BuBu", "BvBv", "BwBw"):
            a = n_rec // 3
            b = a + 2
            l0 = leaf(data_vals, code, per, 0, a - 1, True)
            l1 = leaf(data_vals, code, per, a, a + 1, False)
            l2 = leaf(data_vals, code, per, b, n_rec // 2, True)
            nested = vxr([(a, a + 1, l1), (b, n_rec // 2, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, n_rec // 2, nested)], n_entries=4)
            l3 = leaf(data_vals, code, per, n_rec // 2 + 1, n_rec - 1, True)
            v2 = vxr([(n_rec // 2 + 1, n_rec - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        else:
            l0 = leaf(data_vals, code, per, 0, max_rec, bool(flags & 4))
            head = tail = vxr([(0, max_rec, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    def text(s):
        return (51, s.encode(), len(s.encode()))

    def f32(x):
        return (21, struct.pack(f"{order}f", x), 1)

    globals_ = {
        "Logical_file_id": f"rbsp-a_WFR-spectral-matrix-diagonal_emfisis-L2_{DATE}_v{version}.cdf",
        "Data_version": version,
        "Source_name": "RBSPA>Radiation Belt Storm Probes A",
        "Data_type": "L2>Level 2 Data",
        "RBSP_dataType": "WFRspectralMatrix",
        "Software_used": "wfr_spectra_calibrator.pro, version1.2.1",
    }
    var_attrs = {
        "UNITS": {i: text(units) for i in (1, 2, 3)},
        "FILLVAL": {i: f32(-1e31) for i in (1, 2, 3)},
        "VALIDMIN": {i: f32(1e-30) for i in (1, 2, 3)},
        "VALIDMAX": {i: f32(1e31) for i in (1, 2, 3)},
        "DEPEND_0": {i: text("Epoch") for i in (1, 2, 3)},
        "DEPEND_1": {i: text("WFR_frequencies") for i in (1, 2, 3)},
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
    struct.pack_into(">i", buf, gdr + 60, len(var_specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def f32r(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def expect_error(fn, what: str) -> None:
    try:
        fn()
    except (emfisis.RecipeError, cdf3.CDFError, verify_samples.VerifyError):
        return
    check(False, f"{what} was not rejected")


def run() -> None:
    rng = random.Random(7)
    n_rec = 30
    vals = {n: [f32r(10 ** rng.uniform(-11.5, -3.5)) for _ in range(n_rec * NB)] for n in ("BuBu", "BvBv", "BwBw")}
    # invalid records: 4 fill (BuBu), 7 NaN (BvBv), 11 zero (BwBw), 12 negative (BuBu), 20 whole-record fill
    vals["BuBu"][4 * NB + 3] = f32r(-1e31)
    vals["BvBv"][7 * NB + 64] = math.nan
    vals["BwBw"][11 * NB + 0] = 0.0
    vals["BuBu"][12 * NB + 10] = -1e-9
    for n in ("BuBu", "BvBv", "BwBw"):
        for k in range(NB):
            vals[n][20 * NB + k] = f32r(-1e31)
    bad = {4, 7, 11, 12, 20}
    raw = make_cdf(n_rec, vals)
    cdf = cdf3.CDF(raw)
    check(cdf.encoding == 1 and cdf.byte_order == ">", "network encoding")
    rec, stats = cdf.read_records("BuBu")
    check(rec == struct.pack(f">{n_rec * NB}f", *vals["BuBu"]), "BuBu raw big-endian bytes")
    check(stats["cvvr_blocks"] == 3 and stats["vvr_blocks"] == 1, f"leaf mix {stats}")

    res = emfisis.decode_day(raw, DATE)
    check(res["records"] == n_rec and res["kept_records"] == n_rec - len(bad), f"kept {res['kept_records']}")
    check(res["fill_values"] == 1 + 3 * NB, f"fill count {res['fill_values']}")
    check(res["other_invalid_values"] == 3, f"other invalid {res['other_invalid_values']}")
    check(not res["dropped_day"], "day wrongly dropped")
    for n in ("BuBu", "BvBv", "BwBw"):
        exp = b"".join(struct.pack(f"<{NB}f", *vals[n][r * NB:(r + 1) * NB]) for r in range(n_rec) if r not in bad)
        check(res["axes"][n] == exp, f"{n} little-endian output differs")
    ind = verify_samples.rederive_day(raw, DATE)
    check(ind["kept_records"] == res["kept_records"] and not ind["dropped_day"], "verify mask disagrees")
    for n in ("BuBu", "BvBv", "BwBw"):
        check(ind["axes"][n] == res["axes"][n], f"verify bytes disagree for {n}")

    # fill-dominated day: 16 of 30 records fill -> dropped
    vals2 = {n: list(v) for n, v in vals.items()}
    for r in range(14, 30):
        vals2["BvBv"][r * NB + 5] = f32r(-1e31)
    raw2 = make_cdf(n_rec, vals2)
    res2 = emfisis.decode_day(raw2, DATE)
    check(res2["dropped_day"] and not res2["axes"], "fill-dominated day not dropped")
    check(verify_samples.rederive_day(raw2, DATE)["dropped_day"], "verify did not drop fill day")

    expect_error(lambda: emfisis.decode_day(make_cdf(n_rec, vals, encoding=6), DATE), "little-endian encoding")
    expect_error(lambda: emfisis.decode_day(make_cdf(n_rec, vals, version="1.6.5"), DATE), "wrong Data_version")
    expect_error(lambda: emfisis.decode_day(make_cdf(n_rec, vals, units="V^2/m^2/Hz"), DATE), "wrong UNITS")
    expect_error(lambda: emfisis.decode_day(make_cdf(n_rec, vals, truncate=True), DATE), "truncated CVVR")
    expect_error(lambda: emfisis.decode_day(raw[:-500], DATE), "truncated file")

    # S3 ETag routine: single-part and multipart (8 MiB parts)
    blob = bytes(rng.getrandbits(8) for _ in range(4096)) * 4500  # 18,432,000 bytes
    fd, tmp = tempfile.mkstemp(prefix="emfisis_selftest_")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
        parts = [blob[i:i + emfisis.PART_SIZE] for i in range(0, len(blob), emfisis.PART_SIZE)]
        multi = hashlib.md5(b"".join(hashlib.md5(p).digest() for p in parts)).hexdigest() + f"-{len(parts)}"
        check(len(parts) == 3, "part split")
        check(emfisis.etag_matches(Path(tmp), multi), "multipart ETag")
        check(emfisis.etag_matches(Path(tmp), hashlib.md5(blob).hexdigest()), "single-part ETag")
        check(not emfisis.etag_matches(Path(tmp), multi[:-1] + "2"), "wrong part count accepted")
    finally:
        os.unlink(tmp)
    print("selftest ok: big-endian REAL4 CDF decode, BE->LE float32, joint fill/NaN/zero/negative record mask, "
          "fill-day drop, independent verify path, S3 ETag (single + 8 MiB multipart), negatives")


if __name__ == "__main__":
    run()
