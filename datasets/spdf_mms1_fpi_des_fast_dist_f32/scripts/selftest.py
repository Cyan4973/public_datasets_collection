#!/usr/bin/env python3
"""Synthetic self-test of both CDF decoders and the missing-value policy.

Builds small column-major IBMPC CDF v3 files with the MD5 trailer, a
GZIP-compressed [32,16,32] float32 distribution variable whose leaves mix
CVVRs and a plain VVR behind a two-level VXR tree, and checks:
  * cdfread and verify_samples decode exactly the written bytes;
  * identity/schema checks pass on a well-formed file and fail on a wrong
    Data_version, a row-major file, a non-float32(-1e31) FILLVAL;
  * MD5-trailer tampering, a missing trailer with the flag set, and a trailer
    without the flag are rejected;
  * a FILLVAL record is dropped whole, NaN and negative values are fatal;
  * both decoders read the global Energy_table_name / Correction_table_name
    and the [32] energy variable; the low-energy table energies_des_12-14.txt
    and a masked correction table are rejected by build and verify.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402
import mms  # noqa: E402
import verify_samples  # noqa: E402

RV = 16384
SEG = "20990101000000"


E_STD = [6.52 * (27525.0 / 6.52) ** (i / 31) for i in range(32)]
E_LOW = [4.38 * (868.0 / 4.38) ** (i / 31) for i in range(32)]


def make(dist_records: bytes, nrec: int, *, version="3.4.0", fill=-1e31, row_major=False,
         md5=True, plain=frozenset({1}), etable="energies_des_3-5.txt",
         ctable="mms1_des_fast_f1ct_v44-1444_1453_p3-5.cdf", energies=E_STD) -> bytes:
    rnd = random.Random(7)
    epoch = struct.pack(f"<{nrec}q", *[600_000_000_000_000_000 + 4_500_000_000 * i for i in range(nrec)])
    flags = struct.pack(f"<{nrec}I", *[(1 if i % 2 else 0) for i in range(nrec)])
    split = [1] * nrec if nrec <= 4 else [2] * (nrec // 2) + [1] * (nrec % 2)
    variables = [
        {"name": "Epoch", "dtype": 33, "dims": [], "records": epoch, "nrec": nrec,
         "split": [nrec], "gzip": False},
        {"name": "mms1_des_errorflags_fast", "dtype": 14, "dims": [], "records": flags,
         "nrec": nrec, "split": [nrec], "gzip": True},
        {"name": "mms1_des_dist_fast", "dtype": 21, "dims": [32, 16, 32],
         "records": dist_records, "nrec": nrec, "split": split, "gzip": True, "plain": set(plain)},
        {"name": "mms1_des_energy_fast", "dtype": 21, "dims": [32],
         "records": struct.pack("<32f", *energies) * nrec, "nrec": nrec, "split": [nrec],
         "gzip": False},
    ]
    gattrs = [
        ("Logical_source", "mms1_fpi_fast_l2_des-dist"),
        ("Logical_file_id", f"mms1_fpi_fast_l2_des-dist_{SEG}_v{version}"),
        ("Data_version", version),
        ("Mission_group", "MMS"),
        ("Data_type", "fast_l2_des-dist"),
        ("Time_resolution", "4.5 seconds"),
        ("Source_name", "MMS1>MMS Satellite Number 1"),
        ("Descriptor", "DES>Dual Electron Spectrometers"),
        ("Energy_table_name", etable),
        ("Correction_table_name", ctable),
    ]
    d = "mms1_des_dist_fast"
    vattrs = [
        ("UNITS", d, 51, b"s^3/cm^6", 8),
        ("DEPEND_0", d, 51, b"Epoch", 5),
        ("DEPEND_1", d, 51, b"mms1_des_phi_fast", 17),
        ("DEPEND_2", d, 51, b"mms1_des_theta_fast", 19),
        ("DEPEND_3", d, 51, b"mms1_des_energy_fast", 20),
        ("FILLVAL", d, 21, struct.pack("<f", fill), 1),
    ]
    _ = rnd
    return cdfread.write_synthetic(variables, gattrs, vattrs, md5_trailer=md5, row_major=row_major)


def dist(nrec: int, seed: int = 1) -> list[float]:
    rnd = random.Random(seed)
    out = []
    for _ in range(nrec * RV):
        out.append(0.0 if rnd.random() < 0.02 else 10 ** rnd.uniform(-35, -24))
    return out


def expect_cdf_error(fn, label: str) -> None:
    try:
        fn()
    except (cdfread.CDFError, SystemExit):
        return
    raise AssertionError(f"self-test: {label} was not rejected")


def main() -> None:
    tmp = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    nrec = 5
    vals = dist(nrec)
    raw = struct.pack(f"<{len(vals)}f", *vals)
    blob = make(raw, nrec)

    cdf = cdfread.CDF(blob)
    assert cdf.has_md5 and not cdf.row_major and cdf.eof + 16 == len(blob)
    kinds = {lf[4] for lf in cdf.leaves("mms1_des_dist_fast")}
    assert kinds == {7, 13}, kinds
    assert cdf.read_raw("mms1_des_dist_fast") == raw
    vraw, vn = verify_samples.decode_dist(blob)
    assert vn == nrec and vraw == raw

    # identity and schema checks need a file on disk
    import tempfile
    with tempfile.TemporaryDirectory(dir=tmp) as td:
        p = Path(td) / "x.cdf"
        p.write_bytes(blob)
        c2 = mms.open_checked(p, SEG, nrec)
        ef = mms.errorflag_counts(c2)
        assert ef["errorflags_bit0_manual_records"] == 2, ef
        en = mms.energy_info(c2)
        f32 = [struct.unpack("<f", struct.pack("<f", x))[0] for x in E_STD]
        assert en == {"energy_table_name": "energies_des_3-5.txt",
                      "correction_table_name": "mms1_des_fast_f1ct_v44-1444_1453_p3-5.cdf",
                      "energy_min_ev": min(f32), "energy_max_ev": max(f32)}, en
        ga = verify_samples.global_strings(blob, {"Energy_table_name", "Correction_table_name"})
        assert ga == {"Energy_table_name": [en["energy_table_name"]],
                      "Correction_table_name": [en["correction_table_name"]]}, ga
        assert verify_samples.energies(blob, nrec) == (min(f32), max(f32))
        low = make(raw, nrec, etable="energies_des_12-14.txt", energies=E_LOW)
        assert verify_samples.energies(low, nrec)[1] < verify_samples.MIN_ENERGY_MAX_EV
        expect_cdf_error(lambda: mms.open_checked(p, SEG, nrec + 1), "wrong pinned record count")
        for label, kw in (("wrong version", {"version": "3.3.0"}),
                          ("row-major file", {"row_major": True}),
                          ("wrong FILLVAL", {"fill": -1e30}),
                          ("low-energy table", {"etable": "energies_des_12-14.txt",
                                                "energies": E_LOW}),
                          ("masked correction table",
                           {"ctable": "mms1_des_fast_f1ct_v44-1454_1463_e10mask_p3-5.cdf"})):
            p.write_bytes(make(raw, nrec, **kw))
            expect_cdf_error(lambda: mms.open_checked(p, SEG, nrec), label)

    # MD5 trailer handling
    bad = bytearray(blob)
    bad[200] ^= 0x01
    expect_cdf_error(lambda: cdfread.CDF(bytes(bad)), "tampered body")
    expect_cdf_error(lambda: verify_samples.decode_dist(bytes(bad)), "tampered body (verify)")
    expect_cdf_error(lambda: cdfread.CDF(blob[:-16]), "flag set but trailer missing")
    nomd5 = make(raw, nrec, md5=False)
    cdfread.CDF(nomd5)  # plain file without flag is fine for the reader
    expect_cdf_error(lambda: cdfread.CDF(nomd5 + b"\0" * 16), "trailer without flag")

    # missing-value policy: record 2 carries one FILLVAL -> dropped whole
    fv = list(vals)
    fv[2 * RV + 77] = struct.unpack("<f", struct.pack("<I", mms.FILL_BITS))[0]
    fraw = struct.pack(f"<{len(fv)}f", *fv)
    st = mms.analyse(fraw)
    assert st["kept_records"] == nrec - 1 and st["fill_records"] == 1 and st["fill_values"] == 1
    assert st["bytes"] == raw[:2 * RV * 4] + raw[3 * RV * 4:]
    kept, vst = verify_samples.policy(fraw, nrec)
    assert kept == st["bytes"] and vst["fill_records"] == 1
    for k in ("value_count", "zero_count", "distinct_nonzero", "min", "max", "min_positive"):
        assert vst[k] == st[k], (k, vst[k], st[k])
    for label, badval in (("NaN", float("nan")), ("negative", -1e-30), ("inf", float("inf"))):
        bv = list(vals)
        bv[RV + 5] = badval
        braw = struct.pack(f"<{len(bv)}f", *bv)
        expect_cdf_error(lambda: mms.analyse(braw), f"{label} (build)")
        expect_cdf_error(lambda: verify_samples.policy(braw, nrec), f"{label} (verify)")
    zero = bytes(nrec * RV * 4)
    assert mms.skip_reason(mms.analyse(zero)) is not None
    print("selftest ok: CDF readers, MD5 trailer, schema/energy-table checks and fill policy")


if __name__ == "__main__":
    main()
