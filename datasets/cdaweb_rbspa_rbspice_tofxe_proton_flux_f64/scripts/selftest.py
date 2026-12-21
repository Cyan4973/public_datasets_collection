#!/usr/bin/env python3
"""Synthetic self-test of both CDF decoders, the schema/configuration checks
and the record policy.

Builds small row-major NETWORK-encoded (big-endian) CDF v3 files with the MD5
trailer, as the RBSPICE L2 files, holding a GZIP-compressed CDF_DOUBLE [6,14]
FPDU variable whose leaves mix CVVRs and a plain VVR behind a two-level VXR
tree, plus Epoch, Duration, Sector, FPDU_Quality and the [6,14] float32
FPDU_Energy table, and checks:
  * cdfread/rbspice and verify_samples decode exactly the written bytes and
    the emitted little-endian sample has the same IEEE-754 values;
  * identity/schema/configuration checks pass on a well-formed file and fail
    on: wrong pinned record count, column-major file, IBMPC encoding, no MD5
    trailer, corrupted body (MD5), wrong FILLVAL / VALIDMAX / UNITS, CDF_FLOAT
    FPDU, wrong TEXT, an 18-sector Sector set, a 0.294 s Duration, another
    energy table and an Epoch on another day;
  * records with FILLVAL, NaN, +/-inf, a negative value or a non-zero quality
    flag are dropped whole, identically in build and verify; -0.0 is kept;
  * the skip rules (all-zero record fraction > 0.20, zero fraction > 0.80,
    < 1000 distinct nonzero values) fire.
"""

from __future__ import annotations

import array
import datetime
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402
import rbspice  # noqa: E402
import verify_samples  # noqa: E402

RV = 84
DATE = "20150303"
# Stored (big-endian float32) FPDU_Energy row of the 2014-11 .. 2015-08 files,
# identical for the 6 telescopes: 0.0447 .. 0.5976 MeV.
ENERGY_ROW = ("3d3721b63d6005423d895a263da728603dcbaba23df8358d3e1763523e38dbd6"
              "3e61bec23e89aa4d3ea7b63a3eccd85d3efa53633f18fbab")
ENERGY = bytes.fromhex(ENERGY_ROW * 6)
GOOD_TEXT = ("RBSP RBSPICE TOF x Energy Hydrogen Rates converted into units of physical "
             "intensity (counts/(s*sr*cm^2*MeV) measured at high energy resolution.")


def make(fpdu: bytes, nrec: int, *, fill=-1e31, vmax=6.0e6, units="Counts/(MeV-cm^2-s-sr)",
         row_major=True, md5=True, enc=cdfread.NETWORK, fpdu_dtype=45, text=GOOD_TEXT,
         sectors=None, duration=0.4429, energy=ENERGY, quality=None, date=DATE,
         plain=frozenset({1})) -> bytes:
    e = ">" if enc == cdfread.NETWORK else "<"
    if enc != cdfread.NETWORK:          # re-encode the big-endian test payloads
        fpdu = struct.pack(f"<{len(fpdu) // 8}d", *struct.unpack(f">{len(fpdu) // 8}d", fpdu))
        energy = struct.pack("<84f", *struct.unpack(">84f", energy))
    day0 = datetime.datetime.strptime(date, "%Y%m%d")
    t0 = int((day0 - rbspice.J2000_UTC).total_seconds()) * 10**9
    epoch = struct.pack(f"{e}{nrec}q", *[t0 + 1_000_000_000 + 900_000_000 * i for i in range(nrec)])
    sec = sectors or [(3 * i) % 36 for i in range(nrec)]
    q = quality or [0] * (nrec * RV)
    split = [3] * (nrec // 3) + ([nrec % 3] if nrec % 3 else [])
    if fpdu_dtype == 21:
        vals = struct.unpack(f"{e}{len(fpdu) // 8}d", fpdu)
        fpdu = struct.pack(f"{e}{len(vals)}f", *vals)
    variables = [
        {"name": "Epoch", "dtype": 33, "dims": [], "records": epoch, "nrec": nrec,
         "split": [nrec], "gzip": True},
        {"name": "Duration", "dtype": 45, "dims": [], "nrec": nrec, "split": [nrec],
         "records": struct.pack(f"{e}{nrec}d", *([duration] * nrec)), "gzip": True},
        {"name": "Sector", "dtype": 14, "dims": [], "nrec": nrec, "split": [nrec],
         "records": struct.pack(f"{e}{nrec}I", *sec), "gzip": False},
        {"name": "FPDU", "dtype": fpdu_dtype, "dims": [6, 14], "records": fpdu,
         "nrec": nrec, "split": split, "gzip": True, "plain": set(plain)},
        {"name": "FPDU_Quality", "dtype": 2, "dims": [6, 14], "nrec": nrec, "split": [nrec],
         "records": struct.pack(f"{e}{nrec * RV}h", *q), "gzip": True},
        {"name": "FPDU_Energy", "dtype": 21, "dims": [6, 14], "records": energy,
         "nrec": 1, "split": [1], "gzip": True},
    ]
    gattrs = [
        ("Source_name", "RBSP-B>Radiation Belt Storm Probe B"),   # skeleton value, as upstream
        ("Descriptor", "RBSPICE>Radiation Belt Storm Probes Ion Composition Experiment"),
        ("TEXT", text),
        ("Mission_group", "RBSP"),
        ("Logical_source_description", "RBSP_H0_RBSPICE_TOFxE_H"),
    ]
    d = "FPDU"
    vattrs = [
        ("UNITS", d, 51, units.encode(), len(units)),
        ("DEPEND_0", d, 51, b"Epoch", 5),
        ("DEPEND_1", d, 51, b"Telescope", 9),
        ("DEPEND_2", d, 51, b"Channel", 7),
        ("FILLVAL", d, 45, struct.pack(f"{e}d", fill), 1),
        ("VALIDMIN", d, 45, struct.pack(f"{e}d", 0.0), 1),
        ("VALIDMAX", d, 45, struct.pack(f"{e}d", vmax), 1),
    ]
    return cdfread.write_synthetic(variables, gattrs, vattrs, md5_trailer=md5,
                                   row_major=row_major, encoding=enc)


def fpdu_values(nrec: int, seed: int = 1, zero_p: float = 0.3) -> list[float]:
    rnd = random.Random(seed)
    return [0.0 if rnd.random() < zero_p else
            rnd.randint(1, 3000) * 61234.5 * rnd.uniform(0.9, 1.1) / 0.4429
            for _ in range(nrec * RV)]


def pack(vals: list[float]) -> bytes:
    return struct.pack(f">{len(vals)}d", *vals)


def expect_error(fn, label: str) -> None:
    try:
        fn()
    except (cdfread.CDFError, SystemExit):
        return
    raise AssertionError(f"self-test: {label} was not rejected")


def both_policies(raw: bytes, blob: bytes, nrec: int) -> dict:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(blob)
        c = rbspice.open_checked(p, DATE, nrec)
        braw, bq = rbspice.read_inputs(c)
        assert braw == raw
        st = rbspice.analyse(braw, bq)
    vraw, vn, vq, esha = verify_samples.decode_day(blob)
    assert vn == nrec and vraw == raw and esha == rbspice.ENERGY_SHA256
    kept, vst = verify_samples.policy(vraw, vq)
    assert kept == st["bytes"], "build and verify kept different bytes"
    for k, v in vst.items():
        assert st[k] == v, (k, st[k], v)
    return st


def main() -> None:
    nrec = 20
    vals = fpdu_values(nrec)
    vals[5] = -0.0
    raw = pack(vals)
    blob = make(raw, nrec)

    cdf = cdfread.CDF(blob)
    assert cdf.row_major and cdf.has_md5 and cdf.endian == ">" and cdf.eof + 16 == len(blob)
    kinds = {lf[4] for lf in cdf.leaves("FPDU")}
    assert kinds == {7, 13}, kinds
    assert cdf.read_raw("FPDU") == raw

    st = both_policies(raw, blob, nrec)
    assert st["kept_records"] == nrec
    out = struct.unpack(f"<{nrec * RV}d", st["bytes"])
    assert all(struct.pack(">d", a) == struct.pack(">d", b) for a, b in zip(out, vals)), \
        "emitted values differ bit-wise from the stored values"
    assert rbspice.skip_reason(st) is None, rbspice.skip_reason(st)
    assert st["f32_exact_distinct_nonzero"] == 0

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(blob)
        expect_error(lambda: rbspice.open_checked(p, DATE, nrec + 1), "wrong pinned record count")
        expect_error(lambda: rbspice.open_checked(p, "20150304", nrec), "epoch on another day")
        corrupt = bytearray(blob)
        corrupt[200] ^= 0xFF
        p.write_bytes(bytes(corrupt))
        expect_error(lambda: rbspice.open_checked(p, DATE, nrec), "corrupted body (MD5)")
        expect_error(lambda: verify_samples.decode_day(bytes(corrupt)), "verify: corrupted body")
        for label, kw in (("column-major file", {"row_major": False}),
                          ("IBMPC encoding", {"enc": cdfread.IBMPC}),
                          ("no MD5 trailer", {"md5": False}),
                          ("wrong FILLVAL", {"fill": -1e30}),
                          ("wrong VALIDMAX", {"vmax": 1e8}),
                          ("wrong UNITS", {"units": "1/(cm^2 s sr keV)"}),
                          ("CDF_FLOAT FPDU", {"fpdu_dtype": 21}),
                          ("wrong TEXT", {"text": "RBSP RBSPICE TOF x Energy Ion Rates"}),
                          ("18-sector mode", {"sectors": [(2 * i) % 36 for i in range(nrec)]}),
                          ("0.294 s accumulation", {"duration": 0.294}),
                          ("other energy table", {"energy": bytes(4) + ENERGY[4:]}),
                          ("epoch on another day", {"date": "20150101"})):
            b = make(raw, nrec, **kw)
            p.write_bytes(b)
            expect_error(lambda: rbspice.open_checked(p, DATE, nrec), label)
            if label in ("column-major file", "IBMPC encoding", "no MD5 trailer",
                         "CDF_FLOAT FPDU", "18-sector mode", "0.294 s accumulation"):
                expect_error(lambda: verify_samples.decode_day(b), "verify: " + label)
        b = make(raw, nrec, energy=bytes(4) + ENERGY[4:])
        assert verify_samples.decode_day(b)[3] != rbspice.ENERGY_SHA256

    # record policy: rec1 FILLVAL, rec2 NaN, rec3 +inf, rec4 -inf, rec5
    # negative, rec6 quality flag 4; the rest kept.
    bv = list(vals)
    bv[1 * RV + 10] = -1e31
    bv[2 * RV + 11] = float("nan")
    bv[3 * RV + 12] = float("inf")
    bv[4 * RV + 13] = float("-inf")
    bv[5 * RV + 14] = -61234.5
    q = [0] * (nrec * RV)
    q[6 * RV + 3] = 4
    braw = pack(bv)
    st = both_policies(braw, make(braw, nrec, quality=q), nrec)
    assert st["kept_records"] == nrec - 6, st["kept_records"]
    assert (st["dropped_fill_records"], st["dropped_invalid_records"],
            st["dropped_quality_records"]) == (1, 4, 1)
    assert st["bytes"][:RV * 8] == struct.pack(f"<{RV}d", *vals[:RV])

    # skip rules
    zst_q = array.array("h", [0] * (nrec * RV))
    zst = rbspice.analyse(pack(fpdu_values(nrec, seed=2, zero_p=0.9)), zst_q)
    assert zst["zero_fraction"] > 0.8 and rbspice.skip_reason(zst).startswith("zero fraction")
    av = fpdu_values(nrec, seed=3)
    for r in range(5):                       # 5 of 20 records all-zero = 0.25
        av[r * RV:(r + 1) * RV] = [0.0] * RV
    ast = rbspice.analyse(pack(av), zst_q)
    assert rbspice.skip_reason(ast).startswith("all-zero record fraction"), rbspice.skip_reason(ast)
    small = rbspice.analyse(pack(fpdu_values(3, seed=4)), array.array("h", [0] * 3 * RV))
    assert rbspice.skip_reason(small).startswith("only"), rbspice.skip_reason(small)
    print("selftest ok: CDF readers (NETWORK, row-major, MD5, CVVR+VVR, nested VXR), "
          "schema/configuration checks, record policy and skip rules")


if __name__ == "__main__":
    main()
