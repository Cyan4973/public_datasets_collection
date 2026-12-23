#!/usr/bin/env python3
"""Synthetic self-test: the byte-split builder parser and the csv-module
verifier must agree on values, empty-field drops, PCONF detection and skip
decisions, and the uint32 encodings must be identical little-endian bytes."""
import array
import os
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import meda_ps  # noqa: E402
import verify_meda_ps  # noqa: E402


def make_csv(rows):
    out = meda_ps.HEADER
    for sclk, ch6, p1, p2 in rows:
        out += (f"{sclk},00300M00:00:{sclk % 60:06.3f},0300 00:31:49,502787,528778,257961,"
                f"345528,339811,{ch6},219266,505109,{p1},{p2}\r\n").encode("ascii")
    return out


def check_agree(data, nrec):
    p = meda_ps.parse_ps_csv(data, nrec)
    v, n, empty, odd, unflagged = verify_meda_ps.derive(data, nrec)
    assert list(v) == p["values"], "value mismatch"
    assert n == p["records"] and empty == p["empty_ch6_rows"] and odd == p["non_ff_a3_rows"]
    assert unflagged == p["pconf_unflagged_rows"]
    r1 = meda_ps.decide(p)
    r2 = verify_meda_ps.reason_for(v, odd)
    assert r1 == r2, (r1, r2)
    vv = array.array("I", v)
    if sys.byteorder != "little":
        vv.byteswap()
    assert vv.tobytes() == struct.pack(f"<{len(p['values'])}I", *p["values"])
    return p, r1


def main():
    # 1500 rows, varied values incl. 0 and 2**32-1, two empty CH6, one SCLK gap
    rows = []
    t = 693526530
    for i in range(1500):
        t += 1 if i != 700 else 3500
        ch6 = "" if i in (5, 999) else str(303228 + (i * 7919) % 623)
        if i == 10:
            ch6 = "0"
        if i == 11:
            ch6 = str(2**32 - 1)
        rows.append((t, ch6, "ff", "a3"))
    data = make_csv(rows)
    p, r = check_agree(data, 1500)
    assert r is None and p["empty_ch6_rows"] == 2 and len(p["values"]) == 1498
    assert p["sclk_gaps_over_10s"] == 1 and p["sclk_nonmonotonic_steps"] == 0
    assert p["values"][9] == 0 and p["values"][10] == 2**32 - 1  # index shift by the empty row 5
    raw = struct.pack(f"<{len(p['values'])}I", *p["values"])
    assert raw[36:40] == b"\x00\x00\x00\x00" and raw[40:44] == b"\xff\xff\xff\xff"
    assert raw[:4] == struct.pack("<I", p["values"][0]) and p["values"][0] == 303228 + 0
    # PCONF change -> skip
    rows2 = list(rows)
    rows2[50] = (rows2[50][0], rows2[50][1], "7f", "a3")
    _, r = check_agree(make_csv(rows2), 1500)
    assert r == "pconf_not_ff_a3"
    # both PCONF flags empty -> row dropped (configuration unrecorded), sol kept
    rows4 = list(rows)
    rows4[60] = (rows4[60][0], "999999", "", "")
    rows4[61] = (rows4[61][0], "", "", "")
    p4, r = check_agree(make_csv(rows4), 1500)
    assert r is None and p4["pconf_unflagged_rows"] == 2 and p4["non_ff_a3_rows"] == 0
    assert len(p4["values"]) == 1496 and 999999 not in p4["values"]
    # only one PCONF flag empty -> counts as a different configuration -> skip
    rows5 = list(rows)
    rows5[70] = (rows5[70][0], rows5[70][1], "ff", "")
    p5, r = check_agree(make_csv(rows5), 1500)
    assert r == "pconf_not_ff_a3" and p5["pconf_unflagged_rows"] == 0
    # fill -> skip
    rows3 = [(tt, "303300" if i % 10 else str(303000 + i), "ff", "a3") for i, (tt, _, _, _) in enumerate(rows)]
    _, r = check_agree(make_csv(rows3), 1500)
    assert r == "one_value_ge_80pct"
    # too few
    _, r = check_agree(make_csv(rows[:900]), 900)
    assert r == "fewer_than_1000_values"
    # structural failures are rejected by both parsers
    for bad, n in [(make_csv(rows)[:-2], 1500), (make_csv(rows), 1499),
                   (make_csv(rows).replace(b",303228", b",30x228", 1), 1500),
                   (make_csv(rows).replace(b",ff,a3\r\n", b",ff\r\n", 1), 1500),
                   (make_csv(rows[:3] + [(1, str(2**32), "ff", "a3")]), 4)]:
        for fn in (lambda d, k: meda_ps.parse_ps_csv(d, k), lambda d, k: verify_meda_ps.derive(d, k)):
            try:
                fn(bad, n)
            except (ValueError, OverflowError):
                continue
            raise AssertionError("malformed input accepted")
    print("selftest ok")


if __name__ == "__main__":
    main()
