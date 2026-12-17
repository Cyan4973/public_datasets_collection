#!/usr/bin/env python3
"""Synthetic self-test of both 32-bit RICE_1 decoders and both FITS frame paths.

1. A port of CFITSIO fits_rcomp (int / 4-byte pixels: fsbits 5, fsmax 25,
   bbits 32) encodes synthetic int32 rows covering fs = -1 (constant blocks,
   e.g. BLANK INT_MIN runs), every fs level 0..24, fs = 25 (verbatim 32-bit
   differences, the path taken at every off-disk -> disk transition) and int32
   wraparound (INT_MIN <-> INT_MAX jumps); hmi_fits.rice_decode_tile and
   verify.rice_decode_bytewise must both return the input exactly and must
   reject truncated and over-long tiles.
2. A synthetic 4096 x 4096 HMI-Br-like tile-compressed FITS (empty primary HDU,
   RICE_1 BINTABLE with 1PB descriptors, heap, DATASUM) with an off-disk BLANK
   mask and a field-like disk is decoded by hmi_fits.decode_frame and
   verify.decode_frame and must match; corrupted DATASUM, ZBITPIX 16,
   CONTENT 'HMI vector component Bp', a changed BSCALE and a LICENSE card
   without CC0 must be rejected by both.
"""

from __future__ import annotations

import math
import random
import struct
import sys
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hmi_fits  # noqa: E402
import verify as vfy  # noqa: E402

N = 4096
IMIN, IMAX = -2147483648, 2147483647


def rcomp_int(values: list[int], nblock: int = 32) -> tuple[bytes, list[int]]:
    """Encode signed int32 values like CFITSIO fits_rcomp; return (bytes, fs codes)."""
    fsbits, fsmax, bbits = 5, 25, 32
    bits: list[str] = []
    seed = (values[0] & 0xFFFFFFFF).to_bytes(4, "big")
    codes = []
    lastpix = values[0]
    for i in range(0, len(values), nblock):
        block = values[i:i + nblock]
        diffs = []
        pixelsum = 0.0
        for nextpix in block:
            pdiff = ((nextpix - lastpix + 0x80000000) & 0xFFFFFFFF) - 0x80000000   # C int wrap
            mapped = ((pdiff << 1) ^ (pdiff >> 31)) & 0xFFFFFFFF                     # zigzag
            diffs.append(mapped)
            pixelsum += mapped
            lastpix = nextpix
        n = len(block)
        dpsum = (pixelsum - (n // 2) - 1) / n
        if dpsum < 0:
            dpsum = 0.0
        psum = min(int(dpsum), 0xFFFFFFFF) >> 1
        fs = 0
        while psum > 0:
            psum >>= 1
            fs += 1
        if fs >= fsmax:
            codes.append(fsmax)
            bits.append(format(fsmax + 1, f"0{fsbits}b"))
            bits.extend(format(d, f"0{bbits}b") for d in diffs)
        elif fs == 0 and pixelsum == 0:
            codes.append(-1)
            bits.append("0" * fsbits)
        else:
            codes.append(fs)
            bits.append(format(fs + 1, f"0{fsbits}b"))
            for d in diffs:
                bits.append("0" * (d >> fs) + "1")
                if fs:
                    bits.append(format(d & ((1 << fs) - 1), f"0{fs}b"))
    stream = "".join(bits)
    stream += "0" * (-len(stream) % 8)
    body = int(stream, 2).to_bytes(len(stream) // 8, "big") if stream else b""
    return seed + body, codes


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[IMIN] * nx]                                                # all BLANK: fs = -1
    rows.append([1200 + (rng.random() < 0.3) for _ in range(nx)])       # fs 0
    rows.append([rng.randint(-60, 60) for _ in range(nx)])              # small fs
    rows.append([rng.randint(IMIN + 1, IMAX) for _ in range(nx)])       # fs 25 verbatim
    disk = []                                                           # blank ends + disk
    for i in range(nx):
        if i < nx // 8 or i >= nx - nx // 8:
            disk.append(IMIN)
        else:
            v = int(rng.gauss(0, 9000))
            if rng.random() < 0.01:
                v = rng.choice((-1, 1)) * rng.randint(30000, 320000)     # active-region codes
            disk.append(v)
    rows.append(disk)
    rows.append([(IMIN if (i // 32) % 2 else IMAX) for i in range(nx)])  # max wrap per block
    rows.append([(IMIN if i % 2 else IMAX) for i in range(nx)])          # wrap every pixel
    graded = []
    for i in range(nx):                                                  # every fs level
        spread = 1 << ((i // 32) % 32)
        graded.append(max(IMIN, min(IMAX, rng.randint(-spread, spread))))
    rows.append(graded)
    return rows


def check_decoders() -> None:
    rng = random.Random(20261216)
    seen = set()
    for nx in (4096, 32, 33, 1, 4097):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_int(row)
            seen.update(codes)
            want = array("i", row)
            a = array("i", hmi_fits.rice_decode_tile(tile, nx).tobytes())
            b = array("i", vfy.rice_decode_bytewise(tile, nx).tobytes())
            if a != want or b != want:
                raise SystemExit(f"selftest: decoder mismatch (nx={nx})")
            for label, bad in (("truncated", tile[:-1]), ("over-long", tile + b"\x00")):
                for fn in (hmi_fits.rice_decode_tile, vfy.rice_decode_bytewise):
                    try:
                        fn(bad, nx)
                    except Exception:
                        continue
                    raise SystemExit(f"selftest: {fn.__name__} accepted a {label} tile (nx={nx})")
    missing = set(range(-1, 26)) - seen
    if missing:
        raise SystemExit(f"selftest: block codes never exercised: {sorted(missing)}")
    print(f"selftest decoders ok block_codes={sorted(seen)}")


# ------------------------------------------------- synthetic FITS
def card(key: str, value, comment: str = "") -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, int):
        v = f"{value:>20d}"
    elif isinstance(value, float):
        v = f"{value!r:>20}"
    else:
        v = f"'{value:<8}'"
    text = f"{key:<8}= {v}"
    if comment:
        text += f" / {comment}"
    return text.ljust(80)[:80].encode("ascii")


def header_bytes(cards: list[bytes]) -> bytes:
    raw = b"".join(cards) + b"END".ljust(80)
    return raw + b" " * (-len(raw) % 2880)


def synthetic_fits(rng: random.Random, overrides: dict | None = None,
                   license_comment: str = "CC0 1.0") -> tuple[bytes, bytes]:
    r = 1900.0
    c = 2047.5
    tiles = []
    frame = array("i")
    for y in range(N):
        dy = y - c
        row = [IMIN] * N
        if y % 512 == 7 and abs(dy) < r:           # a handful of disk rows keeps the test fast
            half = math.sqrt(r * r - dy * dy)
            for x in range(int(c - half) + 1, int(c + half) + 1):
                row[x] = int(rng.gauss(0, 9000))
            row[int(c)] = 250000
        frame.extend(row)
        tiles.append(rcomp_int(row)[0])
    heap = b"".join(tiles)
    desc = b""
    off = 0
    for t in tiles:
        desc += struct.pack(">ii", len(t), off)
        off += len(t)
    data = desc + heap
    data += b"\0" * (-len(data) % 2880)
    cards = {
        "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": N,
        "PCOUNT": len(heap), "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
        "TFORM1": f"1PB({max(len(t) for t in tiles)})",
        "ZIMAGE": True, "ZSIMPLE": True, "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N,
        "ZTILE1": N, "ZTILE2": 1, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
        "ZNAME2": "BYTEPIX", "ZVAL2": 4, "T_OBS": "2015.01.01_00:00:00.000_TAI",
        "T_REC": "2015.01.01_00:00:00.000_TAI", "FILENAME": "synthetic.fits", "CADENCE": 720.0,
        "TELESCOP": "SDO/HMI", "INSTRUME": "HMI_SIDE1", "CONTENT": "HMI vector component Br",
        "WAVELNTH": 6173.0, "QUALITY": 0, "QUAL_ME": 0, "BUNIT": "Mx/cm^2",
        "CTYPE1": "HPLN-TAN", "CTYPE2": "HPLT-TAN", "CRPIX1": 2048.5, "CRPIX2": 2048.5,
        "CDELT1": 0.5, "CDELT2": 0.5, "CROTA2": 0.0, "RSUN_OBS": 950.0,
        "DATAMIN": -300.0, "DATAMAX": 2500.0, "DATAMEDN": 0.0, "INVNPRCS": 11000000,
        "SOURCE": "hmi.B_720s[2015.01.01_00:00:00_TAI]",
        "BLANK": IMIN, "BZERO": 0.0, "BSCALE": 0.01,
        "CHECKSUM": "0000000000000000", "DATASUM": str(hmi_fits.ones_complement_sum(data)),
    }
    cards.update(overrides or {})
    prim = header_bytes([card("SIMPLE", True), card("BITPIX", 16), card("NAXIS", 0), card("EXTEND", True)])
    ext = [card(k, v) for k, v in cards.items() if k not in ("BLANK", "BZERO", "BSCALE", "CHECKSUM", "DATASUM")]
    ext.append(card("LICENSE", "LICENSE", license_comment))
    ext += [card(k, cards[k]) for k in ("BLANK", "BZERO", "BSCALE", "CHECKSUM", "DATASUM")]
    blob = prim + header_bytes(ext) + data
    return blob, frame.tobytes()


def check_fits() -> None:
    blob, want = synthetic_fits(random.Random(7))
    a, _ = hmi_fits.decode_frame(blob)
    b, _ = vfy.decode_frame(blob)
    if a != want or b != want:
        raise SystemExit("selftest: synthetic frame decode mismatch")
    bad_cases = {
        "corrupt DATASUM": ({"DATASUM": "12345"}, "CC0 1.0"),
        "ZBITPIX 16": ({"ZBITPIX": 16}, "CC0 1.0"),
        "Bp component": ({"CONTENT": "HMI vector component Bp"}, "CC0 1.0"),
        "BSCALE 0.1": ({"BSCALE": 0.1}, "CC0 1.0"),
        "LICENSE without CC0": ({}, "unknown"),
    }
    for label, (ov, lic) in bad_cases.items():
        bad, _ = synthetic_fits(random.Random(7), ov, lic)
        for fn in (hmi_fits.decode_frame, vfy.decode_frame):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {fn.__module__}.decode_frame accepted '{label}'")
    print(f"selftest fits ok (synthetic frame decoded identically; {len(bad_cases)} header/checksum violations rejected)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    check_fits()
