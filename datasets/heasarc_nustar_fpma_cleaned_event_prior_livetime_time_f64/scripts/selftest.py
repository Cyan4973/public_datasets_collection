#!/usr/bin/env python3
"""Self-test of nustar_fits on synthetic FITS files (no network, no data dir).

Builds a gzip FITS with a primary HDU, a GTI extension placed *before*
EVENTS (so EXTNAME lookup is exercised), and an EVENTS table where PRIOR is
placed *before* TIME at non-zero offsets next to 1I/1J/16X/9E columns (so
lookup by TTYPE name, not position, is exercised); then checks HDU walking,
column geometry, extraction of both columns (big-endian -> native), DATASUM
against a naive reference, the FITS checksum convention, regime checks and
the rejection paths (non-1D column, TNULL, bad TFORM sum, truncation).
"""
from __future__ import annotations

import gzip
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nustar_fits as nf  # noqa: E402

OBSID = "61164005010"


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
    b = b"".join(card(k, v) for k, v in cards) + b"END".ljust(80)
    return b + b" " * (nf.padded(len(b)) - len(b))


def pad(data: bytes) -> bytes:
    return data + b"\0" * (nf.padded(len(data)) - len(data))


def naive_datasum(data: bytes) -> int:
    s = 0
    for (w,) in struct.iter_unpack(">I", data):
        s += w
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


def regime(extra=()):
    base = [("TELESCOP", "NuSTAR"), ("INSTRUME", "FPMA"), ("OBS_ID", OBSID),
            ("SOFTVER", nf.SOFTVER), ("CALDBVER", nf.CALDBVER), ("HDUCLAS1", "EVENTS"),
            ("OBSMODE", "SCIENCE"), ("DEPTHCUT", "NOMINAL"), ("DSVAL1", "0:26"),
            ("TIMESYS", "TT"), ("CLOCKAPP", False), ("TSORTKEY", "TIME"),
            ("TSTART", 5.0e8), ("TSTOP", 5.0e8 + 100.0)]
    d = dict(base)
    d.update(dict(extra))
    return list(d.items())


def make(times, priors, prior_tform="1D", naxis1=None, extra=(), prior_extra=()):
    prim = header([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True),
                   ("INSTRUME", "FPMA"), ("SOFTVER", nf.SOFTVER), ("CALDBVER", nf.CALDBVER),
                   ("CLOCKAPP", False)])
    gti_rows = struct.pack(">dd", 5.0e8, 5.0e8 + 100.0)
    gti = header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 16),
                  ("NAXIS2", 1), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 2),
                  ("TTYPE1", "START"), ("TFORM1", "1D"), ("TTYPE2", "STOP"), ("TFORM2", "1D"),
                  ("EXTNAME", "GTI")]) + pad(gti_rows)
    # Row: X 1I (2) | PRIOR 1D (8) | PI 1J (4) | TIME 1D (8) | STATUS 16X (2) | PHAS 2E (8) = 32
    rows = b"".join(struct.pack(">h", i) + struct.pack(">d", p) + struct.pack(">i", -i)
                    + struct.pack(">d", t) + b"\xa5\x5a" + struct.pack(">ff", 1.5, -2.5)
                    for i, (t, p) in enumerate(zip(times, priors)))
    ev_cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2),
                ("NAXIS1", naxis1 if naxis1 is not None else 32), ("NAXIS2", len(times)),
                ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 6),
                ("TTYPE1", "X"), ("TFORM1", "1I"), ("TTYPE2", "PRIOR"), ("TFORM2", prior_tform),
                ("TUNIT2", "s"), ("TTYPE3", "PI"), ("TFORM3", "1J"), ("TTYPE4", "TIME"),
                ("TFORM4", "1D"), ("TUNIT4", "s"), ("TTYPE5", "STATUS"), ("TFORM5", "16X"),
                ("TTYPE6", "PHAS"), ("TFORM6", "2E"), ("EXTNAME", "EVENTS")] + list(prior_extra) + regime(extra)
    data = pad(rows)
    evh = header(ev_cards + [("DATASUM", str(naive_datasum(data)))])
    return gzip.compress(prim + gti + evh + data), len(prim) + len(gti), len(evh)


def expect_error(fn, needle: str) -> None:
    try:
        fn()
    except nf.FitsError as exc:
        assert needle in str(exc), (needle, str(exc))
        return
    raise AssertionError(f"expected FitsError containing {needle!r}")


def main() -> None:
    tick = 1.0 / 14745600.0
    times = [5.0e8 + 0.731 * i + 1e-6 * (i % 3) for i in range(40)]
    priors = [tick * (1000 + 7919 * i) for i in range(40)]
    gz, ev_pos, evh_len = make(times, priors)
    raw = gzip.decompress(gz)
    prim, ev, dpos = nf.find_events(raw)
    assert ev["EXTNAME"] == "EVENTS" and dpos == ev_pos + evh_len, dpos
    offs, naxis1, naxis2 = nf.scalar_d_offsets(ev)
    assert (offs, naxis1, naxis2) == ({"TIME": 14, "PRIOR": 2}, 32, 40), (offs, naxis1, naxis2)
    tv = nf.extract_d(raw, dpos, naxis1, naxis2, offs["TIME"])
    pv = nf.extract_d(raw, dpos, naxis1, naxis2, offs["PRIOR"])
    assert list(tv) == times, "TIME extraction mismatch"
    assert list(pv) == priors, "PRIOR extraction mismatch"
    if sys.byteorder == "little":
        assert pv.tobytes() == b"".join(struct.pack("<d", p) for p in priors), "LE bytes mismatch"
    assert nf.regime_problems(prim, ev, OBSID) == [], nf.regime_problems(prim, ev, OBSID)
    assert nf.regime_problems(prim, ev, "61164005011"), "obsid mismatch not caught"
    _, ev2, _ = nf.find_events(gzip.decompress(make(times, priors, extra=[("CLOCKAPP", True)])[0]))
    assert any("CLOCKAPP" in p for p in nf.regime_problems(prim, ev2, OBSID)), "CLOCKAPP not caught"
    _, ev2b, _ = nf.find_events(gzip.decompress(make(times, priors, extra=[("INSTRUME", "FPMB")])[0]))
    assert any("INSTRUME" in p for p in nf.regime_problems(prim, ev2b, OBSID)), "FPMB not caught"
    # DATASUM against the naive reference, plus the checksum convention.
    data = raw[dpos:dpos + nf.padded(nf.data_size(ev))]
    assert nf.datasum(data) == naive_datasum(data) == int(ev["DATASUM"])
    blob = bytes(range(256)) * 45 + b"\xff\xff\xff\xf0"
    assert nf.datasum(blob) == naive_datasum(blob)
    comp = (~naive_datasum(blob)) & 0xFFFFFFFF
    assert nf.datasum(blob + struct.pack(">I", comp)) == 0xFFFFFFFF
    # Rejections.
    _, ev3, _ = nf.find_events(gzip.decompress(make(times, priors, prior_tform="2D", naxis1=40)[0]))
    expect_error(lambda: nf.scalar_d_offsets(ev3), "PRIOR is not scalar 1D")
    _, ev4, _ = nf.find_events(gzip.decompress(make(times, priors, naxis1=36)[0]))
    expect_error(lambda: nf.scalar_d_offsets(ev4), "NAXIS1")
    _, ev5, _ = nf.find_events(gzip.decompress(make(times, priors, prior_extra=[("TNULL2", -1)])[0]))
    expect_error(lambda: nf.scalar_d_offsets(ev5), "TNULL2")
    expect_error(lambda: nf.find_events(raw[:ev_pos + 1000]), "truncated")
    expect_error(lambda: nf.extract_d(raw[:dpos + 100], dpos, naxis1, naxis2, offs["TIME"]), "truncated")
    print("selftest ok: HDU walk, TFORM geometry, name-based TIME/PRIOR extraction, DATASUM, "
          "regime checks, rejections")


if __name__ == "__main__":
    main()
