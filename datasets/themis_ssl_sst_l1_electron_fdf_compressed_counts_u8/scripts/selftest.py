#!/usr/bin/env python3
"""Synthetic self-test of the CDF reader, the range planner, the record policy
and the independent verifier, run before every download/build/verify.

Builds small NETWORK-encoded (big-endian) CDF v3 files with the THEMIS L1 SST
identity attributes, a plain-VVR tha_sef_064 [64,16] CDF_UINT1 variable split
over several leaves (a VXRnext chain of single-entry VXRs whose last member
points to a child VXR with two used entries and one unused slot; leaves are
written in reverse file order with junk between them) and the four support
variables, then checks that:
  * the whole-file decode (cdfrange) equals the expected bytes;
  * the sparse plan loop converges on 512-byte blocks and decodes identically;
  * the record policy keeps exactly the expected records (drops nspins != 1,
    atten != 5, config != 21761 and any record holding 255) with exact counts;
  * verify_samples.independent_decode agrees with both;
  * a GZIP-compressed tha_sef_064, wrong dims, wrong type or a renamed file
    identity are rejected.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_sst as T  # noqa: E402
import verify_samples as V  # noqa: E402
from cdfrange import BytesSource, CDFError, SparseSource, write_synthetic  # noqa: E402

DATE = "20190704"
T0 = 1562198400.0  # 2019-07-04T00:00:00Z
NREC = 11


def records():
    recs, ns, at, cf, tm = [], [], [], [], []
    for r in range(NREC):
        rec = bytes(((r * 37 + i * 11) % 200) if (i % 5) else 0 for i in range(1024))
        n, a, c = 1, 5, 21761
        if r == 1:
            rec = rec[:100] + b"\xff" + rec[101:]  # saturated/fill code -> drop
        if r == 2:
            n = 64
        if r == 3:
            a = 10
        if r == 4:
            c = 577
        if r == 6:
            rec = rec[:5] + b"\xff\xff" + rec[7:]
            n = 64  # dropped by nspins first, not counted as fill
        recs.append(rec)
        ns.append(n)
        at.append(a)
        cf.append(c)
        tm.append(T0 + 3.0 * r + 60)
    return recs, ns, at, cf, tm


def build_file(sef_gzip=False, sef_dims=(64, 16), sef_type=11, file_id=None) -> tuple[bytes, bytes, dict]:
    recs, ns, at, cf, tm = records()
    sef = b"".join(recs)
    split = [3, 3, 2, 3]
    variables = [
        {"name": "tha_sef_064", "dtype": sef_type, "dims": list(sef_dims), "records": sef,
         "nrec": NREC, "split": split, "gzip": sef_gzip},
        {"name": "tha_sef_064_nspins", "dtype": 12, "dims": [],
         "records": struct.pack(f">{NREC}H", *ns), "nrec": NREC, "split": [6, 5], "gzip": False},
        {"name": "tha_sef_064_atten", "dtype": 11, "dims": [],
         "records": bytes(at), "nrec": NREC, "split": [NREC], "gzip": False},
        {"name": "tha_sef_064_config", "dtype": 12, "dims": [],
         "records": struct.pack(f">{NREC}H", *cf), "nrec": NREC, "split": [4, 4, 3], "gzip": False},
        {"name": "tha_sef_064_time", "dtype": 22, "dims": [],
         "records": struct.pack(f">{NREC}d", *tm), "nrec": NREC, "split": [NREC], "gzip": False},
    ]
    gattrs = [("Project", "Themis"), ("Source_name", "tha>THEMIS Probe A"),
              ("Data_type", "L1>L1 RAW DATA"), ("Descriptor", "sst>SST Distributions"),
              ("Logical_source", "tha_l1_sst"),
              ("Logical_file_id", file_id or f"tha_l1_sst_{DATE}_v01"),
              ("Logical_source_description",
               "[UNCALIBRATED RAW DATA ONLY] Solid State Telescope instrument, Energetic Particles > 30keV"),
              ("Mission_group", "Themis"), ("Generated_by", "THEMIS SOC"),
              ("Rules_of_use", "Open Data for Scientific Use")]
    vattrs = [("FILLVAL", "tha_sef_064", 11, b"\xff", 1),
              ("UNITS", "tha_sef_064", 51, b"Ccounts", 7),
              ("DEPEND_1", "tha_sef_064", 51, b"tha_sst_064_angleno", 19),
              ("DEPEND_2", "tha_sef_064", 51, b"tha_sst_energno", 15),
              ("VAR_TYPE", "tha_sef_064", 51, b"data", 4),
              ("VALIDMIN", "tha_sef_064", 11, b"\x00", 1),
              ("DEPEND_TIME", "tha_sef_064", 51, b"tha_sef_064_time", 16),
              ("CATDESC", "tha_sef_064", 51, b"[ADC UNITS ONLY] L1 SST  Ion FDF compressed counts", 50)]
    blob = write_synthetic(variables, gattrs, vattrs, encoding=1)
    keep = [r for r in range(NREC) if ns[r] == 1 and at[r] == 5 and cf[r] == 21761 and 255 not in recs[r]]
    expect_counts = {"source_records": NREC, "kept_records": len(keep), "dropped_nspins_records": 2,
                     "dropped_atten_records": 1, "dropped_config_records": 1,
                     "dropped_fill255_records": 1, "fill255_values_in_dropped_records": 1,
                     "time_first_unix": round(tm[keep[0]], 3), "time_last_unix": round(tm[keep[-1]], 3)}
    return blob, b"".join(recs[r] for r in keep), {"sef": sef, "counts": expect_counts}


def expect_fail(blob: bytes, what: str) -> None:
    try:
        T.open_day(BytesSource(blob), len(blob), DATE)
    except CDFError:
        return
    raise SystemExit(f"selftest: {what} was not rejected")


def main() -> int:
    saved_min = T.MIN_SEF_RECORDS
    T.MIN_SEF_RECORDS = 5  # synthetic files are tiny
    try:
        blob, kept_expect, info = build_file()
        c, raw, sup = T.decode_day(BytesSource(blob), len(blob), DATE)
        if raw != info["sef"]:
            raise SystemExit("selftest: whole-file decode mismatch")
        leaves = c.leaves(T.VAR)
        if [(lf[0], lf[1]) for lf in leaves] != [(0, 2), (3, 5), (6, 7), (8, 10)]:
            raise SystemExit(f"selftest: unexpected leaf layout {leaves}")
        kept, st = T.split_records(raw, sup)
        if kept != kept_expect or st != info["counts"]:
            raise SystemExit(f"selftest: record policy mismatch {st} vs {info['counts']}")
        # Sparse plan loop over 512-byte blocks.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            block = 512
            for _ in range(50):
                src = SparseSource(root, len(blob), block)
                miss = T.plan_day(src, len(blob), DATE)
                if not miss:
                    break
                from cdfrange import coalesce
                for first, count in coalesce(miss):
                    end = min((first + count) * block, len(blob))
                    (root / f"{first}_{count}.bin").write_bytes(blob[first * block:end])
            else:
                raise SystemExit("selftest: plan loop did not converge")
            src = SparseSource(root, len(blob), block)
            _c2, raw2, sup2 = T.decode_day(src, len(blob), DATE)
            if raw2 != raw or sup2 != sup:
                raise SystemExit("selftest: sparse decode differs from whole-file decode")
            cached = sum(p.stat().st_size for p in root.glob("*.bin"))
            vraw, vsup = V.independent_decode(SparseSource(root, len(blob), block))
            if vraw != raw or vsup != sup:
                raise SystemExit("selftest: independent decoder disagrees (sparse)")
            vkept, vst = V.filter_records(vraw, vsup)
            if vkept != kept or vst != st:
                raise SystemExit("selftest: independent filter disagrees")
        vraw, vsup = V.independent_decode(BytesSource(blob))
        if vraw != raw:
            raise SystemExit("selftest: independent decoder disagrees (whole)")
        vs = V.check_values(kept * 2, "synthetic")
        if vs != T.sample_stats(kept * 2):
            raise SystemExit(f"selftest: stats disagree {vs} vs {T.sample_stats(kept * 2)}")
        for bad, what in ((build_file(sef_gzip=True)[0], "GZIP-compressed tha_sef_064"),
                          (build_file(sef_dims=(32, 16))[0], "32x16 tha_sef_064"),
                          (build_file(sef_type=12)[0], "CDF_UINT2 tha_sef_064"),
                          (build_file(file_id="tha_l1_sst_20190705_v01")[0], "wrong Logical_file_id")):
            expect_fail(bad, what)
        try:
            V.independent_decode(BytesSource(build_file(sef_gzip=True)[0]))
            raise SystemExit("selftest: verifier accepted a compressed variable")
        except V.VerifyError:
            pass
    finally:
        T.MIN_SEF_RECORDS = saved_min
    print(f"selftest ok: {len(blob)}-byte synthetic CDF, 4 VVR leaves via VXR chain + multi-entry child, "
          f"sparse plan cached {cached} bytes, kept {st['kept_records']}/{NREC} records")
    return 0


if __name__ == "__main__":
    sys.exit(main())
