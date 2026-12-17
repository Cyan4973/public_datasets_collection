#!/usr/bin/env python3
"""Synthetic self-test of both CDF decoders and the record policy.

Builds small row-major IBMPC CDF v3 files (no MD5 trailer, as the HPCA files;
plus one with a trailer) holding a GZIP-compressed CDF_REAL8 [16,63] H+ flux
variable whose leaves mix CVVRs and a plain VVR behind a two-level VXR tree,
the per-record configuration variables (quality, science mode, sweep table,
three decimation factors) and the [63] float32 energy table, and checks:
  * cdfread/hpca and verify_samples decode exactly the written bytes;
  * identity/schema checks pass on a well-formed file and fail on a wrong
    Data_version, a column-major file, a wrong FILLVAL or VALIDMAX, a wrong
    data type (CDF_FLOAT flux), a wrong Logical_file_id, a wrong pinned
    record count;
  * the pinned energy-table hash matches the real table and rejects another;
  * records outside the kept configuration, with FILLVAL, with NaN/inf, a
    negative value or a value above VALIDMAX are dropped whole, identically
    in build and verify; -0.0 and 0.0 are kept;
  * the skip rules (zero fraction > 0.80, energy table) fire.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402
import hpca  # noqa: E402
import verify_samples  # noqa: E402

RV = 16 * 63
START = "20170131235959"
# The 63 stored float32 energies (eV) of the January 2017 v4.1.0 files.
ENERGY_HEX = (
    "a470ad3fbe30c93fdfe0eb3f86380e409d802640bbb84540dc68684082048940994ca140b5c8be40d3bcdf40"
    "7dd0034193181c41add83741cdcc5841f2d27f418fe49641a935b241c7dcd141ea95f7418a1f1242235b2c42"
    "40244b42e3c76f42865a8d42ded3a642fabec4429b15e842e1da08433976214374753e43b5a86043ed7d8443"
    "23499c437e5cb8433e7ad943aa4300449f4c17449177324447835244b35478444276924433c3ac4405c9cb44"
    "3f62f044ecc60d45cc3c274587444545b4b16845be3d89457de3a145ccf5be45e640e14549da0446f9b51c46"
    "74da3846cc0c5a46b59a80460fb3974631f1b246c713d346a3fbf8461fd91247"
)
ENERGY = bytes.fromhex(ENERGY_HEX)


def make(flux: bytes, nrec: int, *, version="v4.1.0", fill=-1e31, vmax=1.0e9,
         row_major=True, md5=False, flux_dtype=22, lfid=None, quality=None, mode=None,
         energy=ENERGY, plain=frozenset({1})) -> bytes:
    epoch = struct.pack(f"<{nrec}q", *[536_500_000_000_000_000 + 625_000_000 * i for i in range(nrec)])
    q = quality or [2] * nrec
    m = mode or [2] * nrec
    split = [1] * nrec if nrec <= 4 else [2] * (nrec // 2) + [1] * (nrec % 2)
    if flux_dtype == 21:
        vals = struct.unpack(f"<{len(flux) // 8}d", flux)
        flux = struct.pack(f"<{len(vals)}f", *vals)
    variables = [
        {"name": "Epoch", "dtype": 33, "dims": [], "records": epoch, "nrec": nrec,
         "split": [nrec], "gzip": False},
        {"name": "mms1_hpca_hplus_flux", "dtype": flux_dtype, "dims": [16, 63], "records": flux,
         "nrec": nrec, "split": split, "gzip": True, "plain": set(plain)},
        {"name": "mms1_hpca_hplus_data_quality", "dtype": 12, "dims": [],
         "records": struct.pack(f"<{nrec}H", *q), "nrec": nrec, "split": [nrec], "gzip": True},
        {"name": "mms1_hpca_science_mode", "dtype": 11, "dims": [],
         "records": struct.pack(f"<{nrec}B", *m), "nrec": nrec, "split": [nrec], "gzip": True},
        {"name": "mms1_hpca_sweep_table_number", "dtype": 11, "dims": [],
         "records": bytes([3] * nrec), "nrec": nrec, "split": [nrec], "gzip": False},
        {"name": "mms1_hpca_energy_decimation_factor", "dtype": 12, "dims": [],
         "records": struct.pack(f"<{nrec}H", *([1] * nrec)), "nrec": nrec, "split": [nrec]},
        {"name": "mms1_hpca_polar_decimation_factor", "dtype": 12, "dims": [],
         "records": struct.pack(f"<{nrec}H", *([1] * nrec)), "nrec": nrec, "split": [nrec]},
        {"name": "mms1_hpca_azimuth_decimation_factor", "dtype": 12, "dims": [],
         "records": struct.pack(f"<{nrec}H", *([1] * nrec)), "nrec": nrec, "split": [nrec]},
        {"name": "mms1_hpca_ion_energy", "dtype": 21, "dims": [63], "records": energy,
         "nrec": 1, "split": [1], "gzip": False},
    ]
    gattrs = [
        ("Logical_source", "mms1_hpca_brst_l2_ion"),
        ("Logical_file_id", lfid or f"mms1_hpca_brst_l2_ion_{START[:12]}00"),
        ("Data_version", version),
        ("Mission_group", "MMS"),
        ("Data_type", "brst_l2_ion"),
        ("Time_resolution", "0.625 seconds"),
        ("Source_name", "MMS1>MMS Satellite Number 1"),
        ("Descriptor", "HPCA> Hot Plasma Composition Analyzer"),
    ]
    d = "mms1_hpca_hplus_flux"
    vattrs = [
        ("UNITS", d, 51, b"1/(cm^2 s sr eV)", 16),
        ("DEPEND_0", d, 51, b"Epoch", 5),
        ("DEPEND_1", d, 51, b"mms1_hpca_polar_anode_number", 28),
        ("DEPEND_2", d, 51, b"mms1_hpca_ion_energy", 20),
        ("FILLVAL", d, 22, struct.pack("<d", fill), 1),
        ("VALIDMIN", d, 22, struct.pack("<d", 0.0), 1),
        ("VALIDMAX", d, 22, struct.pack("<d", vmax), 1),
    ]
    return cdfread.write_synthetic(variables, gattrs, vattrs, md5_trailer=md5, row_major=row_major)


def flux_values(nrec: int, seed: int = 1, zero_p: float = 0.5) -> list[float]:
    rnd = random.Random(seed)
    return [0.0 if rnd.random() < zero_p else 28.7 * rnd.randint(1, 300) * 10 ** rnd.uniform(0, 2)
            for _ in range(nrec * RV)]


def pack(vals: list[float]) -> bytes:
    return struct.pack(f"<{len(vals)}d", *vals)


def expect_error(fn, label: str) -> None:
    try:
        fn()
    except (cdfread.CDFError, SystemExit):
        return
    raise AssertionError(f"self-test: {label} was not rejected")


def both_policies(raw: bytes, blob: bytes, nrec: int) -> tuple[dict, dict]:
    p = None
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(blob)
        c = hpca.open_checked(p, START, nrec)
        st = hpca.analyse(c.read_raw(hpca.VAR), hpca.record_config(c))
    vraw, vn = verify_samples.decode_flux(blob)
    assert vn == nrec and vraw == raw
    kept, vst = verify_samples.policy(vraw, verify_samples.config_mask(blob, vn))
    assert kept == st["bytes"], "build and verify kept different bytes"
    for k in ("value_count", "kept_records", "dropped_config_records", "dropped_fill_records",
              "dropped_invalid_records", "zero_count", "distinct_nonzero", "min", "max",
              "min_positive"):
        assert vst[k] == st[k], (k, vst[k], st[k])
    return st, vst


def main() -> None:
    nrec = 7
    vals = flux_values(nrec)
    vals[5] = -0.0
    raw = pack(vals)
    blob = make(raw, nrec)

    cdf = cdfread.CDF(blob)
    assert cdf.row_major and not cdf.has_md5 and cdf.eof == len(blob)
    kinds = {lf[4] for lf in cdf.leaves(hpca.VAR)}
    assert kinds == {7, 13}, kinds
    assert cdf.read_raw(hpca.VAR) == raw
    assert hpca.energy_ok(cdf) and verify_samples.energy_sha(blob) == hpca.ENERGY_SHA256
    cdfread.CDF(make(raw, nrec, md5=True))
    verify_samples.decode_flux(make(raw, nrec, md5=True))

    st, _ = both_policies(raw, blob, nrec)
    assert st["kept_records"] == nrec and st["bytes"] == raw
    assert hpca.skip_reason(st, True) is None
    assert hpca.skip_reason(st, False) is not None

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(blob)
        expect_error(lambda: hpca.open_checked(p, START, nrec + 1), "wrong pinned record count")
        for label, kw in (("wrong version", {"version": "v4.1.1"}),
                          ("column-major file", {"row_major": False}),
                          ("wrong FILLVAL", {"fill": -1e30}),
                          ("wrong VALIDMAX", {"vmax": 1e8}),
                          ("CDF_FLOAT flux", {"flux_dtype": 21}),
                          ("wrong Logical_file_id", {"lfid": "mms1_hpca_brst_l2_ion_20170101000000"}),
                          ("Logical_file_id 6 min off", {"lfid": "mms1_hpca_brst_l2_ion_20170201000500"}),
                          ("Logical_file_id with seconds", {"lfid": "mms1_hpca_brst_l2_ion_20170131235959"})):
            p.write_bytes(make(raw, nrec, **kw))
            expect_error(lambda: hpca.open_checked(p, START, nrec), label)
        p.write_bytes(make(raw, nrec, lfid="mms1_hpca_brst_l2_ion_20170201000000"))
        hpca.open_checked(p, START, nrec)  # next-minute rounding is accepted
        other = bytearray(ENERGY)
        other[0] ^= 1
        p.write_bytes(make(raw, nrec, energy=bytes(other)))
        c = hpca.open_checked(p, START, nrec)
        assert not hpca.energy_ok(c)
        assert verify_samples.energy_sha(p.read_bytes()) != hpca.ENERGY_SHA256

    # record policy: rec1 quality 1, rec2 mode 0, rec3 FILLVAL, rec4 NaN,
    # rec5 negative, rec6 above VALIDMAX; rec0 kept.
    bv = list(vals)
    bv[3 * RV + 10] = -1e31
    bv[4 * RV + 11] = float("nan")
    bv[5 * RV + 12] = -28.7
    bv[6 * RV + 13] = 2.0e9
    braw = pack(bv)
    q = [2, 1, 2, 2, 2, 2, 2]
    m = [2, 2, 0, 2, 2, 2, 2]
    st, _ = both_policies(braw, make(braw, nrec, quality=q, mode=m), nrec)
    assert st["kept_records"] == 1 and st["bytes"] == braw[:RV * 8], st["kept_records"]
    assert (st["dropped_config_records"], st["dropped_fill_records"],
            st["dropped_invalid_records"]) == (2, 1, 3)
    for label, badval in (("inf", float("inf")), ("-inf", float("-inf"))):
        iv = list(vals)
        iv[RV + 1] = badval
        iraw = pack(iv)
        st, _ = both_policies(iraw, make(iraw, nrec), nrec)
        assert st["dropped_invalid_records"] == 1, label

    # zero-dominated burst is skipped
    zvals = flux_values(nrec, seed=2, zero_p=0.9)
    zst = hpca.analyse(pack(zvals), [True] * nrec)
    assert zst["zero_fraction"] > 0.8 and hpca.skip_reason(zst, True).startswith("zero fraction")
    print("selftest ok: CDF readers (row-major, REAL8, CVVR+VVR), schema checks, energy pin, "
          "record policy and skip rules")


if __name__ == "__main__":
    main()
