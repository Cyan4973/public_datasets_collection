#!/usr/bin/env python3
"""Synthetic self-test (run by build.sh before touching real data).

1. unlzw.compress / unlzw.decompress round trips cross-checked against gzip -dc
   (literal, KwKwK, random, CLEAR path, maxbits 12/16); bad streams rejected.
2. A synthetic PIONIER-like FITS file (primary + IMAGING_DETECTOR + IMAGING_DATA 51200 x 658
   with DATA1..24 '12I' TDIM '(1,3,4)'): pionier_fits.walk accepts it; build's strided-array
   extraction and verify's struct extraction agree byte for byte; tagged cells prove the
   index rule value = cell[3*s + 1] (central spectral pixel, Fowler read s) and output-major
   order; 8 off-regime mutations are rejected by both readers.
"""
from __future__ import annotations

import random
import struct
import subprocess
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pionier_fits as pf  # noqa: E402
import unlzw  # noqa: E402
import verify  # noqa: E402


def lzw_tests() -> None:
    rnd = random.Random(20261222)
    cases = {"one": b"x", "kwkwk": b"a" * 1000, "text": b"TOBEORNOTTOBEORTOBEORNOT" * 200,
             "random": rnd.randbytes(150_000),
             "skewed": bytes(min(255, int(rnd.expovariate(0.05))) for _ in range(200_000))}
    for name, data in cases.items():
        for maxbits, clear in ((16, None), (16, 2500), (12, None)):
            z = unlzw.compress(data, maxbits=maxbits, clear_after=clear)
            g = subprocess.run(["gzip", "-dc"], input=z, capture_output=True)
            if g.returncode != 0 or g.stdout != data:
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
    if " " in key or len(key) > 8:
        text = f"HIERARCH {key} = {value}"
    else:
        text = f"{key:<8}= {value:>20}" if not value.startswith("'") else f"{key:<8}= {value}"
    return text.ljust(80).encode("ascii")


def header(pairs: list[tuple[str, str]]) -> bytes:
    raw = b"".join(card(k, v) for k, v in pairs) + b"END".ljust(80)
    return raw + b" " * (-len(raw) % 2880)


def pad(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % 2880)


def synthetic(mut: dict | None = None) -> tuple[bytes, dict]:
    mut = mut or {}
    prim = [("SIMPLE", "T"), ("BITPIX", "16"), ("NAXIS", "0"), ("EXTEND", "T"), ("INSTRUME", "'PIONIER '"),
            ("OBJECT", "'HD_1    '"), ("DATE-OBS", "'2014-03-01T00:00:00.000'"),
            ("ESO DET DIT", "0.387584"), ("ESO DET NDIT", "100"), ("ESO DET READOUT MODE", "'FOWLER  '"),
            ("ESO DET READOUT NSAMPPIX", "4"), ("ESO DET SAT", "F"), ("ESO DET SCAN NREADS", "512"),
            ("ESO DPR CATG", "'SCIENCE '"), ("ESO DPR TECH", "'INTERFEROMETRY'"), ("ESO DPR TYPE", "'FRINGE,OBJECT'"),
            ("ESO INS OPTI3 NAME", "'SMALL   '"), ("ESO OBS PROG ID", "'092.D-0366(A)'")]
    prim = [(k, mut.get(("p", k), v)) for k, v in prim]
    det = [("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "4"), ("NAXIS2", "24"),
           ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "2"), ("TTYPE1", "'REGION  '"), ("TFORM1", "'I       '"),
           ("TTYPE2", "'DETECTOR'"), ("TFORM2", "'I       '"), ("EXTNAME", "'IMAGING_DETECTOR'")]
    img = [("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "658"),
           ("NAXIS2", mut.get("naxis2", "51200")), ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "30")]
    for i, (n, f) in enumerate(pf.LEAD_COLUMNS, 1):
        img += [(f"TTYPE{i}", f"'{n}'"), (f"TFORM{i}", f"'{f}'")]
    for n in range(1, 25):
        i = n + 6
        img += [(f"TTYPE{i}", f"'DATA{n}'"), (f"TFORM{i}", mut.get(("tform", n), "'12I     '")),
                (f"TDIM{i}", mut.get(("tdim", n), "'(1,3,4)'"))]
        if ("tzero", n) in mut:
            img.append((f"TZERO{i}", "32768"))
    img.append(("EXTNAME", "'IMAGING_DATA'"))
    rnd = random.Random(5)
    rows = bytearray(rnd.randbytes(51200 * 658))
    tags = {}
    for r in (0, 1, 777, 51199):
        for n in (0, 5, 23):
            for s in range(4):
                for p in range(3):
                    val = -20000 - (n * 100 + s * 10 + p) - r % 7
                    struct.pack_into(">h", rows, r * 658 + 82 + 24 * n + 2 * (3 * s + p), val)
                tags[(r, n, s)] = -20000 - (n * 100 + s * 10 + 1) - r % 7
    blob = header(prim) + header(det) + pad(bytes(4 * 24)) + header(img) + pad(bytes(rows))
    return blob, tags


def fits_tests() -> None:
    blob, tags = synthetic()
    facts = pf.walk(blob)
    streams = pf.central_streams(blob, facts["imaging_pos"])
    a = array("h")
    for s in streams:
        a.extend(s)
    if sys.byteorder != "little":
        a.byteswap()
    b, _ = verify.rederive(blob)
    if a.tobytes() != b:
        raise SystemExit("selftest: build and verify extractions disagree")
    for (r, n, s), want in tags.items():
        got = streams[n][4 * r + s]
        if got != want:
            raise SystemExit(f"selftest: index rule broken at row {r} out {n} read {s}: {got} != {want}")
        if struct.unpack_from("<h", b, 2 * (n * 204800 + 4 * r + s))[0] != want:
            raise SystemExit("selftest: output-major layout broken")
    mutations = {
        "nsamppix": {("p", "ESO DET READOUT NSAMPPIX"): "1"},
        "prism": {("p", "ESO INS OPTI3 NAME"): "'LARGE   '"},
        "readout": {("p", "ESO DET READOUT MODE"): "'DOUBLE  '"},
        "sat": {("p", "ESO DET SAT"): "T"},
        "nreads": {("p", "ESO DET SCAN NREADS"): "1024"},
        "tdim": {("tdim", 7): "'(1,3,1)'"},
        "tzero": {("tzero", 3): True},
        "tform": {("tform", 24): "'6I      '"},
    }
    for name, mut in mutations.items():
        bad, _ = synthetic(mut)
        try:
            pf.walk(bad)
        except pf.RegimeError:
            pass
        else:
            raise SystemExit(f"selftest: pionier_fits accepted mutation {name}")
        try:
            verify.rederive(bad)
        except SystemExit:
            pass
        else:
            raise SystemExit(f"selftest: verify reader accepted mutation {name}")
    print(f"selftest: FITS readers ok (extractions agree, {len(tags)} tagged cells, {len(mutations)} mutations rejected)")


if __name__ == "__main__":
    lzw_tests()
    fits_tests()
