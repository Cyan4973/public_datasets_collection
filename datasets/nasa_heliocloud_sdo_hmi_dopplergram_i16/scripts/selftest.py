#!/usr/bin/env python3
"""Synthetic self-test of both RICE_1 decoders and both FITS frame paths.

1. A port of CFITSIO fits_rcomp_short encodes synthetic int16 rows covering
   fs = -1 (constant blocks, e.g. BLANK runs), every fs level 0..13, fs = 14
   (verbatim 16-bit differences) and int16 wraparound (-32768 <-> 32767 jumps);
   hmi_fits.rice_decode_tile and verify.rice_decode_bytewise must both return
   the input exactly and must reject truncated and over-long tiles.
2. A synthetic 4096 x 4096 HMI-like tile-compressed FITS (empty primary HDU,
   RICE_1 BINTABLE with 1PB descriptors, heap, DATASUM) with an off-disk BLANK
   mask and a velocity-like disk is decoded by hmi_fits.decode_frame and
   verify.decode_frame and must match; corrupted DATASUM, a ZBITPIX 32 header,
   CONTENT='MAGNETOGRAM' and a changed BSCALE must be rejected by both.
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


def rcomp_short(values: list[int], nblock: int = 32) -> tuple[bytes, list[int]]:
    """Encode signed int16 values like fits_rcomp_short; return (bytes, fs codes)."""
    fsmax = 14
    bits: list[str] = []
    first = values[0] & 0xFFFF
    seed = bytes([first >> 8, first & 0xFF])
    codes = []
    lastpix = values[0]
    for i in range(0, len(values), nblock):
        block = values[i:i + nblock]
        diffs = []
        pixelsum = 0.0
        for nextpix in block:
            pdiff = (nextpix - lastpix + 0x8000) & 0xFFFF
            pdiff -= 0x8000                       # C short wrap-around
            mapped = ~(pdiff << 1) if pdiff < 0 else (pdiff << 1)
            diffs.append(mapped)
            pixelsum += mapped
            lastpix = nextpix
        n = len(block)
        dpsum = (pixelsum - (n // 2) - 1) / n
        if dpsum < 0:
            dpsum = 0.0
        psum = int(dpsum) >> 1
        fs = 0
        while psum > 0:
            psum >>= 1
            fs += 1
        if fs >= fsmax:
            codes.append(fsmax)
            bits.append(format(fsmax + 1, "04b"))
            bits.extend(format(d, "016b") for d in diffs)
        elif fs == 0 and pixelsum == 0:
            codes.append(-1)
            bits.append("0000")
        else:
            codes.append(fs)
            bits.append(format(fs + 1, "04b"))
            for d in diffs:
                bits.append("0" * (d >> fs) + "1")
                if fs:
                    bits.append(format(d & ((1 << fs) - 1), f"0{fs}b"))
    stream = "".join(bits)
    stream += "0" * (-len(stream) % 8)
    body = int(stream, 2).to_bytes(len(stream) // 8, "big") if stream else b""
    return seed + body, codes


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[-32768] * nx]                                              # all BLANK: fs = -1
    rows.append([4500 + (rng.random() < 0.3) for _ in range(nx)])       # fs 0
    rows.append([rng.randint(4400, 4600) for _ in range(nx)])           # small fs
    rows.append([rng.randint(-32767, 32767) for _ in range(nx)])        # fs 14 verbatim
    disk = []                                                           # blank ends + disk
    for i in range(nx):
        if i < nx // 8 or i >= nx - nx // 8:
            disk.append(-32768)
        else:
            disk.append(int(4400 + 3000 * (i / nx - 0.5) + rng.gauss(0, 300)))
    rows.append(disk)
    rows.append([(-32768 if (i // 32) % 2 else 32767) for i in range(nx)])   # max wrap
    rows.append([(-32768 if i % 2 else 32767) for i in range(nx)])           # wrap every pixel
    graded = []
    for i in range(nx):                                                 # every fs level
        spread = 1 << ((i // 32) % 15)
        graded.append(max(-32768, min(32767, rng.randint(-spread, spread))))
    rows.append(graded)
    return rows


def check_decoders() -> None:
    rng = random.Random(20261210)
    seen = set()
    for nx in (4096, 32, 33, 1, 4097):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_short(row)
            seen.update(codes)
            want = array("h", row)
            a = array("h", hmi_fits.rice_decode_tile(tile, nx).tobytes())
            b = array("h", vfy.rice_decode_bytewise(tile, nx).tobytes())
            if a != want or b != want:
                raise SystemExit(f"selftest: decoder mismatch (nx={nx})")
            for label, bad in (("truncated", tile[:-1]), ("over-long", tile + b"\x00")):
                for fn in (hmi_fits.rice_decode_tile, vfy.rice_decode_bytewise):
                    try:
                        fn(bad, nx)
                    except Exception:
                        continue
                    raise SystemExit(f"selftest: {fn.__name__} accepted a {label} tile (nx={nx})")
    missing = set(range(-1, 15)) - seen
    if missing:
        raise SystemExit(f"selftest: block codes never exercised: {sorted(missing)}")
    print(f"selftest decoders ok block_codes={sorted(seen)}")


# ------------------------------------------------- synthetic FITS
def card(key: str, value) -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, int):
        v = f"{value:>20d}"
    elif isinstance(value, float):
        v = f"{value!r:>20}"
    else:
        v = f"'{value:<8}'"
    return f"{key:<8}= {v}".ljust(80).encode("ascii")


def header_bytes(cards: list[bytes]) -> bytes:
    raw = b"".join(cards) + b"END".ljust(80)
    return raw + b" " * (-len(raw) % 2880)


def synthetic_fits(rng: random.Random, overrides: dict | None = None) -> tuple[bytes, bytes]:
    r = 1890.0
    c = 2047.5
    tiles = []
    frame = array("h")
    valid = 0
    for y in range(N):
        dy = y - c
        row = [-32768] * N
        if y % 512 == 7 and abs(dy) < r:           # a handful of disk rows keeps the test fast
            half = math.sqrt(r * r - dy * dy)
            for x in range(int(c - half) + 1, int(c + half) + 1):
                row[x] = int(4400 + 4000 * (x - c) / r + rng.gauss(0, 330))
                valid += 1
        frame.extend(row)
        tiles.append(rcomp_short(row)[0])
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
        "ZIMAGE": True, "ZSIMPLE": True, "ZBITPIX": 16, "ZNAXIS": 2, "ZNAXIS1": N, "ZNAXIS2": N,
        "ZTILE1": N, "ZTILE2": 1, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
        "ZNAME2": "BYTEPIX", "ZVAL2": 2, "TELESCOP": "SDO/HMI", "INSTRUME": "HMI_SIDE1",
        "WAVELNTH": 6173.0, "FILENAME": "synthetic.fits", "BUNIT": "m/s", "CONTENT": "DOPPLERGRAM",
        "T_OBS": "2013.06.01_00:00:08.000_TAI", "T_REC": "2013.06.01_00:00:00.000_TAI",
        "LICENSE": "CC0-1.0", "PROC_LEV": "level_2HC", "QUALITY": 0,
        "TOTVALS": valid + 10, "DATAVALS": valid, "MISSVALS": 10,
        "DATAMIN": -1000.0, "DATAMAX": 5000.0, "DATAMEDN": 2200.0,
        "CTYPE1": "HPLN-TAN", "CTYPE2": "HPLT-TAN", "CRPIX1": 2048.5, "CRPIX2": 2048.5,
        "CDELT1": 0.5, "CDELT2": 0.5, "CROTA2": 0.0, "OBS_VR": 2000.0, "RSUN_OBS": 945.0,
        "CADENCE": 720.0, "BLANK": -32768, "BZERO": 0.0, "BSCALE": 0.5,
        "CHECKSUM": "0000000000000000", "DATASUM": str(hmi_fits.ones_complement_sum(data)),
    }
    cards.update(overrides or {})
    prim = header_bytes([card("SIMPLE", True), card("BITPIX", 16), card("NAXIS", 0), card("EXTEND", True)])
    ext_cards = [card(k, v) for k, v in cards.items()] + [card("LICENSE", "LICENSE")]
    blob = prim + header_bytes(ext_cards) + data
    return blob, frame.tobytes() if sys.byteorder == "little" else b""


def check_fits() -> None:
    rng = random.Random(7)
    blob, want = synthetic_fits(rng)
    a, table, dups = hmi_fits.decode_frame(blob)
    b, _ = vfy.decode_frame(blob)
    if a != want or b != want:
        raise SystemExit("selftest: synthetic frame decode mismatch")
    if dups != [("LICENSE", "LICENSE")]:
        raise SystemExit(f"selftest: duplicate keyword handling {dups}")
    bad_cases = {
        "corrupt DATASUM": {"DATASUM": "12345"},
        "ZBITPIX 32": {"ZBITPIX": 32},
        "magnetogram": {"CONTENT": "MAGNETOGRAM"},
        "BSCALE 1": {"BSCALE": 1.0},
        "QUALITY": {"QUALITY": 1024},
    }
    for label, ov in bad_cases.items():
        bad, _ = synthetic_fits(random.Random(7), ov)
        for fn in (hmi_fits.decode_frame, vfy.decode_frame):
            try:
                fn(bad)
            except Exception:
                continue
            if label == "QUALITY" and fn is hmi_fits.decode_frame:
                continue  # QUALITY is enforced by check_payload/build, not by the decoder
            raise SystemExit(f"selftest: {fn.__module__}.decode_frame accepted '{label}'")
    print("selftest fits ok (synthetic frame decoded identically; 5 header/checksum violations rejected)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    check_fits()
