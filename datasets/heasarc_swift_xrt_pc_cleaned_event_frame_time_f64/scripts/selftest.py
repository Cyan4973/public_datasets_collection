#!/usr/bin/env python3
"""Self-test of swift_fits on synthetic FITS files (no network, no data dir).

Builds a gzip FITS with a primary HDU, a GTI extension placed *before*
EVENTS (so EXTNAME lookup is exercised), and an EVENTS table whose TIME
column sits at a non-zero offset next to 1I/1J/16X columns; then checks
HDU walking, column geometry, TIME extraction (big-endian -> native),
DATASUM against a naive reference, the FITS checksum convention, regime
checks and the rejection paths (non-1D TIME, bad TFORM sum, truncation).
"""
from __future__ import annotations

import gzip
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402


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
    return b + b" " * (sf.padded(len(b)) - len(b))


def pad(data: bytes) -> bytes:
    return data + b"\0" * (sf.padded(len(data)) - len(data))


def naive_datasum(data: bytes) -> int:
    s = 0
    for (w,) in struct.iter_unpack(">I", data):
        s += w
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


def regime(extra=()):
    base = [("TELESCOP", "SWIFT"), ("INSTRUME", "XRT"), ("DATAMODE", "PHOTON"),
            ("OBS_MODE", "POINTING"), ("OBS_ID", "00012345001"), ("PROCVER", sf.PROCVER),
            ("HDUCLAS1", "EVENTS"), ("DSVAL1", "0:12"), ("WHALFWD", 300), ("WHALFHT", 300),
            ("TIMESYS", "TT"), ("TIMEDEL", 2.5073), ("TSTART", 7.6e8), ("TSTOP", 7.6e8 + 100.0)]
    d = dict(base)
    d.update(dict(extra))
    return list(d.items())


def make(times, time_tform="1D", naxis1=None, extra=()):
    prim = header([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True),
                   ("PROCVER", sf.PROCVER)])
    gti_rows = struct.pack(">dd", 7.6e8, 7.6e8 + 100.0)
    gti = header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 16),
                  ("NAXIS2", 1), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 2),
                  ("TTYPE1", "START"), ("TFORM1", "1D"), ("TTYPE2", "STOP"), ("TFORM2", "1D"),
                  ("EXTNAME", "GTI")]) + pad(gti_rows)
    rows = b"".join(struct.pack(">h", i) + struct.pack(">d", t) + struct.pack(">i", -i) + b"\xa5\x5a"
                    for i, t in enumerate(times))
    ev_cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2),
                ("NAXIS1", naxis1 if naxis1 is not None else 16), ("NAXIS2", len(times)),
                ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 4),
                ("TTYPE1", "X"), ("TFORM1", "1I"), ("TTYPE2", "TIME"), ("TFORM2", time_tform),
                ("TUNIT2", "s"), ("TTYPE3", "PI"), ("TFORM3", "1J"), ("TTYPE4", "STATUS"),
                ("TFORM4", "16X"), ("EXTNAME", "EVENTS")] + regime(extra)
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
    times = [7.6e8 + 2.5073 * (i // 3) + 1e-7 * (i % 2) for i in range(40)]
    gz, ev_pos, rows = make(times)
    raw = gzip.decompress(gz)
    prim, ev, dpos = sf.find_events(raw)
    assert ev["EXTNAME"] == "EVENTS" and dpos == ev_pos + 2880, dpos
    toff, naxis1, naxis2 = sf.time_column(ev)
    assert (toff, naxis1, naxis2) == (2, 16, 40), (toff, naxis1, naxis2)
    vals = sf.extract_time(raw, dpos, naxis1, naxis2, toff)
    assert list(vals) == times, "TIME extraction mismatch"
    le = vals.tobytes() if sys.byteorder == "little" else None
    if le is not None:
        assert le == b"".join(struct.pack("<d", t) for t in times), "little-endian bytes mismatch"
    assert sf.regime_problems(prim, ev, "00012345001") == [], sf.regime_problems(prim, ev, "00012345001")
    assert sf.regime_problems(prim, ev, "00099999001"), "obsid mismatch not caught"
    _, ev2, _ = sf.find_events(gzip.decompress(make(times, extra=[("WHALFWD", 240)])[0]))
    assert any("WHALFWD" in p for p in sf.regime_problems(prim, ev2, "00012345001")), "window not caught"
    # DATASUM against the naive reference, plus the checksum convention on a
    # block whose CHECKSUM complement makes the sum -0.
    data = raw[dpos:dpos + sf.padded(sf.data_size(ev))]
    assert sf.datasum(data) == naive_datasum(data) == int(ev["DATASUM"])
    blob = bytes(range(256)) * 45 + b"\xff\xff\xff\xf0"
    assert sf.datasum(blob) == naive_datasum(blob)
    comp = (~naive_datasum(blob)) & 0xFFFFFFFF
    assert sf.datasum(blob + struct.pack(">I", comp)) == 0xFFFFFFFF
    # Rejections.
    _, ev3, _ = sf.find_events(gzip.decompress(make(times, time_tform="2D", naxis1=24)[0]))
    expect_error(lambda: sf.time_column(ev3), "not scalar 1D")
    _, ev4, _ = sf.find_events(gzip.decompress(make(times, naxis1=20)[0]))
    expect_error(lambda: sf.time_column(ev4), "NAXIS1")
    expect_error(lambda: sf.find_events(raw[:ev_pos + 1000]), "truncated")
    expect_error(lambda: sf.extract_time(raw[:dpos + 100], dpos, naxis1, naxis2, toff), "truncated")
    print("selftest ok: HDU walk, TFORM geometry, TIME extraction, DATASUM, regime checks, rejections")


if __name__ == "__main__":
    main()
