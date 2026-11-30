#!/usr/bin/env python3
"""Synthetic self-test for the FAST EES recipe.

Builds small FAST-like CDF v3 files (IBMPC, row-major) with the cdfrange
synthetic writer: 'data' CDF_UINT1 [64,96] with GZIP CVVRs behind a two-level
VXR tree, plus per-sweep nbins / nenergy / mode_ind / valid / data_quality /
time_delta (CDF_DOUBLE, mixing short ~0.63 s and long ~2.5 s accumulations).
Checks that the build extractor (fast_ees.extract via cdfrange) and the
independent verifier (verify_samples.derive) produce identical bytes and
statistics and the expected sweep policy, that plain (uncompressed) VVRs
decode the same, and that structural violations are rejected. Also checks the
S3 ETag helper.
"""
from __future__ import annotations

import gzip
import hashlib
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fast_ees  # noqa: E402
import verify_samples  # noqa: E402
from cdfrange import CDF, BytesSource, CDFError, write_synthetic  # noqa: E402

NAME = "fa_esa_l2_ees_20050101000000_33000_v02.cdf"


def make(records, meta, gz=True, split=None, encoding=6, dims=(64, 96), catdesc=None, td_short=False):
    n = len(records)
    split = split or [3, 2, 2, n - 7]
    data = b"".join(records)
    variables = [
        {"name": "data", "dtype": 11, "dims": list(dims), "records": data, "nrec": n, "split": split, "gzip": gz},
    ]
    for name, dt in (("nbins", 11), ("nenergy", 11), ("mode_ind", 11), ("valid", 2), ("data_quality", 11),
                     ("time_delta", 45)):
        fmt = {2: "<h", 45: "<d"}.get(dt, "<B")
        vals = meta[name][:-1] if (td_short and name == "time_delta") else meta[name]
        m = len(vals)
        variables.append({"name": name, "dtype": dt, "dims": [], "nrec": m, "split": [m // 2, m - m // 2],
                          "records": b"".join(struct.pack(fmt, x) for x in vals), "gzip": gz})
    gattrs = [("Logical_source", "fa_esa_l2_ees"), ("Project", "FAST"), ("Mission_group", "FAST"),
              ("Logical_file_id", NAME), ("Generated_by", "FAST SOC"),
              ("Data_type", "l2_ees>Level 2 data: Eesa Survey")]
    cd = catdesc or "Survey Electron Raw Counts data with dimensions (96, 64, NUM_DISTS)"
    vattrs = [("FILLVAL", "data", 11, b"\xff", 1), ("UNITS", "data", 51, b"Counts", 6),
              ("DEPEND_1", "data", 51, b"energy_channel", 14), ("DEPEND_2", "data", 51, b"pitch_angle_bin", 15),
              ("CATDESC", "data", 51, cd.encode(), len(cd))]
    return write_synthetic(variables, gattrs, vattrs, encoding=encoding)


def sweep(rng, rows=32, cols=96, fill=False):
    rec = bytearray(64 * 96)
    for i in range(rows):
        for j in range(cols):
            rec[i * 96 + j] = min(254, int(rng.expovariate(1 / 6))) if rng.random() < 0.7 else 0
    if fill:
        rec[5 * 96 + 7] = 255
    return bytes(rec)


def run_both(blob: bytes, tmp: Path):
    src = {"name": NAME, "size": len(blob)}
    c = CDF(BytesSource(blob), len(blob))
    a, sa = fast_ees.extract(c, src)
    p = tmp / NAME
    p.write_bytes(blob)
    b, sb = verify_samples.derive(p)
    return a, sa, b, sb


def expect_fail(label, fn):
    try:
        fn()
    except (CDFError, ValueError, SystemExit, OSError, EOFError, gzip.BadGzipFile) as exc:
        print(f"  rejected as expected: {label}: {str(exc)[:80]}")
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main() -> int:
    rng = random.Random(1234)
    n = 12
    recs, meta, expect = [], {k: [] for k in ("nbins", "nenergy", "mode_ind", "valid", "data_quality",
                                              "time_delta")}, b""
    plan = ["ok", "ok", "invalid", "mode0", "ok", "fill", "dq", "ok", "mode1", "ok", "ok", "ok"]
    # accumulation time per record: kept records 0,1,4,6,7,9,10,11 -> 3 long (2.5 s, 2.53 s, exactly 1.5 s)
    # and 5 short (0.63 s); dropped records carry values that must not be counted
    dts = [0.63, 2.5, 2.5, 0.63, 0.63, 2.5, 1.5, 0.625, 0.63, 2.53, 0.63, 1.4999]
    for kind, dt in zip(plan, dts):
        meta["time_delta"].append(dt)
        r = sweep(rng, rows=64 if kind == "mode1" else 32, cols=48 if kind in ("mode0", "mode1") else 96,
                  fill=kind == "fill")
        recs.append(r)
        meta["valid"].append(0 if kind == "invalid" else 1)
        meta["mode_ind"].append({"mode0": 0, "mode1": 1}.get(kind, 2))
        meta["nbins"].append(64 if kind == "mode1" else 32)
        meta["nenergy"].append(48 if kind in ("mode0", "mode1") else 96)
        meta["data_quality"].append(2 if kind == "dq" else 0)
        if kind in ("ok", "dq"):
            expect += r[:32 * 96]
    with tempfile.TemporaryDirectory(prefix="fast_ees_selftest_") as td:
        tmp = Path(td)
        blob = make(recs, meta)
        a, sa, b, sb = run_both(blob, tmp)
        if a != expect or b != expect:
            raise SystemExit("selftest: extracted bytes differ from expected")
        want = {"source_records": n, "kept_sweeps": 8, "dropped_invalid": 1, "dropped_other_mode": 2,
                "dropped_fill": 1, "kept_data_quality_nonzero": 1,
                "kept_sweeps_dt_lt_1p5s": 5, "kept_sweeps_dt_ge_1p5s": 3}
        if sa != want or sb != want:
            raise SystemExit(f"selftest: stats {sa} / {sb} != {want}")
        # Plain VVR leaves decode identically.
        a2, sa2, b2, sb2 = run_both(make(recs, meta, gz=False), tmp)
        if a2 != expect or b2 != expect or sa2 != want:
            raise SystemExit("selftest: uncompressed VVR path differs")
        # Value stats.
        vs = fast_ees.value_stats(expect)
        if vs["zero_fraction"] != round(expect.count(0) / len(expect), 6) or vs["max"] != max(expect):
            raise SystemExit("selftest: value_stats mismatch")
        # Violations.
        bad = list(recs)
        bad[0] = bad[0][:40 * 96] + b"\x01" + bad[0][40 * 96 + 1:]
        expect_fail("value in angle row 40 of an nbins=32 sweep", lambda: run_both(make(bad, meta), tmp)[0])
        expect_fail("verifier: value in angle row 40",
                    lambda: verify_samples.derive((tmp / NAME).write_bytes(make(bad, meta)) and tmp / NAME))
        expect_fail("network (big-endian) encoding", lambda: run_both(make(recs, meta, encoding=1), tmp))
        expect_fail("wrong CATDESC", lambda: run_both(make(recs, meta, catdesc="Survey Ion Raw Counts"), tmp))
        small = [r[:32 * 96] for r in recs]
        # time_delta with one record fewer than 'data' (MaxRec mismatch) must be rejected by both readers
        expect_fail("time_delta MaxRec != data MaxRec (extractor)",
                    lambda: fast_ees.extract(CDF(BytesSource(make(recs, meta, td_short=True)),
                                                 len(make(recs, meta, td_short=True))), {"name": NAME}))
        expect_fail("time_delta MaxRec != data MaxRec (verifier)",
                    lambda: verify_samples.derive((tmp / NAME).write_bytes(make(recs, meta, td_short=True))
                                                  and tmp / NAME))
        expect_fail("data dims [32,96]", lambda: run_both(make(small, meta, dims=(32, 96)), tmp))
        corrupt = bytearray(blob)
        k = corrupt.find(b"\x1f\x8b")
        corrupt[k + 30:k + 40] = b"\x00" * 10
        expect_fail("corrupted gzip member", lambda: run_both(bytes(corrupt), tmp))
        # S3 ETag helper.
        f = tmp / "etag.bin"
        payload = bytes(rng.getrandbits(8) for _ in range(1000)) * 17000  # 17 MB -> 3 parts
        f.write_bytes(payload)
        if fast_ees.s3_etag(f, 0) != hashlib.md5(payload).hexdigest():
            raise SystemExit("selftest: single-part ETag mismatch")
        P = fast_ees.PART_SIZE
        parts = [payload[i:i + P] for i in range(0, len(payload), P)]
        mp = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + f"-{len(parts)}"
        if fast_ees.s3_etag(f, 3) != mp or not mp.endswith("-3"):
            raise SystemExit("selftest: multipart ETag mismatch")
    print("selftest ok: build extractor and independent verifier agree; policy and rejections checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
