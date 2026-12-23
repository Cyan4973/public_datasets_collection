#!/usr/bin/env python3
"""Synthetic self-test: the byte-split builder parser and the csv-module
verifier must agree on values, empty/non-integer drops, out-of-range
detection, cadence counting and skip decisions, and the uint16 encodings must
be identical little-endian bytes."""
import array
import os
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import meda_ats  # noqa: E402
import verify_meda_ats  # noqa: E402


def make_csv(rows):
    out = meda_ats.HEADER
    for sclk, ats1 in rows:
        out += (f"{sclk},00300M00:00:00.716,0300 00:31:49,{ats1},40111,40222,39000,39001,"
                f"50001,50002,50003,50004,50005\r\n").encode("ascii")
    return out


def check_agree(data, nrec):
    p = meda_ats.parse_ats_csv(data, nrec)
    v, c = verify_meda_ats.derive(data, nrec)
    assert list(v) == p["values"], "value mismatch"
    assert c["records"] == p["records"] and c["empty"] == p["empty_ats1_rows"]
    assert c["nonint"] == p["nonint_ats1_rows"] and c["oor"] == p["out_of_range_ats1_rows"]
    assert c["intra"] == p["intra_session_steps"] and c["off"] == p["off_cadence_steps"], (c, p)
    r1 = meda_ats.decide(p)
    r2 = verify_meda_ats.reason_for(v, c)
    assert r1 == r2, (r1, r2)
    vv = array.array("H", v)
    if sys.byteorder != "little":
        vv.byteswap()
    assert vv.tobytes() == struct.pack(f"<{len(p['values'])}H", *p["values"])
    return p, r1


def base_rows(n=1500, step="1.000", t0=693526530):
    rows = []
    t = t0 * 1000
    inc = int(round(float(step) * 1000))
    for i in range(n):
        t += inc if i != 700 else 3_500_000
        rows.append((f"{t // 1000}.{t % 1000:03d}", str(31249 + (i * 7919) % 18000)))
    return rows


def main():
    rows = base_rows()
    rows[5] = (rows[5][0], "")
    rows[999] = (rows[999][0], "")
    rows[10] = (rows[10][0], "0")
    rows[11] = (rows[11][0], "65535")
    rows[20] = (rows[20][0], "4.5e4")  # non-integer -> dropped and counted
    p, r = check_agree(make_csv(rows), 1500)
    assert r is None, r
    assert p["empty_ats1_rows"] == 2 and p["nonint_ats1_rows"] == 1 and len(p["values"]) == 1497
    assert p["sclk_gaps_over_10s"] == 1 and p["sclk_nonmonotonic_steps"] == 0
    assert p["intra_session_steps"] == 1498 and p["off_cadence_steps"] == 0
    assert p["values"][9] == 0 and p["values"][10] == 65535  # index shift by the empty row 5
    raw = struct.pack(f"<{len(p['values'])}H", *p["values"])
    assert raw[18:20] == b"\x00\x00" and raw[20:22] == b"\xff\xff"
    assert raw[:2] == struct.pack("<H", 31249) and raw[:2] == b"\x11\x7a"
    # value outside 0..65535 (too large or negative) -> sol skipped
    for bad in ("65536", "-3"):
        rows2 = list(rows)
        rows2[50] = (rows2[50][0], bad)
        p2, r = check_agree(make_csv(rows2), 1500)
        assert r == "value_outside_u16" and p2["out_of_range_ats1_rows"] == 1
    # 2 Hz cadence -> skip
    _, r = check_agree(make_csv(base_rows(step="0.500")), 1500)
    assert r == "cadence_not_1hz"
    # a few off-cadence steps (<= 1%) are tolerated, more are not
    rows3 = base_rows()
    rows3b = [(t, v) for i, (t, v) in enumerate(rows3) if i != 100]  # one 2 s step: 1 off-cadence step
    p3, r = check_agree(make_csv(rows3b), len(rows3b))
    assert r is None and p3["off_cadence_steps"] == 1
    rows3c = [(t, v) for i, (t, v) in enumerate(rows3) if i % 50 != 7]  # ~30 off-cadence steps of 2 s (2%)
    p3c, r = check_agree(make_csv(rows3c), len(rows3c))
    assert r == "cadence_not_1hz" and p3c["off_cadence_steps"] > 0.01 * p3c["intra_session_steps"]
    # fill -> skip
    rows4 = [(t, "40000" if i % 10 else str(30000 + i)) for i, (t, _) in enumerate(base_rows())]
    _, r = check_agree(make_csv(rows4), 1500)
    assert r == "one_value_ge_80pct"
    # too few
    _, r = check_agree(make_csv(base_rows(900)), 900)
    assert r == "fewer_than_1000_values"
    # structural failures are rejected by both parsers
    good = make_csv(base_rows())
    for bad, n in [(good[:-2], 1500), (good, 1499),
                   (good.replace(b",50005\r\n", b"\r\n", 1), 1500),
                   (good.replace(b"SCLK,", b"SCLX,", 1), 1500),
                   (good.replace(b"693526531.000,", b"69352x531.000,", 1), 1500)]:
        for fn in (meda_ats.parse_ats_csv, verify_meda_ats.derive):
            try:
                fn(bad, n)
            except (ValueError, ArithmeticError):
                continue
            raise AssertionError("malformed input accepted")
    print("selftest ok")


if __name__ == "__main__":
    main()
