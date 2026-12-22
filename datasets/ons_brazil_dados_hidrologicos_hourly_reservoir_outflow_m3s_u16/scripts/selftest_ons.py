"""Synthetic self-test of the value policies, INT96 decoding and month window.

Run: python3 -I scripts/selftest_ons.py   (no network, no data files)
"""

from __future__ import annotations

import datetime
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_hidro  # noqa: E402
import ons_verify  # noqa: E402


def test_policies():
    cells = [None, 0.0, -0.0, 420.0, 1150.0, 12.5, 0.01, -1.0, -3.5, 65535.0, 65536.0, 840453.0,
             float("nan"), float("inf"), float("-inf"), 22417.0, 1e-300]
    rng = random.Random(7)
    cells += [rng.choice([None, float(rng.randint(-10, 70000)), rng.randint(0, 9999) / 10]) for _ in range(5000)]
    build_keep, build_c = [], {"missing": 0, "nonint": 0, "negative": 0, "over": 0}
    for v in cells:
        kind, iv = ons_hidro.classify(v)
        if kind == "ok":
            build_keep.append(iv)
        else:
            build_c[kind] += 1
    ver_keep, ver_c = ons_verify.policy_from_floats(cells)
    assert build_keep == ver_keep and build_c == ver_c, (build_c, ver_c)
    assert build_keep[:5] == [0, 0, 420, 1150, 65535], build_keep[:5]
    assert all(0 <= v <= 65535 for v in build_keep)
    # CSV text path agrees with the float path on the same values written as ONS text
    def text(v):
        if v is None:
            return ""
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return repr(v)
    finite = [v for v in cells if text(v) is not None and (v is None or abs(v) < 1e6) and v != 1e-300]
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as fh:
        fh.write("\ufeff" + ";".join(ons_hidro.EXPECTED_COLUMNS) + "\n")
        for i, v in enumerate(finite):
            cell = text(v)
            if i % 7 == 3 and cell.endswith(".0"):
                cell = cell[:-2] + ",0"  # decimal comma variant
            row = ["S ", "Sul", "Fio dagua   ", "ANTAS ", "JIUHQJ", "14 DE JULHO ", "99",
                   "2026-11-01 01:00:00", "1.0", "1.0", "1.0", "1.0", f" {cell} ", "", "", "", "", ""]
            fh.write(";".join(row) + "\n")
        name = fh.name
    try:
        csv_keep, csv_c, rows = ons_verify.policy_from_csv(name)
    finally:
        os.remove(name)
    f_keep, f_c = ons_verify.policy_from_floats(finite)
    assert rows == len(finite) and csv_keep == f_keep and csv_c == f_c, (csv_c, f_c)
    print(f"policy ok cells={len(cells)} kept={len(build_keep)} counts={build_c}")


def test_int96_and_window():
    def enc(dt):
        jd = (dt.date() - datetime.date(1970, 1, 1)).days + ons_hidro.JULIAN_UNIX_EPOCH
        ns = ((dt.hour * 60 + dt.minute) * 60 + dt.second) * 1_000_000_000
        return ns.to_bytes(8, "little") + jd.to_bytes(4, "little")
    for dt in (datetime.datetime(2019, 1, 1, 1), datetime.datetime(2023, 6, 30, 23, 59),
               datetime.datetime(2024, 2, 29, 12, 0), datetime.datetime(1999, 12, 31, 0, 0)):
        assert ons_hidro.int96_to_datetime(enc(dt)) == dt, dt
    assert ons_hidro.month_window("2026_12") == (datetime.datetime(2026, 12, 1), datetime.datetime(2027, 1, 1))
    assert ons_hidro.month_window("2024_02") == (datetime.datetime(2024, 2, 1), datetime.datetime(2024, 3, 1))
    print("int96/window ok")


if __name__ == "__main__":
    test_policies()
    test_int96_and_window()
    print("selftest ok")
