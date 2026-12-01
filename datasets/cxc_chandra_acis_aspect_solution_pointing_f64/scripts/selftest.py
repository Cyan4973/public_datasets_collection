#!/usr/bin/env python3
"""Self-test of the FITS/ASPSOL reader on a synthetic gzip FITS file.

The synthetic file has a two-block primary header, a three-block ASPSOL header,
a data unit that needs padding, and an extra trailing HDU. Checks: header
parsing, layout and regime checks, DATASUM, the row extraction (time and
ra/dec/roll at byte offsets 0 and 56..80), the little-endian output bytes,
the download validator, and that layout or value corruptions are rejected.
"""
from __future__ import annotations

import gzip
import math
import struct
import sys
import tempfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asol_fits as A  # noqa: E402
import build  # noqa: E402
import download_check  # noqa: E402


def card(key: str, value: str | None = None) -> bytes:
    if value is None:
        text = key
    else:
        text = f"{key:<8}= {value}"
    return text.ljust(80)[:80].encode("ascii")


def header(cards: list[bytes]) -> bytes:
    body = b"".join(cards) + card("END")
    pad = (-len(body)) % A.BLOCK
    return body + b" " * pad


def make_fits(nrows=777, obsid=12345, layout=None, rows_override=None):
    layout = layout or A.LAYOUT
    prim = [card("SIMPLE", "T"), card("BITPIX", "16"), card("NAXIS", "0"), card("EXTEND", "T")]
    prim += [card(f"COMMENT   filler {i}") for i in range(40)]  # forces 2 blocks
    prim += [card("OBS_ID", f"'{obsid}'")]
    rows = []
    for i in range(nrows):
        t = 6.8e8 + i * 0.25625
        ra = 10.0 + 0.004 * math.sin(i / 50.0)
        dec = -20.0 + 0.004 * math.cos(i / 35.0)
        roll = 100.0 + 1e-6 * i
        errs = [1e-5 * (k + 1) for k in range(12)]
        small = [0.01, -0.02, 1e-4]
        q = [0.5, 0.5, 0.5, 0.5]
        rows.append(struct.pack(">d12f3d3f4d", t, *errs, ra, dec, roll, *small, *q))
    if rows_override:
        rows_override(rows)
    data = b"".join(rows)
    padded = data + b"\x00" * ((-len(data)) % A.BLOCK)
    datasum = A.fits_datasum(padded)
    ext = [
        card("XTENSION", "'BINTABLE'"), card("BITPIX", "8"), card("NAXIS", "2"),
        card("NAXIS1", "124"), card("NAXIS2", str(nrows)), card("PCOUNT", "0"),
        card("GCOUNT", "1"), card("TFIELDS", str(len(layout))), card("EXTNAME", "'ASPSOL  '"),
    ]
    for i, (name, form, _o) in enumerate(layout, start=1):
        ext += [card(f"TTYPE{i}", f"'{name}'"), card(f"TFORM{i}", f"'{form}'")]
        if 14 <= i <= 16:
            ext.append(card(f"TUNIT{i}", "'deg     '"))
    ext += [
        card("DTASPSOL", "2.5625000000000E-01 / [s] nominal"),
        card("PITCHAMP", "7.4996948242188E-03"), card("YAWAMP", "6.34E-03"),
        card("DATASUM", f"'{datasum}'"), card("INSTRUME", "'PCAD    '"), card("TELESCOP", "'CHANDRA '"),
        card("HDUCLAS2", "'ASPSOL  '"), card("GRATING", "'NONE    '"), card("OBS_MODE", "'POINTING'"),
        card("DATACLAS", "'OBSERVED'"), card("SIM_Z", "-1.9014006604987E+02"), card("OBS_ID", f"'{obsid}   '"),
        card("RA_NOM", "10.0"), card("DEC_NOM", "-20.0"),
        card("OBJECT", "'it''s a test'"),
    ]
    ext += [card(f"HISTORY  line {i}") for i in range(10)]
    trailer = header([card("XTENSION", "'BINTABLE'"), card("BITPIX", "8"), card("NAXIS", "2"),
                      card("NAXIS1", "8"), card("NAXIS2", "3"), card("PCOUNT", "0"), card("GCOUNT", "1"),
                      card("TFIELDS", "1"), card("EXTNAME", "'GTI'")])
    trailer += (struct.pack(">3d", 1.0, 2.0, 3.0)).ljust(A.BLOCK, b"\x00")
    raw = header(prim) + header(ext) + padded + trailer
    return raw, rows, datasum


def expect_fail(fn, label):
    try:
        fn()
    except (build.BuildError, A.FitsError, SystemExit):
        return
    raise AssertionError(f"selftest: {label} was not rejected")


def main() -> None:
    raw, rows, datasum = make_fits()
    primary, cards, data_off, nrows = A.open_asol(raw)
    assert data_off == 5 * A.BLOCK, data_off  # 2-block primary (46 cards) + 3-block ASPSOL (78 cards)
    assert nrows == 777 and cards["OBJECT"] == "it's a test"
    assert A.check_aspsol_header(cards) == [], A.check_aspsol_header(cards)
    assert A.regime_problems(cards, 12345) == [], A.regime_problems(cards, 12345)
    assert A.regime_problems(cards, 12346)  # wrong obsid caught
    assert cards["DATASUM"] == str(datasum)
    # ones'-complement end-around carry
    assert A.fits_datasum(b"\xff\xff\xff\xff" * 2) == 0xFFFFFFFF
    assert A.fits_datasum(b"\x80\x00\x00\x00" * 2) == 1

    _c, times, rdr, stats = build.extract(raw)
    for i, row in enumerate(rows):
        t = struct.unpack(">d", row[:8])[0]
        triple = struct.unpack(">3d", row[56:80])
        assert times[i] == t and tuple(rdr[3 * i : 3 * i + 3]) == triple
    le = build.to_le_bytes(rdr)
    assert le[:24] == struct.pack("<3d", *struct.unpack(">3d", rows[0][56:80]))
    assert stats["time_gaps_gt_1p5x"] == 0 and stats["rows"] == 777

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pcadf12345_000N001_asol1.fits.gz"
        path.write_bytes(gzip.compress(raw, mtime=0))
        row = {"obsid": "12345", "size_bytes": str(path.stat().st_size), "naxis2": "777",
               "datasum": str(datasum), "sha256": ""}
        download_check.check(row, path)
        expect_fail(lambda: download_check.check({**row, "datasum": "1"}, path), "pinned DATASUM mismatch")
        expect_fail(lambda: download_check.check({**row, "naxis2": "776"}, path), "pinned NAXIS2 mismatch")
        bad = bytearray(raw)
        bad[data_off + 100] ^= 0x01  # flip one data bit -> DATASUM mismatch
        path.write_bytes(gzip.compress(bytes(bad), mtime=0))
        expect_fail(lambda: download_check.check({**row, "size_bytes": str(path.stat().st_size)}, path),
                    "corrupted data unit")
        path.write_bytes(gzip.compress(raw, mtime=0)[:-20])
        expect_fail(lambda: download_check.check({**row, "size_bytes": str(path.stat().st_size)}, path),
                    "truncated gzip")

    swapped = list(A.LAYOUT)
    swapped[13], swapped[14] = swapped[14], swapped[13]
    expect_fail(lambda: build.extract(make_fits(layout=swapped)[0]), "column layout change")

    def put_nan(rows):
        r = bytearray(rows[5])
        r[64:72] = struct.pack(">d", float("nan"))
        rows[5] = bytes(r)
    expect_fail(lambda: build.extract(make_fits(rows_override=put_nan)[0]), "NaN dec")

    def put_gap(rows):
        for k in range(400, len(rows)):
            r = bytearray(rows[k])
            t = struct.unpack(">d", r[:8])[0] + 30.0
            r[:8] = struct.pack(">d", t)
            rows[k] = bytes(r)
    _c, _t, _r, gstats = build.extract(make_fits(rows_override=put_gap)[0])
    assert gstats["time_gaps_gt_1p5x"] == 1 and gstats["rows"] == 777  # gap counted, rows kept

    def slew(rows):
        r = bytearray(rows[700])
        r[56:64] = struct.pack(">d", 11.0)
        rows[700] = bytes(r)
    expect_fail(lambda: build.extract(make_fits(rows_override=slew)[0]), "off-target pointing")
    assert array("d", [1.0]).itemsize == 8
    print("selftest ok")


if __name__ == "__main__":
    main()
