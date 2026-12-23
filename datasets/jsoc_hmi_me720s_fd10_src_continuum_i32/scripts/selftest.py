#!/usr/bin/env python3
"""Synthetic self-test of both 32-bit RICE_1 decoders, both FITS paths and the code checks.

1. A port of CFITSIO fits_rcomp (int / 4-byte pixels: fsbits 5, fsmax 25,
   bbits 32) encodes synthetic rows covering fs = -1 (constant blocks, e.g. the
   BLANK off-limb runs), every fs level 0..24, fs = 25 (verbatim 32-bit
   differences, the path taken at the BLANK -> on-disk jump at the limb) and
   int32 wraparound; hmi_fits.rice_decode_tile and verify.rice_decode_bytewise
   must both return the input exactly and must reject truncated and over-long
   tiles.
2. A synthetic 4096 x 4096 src_continuum-like tile-compressed FITS (empty
   primary HDU, RICE_1 BINTABLE with 1PB descriptors, heap, BSCALE 0.1, BZERO 0,
   BLANK INT_MIN, DATASUM and a real FITS ASCII CHECKSUM) with a BLANK off-limb
   mask and limb-darkened positive codes on the disk is decoded by
   hmi_fits.decode_codes and verify.decode_frame and must match; a corrupted
   DATASUM, a corrupted CHECKSUM, ZBITPIX 16, BSCALE 1, BZERO 32768, a missing
   BSCALE and a changed BLANK must be rejected by both.
3. hmi_fits.code_stats / code_problems accept the clean synthetic image and
   reject versions with a non-BLANK pixel beyond the limb, a BLANK block inside
   the disk, a block of negative codes, a constant disk, a disk of small
   (< 65536) codes, and a valid count that disagrees with INVNPRCS.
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
IMIN = -2147483648
GEOM = (2040.5, 2050.25, 0.504, 958.4)   # CRPIX1, CRPIX2, CDELT1, RSUN_OBS -> R = 1901.59 px


def rcomp_int(values: list[int], nblock: int = 32) -> tuple[bytes, list[int]]:
    """Encode int32 values (signed or unsigned 32-bit) like CFITSIO fits_rcomp; return (bytes, fs codes)."""
    fsbits, fsmax, bbits = 5, 25, 32
    values = [((v + 0x80000000) & 0xFFFFFFFF) - 0x80000000 for v in values]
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
    rows.append([120000 + (rng.random() < 0.3) for _ in range(nx)])     # fs 0
    rows.append([rng.randint(20000, 260000) for _ in range(nx)])        # src_continuum-like noise
    rows.append([rng.randint(IMIN, 2147483647) for _ in range(nx)])     # fs 25 verbatim
    rows.append([IMIN if (i < nx // 8 or i >= nx - nx // 8) else rng.randint(30000, 250000)
                 for i in range(nx)])                                   # limb row: BLANK | disk | BLANK
    rows.append([(IMIN if (i // 32) % 2 else 2147483647) for i in range(nx)])  # max wrap per block
    rows.append([(IMIN if i % 2 else 2147483647) for i in range(nx)])          # wrap every pixel
    rows.append([rng.randint(0, 1 << ((i // 32) % 32)) for i in range(nx)])    # every fs level
    return rows


def check_decoders() -> None:
    rng = random.Random(20261223)
    seen = set()
    for nx in (4096, 32, 33, 1, 4097):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_int(row)
            seen.update(codes)
            want = array("I", [v & 0xFFFFFFFF for v in row])
            a = hmi_fits.rice_decode_tile(tile, nx)
            b = vfy.rice_decode_bytewise(tile, nx)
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
def card(key: str, value) -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, int):
        v = f"{value:>20d}"
    elif isinstance(value, float):
        v = f"{value!r:>20}"
    else:
        v = f"'{value:<8}'"
    return f"{key:<8}= {v}".ljust(80)[:80].encode("ascii")


def header_bytes(cards: list[bytes]) -> bytes:
    raw = b"".join(cards) + b"END".ljust(80)
    return raw + b" " * (-len(raw) % 2880)


def checksum_encode(total: int) -> str:
    """FITS ASCII encoding of the one's complement of `total` (CFITSIO ffesum, complement=1)."""
    value = (~total) & 0xFFFFFFFF
    exclude = (0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60)
    asc = [0] * 16
    for i in range(4):
        byte = (value >> (24 - 8 * i)) & 0xFF
        q, r = byte // 4 + 0x30, byte % 4
        ch = [q + r, q, q, q]
        check = True
        while check:
            check = False
            for k in exclude:
                for j in (0, 2):
                    if ch[j] == k or ch[j + 1] == k:
                        ch[j] += 1
                        ch[j + 1] -= 1
                        check = True
        for j in range(4):
            asc[4 * j + i] = ch[j]
    return "".join(chr(asc[(i + 15) % 16]) for i in range(16))


def disk_value(x: int, y: int, cx: float, cy: float, R: float) -> int:
    """Piecewise-constant (64-px steps) limb-darkened code ~ 0.1 DN/s units: cheap to Rice-encode."""
    xs = (x // 64) * 64 + 32
    r2 = ((xs - cx) ** 2 + (y - cy) ** 2) / (R * R)
    mu = math.sqrt(max(0.0, 1.0 - min(r2, 1.0)))
    return 30000 + int(150000 * mu) + (y % 97)


def synthetic_image() -> array:
    cx, cy = GEOM[0] - 1, GEOM[1] - 1
    R = GEOM[3] / GEOM[2]
    out = array("i")
    for y in range(N):
        dy = y - cy
        if abs(dy) >= R:
            out.extend(array("i", [IMIN]) * N)
            continue
        h = math.sqrt(R * R - dy * dy)
        a, b = math.floor(cx - h) + 1, math.ceil(cx + h)       # pixels strictly inside the limb
        a, b = max(0, a), min(N, b)
        out.extend(array("i", [IMIN]) * a)
        out.extend(array("i", [disk_value(x, y, cx, cy, R) for x in range(a, b)]))
        out.extend(array("i", [IMIN]) * (N - b))
    return out


def encode_tiles(img: array) -> list[bytes]:
    return [rcomp_int(list(img[y * N:(y + 1) * N]))[0] for y in range(N)]


def synthetic_fits(tiles: list[bytes], overrides: dict | None = None, corrupt_checksum: bool = False,
                   drop: tuple = ()) -> bytes:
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
        "ZNAME2": "BYTEPIX", "ZVAL2": 4, "BLANK": IMIN, "BZERO": 0.0, "BSCALE": 0.1,
        "CHECKSUM": "0000000000000000", "DATASUM": str(hmi_fits.ones_complement_sum(data)),
    }
    cards.update(overrides or {})
    for k in drop:
        cards.pop(k, None)
    prim = header_bytes([card("SIMPLE", True), card("BITPIX", 16), card("NAXIS", 0), card("EXTEND", True)])
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    total = hmi_fits.ones_complement_sum(ext + data)
    enc = checksum_encode(total)
    if corrupt_checksum:
        enc = enc[:-1] + ("A" if enc[-1] != "A" else "B")
    cards["CHECKSUM"] = enc
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    return prim + ext + data


def check_fits(img: array) -> None:
    tiles = encode_tiles(img)
    blob = synthetic_fits(tiles)
    if hmi_fits.ones_complement_sum(blob[2880:]) != 0xFFFFFFFF:
        raise SystemExit("selftest: synthetic CHECKSUM encoding is wrong")
    a, _ = hmi_fits.decode_codes(blob)
    b, _ = vfy.decode_frame(blob)
    if a != img or b != hmi_fits.to_le_bytes(img):
        raise SystemExit("selftest: synthetic frame decode mismatch")
    bad_cases = {
        "corrupt DATASUM": ({"DATASUM": "12345"}, False, ()),
        "corrupt CHECKSUM": ({}, True, ()),
        "ZBITPIX 16": ({"ZBITPIX": 16}, False, ()),
        "BSCALE 1": ({"BSCALE": 1.0}, False, ()),
        "BZERO 32768": ({"BZERO": 32768.0}, False, ()),
        "BSCALE missing": ({}, False, ("BSCALE",)),
        "BLANK 0": ({"BLANK": 0}, False, ()),
    }
    for label, (ov, cc, drop) in bad_cases.items():
        bad = synthetic_fits(tiles, ov, cc, drop)
        for fn in (hmi_fits.decode_codes, vfy.decode_frame):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {fn.__module__}.{fn.__name__} accepted '{label}'")
    print(f"selftest fits ok (synthetic frame decoded identically; {len(bad_cases)} header/checksum violations rejected)")


def check_code_rules(img: array) -> None:
    st = hmi_fits.code_stats(img, *GEOM)
    probs = hmi_fits.code_problems(st, st["valid"])
    if probs:
        raise SystemExit(f"selftest: clean synthetic image rejected: {probs}")
    if st["min"] <= 0 or st["blank"] + st["valid"] != N * N:
        raise SystemExit("selftest: clean synthetic stats inconsistent")
    cy = int(GEOM[1] - 1)
    row0 = cy * N
    disk = [i for i in range(N * N) if img[i] != IMIN]
    corruptions = {
        "non-BLANK beyond limb": ([(10 + 5 * N, 100000)], None),
        "BLANK block inside disk": ([(row0 + x + dy * N, IMIN) for dy in range(0, 120) for x in range(1500, 1700)], None),
        "negative code block": ([(row0 + x + dy * N, -5) for dy in range(0, 120) for x in range(1500, 1700)], None),
        "constant disk": ([(i, 120000) for i in disk], None),
        "small codes only": ([(i, img[i] % 60000 + 1) for i in disk], None),
        "INVNPRCS mismatch": ([], st["valid"] + 50000),
    }
    for label, (edits, invn) in corruptions.items():
        bad = array("i", img)
        for i, v in edits:
            bad[i] = v
        bst = hmi_fits.code_stats(bad, *GEOM)
        if not hmi_fits.code_problems(bst, bst["valid"] if invn is None else invn):
            raise SystemExit(f"selftest: code rules accepted '{label}'")
    print(f"selftest code rules ok (clean image accepted, {len(corruptions)} corruptions rejected)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    image = synthetic_image()
    check_code_rules(image)
    check_fits(image)
