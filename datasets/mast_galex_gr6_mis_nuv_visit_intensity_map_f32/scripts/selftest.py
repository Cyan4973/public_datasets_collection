#!/usr/bin/env python3
"""Self-test both FITS header walkers and both byte-swap decoders on a synthetic
gzip FITS file shaped like a GALEX -nd-int map (multi-block header with HISTORY,
CONTINUE and quoted strings containing '/', BITPIX -32, exact zeros, signed zero,
subnormals, k/rrhr lattice values, float32 extremes, a NaN payload)."""
import gzip
import math
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import galex_fits as gf  # noqa: E402
import build  # noqa: E402
import verify  # noqa: E402

NAX = 8


def card(text):
    assert len(text) <= 80, text
    return text.ljust(80).encode("ascii")


def synthetic():
    cards = [
        card("SIMPLE  =                    T / file does conform to FITS standard"),
        card("BITPIX  =                  -32 / number of bits per data pixel"),
        card("NAXIS   =                    2 / number of data axes"),
        card(f"NAXIS1  = {NAX:20d} / length of data axis 1"),
        card(f"NAXIS2  = {NAX:20d} / length of data axis 2"),
        card("BSCALE  =                   1."),
        card("BZERO   =                   0."),
        card("PHOFILE = '/home/eisa2/fltops/pipe/01-vsn/x/d/&'"),
        card("CONTINUE  'a/b/c.fits'"),
    ]
    cards += [card(f"HISTORY filler card {i} with = sign / and slash") for i in range(60)]
    cards += [
        card("BAND    =                    1"),
        card("DIRECT  =                    1"),
        card("GRISM   =                    0"),
        card("MPSTYPE = 'MIS     '"),
        card("VISIT   =                    1"),
        card("TILE    = 'MISTEST_00001_0001'"),
        card("OBJECT  = 'MISTEST_00001_0001_0001'"),
        card("GRELEASE= 'ops-v7_0_2'"),
        card("EXPTIME =              1677.05"),
        card("END"),
    ]
    hdr = b"".join(cards)
    hdr += b" " * ((-len(hdr)) % 2880)
    rr = [1224.0, 1238.25, 916.75, 1405.5]
    vals = [0.0, -0.0, 1.0e-45, -1.0e-45, 3.4028235e38, -3.4028235e38, 1.1754944e-38]
    vals += [k / rr[k % 4] for k in range(1, 15)]
    while len(vals) < NAX * NAX:
        vals.append(0.0 if len(vals) % 3 else (len(vals) % 7) / 1263.75)
    be = b"".join(struct.pack(">f", v) for v in vals)
    be = be[:-4] + b"\x7f\xc0\x12\x34"  # NaN with payload as last pixel
    data = be + b"\x00" * ((-len(be)) % 2880)
    return hdr, be, gzip.compress(hdr + data), vals


def main():
    hdr, be, gzbytes, vals = synthetic()
    expect_le = b"".join(be[i:i + 4][::-1] for i in range(0, len(be), 4))
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.fits.gz")
        with open(p, "wb") as fh:
            fh.write(gzbytes)
        buf = gf.load_gz(p)
        h, hb, raw = gf.parse_header(buf)
        assert hb == len(hdr) and hb > 2880, hb
        assert h["PHOFILE"].endswith("&") and h["MPSTYPE"] == "MIS" and h["EXPTIME"] == "1677.05"
        assert gf.check_regime(h, "MISTEST_00001_0001", nax=NAX) == 1677.05
        try:
            gf.check_regime(dict(h, EXPTIME="643.1"), "MISTEST_00001_0001", nax=NAX)
            raise AssertionError("short exposure accepted")
        except ValueError:
            pass
        try:
            gf.check_regime(dict(h, BAND="2"), "MISTEST_00001_0001", nax=NAX)
            raise AssertionError("FUV accepted")
        except ValueError:
            pass
        le = gf.decode_le(buf, hb, nax=NAX)
        assert le == expect_le, "galex_fits decode mismatch"
        buf2 = verify.gunzip(p)
        kv, off = verify.header_cards(buf2)
        assert off == hb and kv["TILE"] == "MISTEST_00001_0001" and kv["BITPIX"] == "-32"
        assert kv["NAXIS1"] == str(NAX) and kv["EXPTIME"] == "1677.05"
        assert verify.swap_interleave(buf2[off:off + NAX * NAX * 4]) == expect_le, "verify decode mismatch"
        # ranged-prefix header parse (discover.py path)
        pre = os.path.join(td, "pre.gz")
        with open(pre, "wb") as fh:
            fh.write(gzbytes[:-20])
        hp, hbp, _ = gf.header_from_gz_prefix(pre)
        assert hp == h and hbp == hb, "prefix header parse mismatch"
        st = build.stats_from_bits(le)
        assert st["zero_count"] == sum(1 for v in vals[:-1] if v == 0.0), st
        assert st["nonfinite_count"] == 1 and st["negative_count"] == 2, st
        assert st["max"] == struct.unpack("<f", struct.pack("<f", 3.4028235e38))[0]
        assert st["min"] == -st["max"]
        assert not math.isnan(st["mean"])
    lon, lat = gf.galactic(266.40499, -28.93617)  # galactic centre (l, b) = (0, 0)
    assert abs(lat) < 0.01 and (lon > 359.99 or lon < 0.01), (lon, lat)
    lon, lat = gf.galactic(266.41683, -29.00781)  # Sgr A* ~ (359.944, -0.046)
    assert abs(lat + 0.046) < 0.01 and abs(lon - 359.944) < 0.01, (lon, lat)
    lon, lat = gf.galactic(192.85948, 27.12825)  # north galactic pole
    assert abs(lat - 90.0) < 1e-6
    print("selftest ok: header walkers, regime checks, both decoders, bit statistics, galactic transform")


if __name__ == "__main__":
    main()
