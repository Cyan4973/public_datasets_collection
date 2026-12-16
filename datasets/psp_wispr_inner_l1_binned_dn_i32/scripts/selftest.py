#!/usr/bin/env python3
"""Synthetic self-test of the FITS parser, payload checks, build metrics and verify path.

Builds WISPR-like FITS images in memory (7 header blocks, 960 x 1024 big-endian int32,
1,920 padding bytes) and checks that: a clean frame is accepted by check_blob and decodes
to the exact pixels on both the build path (array.byteswap) and the independent verify
path (struct); header-regime violations (outer detector, full resolution, BITPIX 16,
HIGH gain, NSUMEXP 12, lossy compression, BZERO != 0, V2) and payload violations (zero
pixel, non-zero padding, DATAMAX mismatch) are rejected; constant-fill and missing-block
frames are flagged as degenerate by both build.problems_of and verify.degenerate.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wispr_fits as W  # noqa: E402
import build as B  # noqa: E402
import verify as V  # noqa: E402
from check_payload import check_blob  # noqa: E402

BASE = {
    "SIMPLE": "T", "BITPIX": "32", "NAXIS": "2", "NAXIS1": "960", "NAXIS2": "1024",
    "FILENAME": "'psp_L1_wispr_20211121T081500_V1_1211.fits'", "DATE-OBS": "'2021-11-21T08:15:03.000'",
    "NSUMEXP": "5", "NSUMBAD": "0", "XPOSURE": "21.7600", "LEVEL": "'L1      '", "DETECTOR": "1",
    "READOUT0": "3", "CAMERA": "'FMCFMD  '", "VERSION": "1", "BSCALE": "1.00000", "BZERO": "0.00000",
    "BUNIT": "'DN      '", "DATAMIN": "0", "DATAMAX": "0", "RECTIFY": "T", "NBIN1": "2", "NBIN2": "2",
    "NBIN": "4.00000", "COMPRESS": "'Lossless'", "IPBITSPP": "19", "OFFSET": "2238", "GAINCMD": "8",
    "GAINMODE": "'LOW     '", "DATAZER": "0", "DSATVAL": "524287", "DATAP99": "92557",
    "OBSRVTRY": "'Parker Solar Probe'", "INSTRUME": "'WISPR   '",
}


def fits(px: list[int], over: dict | None = None, pad: bytes | None = None, fix_stats=True) -> bytes:
    kw = dict(BASE)
    if fix_stats:
        nz = [v for v in px if v]
        kw["DATAMIN"] = f"{float(min(nz)):.2f}"
        kw["DATAMAX"] = f"{float(max(px)):.1f}"
        kw["DATAZER"] = str(px.count(0))
    kw.update(over or {})
    cards = [f"{k:<8}= {v:>20} /" if not v.startswith("'") else f"{k:<8}= {v:<20} /" for k, v in kw.items()]
    cards += [f"COMMENT filler card {i}" for i in range(200)]  # push END into block 7
    cards.append("END")
    hdr = b"".join(c.ljust(80).encode("ascii") for c in cards)
    assert 6 * 2880 < len(hdr) <= 7 * 2880, len(hdr)
    hdr = hdr.ljust(7 * 2880, b" ")
    data = struct.pack(f">{len(px)}i", *px)
    return hdr + data + (pad if pad is not None else bytes(W.PAD_BYTES))


def clean_frame(seed: int) -> list[int]:
    rng = random.Random(seed)
    px = []
    for y in range(W.NY):
        for x in range(W.NX):
            base = 2000 + 300 * x + 20 * y  # F-corona-like gradient reaching ~310k
            px.append(base + rng.randrange(0, 4000))
    return px


def expect_reject(blob: bytes, label: str) -> None:
    try:
        check_blob(blob, None)
    except ValueError:
        return
    raise SystemExit(f"selftest: {label} was accepted")


def main() -> None:
    px = clean_frame(1)
    good = fits(px)
    assert len(good) == W.FILE_SIZE
    h, dec = check_blob(good, None)
    assert list(dec) == px, "build decode mismatch"
    cards, off = V.header_cards(good[:W.HEADER_SIZE])
    assert off == W.HEADER_SIZE
    for k, v in V.EXPECT.items():
        assert cards.get(k) == v, (k, cards.get(k))
    assert struct.unpack(f">{W.NPIX}i", good[W.HEADER_SIZE:W.HEADER_SIZE + W.DATA_BYTES]) == tuple(px)
    m = B.metrics(dec)
    assert not B.problems_of(m), B.problems_of(m)
    assert not V.degenerate(tuple(px))
    assert m["frac_gt_65535"] > 0.5

    for over, label in [({"DETECTOR": "2"}, "outer detector"), ({"NBIN": "1.00000"}, "unbinned"),
                        ({"NAXIS1": "1920"}, "full resolution"), ({"BITPIX": "16"}, "BITPIX 16"),
                        ({"GAINMODE": "'HIGH    '", "GAINCMD": "12", "OFFSET": "2240"}, "HIGH gain"),
                        ({"NSUMEXP": "12"}, "NSUMEXP 12"), ({"COMPRESS": "'Lossy   '"}, "lossy"),
                        ({"BZERO": "2147483648"}, "BZERO"), ({"VERSION": "2"}, "V2")]:
        expect_reject(fits(px, over), label)
    zero = list(px)
    zero[5000] = 0
    expect_reject(fits(zero), "zero pixel")
    expect_reject(fits(px, pad=b"\x01" + bytes(W.PAD_BYTES - 1)), "non-zero padding")
    expect_reject(fits(px, {"DATAMAX": f"{float(max(px) + 1):.1f}"}), "DATAMAX mismatch")

    fill = list(px)
    fill[100000:200000] = [61166] * 100000  # large constant fill / missing block
    _, dfill = check_blob(fits(fill), None)
    assert B.problems_of(B.metrics(dfill)), "constant fill not flagged by build"
    assert V.degenerate(tuple(fill)), "constant fill not flagged by verify"
    block = list(px)
    block[960 * 500:960 * 501] = [4242] * 960  # one constant row
    _, dblock = check_blob(fits(block), None)
    assert B.problems_of(B.metrics(dblock)) and V.degenerate(tuple(block)), "constant row not flagged"
    print("selftest ok: clean frame decoded identically by both paths; 12 header/payload "
          "violations rejected; fill and missing-row frames flagged")


if __name__ == "__main__":
    main()
