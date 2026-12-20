#!/usr/bin/env python3
"""Synthetic self-test of nc3.py and the SOFIE identity checks (no network).

Covers: classic (CDF\\x01) and 64-bit-offset (CDF\\x02) headers, STREAMING
numrecs derived from the file size, padded multi-record-variable layout,
the unpadded single-record-variable special case (odd-length short
records), fixed variables, char/numeric attributes, bounds checks, and
rejection of netCDF-4/HDF5 and CDF-5 magic and truncated files. Then a
synthetic SOFIE-shaped day goes through sofie.open_day / series_stats and
must round-trip byte-exactly to little-endian float64.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc3  # noqa: E402
import sofie  # noqa: E402


def check(cond: bool, msg: str) -> None:
    if not cond:
        print(f"SELFTEST FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


def roundtrip(tmp: Path, name: str, blob: bytes) -> nc3.NC3File:
    p = tmp / name
    p.write_bytes(blob)
    return nc3.parse(str(p))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sofie_selftest_") as td:
        tmp = Path(td)
        # 1. multi record vars (int, double[3], short[3] -> padded 8), fixed double[3]
        dims = [("rec", 0), ("x", 3)]
        nrec = 4
        a = list(range(10, 10 + nrec))
        b = [i * 0.5 - 3.25 for i in range(nrec * 3)]
        s = [i - 6 for i in range(nrec * 3)]
        fixed = [1.5, -2.5, 1e300]
        variables = [
            ("a", [0], [("units", 2, "count")], 4, a),
            ("fx", [1], [], 6, fixed),
            ("b", [0, 1], [("fill_value", 6, [-1e24]), ("units", 2, "K")], 6, b),
            ("s", [0, 1], [], 3, s),
        ]
        for version in (1, 2):
            for streaming in (False, True):
                blob = nc3.write_synthetic(dims, [("Title", 2, "t"), ("n", 4, [7, 8])], variables,
                                           nrec, version=version, streaming=streaming)
                nc = roundtrip(tmp, f"m{version}{int(streaming)}.nc", blob)
                check(nc.version == version and nc.numrecs == nrec, f"numrecs v{version} s{streaming}")
                check(nc.numrecs_streaming == streaming, "streaming flag")
                check(nc.recsize == 4 + 24 + 8, f"recsize {nc.recsize}")
                check(nc.gattrs == {"Title": "t", "n": [7, 8]}, "global attrs")
                check(nc.var("b").attrs["fill_value"] == [-1e24], "var attr")
                with open(tmp / f"m{version}{int(streaming)}.nc", "rb") as fh:
                    check(nc.read_values(fh, "a") == a, "a values")
                    check(nc.read_values(fh, "b") == b, "b values")
                    check(nc.read_values(fh, "s") == s, "s values")
                    check(nc.read_values(fh, "fx") == fixed, "fixed values")
        # 2. single record variable: short[3] records stored unpadded (6 bytes)
        blob = nc3.write_synthetic(dims, [], [("s", [0, 1], [], 3, s)], nrec)
        nc = roundtrip(tmp, "single.nc", blob)
        check(nc.recsize == 6, f"single-recvar recsize {nc.recsize}")
        with open(tmp / "single.nc", "rb") as fh:
            check(nc.read_values(fh, "s") == s, "single-recvar values")
        blob = nc3.write_synthetic(dims, [], [("s", [0, 1], [], 3, s)], nrec, streaming=True)
        nc = roundtrip(tmp, "single_s.nc", blob)
        check(nc.numrecs == nrec, "single-recvar streaming numrecs")
        # 3. rejections
        good = nc3.write_synthetic(dims, [], variables, nrec)
        for nm, bad in [("hdf5", b"\x89HDF\r\n\x1a\n" + good[8:]), ("cdf5", b"CDF\x05" + good[4:]),
                        ("trunc", good[:-5]), ("hdr", good[:40])]:
            p = tmp / f"bad_{nm}.nc"
            p.write_bytes(bad)
            try:
                nc3.parse(str(p))
            except nc3.NC3Error:
                continue
            check(False, f"{nm} not rejected")

        # 4. synthetic SOFIE day
        day = "2010123"
        nev = 3
        alt = [round(150.0 - 0.2 * i, 1) for i in range(sofie.N_ALT)]
        T, E = [], []
        for ev in range(nev):
            for i in range(sofie.N_ALT):
                if 240 <= i <= 700:
                    T.append(float(f"{150 + 0.1 * i + ev:.6g}"))
                else:
                    T.append(-1e24)
                if 275 <= i <= 672:
                    E.append(1e-14 if i % 7 == 0 else float(f"{(i + 1) * 1.234567e-7:.6g}"))
                else:
                    E.append(-1e24)
        vat = lambda u: [("units", 2, u), ("valid_min", 2, "0"), ("valid_max", 2, "1000"),
                         ("missing_value", 6, [-1e24]), ("fill_value", 6, [-1e24])]
        sdims = [("event", 0), ("altitude", sofie.N_ALT), ("name_size", 300)]
        svars = [
            ("event", [0], [], 4, list(range(1, nev + 1))),
            ("Date", [0], [], 4, [int(day)] * nev),
            ("Temperature", [0, 1], vat("K"), 6, T),
            ("Altitude", [1], [("units", 2, "km")], 6, alt),
            ("Extinction_3064", [0, 1], vat("1/km"), 6, E),
            ("Time_UT", [0], [], 5, [1.5] * nev),
        ]
        gat = [("Title", 2, "SOFIE Level2"), ("DP_Type", 2, "Level2"), ("Mission", 2, "AIM"),
               ("DP_Version", 2, "01.3")]
        p = tmp / "sofie.nc"
        p.write_bytes(nc3.write_synthetic(sdims, gat, svars, nev))
        nc = sofie.open_day(str(p), day)
        for var, ref in (("Temperature", T), ("Extinction_3064", E)):
            be = sofie.read_series(nc, str(p), var)
            st = sofie.series_stats(be, 0.0, 1000.0, var)
            check(list(st["vals"]) == ref, f"{var} values")
            le = struct.pack(f"<{len(ref)}d", *st["vals"])
            check(le == struct.pack(f"<{len(ref)}d", *ref), f"{var} LE bytes")
        # wrong version / wrong day must be rejected
        for nm, g2, d2 in [("ver", gat[:3] + [("DP_Version", 2, "01.2")], day), ("day", gat, "2010124")]:
            p2 = tmp / f"sofie_{nm}.nc"
            p2.write_bytes(nc3.write_synthetic(sdims, g2, svars, nev))
            try:
                sofie.open_day(str(p2), d2)
            except nc3.NC3Error:
                continue
            check(False, f"sofie {nm} not rejected")
        # day arithmetic across year boundaries
        check(sofie.yday_shift("2007365", 1) == "2008001", "yday +1 year end")
        check(sofie.yday_shift("2008001", -1) == "2007365", "yday -1 year start")
        check(sofie.yday_shift("2008366", 1) == "2009001", "yday leap year end")
        # last events on the next UT day are accepted; a far date is rejected
        nxt = int(sofie.yday_shift(day, 1))
        for nm, dvals, ok in [("next", [int(day)] * (nev - 1) + [nxt], True),
                              ("far", [int(day)] * (nev - 1) + [nxt + 5], False)]:
            sv2 = [(n, d, a, t, (dvals if n == "Date" else v)) for n, d, a, t, v in svars]
            p3 = tmp / f"sofie_date_{nm}.nc"
            p3.write_bytes(nc3.write_synthetic(sdims, gat, sv2, nev))
            try:
                sofie.open_day(str(p3), day)
                check(ok, f"sofie date {nm} not rejected")
            except nc3.NC3Error:
                check(not ok, f"sofie date {nm} wrongly rejected")
        # out-of-range value rejected
        try:
            sofie.series_stats(struct.pack(">2d", 5.0, -3.0), 0.0, 1000.0, "x")
            check(False, "negative value not rejected")
        except nc3.NC3Error:
            pass
    print("selftest ok: nc3 classic/64-bit/streaming/single-recvar + SOFIE identity checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
