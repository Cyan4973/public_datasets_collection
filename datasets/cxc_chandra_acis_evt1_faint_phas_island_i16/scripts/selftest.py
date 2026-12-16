#!/usr/bin/env python3
"""Self-test of the evt1 FITS reader on a synthetic gzip FITS file.

The synthetic file has a two-block primary header, a dummy extension before
EVENTS, an EVENTS header spanning several blocks with the real 20-column
FAINT layout (phas 9I at byte 40 of an 82-byte row), a data unit that needs
padding, and a trailing GTI HDU. Checks: header parsing, the TFORM-derived
phas offset, layout and regime checks, DATASUM, the phas extraction and its
little-endian output bytes, the download validator, and that VFAINT (25I),
CC mode, wrong grating, out-of-range values and corruptions are rejected.
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import download_check  # noqa: E402
import evt1_fits as F  # noqa: E402

FAINT_COLS = [("time", "1D"), ("ccd_id", "1I"), ("node_id", "1I"), ("expno", "1J"),
              ("chipx", "1I"), ("chipy", "1I"), ("tdetx", "1I"), ("tdety", "1I"),
              ("detx", "1E"), ("dety", "1E"), ("x", "1E"), ("y", "1E"), ("phas", "9I"),
              ("pha", "1J"), ("pha_ro", "1J"), ("energy", "1E"), ("pi", "1J"),
              ("fltgrade", "1I"), ("grade", "1I"), ("status", "32X")]


def card(key: str, value: str | None = None) -> bytes:
    text = key if value is None else f"{key:<8}= {value}"
    return text.ljust(80)[:80].encode("ascii")


def header(cards: list[bytes]) -> bytes:
    body = b"".join(cards) + card("END")
    return body + b" " * ((-len(body)) % F.BLOCK)


def make_fits(nrows=1001, obsid=4321, datamode="FAINT", readmode="TIMED", grating="NONE",
              phas_form="9I", islands=None):
    rng = random.Random(7)
    prim = [card("SIMPLE", "T"), card("BITPIX", "16"), card("NAXIS", "0"), card("EXTEND", "T")]
    prim += [card(f"COMMENT   filler {i}") for i in range(40)]
    dummy = header([card("XTENSION", "'IMAGE   '"), card("BITPIX", "16"), card("NAXIS", "1"),
                    card("NAXIS1", "5"), card("PCOUNT", "0"), card("GCOUNT", "1"), card("EXTNAME", "'DUMMY'")])
    dummy += struct.pack(">5h", 1, 2, 3, 4, 5).ljust(F.BLOCK, b"\x00")
    nphas = int(phas_form[:-1])
    rows, isl_all = [], []
    for i in range(nrows):
        if islands is not None:
            isl = islands(i)
        else:
            centre = rng.randint(20, 4000)
            isl = [rng.randint(-30, min(centre, 60)) for _ in range(nphas)]
            isl[nphas // 2] = centre
        isl_all.append(isl)
        rows.append(struct.pack(f">dhhihhhhffff{nphas}hiifihh4s", 1e8 + i * 3.2, 7 if i % 3 else 6, i % 4,
                                i // 10, 1 + i % 1024, 1 + (i * 7) % 1024, 4000, 4100, 4096.5, 4096.5,
                                4096.5, 4096.5, *isl, sum(isl), sum(isl), 1000.0, 70, 0, 0, b"\x00" * 4))
    width = len(rows[0])
    data = b"".join(rows)
    padded = data + b"\x00" * ((-len(data)) % F.BLOCK)
    datasum = F.fits_datasum(padded)
    ext = [card("XTENSION", "'BINTABLE'"), card("BITPIX", "8"), card("NAXIS", "2"),
           card("NAXIS1", str(width)), card("NAXIS2", str(nrows)), card("PCOUNT", "0"),
           card("GCOUNT", "1"), card("TFIELDS", str(len(FAINT_COLS))), card("EXTNAME", "'EVENTS  '"),
           card("DATASUM", f"'{datasum}'"), card("CONTENT", "'EVT1    '"), card("HDUCLAS1", "'EVENTS  '"),
           card("INSTRUME", "'ACIS    '"), card("TELESCOP", "'CHANDRA '"), card("GRATING", f"'{grating}'"),
           card("READMODE", f"'{readmode}'"), card("DATAMODE", f"'{datamode}'"), card("OBS_MODE", "'POINTING'"),
           card("DATACLAS", "'OBSERVED'"), card("SUM_2X2", "0"), card("CYCLE", "'P       '"),
           card("OBS_ID", f"'{obsid}   '"), card("DETNAM", "'ACIS-67'"), card("OBJECT", "'it''s a test'")]
    for i, (name, form) in enumerate(FAINT_COLS, start=1):
        form = phas_form if name == "phas" else form
        ext += [card(f"TTYPE{i}", f"'{name}'"), card(f"TFORM{i}", f"'{form}'")]
        if name == "phas":
            dim = "(3,3)" if form == "9I" else "(5,5)"
            ext += [card(f"TUNIT{i}", "'adu     '"), card(f"TDIM{i}", f"'{dim}'"),
                    card(f"TLMIN{i}", "-4096"), card(f"TLMAX{i}", "4095")]
    ext += [card(f"HISTORY  line {i}") for i in range(60)]
    trailer = header([card("XTENSION", "'BINTABLE'"), card("BITPIX", "8"), card("NAXIS", "2"),
                      card("NAXIS1", "16"), card("NAXIS2", "2"), card("PCOUNT", "0"), card("GCOUNT", "1"),
                      card("TFIELDS", "2"), card("EXTNAME", "'GTI7'")])
    trailer += struct.pack(">4d", 1.0, 2.0, 3.0, 4.0).ljust(F.BLOCK, b"\x00")
    raw = header(prim) + dummy + header(ext) + padded + trailer
    return raw, isl_all, datasum


def expect_fail(fn, label):
    try:
        fn()
    except (build.BuildError, F.FitsError, SystemExit):
        return
    raise AssertionError(f"selftest: {label} was not rejected")


def main() -> None:
    raw, isl_all, datasum = make_fits()
    _p, cards, data_off, nrows = F.open_events(raw)
    assert data_off == 8 * F.BLOCK, data_off  # 2 primary + 2 dummy + 4 EVENTS header blocks (132 cards)
    assert nrows == 1001 and cards["OBJECT"] == "it's a test"
    assert F.phas_offset(cards) == 40 and int(cards["NAXIS1"]) == 82
    assert F.events_problems(cards) == [], F.events_problems(cards)
    assert F.regime_problems(cards, 4321) == [], F.regime_problems(cards, 4321)
    assert F.regime_problems(cards, 4322)
    assert F.fits_datasum(b"\xff\xff\xff\xff" * 2) == 0xFFFFFFFF
    assert F.fits_datasum(b"\x80\x00\x00\x00" * 2) == 1

    _c, phas, stats = build.extract(raw)
    flat = [v for isl in isl_all for v in isl]
    assert list(phas) == flat
    le = build.to_le_bytes(phas)
    assert le == struct.pack(f"<{len(flat)}h", *flat)
    assert stats["events"] == 1001 and stats["centre_is_max_fraction"] == 1.0
    assert stats["events_per_ccd"] == {"6": 334, "7": 667}

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "acisf04321_000N001_evt1.fits.gz"
        path.write_bytes(gzip.compress(raw, mtime=0))
        row = {"obsid": "4321", "size_bytes": str(path.stat().st_size), "naxis2": "1001",
               "datasum": str(datasum), "sha256": "-"}
        download_check.check(row, path)
        expect_fail(lambda: download_check.check({**row, "datasum": "1"}, path), "pinned DATASUM mismatch")
        expect_fail(lambda: download_check.check({**row, "naxis2": "1000"}, path), "pinned NAXIS2 mismatch")
        expect_fail(lambda: download_check.check({**row, "obsid": "9"}, path), "wrong OBS_ID")
        expect_fail(lambda: download_check.check({**row, "sha256": "0" * 64}, path), "sha256 pin mismatch")
        bad = bytearray(raw)
        bad[data_off + 41] ^= 0x01
        path.write_bytes(gzip.compress(bytes(bad), mtime=0))
        expect_fail(lambda: download_check.check({**row, "size_bytes": str(path.stat().st_size)}, path),
                    "corrupted data unit")
        path.write_bytes(gzip.compress(raw, mtime=0)[:-20])
        expect_fail(lambda: download_check.check({**row, "size_bytes": str(path.stat().st_size)}, path),
                    "truncated gzip")
        vf, _i, vds = make_fits(datamode="VFAINT", phas_form="25I")
        path.write_bytes(gzip.compress(vf, mtime=0))
        expect_fail(lambda: download_check.check({**row, "size_bytes": str(path.stat().st_size),
                                                  "datasum": str(vds)}, path), "VFAINT 25I file")

    _p, vcards, _o, _n = F.open_events(make_fits(datamode="VFAINT", phas_form="25I")[0])
    assert F.phas_offset(vcards) == 40 and int(vcards["NAXIS1"]) == 114
    assert F.events_problems(vcards) and F.regime_problems(vcards, 4321)
    expect_fail(lambda: build.extract(make_fits(phas_form="25I")[0]), "25I phas")
    _p, cc, _o, _n = F.open_events(make_fits(readmode="CONTINUOUS")[0])
    assert F.regime_problems(cc, 4321)
    _p, gr, _o, _n = F.open_events(make_fits(grating="HETG")[0])
    assert F.regime_problems(gr, 4321)
    expect_fail(lambda: build.extract(make_fits(islands=lambda i: [0, 0, 0, 0, 5000, 0, 0, 0, 0])[0]),
                "phas above TLMAX")
    expect_fail(lambda: build.extract(make_fits(islands=lambda i: [3] * 9)[0]), "constant phas")
    expect_fail(lambda: build.extract(make_fits(islands=lambda i: [900, 0, 0, 0, 100 + i % 7, 0, 0, 0, 1])[0]),
                "centre not the island maximum")
    print("selftest ok")


if __name__ == "__main__":
    main()
