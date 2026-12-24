#!/usr/bin/env python3
"""Synthetic self-test: the byte-split builder parser and the csv-module
verifier must agree on values, empty-field drops, cumulate-number handling
and skip decisions, and the uint32 encodings must be identical
little-endian bytes."""
import array
import os
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import meda_rds  # noqa: E402
import verify_meda_rds  # noqa: E402


def make_row(sclk, cum, top1, hg):
    f = [""] * meda_rds.NFIELDS
    f[0] = f"{sclk:.3f}"
    f[1] = "00950M12:00:00.000"
    f[2] = "0950 12:00:00"
    f[3] = cum
    f[meda_rds.TOP1] = top1
    f[meda_rds.TOP1 - 1] = "" if top1 == "" else "3"
    f[meda_rds.TOP1_HG] = hg
    f[5] = "" if top1 == "" else "8384764"  # a sibling LG column (never collected)
    f[37] = hg and "14931232"               # a sibling HG column (never collected)
    return (",".join(f) + "\r\n").encode("ascii")


def make_csv(rows):
    return meda_rds.HEADER + b"".join(make_row(*r) for r in rows)


def check_agree(data, nrec):
    p = meda_rds.parse_rds_csv(data, nrec)
    v, n, empty, cum_missing, non32, both = verify_meda_rds.derive(data, nrec)
    assert list(v) == p["values"], "value mismatch"
    assert (n, empty, cum_missing, non32, both) == (
        p["records"], p["empty_top1_rows"], p["cum_missing_rows"], p["non32_top1_rows"], p["top1_and_hg_rows"])
    r1 = meda_rds.decide(p)
    r2 = verify_meda_rds.reason_for(v, non32)
    assert r1 == r2, (r1, r2)
    vv = array.array("I", v)
    if sys.byteorder != "little":
        vv.byteswap()
    assert vv.tobytes() == struct.pack(f"<{len(p['values'])}I", *p["values"])
    return p, r1


def main():
    # 3000 rows: first 1000 night (HG filled, TOP1 empty), 1500 day, 500 night; one SCLK gap
    rows = []
    t = 819000000.5
    for i in range(3000):
        t += 1.0 if i != 1800 else 3600.0
        if 1000 <= i < 2500:
            top1 = str(8384764 + (i * 7919) % 15000000)
            if i == 1010:
                top1 = "0"
            if i == 1011:
                top1 = str(2**32 - 1)
            rows.append((t, "32", top1, ""))
        else:
            rows.append((t, "32", "", str(9000000 + i)))
    data = make_csv(rows)
    assert len(meda_rds.HEADER) == 1937
    p, r = check_agree(data, 3000)
    assert r is None and p["empty_top1_rows"] == 1500 and len(p["values"]) == 1500
    assert p["sclk_gaps_over_10s"] == 1 and p["sclk_nonmonotonic_steps"] == 0
    assert p["values"][10] == 0 and p["values"][11] == 2**32 - 1
    raw = struct.pack(f"<{len(p['values'])}I", *p["values"])
    assert raw[40:44] == b"\x00\x00\x00\x00" and raw[44:48] == b"\xff\xff\xff\xff"
    assert raw[:4] == struct.pack("<I", 8384764 + (1000 * 7919) % 15000000)
    # filled TOP1 with cumulate 16 -> sol skipped; cumulate 16 on a night row is irrelevant
    rows2 = list(rows)
    rows2[1500] = (rows2[1500][0], "16", rows2[1500][2], "")
    rows2[10] = (rows2[10][0], "16", "", rows2[10][3])
    p2, r = check_agree(make_csv(rows2), 3000)
    assert r == "cumulate_not_32" and p2["non32_top1_rows"] == 1
    rows2b = list(rows)
    rows2b[10] = (rows2b[10][0], "16", "", rows2b[10][3])
    _, r = check_agree(make_csv(rows2b), 3000)
    assert r is None
    # "032" is not accepted as 32 by either parser
    rows2c = list(rows)
    rows2c[1600] = (rows2c[1600][0], "032", rows2c[1600][2], "")
    _, r = check_agree(make_csv(rows2c), 3000)
    assert r == "cumulate_not_32"
    # empty cumulate on a filled row -> row dropped and counted, sol kept
    rows3 = list(rows)
    rows3[1200] = (rows3[1200][0], "", "999999999", "")
    p3, r = check_agree(make_csv(rows3), 3000)
    assert r is None and p3["cum_missing_rows"] == 1 and 999999999 not in p3["values"]
    assert len(p3["values"]) == 1499
    # TOP1 and HG both filled -> counted (informational), value kept
    rows4 = list(rows)
    rows4[1300] = (rows4[1300][0], "32", rows4[1300][2], "123")
    p4, r = check_agree(make_csv(rows4), 3000)
    assert r is None and p4["top1_and_hg_rows"] == 1 and len(p4["values"]) == 1500
    # fill -> skip
    rows5 = [(tt, c, ("8400000" if i % 10 else str(8400001 + i)) if v else "", h)
             for i, (tt, c, v, h) in enumerate(rows)]
    _, r = check_agree(make_csv(rows5), 3000)
    assert r == "one_value_ge_80pct"
    # too few
    _, r = check_agree(make_csv(rows[:1900]), 1900)
    assert r == "fewer_than_1000_values"
    # structural failures are rejected by both parsers
    good = make_csv(rows)
    bad_value = make_csv(rows[:1005] + [(1.0, "32", "84x4764", "")])
    bad_cum = make_csv(rows[:5] + [(1.0, "3a", "", "1")])
    too_big = make_csv(rows[:3] + [(1.0, "32", str(2**32), "")])
    lf_only = good.replace(b"\r\n", b"\n", 5).replace(b"\n", b"\r\n", 1)
    short = good.replace(b",\r\n", b"\r\n", 1)
    for bad, n in [(good[:-2], 3000), (good, 2999), (bad_value, 1006), (bad_cum, 6), (too_big, 4),
                   (lf_only, 3000), (short, 3000), (b"X" + good[1:], 3000)]:
        for fn in (meda_rds.parse_rds_csv, verify_meda_rds.derive):
            try:
                fn(bad, n)
            except (ValueError, OverflowError):
                continue
            raise AssertionError(f"malformed input accepted by {fn.__name__}")
    print("selftest ok")


if __name__ == "__main__":
    main()
