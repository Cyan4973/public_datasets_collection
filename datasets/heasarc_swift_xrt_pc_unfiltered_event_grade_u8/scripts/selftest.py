#!/usr/bin/env python3
"""Self-test of swift_fits on synthetic FITS files (no network, no data dir).

Builds a gzip FITS with a primary HDU, a GTI extension placed *before*
EVENTS (so the EXTNAME walk is exercised), and an EVENTS table with the
full pinned 16-column Swift XRT PC layout (1D, 1J, 1I x6, 9I, 1B, 1J, 1J,
1I GRADE, 1I, 16X, 9I = 75-byte rows), HISTORY with two xrtpcgrade
parameter lists (the last one must win), and known GRADE values.  Checks
the HDU walk, TFORM geometry (GRADE offset 51 computed, not assumed), the
big-endian int16 -> uint8 GRADE extraction against an independent
struct-based decode, DATASUM against a naive reference, the FITS checksum
convention, regime checks, and the rejection paths (GRADE -1 / 33 / 256,
non-1I GRADE, wrong layout, TFORM sum != NAXIS1, wrong split parameter,
truncation).
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402

COLS = [("TIME", "1D"), ("CCDFrame", "1J"), ("X", "1I"), ("Y", "1I"), ("RAWX", "1I"),
        ("RAWY", "1I"), ("DETX", "1I"), ("DETY", "1I"), ("PHAS", "9I"), ("Amp", "1B"),
        ("PHA", "1J"), ("PI", "1J"), ("GRADE", "1I"), ("PixsAbove", "1I"), ("STATUS", "16X"),
        ("PHASO", "9I")]


def card(key: str, value) -> bytes:
    if isinstance(value, str):
        v = "'" + value.replace("'", "''").ljust(8) + "'"
        s = f"{key:<8}= {v:<20}"
    elif isinstance(value, bool):
        s = f"{key:<8}= {('T' if value else 'F'):>20}"
    else:
        s = f"{key:<8}= {value!s:>20}"
    return s.ljust(80).encode("ascii")


def header(cards: list[tuple]) -> bytes:
    out = []
    for k, v in cards:
        out.append(("HISTORY " + v).ljust(80).encode("ascii") if k == "HISTORY" else card(k, v))
    b = b"".join(out) + b"END".ljust(80)
    return b + b" " * (sf.padded(len(b)) - len(b))


def pad(data: bytes) -> bytes:
    return data + b"\0" * (sf.padded(len(data)) - len(data))


def naive_datasum(data: bytes) -> int:
    s = 0
    for (w,) in struct.iter_unpack(">I", data):
        s += w
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


def grade_history(split_last: str) -> list[tuple]:
    h = []
    for thr, split in (("NONE", "120"), ("CALDB", split_last)):
        h += [("HISTORY", "START PARAMETER list for xrtpcgrade_0.3.1 at 2016-06-11T11:36:08"),
              ("HISTORY", ""), ("HISTORY", "P1 infile = x.evt"), ("HISTORY", "P4 gradefile = CALDB"),
              ("HISTORY", f"P5 thrfile = {thr}"), ("HISTORY", f"P6 split = {split}"),
              ("HISTORY", "P7 ascagrade = no"), ("HISTORY", "END PARAMETER list for xrtpcgrade_0.3.1")]
    return h


def regime(extra=()):
    base = [("TELESCOP", "SWIFT"), ("INSTRUME", "XRT"), ("DATAMODE", "PHOTON"),
            ("OBS_MODE", "POINTING"), ("OBS_ID", "00012345001"), ("PROCVER", sf.PROCVER),
            ("HDUCLAS1", "EVENTS"), ("DSTYP1", "GRADE"), ("DSVAL1", "0:32"), ("WHALFWD", 300),
            ("WHALFHT", 300), ("TIMESYS", "TT"), ("XRTPHA", True), ("TIMEDEL", 2.5073),
            ("TSTART", 4.8e8), ("TSTOP", 4.8e8 + 100.0), ("CALDBVER", "b_u_x_m")]
    d = dict(base)
    d.update(dict(extra))
    return list(d.items())


def row(i: int, grade_raw: int, rng: random.Random) -> bytes:
    return (struct.pack(">d", 4.8e8 + 2.5073 * (i // 4)) + struct.pack(">i", i)
            + struct.pack(">6h", *(rng.randrange(-1, 1000) for _ in range(6)))
            + struct.pack(">9h", *(rng.randrange(-50, 4095) for _ in range(9)))
            + bytes([rng.randrange(256)])
            + struct.pack(">ii", rng.randrange(4096), rng.randrange(1024))
            + struct.pack(">h", grade_raw)
            + struct.pack(">h", rng.randrange(-1, 10))
            + bytes([rng.randrange(256), rng.randrange(256)])
            + struct.pack(">9h", *(rng.randrange(-50, 4095) for _ in range(9))))


def make(grades, cols=COLS, naxis1=75, extra=(), split_last="40", grade_tlim=(0, 32)):
    rng = random.Random(7)
    prim = header([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True),
                   ("PROCVER", sf.PROCVER)])
    gti = header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 16),
                  ("NAXIS2", 1), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 2),
                  ("TTYPE1", "START"), ("TFORM1", "1D"), ("TTYPE2", "STOP"), ("TFORM2", "1D"),
                  ("EXTNAME", "GTI")]) + pad(struct.pack(">dd", 4.8e8, 4.8e8 + 100.0))
    rows = b"".join(row(i, g, rng) for i, g in enumerate(grades))
    ev_cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", naxis1),
                ("NAXIS2", len(grades)), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", len(cols))]
    for i, (n, t) in enumerate(cols, 1):
        ev_cards += [(f"TTYPE{i}", n), (f"TFORM{i}", t)]
        if n == "GRADE":
            ev_cards += [(f"TLMIN{i}", grade_tlim[0]), (f"TLMAX{i}", grade_tlim[1])]
    ev_cards += [("EXTNAME", "EVENTS")] + regime(extra) + grade_history(split_last)
    data = pad(rows)
    ev = header(ev_cards + [("DATASUM", str(naive_datasum(data)))]) + data
    return gzip.compress(prim + gti + ev), len(prim) + len(gti), rows


def expect_error(fn, needle: str) -> None:
    try:
        fn()
    except sf.FitsError as exc:
        assert needle in str(exc), (needle, str(exc))
        return
    raise AssertionError(f"expected FitsError containing {needle!r}")


def main() -> None:
    rng = random.Random(3)
    grades = [rng.choice([0] * 8 + list(range(1, 33))) for _ in range(500)] + [0, 32, 13, 1]
    gz, ev_pos, rows = make(grades)
    raw = gzip.decompress(gz)
    prim, ev, dpos = sf.find_events(raw)
    assert ev["EXTNAME"] == "EVENTS" and dpos > ev_pos, dpos
    assert sf.layout(ev) == sf.LAYOUT, sf.layout(ev)
    goff, naxis1, naxis2 = sf.grade_column(ev)
    assert (goff, naxis1, naxis2) == (51, 75, len(grades)), (goff, naxis1, naxis2)
    out = sf.extract_grade(raw, dpos, naxis1, naxis2, goff)
    ref = bytes(struct.unpack_from(">h", rows, i * 75 + 51)[0] for i in range(len(grades)))
    assert out == bytes(grades) == ref, "GRADE extraction mismatch"
    assert sf.last_param_list(ev["__HISTORY__"], "xrtpcgrade")["split"] == "40"
    assert sf.regime_problems(prim, ev, "00012345001") == [], sf.regime_problems(prim, ev, "00012345001")
    assert sf.regime_problems(prim, ev, "00099999001"), "obsid mismatch not caught"
    for extra, needle in (([("WHALFWD", 240)], "WHALFWD"), ([("DSVAL1", "0:12")], "DSVAL1"),
                          ([("PROCVER", "3.20.02")], "PROCVER")):
        _, e2, _ = sf.find_events(gzip.decompress(make(grades, extra=extra)[0]))
        assert any(needle in p for p in sf.regime_problems(prim, e2, "00012345001")), needle
    _, e3, _ = sf.find_events(gzip.decompress(make(grades, split_last="120")[0]))
    assert any("split" in p for p in sf.regime_problems(prim, e3, "00012345001")), "split not caught"
    # DATASUM and the checksum convention.
    data = raw[dpos:dpos + sf.padded(sf.data_size(ev))]
    assert sf.datasum(data) == naive_datasum(data) == int(ev["DATASUM"])
    blob = bytes(range(256)) * 45 + b"\xff\xff\xff\xf0"
    assert sf.datasum(blob) == naive_datasum(blob)
    comp = (~naive_datasum(blob)) & 0xFFFFFFFF
    assert sf.datasum(blob + struct.pack(">I", comp)) == 0xFFFFFFFF
    # Out-of-range GRADE values must fail loudly (never clipped).
    for badv in (-1, 33, 256, -32768):
        g = list(grades)
        g[123] = badv
        r = gzip.decompress(make(g)[0])
        _, e, dp = sf.find_events(r)
        expect_error(lambda: sf.extract_grade(r, dp, 75, len(g), 51), "out of range at row 123")
    # Schema rejections.
    cols_bad = [(n, "1J" if n == "GRADE" else t) for n, t in COLS]
    _, e4, _ = sf.find_events(gzip.decompress(make(grades, cols=cols_bad, naxis1=77)[0]))
    expect_error(lambda: sf.grade_column(e4), "not scalar 1I")
    assert any("layout" in p for p in sf.regime_problems(prim, e4, "00012345001"))
    cols_short = COLS[:-1]
    _, e5, _ = sf.find_events(gzip.decompress(make(grades, cols=cols_short, naxis1=57)[0]))
    assert any("layout" in p for p in sf.regime_problems(prim, e5, "00012345001")), "short layout"
    assert sf.grade_column(e5)[0] == 51
    _, e6, _ = sf.find_events(gzip.decompress(make(grades, naxis1=80)[0]))
    expect_error(lambda: sf.grade_column(e6), "NAXIS1")
    _, e7, _ = sf.find_events(gzip.decompress(make(grades, grade_tlim=(0, 31))[0]))
    expect_error(lambda: sf.grade_column(e7), "TLMIN/TLMAX")
    expect_error(lambda: sf.find_events(raw[:ev_pos + 1000]), "truncated")
    expect_error(lambda: sf.extract_grade(raw[:dpos + 100], dpos, naxis1, naxis2, goff), "truncated")
    print("selftest ok: HDU walk, 16-column TFORM geometry (GRADE@51 of 75), GRADE extraction, "
          "HISTORY xrtpcgrade pins, DATASUM, regime checks, out-of-range and schema rejections")


if __name__ == "__main__":
    main()
