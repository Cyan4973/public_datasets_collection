#!/usr/bin/env python3
"""Self-test of both FITS readers (build: sp_fits, verify: verify.cards_to_end + byte swap)
on synthetic HAO-style SP3D files, including negative cases. Optional argument: a real
slit FITS file, decoded by both paths and compared."""

from __future__ import annotations

import random
import struct
import sys
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sp_fits  # noqa: E402
import verify  # noqa: E402


def card(key: str, value) -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, str):
        v = f"'{value:<8}'"
        v = f"{v:<20}"
    elif isinstance(value, float):
        v = f"{value:>20.6f}"
    else:
        v = f"{value:>20d}"
    text = f"{key:<8}= {v} /"
    return f"{text:<80}".encode("ascii")


def pad(b: bytes, fill: bytes = b" ") -> bytes:
    return b + fill * ((-len(b)) % 2880)


def synth(values, extra: dict | None = None, drop: tuple = (), dump: bool = True, history: int = 6) -> bytes:
    hdr = {"SIMPLE": True, **{k: v for k, v in sp_fits.REGIME.items() if k not in ("CTYPE1", "CTYPE2")},
           "EXTEND": True, "CTYPE1": "Wavelength", "CTYPE2": "Solar-Y", "SLITINDX": 0, "NSLITPOS": 280,
           "DATE_OBS": "2015-01-08T10:28:36.000", "XCEN": 75.0, "YCEN": 158.0}
    order = ["SIMPLE", "BITPIX", "NAXIS", "NAXIS1", "NAXIS2", "NAXIS3", "EXTEND"]
    keys = order + [k for k in hdr if k not in order]
    hdr.update(extra or {})
    keys += [k for k in (extra or {}) if k not in keys]
    cards = b"".join(card(k, hdr[k]) for k in keys if k not in drop)
    cards += b"".join(f"{'HISTORY sp_prep VERSION:  1.10 line ' + str(i):<80}".encode() for i in range(history))
    cards += f"{'END':<80}".encode()
    data = struct.pack(f">{len(values)}h", *values)
    out = pad(cards) + pad(data, b"\0")
    if dump:
        ext = (card("XTENSION", "DUMP") + card("BITPIX", 8) + card("NAXIS", 1) + card("NAXIS1", 1264)
               + card("PCOUNT", 0) + card("GCOUNT", 1) + f"{'END':<80}".encode())
        out += pad(ext) + pad(bytes(range(256)) * 4 + bytes(240), b"\0")
    return out


def build_path(blob: bytes) -> bytes:
    prim, ds, _ = sp_fits.walk(blob)
    assert not sp_fits.regime_problems(prim), sp_fits.regime_problems(prim)
    arr = array("h", sp_fits.decode_cube(blob, ds))
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def verify_path(blob: bytes) -> bytes:
    hdr, at = verify.cards_to_end(blob, 0)
    for k, v in verify.REQUIRED.items():
        assert hdr.get(k) == v, (k, hdr.get(k), v)
    raw = blob[at:at + verify.N_VAL * 2]
    le = bytearray(len(raw))
    le[0::2] = raw[1::2]
    le[1::2] = raw[0::2]
    return bytes(le)


def expect_fail(fn, blob, what):
    try:
        fn(blob)
    except (ValueError, AssertionError, KeyError):
        return
    raise SystemExit(f"selftest: {what} was not rejected")


def main() -> None:
    rng = random.Random(20261130)
    n = sp_fits.NVAL
    # extremes, sign boundaries and byte patterns that expose swap errors
    vals = [rng.randint(-32768, 32767) for _ in range(n)]
    vals[:8] = [-32768, 32767, -1, 0, 1, 255, 256, -256]
    blob = synth(vals)
    want = struct.pack(f"<{n}h", *vals)
    assert build_path(blob) == want, "build path mismatch"
    assert verify_path(blob) == want, "verify path mismatch"
    # longer header (more HISTORY -> extra header block) must still decode
    blob2 = synth(vals, history=40)
    assert len(blob2) > len(blob)
    assert build_path(blob2) == want and verify_path(blob2) == want, "long-header mismatch"
    # element order: FITS axis 1 (wavelength) fastest, then slit, then Stokes
    ordered = [(s * 1000 + y) % 30000 if w == 0 else w for s in range(4) for y in range(384) for w in range(112)]
    got = struct.unpack(f"<{n}h", build_path(synth(ordered)))
    assert got[2 * 384 * 112 + 7 * 112] == 2007 and got[5] == 5, "axis order"
    # negative cases
    expect_fail(build_path, synth(vals, extra={"BZERO": 32768}), "BZERO")
    expect_fail(build_path, synth(vals, extra={"QTABLE1": 2}), "QTABLE1=2")
    expect_fail(build_path, synth(vals, extra={"NAXIS2": 512}), "NAXIS2=512")
    expect_fail(build_path, synth(vals, extra={"SAA": "IN"}), "SAA=IN")
    expect_fail(build_path, synth(vals, dump=False), "missing DUMP extension")
    expect_fail(build_path, blob[:-2880], "truncated file")
    expect_fail(build_path, blob + b"\0" * 2880, "trailing bytes")
    expect_fail(verify_path, synth(vals, extra={"SPBSHFT": 0}), "SPBSHFT=0 (verify)")
    expect_fail(verify_path, synth(vals, extra={"SPNINT": 1}), "SPNINT=1 (verify)")
    print("selftest synthetic ok")
    if len(sys.argv) > 1:
        real = Path(sys.argv[1]).read_bytes()
        prim, ds, ext = sp_fits.walk(real)
        a = array("h", sp_fits.decode_cube(real, ds))
        if sys.byteorder != "little":
            a.byteswap()
        hdr, at = verify.cards_to_end(real, 0)
        raw = real[at:at + verify.N_VAL * 2]
        le = bytearray(len(raw)); le[0::2] = raw[1::2]; le[1::2] = raw[0::2]
        assert a.tobytes() == bytes(le) and at == ds, "real file: decoders disagree"
        print(f"selftest real ok {sys.argv[1]} regime_problems={sp_fits.regime_problems(prim)} "
              f"dump={ext.get('NAXIS1')}")


if __name__ == "__main__":
    main()
