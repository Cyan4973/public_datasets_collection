#!/usr/bin/env python3
"""Synthetic self-test: build-side (hinode_fg) and verify-side (verify.py) parsers must agree.

Creates an in-memory FITS file with the exact SDAC FG layout and the pinned header regime,
checks both paths decode it identically (byte-exact little-endian output, known pixel values),
accept a clean frame, and reject header-regime violations, layout corruption and degenerate data.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hinode_fg as F  # noqa: E402
import verify as V  # noqa: E402

KEY = "sdac/hinode/sot/level0/2011/09/01/FG/H1700/FG20110901_173634.4.fits"


def card(k: str, v) -> bytes:
    if isinstance(v, str) and v not in ("T", "F"):
        s = f"{k:<8}= '{v:<8}'"
    else:
        s = f"{k:<8}= {str(v):>20}"
    return s.ljust(80).encode("ascii")


def make(over: dict | None = None, drop: tuple = (), extra_cards: int = 130, pixels=None, ext_name="DUMP") -> bytes:
    hdr = {"SIMPLE": "T", "BITPIX": 16, "NAXIS": 2, "NAXIS1": 2048, "NAXIS2": 1024, "EXTEND": "T",
           "TELESCOP": "HINODE", "DATE_OBS": "2011-09-01T17:36:34.400", "INSTRUME": "SOT/WB",
           "DATA_LEV": 0, "DATATYPE": "SCI", "SAA": "OUT", "HLZ": "OUT", "WAVEID": 2,
           "OBS_TYPE": "FG (simple)", "FGCCDIX0": 0, "FGCCDIX1": 4095, "FGCCDIY0": 0, "FGCCDIY1": 2047,
           "FGBINX": 1, "FGBINY": 1, "EXPTIME": "0.204800", "WAVE": "Ca II H line", "DARKFLAG": 0,
           "BITCOMP1": 6, "IMGCOMP1": 7, "QTABLE1": 3, "FGMODE": "shuttered", "FGNINT": 1,
           "CAMGAIN": 2, "CAMAMP": 0, "CAMPSUM": 2, "CAMSSUM": 2, "BYTECNTI": 270000,
           "PIXCNTI": 2097152, "PERCENTD": "100.000"}
    hdr.update(over or {})
    for k in drop:
        hdr.pop(k, None)
    raw = b"".join(card(k, v) for k, v in hdr.items())
    raw += b"".join(card(f"PAD{i:05d}", i) for i in range(extra_cards))
    raw += b"END".ljust(80)
    raw = raw.ljust(-(-len(raw) // 2880) * 2880, b" ")
    if pixels is None:
        rnd = random.Random(7)
        pixels = [600 + int(rnd.gauss(0, 60)) + (x % 2048) // 64 for x in range(F.NPIX)]
    data = struct.pack(f">{F.NPIX}h", *pixels)
    data = data.ljust(-(-len(data) // 2880) * 2880, b"\x00")
    ext = (card("XTENSION", ext_name) + card("BITPIX", 8) + card("NAXIS", 1) + card("NAXIS1", 560)
           + card("PCOUNT", 0) + card("GCOUNT", 1) + b"END".ljust(80))
    ext = ext.ljust(2880, b" ") + bytes(range(256)) * 2 + bytes(48)
    ext = ext.ljust(2 * 2880, b"\x00")
    return raw + data + ext


def both_accept(blob: bytes) -> bool:
    ok_b = ok_v = True
    try:
        h = F.check_layout(blob)
        ok_b = not F.regime_problems(h) and F.key_matches_header(KEY, h)
        if ok_b:
            ok_b = not F.data_problems(F.frame_metrics(F.decode_pixels(blob)))
    except ValueError:
        ok_b = False
    try:
        V.header_ok(blob, KEY)
        ok_v = not V.data_reasons(V.decode(blob))[0]
    except (ValueError, KeyError):
        ok_v = False
    if ok_b != ok_v:
        raise SystemExit("build and verify paths disagree")
    return ok_b


def main() -> None:
    clean = make()
    assert len(clean) == F.FILE_SIZE, len(clean)
    assert both_accept(clean), "clean frame rejected"
    px = F.decode_pixels(clean)
    rnd = random.Random(7)
    assert px[0] == 600 + int(rnd.gauss(0, 60)), "pixel 0 decoded wrongly"
    le = F.to_le_bytes(px)
    assert le == V.decode(clean).tobytes(), "LE outputs differ"
    assert struct.unpack_from("<h", le, 2 * 2047)[0] == px[2047]

    bad_headers = [
        {"WAVE": "G band 4305"}, {"CAMSSUM": 1}, {"QTABLE1": 2}, {"PERCENTD": "90.6250"},
        {"EXPTIME": "0.122880"}, {"DARKFLAG": 1}, {"OBS_TYPE": "FG shuttered I and V"},
        {"FGCCDIX0": 1536}, {"SAA": "IN"}, {"DATE_OBS": "2011-09-01T17:36:35.400"}, {"NAXIS1": 1024},
    ]
    for over in bad_headers:
        assert not both_accept(make(over)), f"accepted bad header {over}"
    assert not both_accept(make(drop=("PERCENTD",))), "accepted missing PERCENTD"
    assert not both_accept(make({"BZERO": 32768})), "accepted BZERO"
    assert not both_accept(make(extra_cards=200)), "accepted a 6-block header"
    assert not both_accept(make(ext_name="IMAGE")), "accepted wrong extension"
    corrupt = bytearray(clean)
    corrupt[F.DATA_OFFSET + F.DATA_BYTES + 5] = 1
    assert not both_accept(bytes(corrupt)), "accepted non-zero padding"

    base = list(F.decode_pixels(clean))
    zero = base[:]
    zero[:8192] = [0] * 8192
    assert not both_accept(make(pixels=zero)), "accepted zero-filled block"
    dark = [v - 500 if v > 500 else v for v in base]
    dark = [max(v, 1) for v in dark]
    assert not both_accept(make(pixels=dark)), "accepted dark frame"
    flat = base[:]
    flat[2048 * 10:2048 * 11] = [700] * 2048
    assert not both_accept(make(pixels=flat)), "accepted constant row"
    few = [600 + (v % 100) for v in base]
    assert not both_accept(make(pixels=few)), "accepted <256 distinct values"
    print("selftest ok")


if __name__ == "__main__":
    main()
