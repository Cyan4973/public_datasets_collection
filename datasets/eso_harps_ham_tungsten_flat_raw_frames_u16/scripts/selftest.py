#!/usr/bin/env python3
"""Synthetic self-test of the LZW codec, the FITS regime reader and the uint16 conversion.

1. unlzw.compress / unlzw.decompress round trips (literal-only, KwKwK, random, skewed,
   CLEAR path, maxbits 12/16), each cross-checked against gzip -dc.
2. A synthetic 3-HDU HARPS-like FITS file (primary + 2 x 2148x4096 BITPIX 16 images):
   harps_fits.layout accepts it; 8 off-regime mutations are rejected.
3. be_int16_bzero_to_le_uint16 against struct arithmetic on edge values.
"""
from __future__ import annotations

import random
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import harps_fits  # noqa: E402
import unlzw  # noqa: E402


def lzw_tests() -> None:
    rnd = random.Random(20261216)
    cases = {
        "empty": b"",
        "one": b"x",
        "kwkwk": b"a" * 1000,
        "text": b"TOBEORNOTTOBEORTOBEORNOT" * 200,
        "random": bytes(rnd.getrandbits(8) for _ in range(200_000)),
        "skewed": bytes(min(255, int(rnd.expovariate(0.05))) for _ in range(300_000)),
    }
    for name, data in cases.items():
        for maxbits, clear in ((16, None), (16, 2500), (12, None)):
            z = unlzw.compress(data, maxbits=maxbits, clear_after=clear)
            g = subprocess.run(["gzip", "-dc"], input=z, capture_output=True)
            if data and (g.returncode != 0 or g.stdout != data):
                raise SystemExit(f"selftest: gzip -dc rejects synthetic stream {name}/{maxbits}/{clear}")
            if unlzw.decompress(z) != data:
                raise SystemExit(f"selftest: unlzw round trip failed {name}/{maxbits}/{clear}")
    for bad in (b"\x1f\x8b\x08", b"\x1f\x9d\x91", b"\x1f\x9d\x90\xff\x01"):
        try:
            unlzw.decompress(bad + b"\x00" * 16)
        except unlzw.LZWError:
            continue
        raise SystemExit(f"selftest: unlzw accepted a bad stream {bad!r}")
    print("selftest: LZW codec ok (round trips agree with gzip -dc, bad streams rejected)")


def card(key: str, value: str) -> bytes:
    if key.startswith("ESO "):
        text = f"HIERARCH {key} = {value}"
    else:
        text = f"{key:<8}= {value:>20}" if not value.startswith("'") else f"{key:<8}= {value}"
    return text.ljust(80).encode("ascii")


def header(pairs: list[tuple[str, str]]) -> bytes:
    raw = b"".join(card(k, v) for k, v in pairs) + b"END".ljust(80)
    return raw + b" " * (-len(raw) % 2880)


def synthetic(mutate: dict | None = None) -> bytes:
    mutate = mutate or {}
    def q(v: str) -> str:
        return v if v in ("T", "F") or v.replace(".", "").replace("-", "").isdigit() else f"'{v}'"
    prim = [("SIMPLE", "T"), ("BITPIX", "16"), ("NAXIS", "0"), ("EXTEND", "T"), ("EXPTIME", "24.9982"),
            ("DATE-OBS", "'2018-04-15T19:56:51.035'")]
    prim += [(k, q(v)) for k, v in harps_fits.PRIMARY_EXPECT.items() if k not in ("SIMPLE", "BITPIX", "NAXIS")]
    prim = [(k, mutate.get(("p", k), v)) for k, v in prim]
    blob = bytearray(header(prim))
    rnd = random.Random(7)
    for idx in (1, 2):
        ext = [("XTENSION", "'IMAGE   '"), ("BITPIX", "16"), ("NAXIS", "2"), ("NAXIS1", "2148"), ("NAXIS2", "4096"),
               ("PCOUNT", "0"), ("GCOUNT", "1"), ("EXTNAME", "'CCD-44  '"), ("BZERO", "32768.0"), ("BSCALE", "1.0")]
        ext += [(k, q(v)) for k, v in harps_fits.EXT_EXPECT.items() if k.startswith("ESO ")]
        ext += [(f"ESO DET CHIP{idx} INDEX", str(idx)), ("ESO DET OUT1 CHIP", str(idx)),
                ("ESO DET OUT1 GAIN", "0.75"), ("ESO DET OUT1 RON", "6.08")]
        ext = [(k, mutate.get((idx, k), v)) for k, v in ext]
        blob += header(ext)
        row = struct.pack(">2148h", *[rnd.randrange(-32768, 32768) for _ in range(2148)])
        blob += row * 4096
        blob += b"\x00" * (-len(blob) % 2880)
    if mutate.get("trailing"):
        blob += b"\x00" * 2880
    return bytes(blob)


def fits_tests() -> None:
    good = synthetic()
    facts = harps_fits.layout(good)
    if len(facts["chips"]) != 2 or facts["chips"][1]["data_offset"] <= facts["chips"][0]["data_offset"]:
        raise SystemExit("selftest: expected two chip arrays in file order")
    off = facts["chips"][0]["data_offset"]
    if good[off : off + 2 * 2148] != synthetic()[off : off + 2 * 2148]:
        raise SystemExit("selftest: nondeterministic synthetic file")
    mutations = {
        "dpr_type": {("p", "ESO DPR TYPE"): "'LAMP,LAMP,THAR'"},
        "template": {("p", "ESO TPL ID"): "'HARPS_eggs_cal_tunAB'"},
        "exptime": {("p", "EXPTIME"): "13.0"},
        "binning": {("p", "ESO DET WIN1 BINX"): "2"},
        "readspeed": {("p", "ESO DET READ SPEED"): "'104kHz,1,low'"},
        "naxis1": {(1, "NAXIS1"): "2048"},
        "chip_order": {(2, "ESO DET CHIP2 INDEX"): "1"},
        "trailing_hdu": {"trailing": True},
    }
    for name, mut in mutations.items():
        try:
            harps_fits.layout(synthetic(mut))
        except harps_fits.RegimeError:
            continue
        raise SystemExit(f"selftest: off-regime mutation {name} was accepted")
    print(f"selftest: FITS reader ok (synthetic file accepted, {len(mutations)} off-regime mutations rejected)")


def conversion_tests() -> None:
    values = [-32768, -32767, -1, 0, 1, 255, 256, 32766, 32767]
    raw = struct.pack(f">{len(values)}h", *values)
    got = struct.unpack(f"<{len(values)}H", build.be_int16_bzero_to_le_uint16(raw))
    if list(got) != [v + 32768 for v in values]:
        raise SystemExit(f"selftest: conversion mismatch {got}")
    print("selftest: BZERO conversion ok")


if __name__ == "__main__":
    lzw_tests()
    fits_tests()
    conversion_tests()
