#!/usr/bin/env python3
"""Synthetic self-test of both RICE_1 BYTEPIX=1 decoders and both FITS paths.

1. A port of CFITSIO fits_rcomp_byte encodes synthetic byte rows covering
   fs = -1 (constant blocks), every fs level 0..5, fs = 6 (verbatim 8-bit
   differences), mod-256 wraparound and rows whose final block is shorter
   than 32 pixels. hmi_fits.rice_decode_tile and verify.rice_decode_bytewise
   must both return the input exactly and reject truncated / over-long tiles.
2. Synthetic full-disk-like tile-compressed FITS images (empty primary HDU,
   RICE_1 BINTABLE with 1PB descriptors, one tile per row, heap, DATASUM,
   valid CHECKSUM, BZERO -128, BLANK 0): a disc of on-disk codes (confid_map
   0..3 clustered, rare 4/5; disambig 3-bit words with 0/7 strong-field
   clusters) surrounded by the off-disk code (6 / 0). Both decoders must
   reproduce the image; check_payload-style code and corner checks must pass;
   corrupted DATASUM / CHECKSUM, ZBITPIX 16, BZERO 0, NAXIS2 != ZNAXIS2 and
   ZTILE2 = 2 must be rejected by both decoders.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hmi_fits  # noqa: E402
import verify as vfy  # noqa: E402


def rcomp_byte(values: list[int], nblock: int = 32) -> tuple[bytes, list[int]]:
    """Encode stored bytes (0..255) like CFITSIO fits_rcomp_byte; return (bytes, fs codes)."""
    fsbits, fsmax, bbits = 3, 6, 8
    bits: list[str] = [format(values[0] & 0xFF, "08b")]
    codes = []
    lastpix = values[0] & 0xFF
    for i in range(0, len(values), nblock):
        block = values[i:i + nblock]
        diffs = []
        pixelsum = 0.0
        for nextpix in block:
            pdiff = ((nextpix - lastpix + 128) & 0xFF) - 128          # signed char wraparound
            mapped = ~(pdiff << 1) if pdiff < 0 else (pdiff << 1)
            diffs.append(mapped)
            pixelsum += mapped
            lastpix = nextpix & 0xFF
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
    return int(stream, 2).to_bytes(len(stream) // 8, "big"), codes


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[134] * nx]                                                     # constant confid 6: fs -1
    rows.append([128 + (rng.random() < 0.05) * 7 for _ in range(nx)])      # sparse disambig 7
    rows.append([128 + rng.randint(0, 7) for _ in range(nx)])               # random 3-bit words
    rows.append([128 + rng.choice((0, 1, 1, 1, 2, 3)) for _ in range(nx)])  # confid on-disk mix
    rows.append([rng.randint(0, 255) for _ in range(nx)])                   # fs 6 verbatim
    rows.append([(0 if (i // 32) % 2 else 255) for i in range(nx)])         # block-wise wrap
    rows.append([(0 if i % 2 else 255) for i in range(nx)])                 # wrap every pixel
    rows.append([(128 if i % 2 else 0) for i in range(nx)])                 # pdiff = -128 / +128
    graded = []
    for i in range(nx):                                                     # every fs level
        spread = 1 << ((i // 32) % 8)
        graded.append(rng.randint(0, spread - 1) & 0xFF)
    rows.append(graded)
    return rows


def check_decoders() -> None:
    rng = random.Random(20261221)
    seen = set()
    short_tail = 0
    for nx in (4096, 32, 33, 31, 1, 1001, 64):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_byte(row)
            seen.update(codes)
            if nx % 32:
                short_tail += 1
            want = bytes(row)
            a = hmi_fits.rice_decode_tile(tile, nx)
            b = bytes(vfy.rice_decode_bytewise(tile, nx))
            if a != want or b != want:
                raise SystemExit(f"selftest: decoder mismatch (nx={nx}) codes={codes[:8]}")
            for label, bad in (("truncated", tile[:-1]), ("over-long", tile + b"\x00")):
                for fn in (hmi_fits.rice_decode_tile, vfy.rice_decode_bytewise):
                    try:
                        fn(bad, nx)
                    except Exception:
                        continue
                    raise SystemExit(f"selftest: {fn.__name__} accepted a {label} tile (nx={nx})")
    missing = set(range(-1, 7)) - seen
    if missing:
        raise SystemExit(f"selftest: block codes never exercised: {sorted(missing)}")
    print(f"selftest decoders ok block_codes={sorted(seen)} rows_with_short_final_block={short_tail}")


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


def encode_checksum(value: int) -> str:
    """FITS checksum ASCII encoding (Seaman et al.) of a 32-bit complement value."""
    exclude = set(b":;<=>?@[\\]^_`")
    asc = [0] * 16
    for i in range(4):
        byte = (value >> (24 - 8 * i)) & 0xFF
        quotient, remainder = byte // 4 + 0x30, byte % 4
        ch = [quotient] * 4
        ch[0] += remainder
        changed = True
        while changed:
            changed = False
            for j in (0, 2):
                if ch[j] in exclude or ch[j + 1] in exclude:
                    ch[j] += 1
                    ch[j + 1] -= 1
                    changed = True
        for j in range(4):
            asc[4 * j + i] = ch[j]
    return bytes(asc[15:] + asc[:15]).decode("ascii")


def synthetic_image(rng: random.Random, seg: str, nx: int, ny: int) -> list[list[int]]:
    """Physical codes of a synthetic full-disk map: disc of on-disk codes, off-disk code outside."""
    cx, cy, rad = nx / 2, ny / 2, 0.46 * min(nx, ny)
    img = []
    for y in range(ny):
        row = []
        for x in range(nx):
            r2 = (x - cx) ** 2 + (y - cy) ** 2
            if r2 >= rad * rad:
                row.append(hmi_fits.OFF_DISK_CODE[seg])
                continue
            strong = ((x - 0.4 * nx) ** 2 + (y - 0.55 * ny) ** 2) < (0.08 * nx) ** 2
            if seg == "confid_map":
                v = 0 if strong else rng.choice((0, 1, 1, 1, 2, 2, 3))
                if rng.random() < 0.002:
                    v = rng.choice((4, 5))
            else:
                v = rng.choice((0, 7)) if strong else rng.randint(0, 7)
            row.append(v)
        img.append(row)
    return img


def synthetic_segment(rng: random.Random, seg: str, nx: int, ny: int, overrides: dict | None = None,
                      tile_rows: int = 1) -> tuple[bytes, bytes]:
    stored = bytearray()
    tiles = []
    for prow in synthetic_image(rng, seg, nx, ny):
        row = [v + 128 for v in prow]
        stored.extend(row)
        tiles.append(rcomp_byte(row)[0])
    heap = b"".join(tiles)
    desc = b""
    off = 0
    for t in tiles:
        desc += struct.pack(">ii", len(t), off)
        off += len(t)
    data = desc + heap
    data += b"\0" * (-len(data) % 2880)
    cards = {
        "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": ny,
        "PCOUNT": len(heap), "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
        "TFORM1": f"1PB({max(len(t) for t in tiles)})",
        "ZIMAGE": True, "ZSIMPLE": True, "ZBITPIX": 8, "ZNAXIS": 2, "ZNAXIS1": nx, "ZNAXIS2": ny,
        "ZTILE1": nx, "ZTILE2": tile_rows, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
        "ZNAME2": "BYTEPIX", "ZVAL2": 1, "BZERO": -128, "BSCALE": 1, "BLANK": 0,
        "CHECKSUM": "0000000000000000", "DATASUM": str(hmi_fits.ones_complement_sum(data)),
    }
    corrupt_checksum = bool(overrides and overrides.pop("_corrupt_checksum", False))
    cards.update(overrides or {})
    prim = header_bytes([card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True)])
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    total = hmi_fits.ones_complement_sum(ext + data)
    cards["CHECKSUM"] = encode_checksum((~total) & 0xFFFFFFFF)
    if corrupt_checksum:
        cards["CHECKSUM"] = ("A" if cards["CHECKSUM"][0] != "A" else "B") + cards["CHECKSUM"][1:]
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    return prim + ext + data, bytes(stored)


def check_fits() -> None:
    for seg, nx, ny in (("confid_map", 97, 81), ("disambig", 128, 77), ("disambig", 33, 40)):
        blob, want = synthetic_segment(random.Random(nx), seg, nx, ny)
        a, ax, ay, _ = hmi_fits.decode_segment(blob)
        b, bx, by = vfy.decode_segment(blob)
        if a != want or b != want or (ax, ay) != (nx, ny) or (bx, by) != (nx, ny):
            raise SystemExit(f"selftest: synthetic {seg} decode mismatch")
        phys = set(hmi_fits.physical_histogram(a))
        if not phys <= set(hmi_fits.SEGMENT_CODES[seg]):
            raise SystemExit(f"selftest: synthetic {seg} codes {phys}")
        values = hmi_fits.to_physical_u8(a)
        if hmi_fits.corner_values(values, nx, ny) != {hmi_fits.OFF_DISK_CODE[seg]}:
            raise SystemExit(f"selftest: synthetic {seg} corner codes")
        if values != bytes(v - 128 for v in want):
            raise SystemExit(f"selftest: synthetic {seg} physical mapping")
    bad_cases = {
        "corrupt DATASUM": {"DATASUM": "12345"},
        "corrupt CHECKSUM": {"_corrupt_checksum": True},
        "ZBITPIX 16": {"ZBITPIX": 16},
        "BZERO 0": {"BZERO": 0},
        "NAXIS2 != ZNAXIS2": {"ZNAXIS2": 40},
        "ZTILE2 2": {"ZTILE2": 2},
    }
    for label, ov in bad_cases.items():
        bad, _ = synthetic_segment(random.Random(3), "confid_map", 75, 41, dict(ov))
        for fn in (hmi_fits.decode_segment, vfy.decode_segment):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {fn.__module__}.decode_segment accepted '{label}'")
    print(f"selftest fits ok (3 synthetic full-disk-like segments decoded identically; "
          f"{len(bad_cases)} header/checksum violations rejected)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    check_fits()
