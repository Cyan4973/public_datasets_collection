#!/usr/bin/env python3
"""Synthetic self-test of both 32-bit RICE_1 decoders, both FITS paths and the word checks.

1. A port of CFITSIO fits_rcomp (int / 4-byte pixels: fsbits 5, fsmax 25,
   bbits 32) encodes synthetic rows covering fs = -1 (constant blocks, e.g.
   0x80000000 off-limb runs), every fs level 0..24, fs = 25 (verbatim 32-bit
   differences, the path taken by info_map flag jumps such as 0x00000001 ->
   0x40000001 -> 0x80000000) and int32 wraparound; hmi_fits.rice_decode_tile and
   verify.rice_decode_bytewise must both return the input exactly and must
   reject truncated and over-long tiles.
2. A synthetic 4096 x 4096 info_map-like tile-compressed FITS (empty primary
   HDU, RICE_1 BINTABLE with 1PB descriptors, heap, DATASUM and a real FITS
   ASCII CHECKSUM) with a 0x80000000 off-limb mask and salt-and-pepper flag
   words on the disk is decoded by hmi_fits.decode_words and verify.decode_frame
   and must match; a corrupted DATASUM, a corrupted CHECKSUM, ZBITPIX 16, a BZERO
   card and a changed BLANK must be rejected by both.
3. hmi_fits.word_stats / word_problems accept the clean synthetic image and
   reject versions with a non-missing pixel beyond the limb, an undocumented
   bit, bit 31 combined with another bit, disambiguation class 2, and a
   missing pixel block inside the disk.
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
M = 0x80000000
GEOM = (2040.5, 2050.25, 0.504, 960.4)   # CRPIX1, CRPIX2, CDELT1, RSUN_OBS -> R = 1905.56 px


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


WORDS = (0x40000001, 0x50000001, 0x00000001, 0x10000001, 0x60000001, 0x00000003, 0x70000001,
         0x40000003, 0x00000007, 0x10000003, 0x40000000, 0x00000000, 0x02000000, 0x42000001)
WEIGHTS = (31, 15, 11, 5, 1.2, 1.0, 0.6, 0.5, 0.4, 0.3, 0.3, 0.2, 0.05, 0.05)


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[M] * nx]                                                   # all missing: fs = -1
    rows.append([1200 + (rng.random() < 0.3) for _ in range(nx)])       # fs 0
    rows.append([rng.randint(0, 120) for _ in range(nx)])               # small fs
    rows.append([rng.randint(0, 0xFFFFFFFF) for _ in range(nx)])        # fs 25 verbatim
    rows.append([M if (i < nx // 8 or i >= nx - nx // 8) else rng.choices(WORDS, WEIGHTS)[0]
                 for i in range(nx)])                                   # info_map-like row
    rows.append([(M if (i // 32) % 2 else 0x7FFFFFFF) for i in range(nx)])  # max wrap per block
    rows.append([(M if i % 2 else 0x7FFFFFFF) for i in range(nx)])           # wrap every pixel
    rows.append([rng.randint(0, 1 << ((i // 32) % 32)) for i in range(nx)])  # every fs level
    return rows


def check_decoders() -> None:
    rng = random.Random(20261222)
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


def synthetic_image(rng: random.Random) -> array:
    cx, cy = GEOM[0] - 1, GEOM[1] - 1
    R = GEOM[3] / GEOM[2]
    out = array("I")
    for y in range(N):
        dy = y - cy
        if abs(dy) >= R:
            out.extend(array("I", [M]) * N)
            continue
        h = math.sqrt(R * R - dy * dy)
        a, b = math.floor(cx - h) + 1, math.ceil(cx + h)       # pixels strictly inside the limb
        a, b = max(0, a), min(N, b)
        disk = rng.choices(WORDS, WEIGHTS, k=b - a) if y % 97 == 5 else [0x40000001] * (b - a)
        out.extend(array("I", [M]) * a)
        out.extend(array("I", disk))
        out.extend(array("I", [M]) * (N - b))
    return out


def synthetic_fits(img: array, overrides: dict | None = None, corrupt_checksum: bool = False) -> bytes:
    tiles = [rcomp_int(list(img[y * N:(y + 1) * N]))[0] for y in range(N)]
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
        "ZNAME2": "BYTEPIX", "ZVAL2": 4, "BLANK": IMIN,
        "CHECKSUM": "0000000000000000", "DATASUM": str(hmi_fits.ones_complement_sum(data)),
    }
    cards.update(overrides or {})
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
    blob = synthetic_fits(img)
    if hmi_fits.ones_complement_sum(blob[2880:]) != 0xFFFFFFFF:
        raise SystemExit("selftest: synthetic CHECKSUM encoding is wrong")
    a, _ = hmi_fits.decode_words(blob)
    b, _ = vfy.decode_frame(blob)
    if a != img or b != hmi_fits.to_le_bytes(img):
        raise SystemExit("selftest: synthetic frame decode mismatch")
    bad_cases = {
        "corrupt DATASUM": ({"DATASUM": "12345"}, False),
        "corrupt CHECKSUM": ({}, True),
        "ZBITPIX 16": ({"ZBITPIX": 16}, False),
        "BZERO card": ({"BZERO": 2147483648}, False),
        "BLANK 0": ({"BLANK": 0}, False),
    }
    for label, (ov, cc) in bad_cases.items():
        bad = synthetic_fits(img, ov, cc)
        for fn in (hmi_fits.decode_words, vfy.decode_frame):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {fn.__module__}.{fn.__name__} accepted '{label}'")
    print(f"selftest fits ok (synthetic frame decoded identically; {len(bad_cases)} header/checksum violations rejected)")


def check_word_rules(img: array) -> None:
    st = hmi_fits.word_stats(img, *GEOM)
    probs = hmi_fits.word_problems(st)
    if probs:
        raise SystemExit(f"selftest: clean synthetic image rejected: {probs}")
    cy = int(GEOM[1] - 1)
    row0 = cy * N
    # the pixel of the centre row 1.5 px inside the left limb: a legal limb-tagged location
    R = GEOM[3] / GEOM[2]
    limb_x = math.ceil(GEOM[0] - 1 - R + 1.5)
    ok = array("I", img)
    ok[row0 + limb_x] = 0x80000001
    ok[row0 + limb_x + 1] = 0x80000003
    ring = {}
    for k in range(1200):   # 1200 distinct pixels ~1.5 px inside the limb (only the count is illegal)
        a = 2 * math.pi * k / 1200
        x = round(GEOM[0] - 1 + (R - 1.5) * math.cos(a))
        y = round(GEOM[1] - 1 + (R - 1.5) * math.sin(a))
        ring[y * N + x] = 0x80000001
    ring_edits = sorted(ring.items())
    if len(ring_edits) <= hmi_fits.MAX_LIMB_TAGGED:
        raise SystemExit("selftest: ring construction failed")
    st_ok = hmi_fits.word_stats(ok, *GEOM)
    if hmi_fits.word_problems(st_ok) or st_ok["limb_tagged"] != 2:
        raise SystemExit(f"selftest: legal limb-tagged words rejected: {hmi_fits.word_problems(st_ok)}")
    corruptions = {
        "non-missing beyond limb": [(10 + 5 * N, 0x40000001)],
        "undocumented bit": [(row0 + 2040, 0x40000101)],
        "bit 31 combined (disk centre)": [(row0 + 2040, 0x80000001)],
        "bit 31 combined with a weak-signal flag": [(row0 + limb_x, 0xC0000001)],
        "bit 31 combined with class 2": [(row0 + limb_x, 0x80000002)],
        "limb-tagged word off-limb": [(row0 + limb_x - 6, 0x80000001)],
        "too many limb-tagged words": ring_edits,
        "disambiguation class 2": [(row0 + 2040, 0x40000002)],
        "missing block inside disk": [(row0 + x + dy * N, M) for dy in range(0, 120) for x in range(1500, 1700)],
    }
    for label, edits in corruptions.items():
        bad = array("I", img)
        for i, v in edits:
            bad[i] = v
        if not hmi_fits.word_problems(hmi_fits.word_stats(bad, *GEOM)):
            raise SystemExit(f"selftest: word rules accepted '{label}'")
    print(f"selftest word rules ok (clean image accepted, {len(corruptions)} corruptions rejected)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    image = synthetic_image(random.Random(7))
    check_word_rules(image)
    check_fits(image)
