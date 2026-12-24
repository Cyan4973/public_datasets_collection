#!/usr/bin/env python3
"""Synthetic self-test of the CDF reader, the range planner, the record policy
and the independent verifier, run before every download/build/verify.

Builds a small NETWORK-encoded (big-endian) CDF v3 file with the THEMIS L1 mom
identity attributes, a plain-VVR tha_mom [4,13] CDF_INT4 variable in exactly
one VVR, tha_mom_qf (CDF_UINT2), tha_mom_time (CDF_DOUBLE) and the two label
variables, then checks that:
  * the whole-file decode (cdfrange) gives the expected pres1 words (element
    [0][4] of each record, distinct from every other element);
  * the sparse plan loop converges on 4 KiB blocks and decodes identically;
  * the record policy keeps exactly the expected records with exact counts;
  * verify_samples.independent_decode / policy agree with both;
  * a two-VVR tha_mom, wrong dims, a changed CATDESC, a changed component
    label or a GZIP-compressed tha_mom are rejected.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_mom as T  # noqa: E402
import verify_samples as V  # noqa: E402
from cdfrange import BytesSource, CDFError, MissingRange, SparseSource, write_synthetic  # noqa: E402

PROBE, DATE = "tha", "20150101"
T0 = 1420070400.0
NREC = T.MIN_MOM_RECORDS + 10
QF_OK = 0x0503


def make(split=None, dims=(4, 13), catdesc=T.CATDESC, comp_labels=None, gz=False):
    recs, qf, tm, want = bytearray(), [], [], []
    for r in range(NREC):
        vals = [(r * 7919 + i * 104729) % 2000000000 - 1000000000 for i in range(52)]
        vals[T.WORD] = 500000 + (r * 2654435761) % 150000000
        q = QF_OK
        if r == 1:
            q = 0x0502  # ESA invalid
        elif r == 2:
            q = 0x0ED7  # undefined low bits (corrupted spin)
            vals[T.WORD] = 1696202799
        elif r == 3:
            vals[T.WORD] = T.FILL
        elif r == 4:
            vals[T.WORD] = -5
        elif r == 5:
            vals[T.WORD] = 0
        elif r == 6:
            q = 0x0A03  # SST attenuator nibble differs: kept
        elif r == 7:
            q = 0x0501  # SST invalid only: kept
        recs += struct.pack(">52i", *vals)
        qf.append(q)
        tm.append(T0 + 30 + 3.0 * r)
        if r not in (1, 2, 3, 4, 5):
            want.append(vals[T.WORD])
    # Exact byte layout of the 2026-reprocessed files: NUL-terminated labels
    # followed by stale buffer bytes (older files pad with blanks instead).
    lt = b"esa_ions\x00\x001] esa_electronssst_ions\x00\x00onssst_electrons"
    assert len(lt) == 13 * len(T.LABL_TYPE[1])
    lc = b"".join(s.encode().ljust(5, b"\x00") for s in (comp_labels or T.LABL_COMP[1]))
    variables = [
        {"name": f"{PROBE}_mom", "dtype": 4, "dims": list(dims), "records": bytes(recs),
         "nrec": NREC, "split": split or [NREC], "gzip": gz},
        {"name": f"{PROBE}_mom_qf", "dtype": 12, "dims": [], "nrec": NREC, "split": [NREC],
         "records": struct.pack(f">{NREC}H", *qf), "gzip": False},
        {"name": f"{PROBE}_mom_time", "dtype": 22, "dims": [], "nrec": NREC, "split": [NREC],
         "records": struct.pack(f">{NREC}d", *tm), "gzip": False},
        {"name": f"{PROBE}_mom_labl_type", "dtype": 51, "dims": [len(lt)], "nrec": 1,
         "split": [1], "records": lt, "gzip": False},
        {"name": f"{PROBE}_mom_labl_comp", "dtype": 51, "dims": [len(lc)], "nrec": 1,
         "split": [1], "records": lc, "gzip": False},
    ]
    gattrs = [("Project", "themis"), ("Source_name", "tha>THEMIS Probe A"),
              ("Descriptor", "mom> ESA, SST ion and electron moments"),
              ("Data_type", "l1>Level 1 raw data"), ("Logical_source", "tha_l1_mom"),
              ("Logical_file_id", f"tha_l1_mom_{DATE}_v01"), ("Generated_by", "THEMIS SOC"),
              ("Logical_source_description",
               "[UNCALIBRATED RAW DATA ONLY] Probe partial moments from the ESA and SST detectors")]
    mv = f"{PROBE}_mom"

    def ch(attr, var, text):
        return (attr, var, 51, text.encode(), len(text))

    vattrs = [ch("CATDESC", mv, catdesc), ch("UNITS", mv, "ADC"),
              ("FILLVAL", mv, 4, struct.pack(">i", T.FILL), 1), ch("VAR_TYPE", mv, "data"),
              ch("DEPEND_1", mv, f"{PROBE}_mom_type"), ch("DEPEND_2", mv, f"{PROBE}_mom_compno"),
              ch("LABL_PTR_1", mv, f"{PROBE}_mom_labl_type"),
              ch("LABL_PTR_2", mv, f"{PROBE}_mom_labl_comp"),
              ch("DEPEND_TIME", mv, f"{PROBE}_mom_time"),
              ch("VAR_NOTES", f"{PROBE}_mom_labl_type", T.LABL_TYPE_NOTES),
              ch("VAR_NOTES", f"{PROBE}_mom_qf",
                 "quality flag, (SST data valid: bit1=1) and ESA data valid: bit0=1)")]
    return write_synthetic(variables, gattrs, vattrs, encoding=1), want


def expect_reject(label: str, blob: bytes) -> None:
    try:
        T.decode_day(BytesSource(blob), len(blob), PROBE, DATE)
    except CDFError as exc:
        print(f"selftest: {label} rejected ({str(exc)[:80]})")
        return
    raise SystemExit(f"selftest FAILED: {label} was accepted")


def main() -> int:
    blob, want = make()
    _c, raw, qf, tm = T.decode_day(BytesSource(blob), len(blob), PROBE, DATE)
    kept, st = T.split_records(raw, qf, tm)
    assert kept == want, "whole-file decode/policy mismatch"
    exp = {"source_records": NREC, "kept_records": NREC - 5, "dropped_esa_invalid_records": 1,
           "dropped_qf_undefined_bits_records": 1, "dropped_fill_records": 1,
           "dropped_nonpositive_records": 2, "time_backsteps": 0}
    for k, v in exp.items():
        assert st[k] == v, f"count {k} = {st[k]}, expected {v}"
    T.check_day_times(st, DATE)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "runs"
        root.mkdir()
        block = 4096
        for rnd in range(50):
            src = SparseSource(root, len(blob), block)
            miss = T.plan_day(src, len(blob), PROBE, DATE)
            if not miss:
                break
            from cdfrange import coalesce
            for first, cnt in coalesce(miss):
                (root / f"{first}_{cnt}.bin").write_bytes(
                    blob[first * block:min((first + cnt) * block, len(blob))])
        else:
            raise SystemExit("selftest FAILED: plan loop did not converge")
        src = SparseSource(root, len(blob), block)
        _c, raw2, qf2, tm2 = T.decode_day(src, len(blob), PROBE, DATE)
        assert (raw2, qf2, tm2) == (raw, qf, tm), "sparse decode differs"
        words, vqf, vtm = V.independent_decode(V.Runs(root, len(blob), block), PROBE)
        vkept, vst = V.policy(words, vqf, vtm)
        assert vkept == kept, "independent decode differs"
        for k, v in exp.items():
            assert vst[k] == v, f"independent count {k}"
        print(f"selftest: plan converged in {rnd} rounds; cdfrange, sparse and independent decodes agree "
              f"(kept {len(kept)} of {NREC})")
    try:
        V.independent_decode(V.Runs(None, 0, whole=make(split=[5000, NREC - 5000])[0]), PROBE)
        raise SystemExit("selftest FAILED: verifier accepted a two-VVR tha_mom")
    except V.Fail:
        pass
    expect_reject("two-VVR tha_mom", make(split=[5000, NREC - 5000])[0])
    expect_reject("dims [4,12]", make(dims=(4, 12))[0])
    expect_reject("changed CATDESC", make(catdesc="Partial moments")[0])
    labels = list(T.LABL_COMP[1])
    labels[4] = "pres9"
    expect_reject("changed comp label", make(comp_labels=labels)[0])
    expect_reject("gzip tha_mom", make(gz=True)[0])
    print("selftest: ok")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MissingRange as m:
        raise SystemExit(f"selftest FAILED: unexpected missing range {m}")
