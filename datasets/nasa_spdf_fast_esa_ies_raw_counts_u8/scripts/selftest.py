#!/usr/bin/env python3
"""Synthetic self-test for the FAST IES recipe.

Builds small FAST-like CDF v3 files (IBMPC, row-major) with the cdfrange
synthetic writer: 'data' CDF_UINT1 [64,96] with GZIP CVVRs behind a two-level
VXR tree, plus per-sweep nbins / nenergy / mode_ind / valid / data_quality /
time_delta (CDF_DOUBLE, mixing ~1.27 s and ~2.5 s accumulations and the
1.9 s split edge). Checks that the build extractor (fast_ies.extract via
cdfrange) and the independent verifier (verify_samples.derive) produce
identical bytes and statistics and the expected sweep policy (mode 0 crop to
rows 0-31 x columns 0-47, mode 1 / other geometries dropped, 255 kept only in
counter-overflow-flagged sweeps without an all-255 angle row), that plain
(uncompressed) VVRs decode the same, and that structural violations are
rejected. Also checks the S3 ETag helper.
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

import fast_ies  # noqa: E402
import verify_samples  # noqa: E402
from cdfrange import CDF, BytesSource, CDFError, write_synthetic  # noqa: E402

NAME = "fa_esa_l2_ies_20000101000000_13300_v02.cdf"


def make(records, meta, gz=True, split=None, encoding=6, dims=(64, 96), catdesc=None, td_short=False,
         dq_fieldnam=None):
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
    gattrs = [("Logical_source", "fa_esa_l2_ies"), ("Project", "FAST"), ("Mission_group", "FAST"),
              ("Logical_file_id", NAME), ("Generated_by", "FAST SOC"),
              ("Data_type", "l2_ies>Level 2 data: Iesa Survey")]
    cd = catdesc or fast_ies.CATDESC
    fn = dq_fieldnam or fast_ies.DQ_FIELDNAM
    vattrs = [("FILLVAL", "data", 11, b"\xff", 1), ("UNITS", "data", 51, b"Counts", 6),
              ("DEPEND_1", "data", 51, b"energy_channel", 14), ("DEPEND_2", "data", 51, b"pitch_angle_bin", 15),
              ("CATDESC", "data", 51, cd.encode(), len(cd)),
              ("FIELDNAM", "data_quality", 51, fn.encode(), len(fn))]
    return write_synthetic(variables, gattrs, vattrs, encoding=encoding)


def sweep(rng, rows=32, cols=48, fill=None):
    rec = bytearray(64 * 96)
    for i in range(rows):
        for j in range(cols):
            rec[i * 96 + j] = min(254, int(rng.expovariate(1 / 6))) if rng.random() < 0.5 else 0
    if fill == "one":
        rec[3 * 96 + 45] = 255
        rec[4 * 96 + 46] = 255
    elif fill == "row":
        rec[7 * 96:7 * 96 + 48] = b"\xff" * 48
    return bytes(rec)


def crop(rec: bytes) -> bytes:
    return b"".join(rec[i * 96:i * 96 + 48] for i in range(32))


def run_both(blob: bytes, tmp: Path):
    src = {"name": NAME, "size": len(blob)}
    c = CDF(BytesSource(blob), len(blob))
    a, sa = fast_ies.extract(c, src)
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
    rng = random.Random(4321)
    keys = ("nbins", "nenergy", "mode_ind", "valid", "data_quality", "time_delta")
    recs, meta, expect = [], {k: [] for k in keys}, b""
    # kind -> (mode_ind, nbins, nenergy, valid, data_quality, fill, kept)
    kinds = {
        "ok": (0, 32, 48, 1, 0, None, True),
        "invalid": (0, 32, 48, 0, 0, None, False),
        "mode1": (1, 64, 48, 1, 0, None, False),
        "mode2": (2, 32, 96, 1, 0, None, False),
        "fill_unflagged": (0, 32, 48, 1, 0, "one", False),
        "fill_deadtime_only": (0, 32, 48, 1, 4, "one", False),
        "overflow": (0, 32, 48, 1, 2, "one", True),
        "overflow_dead": (0, 32, 48, 1, 6, "one", True),
        "fullrow": (0, 32, 48, 1, 2, "row", False),
        "dq4": (0, 32, 48, 1, 4, None, True),
    }
    plan = ["ok", "ok", "invalid", "mode1", "mode2", "ok", "fill_unflagged", "overflow", "fullrow", "dq4",
            "ok", "fill_deadtime_only", "overflow_dead", "ok"]
    dts = [2.5, 1.27, 2.5, 2.5, 2.5, 1.9, 2.5, 2.51, 2.5, 1.8999, 0.0, 2.5, 1.27, 2.53]
    for kind, dt in zip(plan, dts):
        mo, nb, ne, va, dq, fill, kept = kinds[kind]
        r = sweep(rng, rows=nb, cols=ne, fill=fill)
        recs.append(r)
        for k, v in zip(keys, (nb, ne, mo, va, dq, dt)):
            meta[k].append(v)
        if kept:
            expect += crop(r)
    n = len(plan)
    with tempfile.TemporaryDirectory(prefix="fast_ies_selftest_") as td:
        tmp = Path(td)
        blob = make(recs, meta)
        a, sa, b, sb = run_both(blob, tmp)
        if a != expect or b != expect:
            raise SystemExit("selftest: extracted bytes differ from expected")
        # kept: ok x5 (dt 2.5, 1.27, 1.9, 0.0, 2.53), overflow (2.51), dq4 (1.8999), overflow_dead (1.27)
        want = {"source_records": n, "kept_sweeps": 8, "dropped_invalid": 1, "dropped_other_mode": 2,
                "dropped_fill": 3, "kept_data_quality_nonzero": 3, "kept_overflow_sweeps": 2,
                "kept_sweeps_dt_lt_1p9s": 4, "kept_sweeps_dt_ge_1p9s": 4}
        if sa != want or sb != want:
            raise SystemExit(f"selftest: stats {sa} / {sb} != {want}")
        if expect.count(255) != 4:
            raise SystemExit("selftest: expected exactly four kept overflow codes")
        # Plain VVR leaves decode identically.
        a2, sa2, b2, sb2 = run_both(make(recs, meta, gz=False), tmp)
        if a2 != expect or b2 != expect or sa2 != want or sb2 != want:
            raise SystemExit("selftest: uncompressed VVR path differs")
        # Compressed variables mixing gzip CVVRs and plain VVRs (the CDF
        # library stores incompressible blocks uncompressed) decode identically.
        a3, sa3, b3, sb3 = run_both(make(recs, meta, gz="mixed"), tmp)
        if a3 != expect or b3 != expect or sa3 != want or sb3 != want:
            raise SystemExit("selftest: mixed CVVR/VVR path differs")
        # Value stats.
        vs = fast_ies.value_stats(expect)
        if vs["zero_fraction"] != round(expect.count(0) / len(expect), 6) or vs["max"] != 255 \
                or vs["overflow_values"] != 4:
            raise SystemExit("selftest: value_stats mismatch")
        # Violations.
        bad = list(recs)
        bad[0] = bad[0][:40 * 96] + b"\x01" + bad[0][40 * 96 + 1:]
        expect_fail("value in angle row 40 of an nbins=32 sweep", lambda: run_both(make(bad, meta), tmp)[0])
        expect_fail("verifier: value in angle row 40",
                    lambda: verify_samples.derive((tmp / NAME).write_bytes(make(bad, meta)) and tmp / NAME))
        bad2 = list(recs)
        bad2[1] = bad2[1][:3 * 96 + 60] + b"\x02" + bad2[1][3 * 96 + 61:]
        expect_fail("value in energy column 60 of an nenergy=48 sweep", lambda: run_both(make(bad2, meta), tmp)[0])
        expect_fail("verifier: value in energy column 60",
                    lambda: verify_samples.derive((tmp / NAME).write_bytes(make(bad2, meta)) and tmp / NAME))
        expect_fail("network (big-endian) encoding", lambda: run_both(make(recs, meta, encoding=1), tmp))
        expect_fail("wrong CATDESC", lambda: run_both(make(recs, meta, catdesc="Survey Electron Raw Counts"), tmp))
        expect_fail("changed data_quality FIELDNAM",
                    lambda: run_both(make(recs, meta, dq_fieldnam="Quality flag"), tmp))
        blob_s = make(recs, meta, td_short=True)
        expect_fail("time_delta MaxRec != data MaxRec (extractor)",
                    lambda: fast_ies.extract(CDF(BytesSource(blob_s), len(blob_s)), {"name": NAME}))
        expect_fail("time_delta MaxRec != data MaxRec (verifier)",
                    lambda: verify_samples.derive((tmp / NAME).write_bytes(blob_s) and tmp / NAME))
        small = [r[:32 * 96] for r in recs]
        expect_fail("data dims [32,96]", lambda: run_both(make(small, meta, dims=(32, 96)), tmp))
        corrupt = bytearray(blob)
        k = corrupt.find(b"\x1f\x8b")
        corrupt[k + 30:k + 40] = b"\x00" * 10
        expect_fail("corrupted gzip member", lambda: run_both(bytes(corrupt), tmp))
        # S3 ETag helper.
        f = tmp / "etag.bin"
        payload = bytes(rng.getrandbits(8) for _ in range(1000)) * 17000  # 17 MB -> 3 parts
        f.write_bytes(payload)
        if fast_ies.s3_etag(f, 0) != hashlib.md5(payload).hexdigest():
            raise SystemExit("selftest: single-part ETag mismatch")
        P = fast_ies.PART_SIZE
        parts = [payload[i:i + P] for i in range(0, len(payload), P)]
        mp = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + f"-{len(parts)}"
        if fast_ies.s3_etag(f, 3) != mp or not mp.endswith("-3"):
            raise SystemExit("selftest: multipart ETag mismatch")
    print("selftest ok: build extractor and independent verifier agree; policy and rejections checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
