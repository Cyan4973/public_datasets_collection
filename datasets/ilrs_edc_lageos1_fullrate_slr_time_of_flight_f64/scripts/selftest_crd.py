#!/usr/bin/env python3
"""Synthetic self-test for scripts/crd.py and scripts/verify_samples.py decoders.

Builds small CRD v1/v2 files (mixed-case headers, 12- and 13-decimal times of
flight, two passes) and checks that both decode paths agree bit-exactly, and
that wrong targets, non-two-way passes, out-of-range values and missing H9
are rejected.  Run from any scratch directory: python3 selftest_crd.py
"""

from __future__ import annotations

import gzip
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crd  # noqa: E402
import verify_samples  # noqa: E402

PASS_V1 = """h1 CRD  1 2021 12 26 22
h2 BADL       1890 09 01  4
h3 lageos1     7603901 1155     8820 0 1
h4  0 2021 12 26 14 12 37 2021 12 26 14 13 18  0 0 0 0 1 0 2 0
c0 0 532.000 std las1
10 51157.353673220001 0.046256595340 std 2 2 0 0 0
30 51157.353673220001 229.8126 43.4826 0 0 0
10 51157.906457680001 0.0462497898441 std 2 1 0 0 0
10 51158.342675380001 0.046244422407 std 2 2 0 0 0
h8
"""
PASS_V2 = """H1 CRD  2 2021 12 26 22
H2 GRZL       7839 34 01  4 ILRS
H3 lageos1     7603901 1155     8820 0 1 1
H4  0 2021 12 26 15 00 00 2021 12 26 15 10 00  0 0 0 0 1 0 2 0
10 54000.000000000000 0.0400000000001 std 2 2 0 0 na na
10 54000.500000000000 0.039999999999 std 2 0 0 0 na na
H8
"""


def write_gz(path: Path, text: str) -> None:
    with gzip.open(path, "wt", encoding="ascii") as h:
        h.write(text)


def expect_reject(tmp: Path, text: str, what: str) -> None:
    p = tmp / "bad.frd.gz"
    write_gz(p, text)
    try:
        crd.parse_gz(p)
    except crd.CRDError:
        pass
    else:
        raise SystemExit(f"selftest: crd.py accepted {what}")
    try:
        verify_samples.rederive(p)
        if what in ("missing H9", "record outside pass"):
            return  # verifier relies on build for these structural checks
    except SystemExit:
        return
    raise SystemExit(f"selftest: verify_samples accepted {what}")


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        good = PASS_V1 + PASS_V2 + "h9\n"
        p = tmp / "lageos1_20210101.frd.gz"
        write_gz(p, good)
        values, stats = crd.parse_gz(p)
        expected = [0.046256595340, 0.0462497898441, 0.046244422407, 0.0400000000001, 0.039999999999]
        if values != expected:
            raise SystemExit(f"selftest: values {values}")
        if stats["crd_versions"] != {"1": 1, "2": 1} or stats["filter_flags"] != {"2": 3, "1": 1, "0": 1}:
            raise SystemExit(f"selftest: stats {stats}")
        if stats["decimals"] != {"12": 3, "13": 2}:
            raise SystemExit(f"selftest: decimals {stats['decimals']}")
        payload, n, lo, hi = verify_samples.rederive(p)
        if payload != struct.pack("<5d", *expected) or n != 5 or lo != min(expected) or hi != max(expected):
            raise SystemExit("selftest: verifier disagrees")
        # multi-member gzip must decode identically in the verifier
        q = tmp / "multi.frd.gz"
        q.write_bytes(gzip.compress(PASS_V1.encode()) + gzip.compress((PASS_V2 + "h9\n").encode()))
        if verify_samples.rederive(q)[0] != payload or crd.parse_gz(q)[0] != values:
            raise SystemExit("selftest: multi-member gzip mismatch")

        if stats["duplicate_records"] != 0:
            raise SystemExit("selftest: spurious duplicates")
        # a verbatim repeated record 10 is kept and counted
        d = tmp / "dup.frd.gz"
        dup_line = "10 51158.342675380001 0.046244422407 std 2 2 0 0 0\n"
        write_gz(d, PASS_V1.replace("h8\n", dup_line + "h8\n") + "h9\n")
        dv, ds = crd.parse_gz(d)
        if dv != expected[:3] + [0.046244422407] or ds["duplicate_records"] != 1:
            raise SystemExit(f"selftest: duplicate handling {dv} {ds['duplicate_records']}")
        if verify_samples.rederive(d)[1] != 4:
            raise SystemExit("selftest: verifier dropped a duplicate")

        # zero-padded fixed-width integers (GRSM/HERL style) are the same target
        z = tmp / "pad.frd.gz"
        write_gz(z, PASS_V1.replace("h1 CRD  1", "H1 CRD 01").replace("lageos1     7603901 1155     8820", "lageos1    07603901 1155    08820") + "h9\n")
        if crd.parse_gz(z)[0] != expected[:3] or verify_samples.rederive(z)[1] != 3:
            raise SystemExit("selftest: zero-padded H3 not accepted")
        # GLSL-style zero-padded H4 data type "00" is full rate
        g = tmp / "h4pad.frd.gz"
        write_gz(g, PASS_V1.replace("h4  0 2021", "H4 00 2021").replace("lageos1     7603901 1155     8820", "lageos1  7603901 1155 00008820") + "h9\n")
        if crd.parse_gz(g)[0] != expected[:3] or verify_samples.rederive(g)[1] != 3:
            raise SystemExit("selftest: H4 data type 00 not accepted")
        expect_reject(tmp, PASS_V1.replace("h4  0 2021", "h4  1 2021") + "h9\n", "normal-point H4")
        expect_reject(tmp, PASS_V1.replace("h4  0 2021", "h4 -0 2021") + "h9\n", "signed H4 data type")
        expect_reject(tmp, PASS_V1.replace("0.046244422407", "0.135293373435") + "h9\n", "GNSS-like TOF")
        expect_reject(tmp, PASS_V1.replace("lageos1     7603901 1155     8820", "lageos1     7603901 1155     8821") + "h9\n", "wrong NORAD id")
        expect_reject(tmp, PASS_V1.replace("lageos1     7603901 1155", "lageos1     7603901 1156") + "h9\n", "wrong SIC")
        expect_reject(tmp, PASS_V1.replace("lageos1     7603901", "lageos1     -7603901") + "h9\n", "signed id")
        expect_reject(tmp, PASS_V1.replace("lageos1     7603901", "lageos2     9207002") + "h9\n", "wrong target")
        expect_reject(tmp, PASS_V1.replace("1 0 2 0\n", "1 0 1 0\n", 1) + "h9\n", "one-way pass")
        expect_reject(tmp, PASS_V1.replace("0.046244422407", "0.074244422407") + "h9\n", "out-of-range TOF")
        expect_reject(tmp, PASS_V1.replace("0.046244422407", "nan") + "h9\n", "NaN TOF")
        expect_reject(tmp, "c0 0\n" + PASS_V1 + "h9\n", "missing leading H1")
        expect_reject(tmp, PASS_V1, "missing H9")
        expect_reject(tmp, PASS_V1 + "10 1.0 0.045 std 2 2 0 0 0\nh9\n", "record outside pass")
    print("selftest_crd=ok")


if __name__ == "__main__":
    main()
