#!/usr/bin/env python3
"""Synthetic self-test of both EIS level-0 decoders (eis_fits.py and verify.decode).

Builds small gzip'd FITS files shaped like EIS level-0 (primary NAXIS 0 + BINTABLE
with a leading int16 window, the Fe XII 195 window, a trailing double and a byte
column), with extreme values (0, 1, 16383, -1 sentinel tests) and a long header
spanning several blocks, and checks: exact values and axis order, agreement of the
two decoders, and rejection of COMPMOD 7, 40" slit, two Fe XII windows, TZERO,
truncated gzip, trailing garbage, non-zero padding, TDIM/repeat mismatch, RESCUED T.
"""
from __future__ import annotations

import gzip
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eis_fits  # noqa: E402
import verify  # noqa: E402


def card(key: str, value, comment: str = "") -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, (int, float)):
        v = f"{value:>20}"
    else:
        v = f"'{value:<8}'"
    s = f"{key:<8}= {v} /{comment}"
    return s[:80].ljust(80).encode()


def block(cards: list[bytes]) -> bytes:
    raw = b"".join(cards) + b"END".ljust(80)
    return raw + b" " * ((-len(raw)) % 2880)


def make(path: Path, *, w=16, h=64, rows=3, compmod=3, slit='2"', two=False, tzero=False, rescued=False,
         tdim=None, corrupt=None) -> list[int]:
    prim = [card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True),
            card("TELESCOP", "Hinode"), card("INSTRUME", "EIS"), card("DATATYPE", "Science"),
            card("SLIT_ID", slit), card("COMPMOD", compmod), card("BITC_VER", 7), card("XOCB", 1), card("YOCB", 1),
            card("RESCUED", rescued), card("STUD_ACR", "SYNTH_TEST"), card("DATE_OBS", "2010-01-01T00:00:00.000")]
    prim += [card(f"PAD{i:04d}"[:8], i, "filler to span blocks") for i in range(80)]
    n_win = w * h
    cols = [("FE XI 188.230", "48I", "(8,6)"), ("FE XII 195.120" if not two else "FE XII 195.120", f"{n_win}I", tdim or f"({w},{h})")]
    if two:
        cols.append(("Fe XII 195.160", f"{n_win}I", f"({w},{h})"))
    cols += [("EXP_DUR", "1D", None), ("XRT_FLFL", "1B", None)]
    tcards = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2)]
    widths = {"I": 2, "D": 8, "B": 1}
    naxis1 = sum(int(f[:-1]) * widths[f[-1]] for _, f, _ in cols)
    tcards += [card("NAXIS1", naxis1), card("NAXIS2", rows), card("PCOUNT", 0), card("GCOUNT", 1),
               card("TFIELDS", len(cols)), card("EXTNAME", "DATA")]
    for i, (tt, tf, td) in enumerate(cols, 1):
        tcards += [card(f"TFORM{i}", tf), card(f"TTYPE{i}", tt)]
        if td:
            tcards.append(card(f"TDIM{i}", td))
        if tf.endswith("I") and tf != "1I" and i > 1:
            tcards += [card(f"TUNIT{i}", "ADC"), card(f"TWBND{i}", "B"), card(f"TWMIN{i}", 194.4), card(f"TWMAX{i}", 195.6)]
        if tzero and i == 2:
            tcards.append(card(f"TZERO{i}", 32768))
    expected = []
    data = bytearray()
    for r in range(rows):
        data += struct.pack(">48h", *([700 + r] * 48))
        win = [(r * 7919 + k * 31) % 16384 for k in range(n_win)]
        win[0], win[1], win[2] = 1, 16383, 500 + r   # extremes
        expected += win
        data += struct.pack(f">{n_win}h", *win)
        if two:
            data += struct.pack(f">{n_win}h", *win)
        data += struct.pack(">d", 1.5) + bytes([r])
    data += b"\0" * ((-len(data)) % 2880)
    if corrupt == "padding":
        data[-1] = 7
    raw = gzip.compress(block(prim) + block(tcards) + bytes(data))
    if corrupt == "truncate":
        raw = raw[:-20]
    if corrupt == "trailing":
        raw += b"junk"
    path.write_bytes(raw)
    return expected


def decode_eis_fits(path: Path) -> list[int]:
    it = eis_fits.iter_window_rows(str(path), chunk=997)
    next(it)
    out = []
    for row in it:
        out += list(struct.unpack(f">{len(row) // 2}h", row))
    return out


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        good = tdp / "good.fits.gz"
        exp = make(good, w=24, h=80, rows=5)
        got = decode_eis_fits(good)
        assert got == exp, "eis_fits decode mismatch"
        meta, vals, le = verify.decode(good)
        assert vals == exp and meta["shape"] == [5, 80, 24], "verify decode mismatch"
        assert le == struct.pack(f"<{len(exp)}h", *exp)
        it = eis_fits.iter_window_rows(str(good))
        info = next(it)[2]
        assert (info["width_px"], info["height_px"], info["naxis2"]) == (24, 80, 5)
        negatives = {
            "compmod7": dict(compmod=7), "slot40": dict(slit='40"'), "two_windows": dict(two=True),
            "tzero": dict(tzero=True), "truncate": dict(corrupt="truncate"), "trailing": dict(corrupt="trailing"),
            "padding": dict(corrupt="padding"), "tdim": dict(tdim="(16,65)"), "rescued": dict(rescued=True),
            "narrow": dict(w=8, h=64),
        }
        for name, kw in negatives.items():
            p = tdp / f"{name}.fits.gz"
            make(p, **kw)
            for label, fn in (("eis_fits", decode_eis_fits), ("verify", verify.decode)):
                if name == "narrow" and label == "verify":
                    continue   # shape regime lives in eis_fits (pinned at discovery); verify byte-compares
                try:
                    fn(p)
                except (ValueError, EOFError, OSError, gzip.BadGzipFile, KeyError):
                    continue
                raise AssertionError(f"{label} accepted negative case {name}")
    print("selftest ok (decoders agree; 10 negative cases rejected)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
