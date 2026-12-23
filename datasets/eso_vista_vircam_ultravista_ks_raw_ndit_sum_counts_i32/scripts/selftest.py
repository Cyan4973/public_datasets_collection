#!/usr/bin/env python3
"""Synthetic self-test of both RICE_1 decoders and both FITS paths (run by build.sh).

1. A port of CFITSIO fits_rcomp (32-bit ints: FSBITS 5, FSMAX 25, BBITS 32)
   encodes synthetic int32 rows covering fs = -1 (constant blocks), fs = 0,
   small and large fs, fs = 25 (verbatim differences), 32-bit wraparound,
   negative values, VIRCAM-like sky rows (~1e5 with Poisson-like noise,
   negative and zero bad-pixel codes, saturated stars ~2e5) and short final
   blocks. vircam_fits.rice_decode_tile and verify.rdecomp must both return
   the input exactly and reject truncated / over-long tiles.
2. A synthetic raw-VIRCAM-like prefix (primary HDU with ESO HIERARCH cards +
   a 2048x2048 RICE_1 DET1.CHIP1 BINTABLE with descriptors, heap, DATASUM,
   ZDATASUM and a valid CHECKSUM) is decoded by vircam_fits.decode_chip1 and by
   the verify.py primitives (cards_of, regime, csum, rdecomp) identically;
   13 off-regime mutations must be rejected by both paths.
"""

from __future__ import annotations

import random
import struct
import sys
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vircam_fits as vf  # noqa: E402
import verify as vfy  # noqa: E402

M32 = 0xFFFFFFFF
N = 2048
DP = "VCAM.2015-03-10T01:55:09.802"


def s32(v: int) -> int:
    v &= M32
    return v - (1 << 32) if v & 0x80000000 else v


def rcomp_int(values: list[int], nblock: int = 32) -> tuple[bytes, list[int]]:
    """Encode int32 values like CFITSIO fits_rcomp; return (bytes, fs codes)."""
    fsbits, fsmax, bbits = 5, 25, 32
    bits: list[str] = [format(values[0] & M32, "032b")]
    codes = []
    lastpix = values[0]
    for i in range(0, len(values), nblock):
        block = values[i:i + nblock]
        diffs = []
        pixelsum = 0.0
        for nextpix in block:
            pdiff = s32(nextpix - lastpix)
            mapped = (~(pdiff << 1)) & M32 if pdiff < 0 else (pdiff << 1) & M32
            diffs.append(mapped)
            pixelsum += mapped
            lastpix = nextpix
        n = len(block)
        dpsum = (pixelsum - (n // 2) - 1) / n
        if dpsum < 0:
            dpsum = 0.0
        psum = (int(dpsum) & M32) >> 1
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


def sky_row(rng: random.Random, nx: int) -> list[int]:
    level = rng.randint(60000, 130000)
    row = [level + int(rng.gauss(0, 300)) for _ in range(nx)]
    for _ in range(nx // 50):
        row[rng.randrange(nx)] = rng.choice((0, -rng.randint(1, 25000), rng.randint(150000, 201000)))
    return row


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[123456] * nx, [-5] * nx, [rng.randint(0, 1) for _ in range(nx)],
            [rng.randint(-3, 3) for _ in range(nx)],
            [rng.randint(-2**31, 2**31 - 1) for _ in range(nx)],
            [(-2**31 if i % 2 else 2**31 - 1) for i in range(nx)],
            [(-2**31 if (i // 32) % 2 else 2**31 - 1) for i in range(nx)],
            sky_row(rng, nx)]
    graded = []
    for i in range(nx):
        spread = 1 << ((i // 32) % 31)
        graded.append(rng.randint(-spread, spread))
    rows.append(graded)
    return rows


def check_decoders() -> None:
    rng = random.Random(20261223)
    seen = set()
    for nx in (1, 31, 32, 33, 1001, 2048):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_int(row)
            seen.update(codes)
            a = list(vf.rice_decode_tile(tile, nx))
            b = [s32(v) for v in vfy.rdecomp(tile, nx)]
            if a != row or b != row:
                raise SystemExit(f"selftest: decoder mismatch (nx={nx}) codes={codes[:8]}")
            for label, bad in (("truncated", tile[:-1]), ("over-long", tile + b"\x00")):
                for fn in (vf.rice_decode_tile, vfy.rdecomp):
                    try:
                        fn(bad, nx)
                    except Exception:
                        continue
                    raise SystemExit(f"selftest: {fn.__module__}.{fn.__name__} accepted a {label} tile (nx={nx})")
    need = {-1, 0, 1, 5, 10, 15, 20, 24, 25}
    if not need <= seen:
        raise SystemExit(f"selftest: block codes never exercised: {sorted(need - seen)}")
    print(f"selftest decoders ok block_codes={sorted(seen)}")


# ------------------------------------------------- synthetic FITS
def card(key: str, value) -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, int):
        v = f"{value:>20d}"
    elif isinstance(value, float):
        v = f"{value:>20.7f}"
    else:
        v = f"'{value:<8}'"
    if " " in key or len(key) > 8:
        return f"HIERARCH {key} = {v.strip()} / synthetic".ljust(80)[:80].encode("ascii")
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


_ROW_CACHE: list = []


def row_pool() -> list:
    if not _ROW_CACHE:
        rng = random.Random(7)
        for k in range(24):
            row = sky_row(rng, N) if k % 6 else [rng.randint(90000, 90010)] * N
            _ROW_CACHE.append((row, rcomp_int(row)[0]))
    return _ROW_CACHE


def synthetic_prefix(primary_ov: dict | None = None, ext_ov: dict | None = None) -> tuple[bytes, list[int]]:
    pool = row_pool()
    tiles, image = [], []
    for r in range(N):
        row, tile = pool[(r * 7) % len(pool)]
        tiles.append(tile)
        image.extend(row)
    heap = b"".join(tiles)
    desc = b""
    off = 0
    for t in tiles:
        desc += struct.pack(">ii", len(t), off)
        off += len(t)
    data = desc + heap
    data += b"\0" * (-len(data) % 2880)
    be = array("i", image)
    if sys.byteorder == "little":
        be.byteswap()
    prim = {"SIMPLE": True, "BITPIX": 8, "NAXIS": 0, "EXTEND": True, "INSTRUME": "VIRCAM",
            "ARCFILE": DP + ".fits", "ESO DET DIT": 10.0, "ESO DET NDIT": 6, "ESO DET NCORRS NAME": "Double",
            "ESO DPR CATG": "SCIENCE", "ESO INS FILT1 NAME": "Ks", "ESO OBS PROG ID": "179.A-2005(L)"}
    prim.update(primary_ov or {})
    ext = {
        "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": N, "PCOUNT": len(heap),
        "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA", "TFORM1": f"1PB({max(len(t) for t in tiles)})",
        "ZIMAGE": True, "ZTILE1": N, "ZTILE2": 1, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
        "ZNAME2": "BYTEPIX", "ZVAL2": 4, "ZTENSION": "IMAGE", "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": N,
        "ZNAXIS2": N, "EXTNAME": "DET1.CHIP1", "ESO DET CHIP NO": 1, "ESO DET CHIP NX": N, "ESO DET CHIP NY": N,
        "ESO DET DIT": 10.0, "ESO DET NDIT": 6,
        "ZDATASUM": str(vf.ones_complement_sum(be.tobytes())), "CHECKSUM": "0000000000000000",
        "DATASUM": str(vf.ones_complement_sum(data)),
    }
    ov = dict(ext_ov or {})
    corrupt_checksum = bool(ov.pop("_corrupt_checksum", False))
    ext.update(ov)
    p = header_bytes([card(k, v) for k, v in prim.items()])
    e = header_bytes([card(k, v) for k, v in ext.items()])
    total = vf.ones_complement_sum(e + data)
    ext["CHECKSUM"] = encode_checksum((~total) & M32)
    if corrupt_checksum:
        c0 = ext["CHECKSUM"]
        ext["CHECKSUM"] = ("A" if c0[0] != "A" else "B") + c0[1:]
    e = header_bytes([card(k, v) for k, v in ext.items()])
    return p + e + data, image


def verify_path(blob: bytes) -> list[int]:
    """Decode a prefix with verify.py's own primitives only."""
    p, d0 = vfy.cards_of(blob, 0)
    t, d1 = vfy.cards_of(blob, d0)
    vfy.regime(p, t, DP)
    if str(vfy.csum(blob[d1:])) != t["DATASUM"]:
        raise vfy.Bad("DATASUM")
    if vfy.csum(blob[d0:]) != M32:
        raise vfy.Bad("CHECKSUM")
    heap = d1 + 8 * N
    out = []
    for row in range(N):
        nelem, off = struct.unpack(">ii", blob[d1 + 8 * row:d1 + 8 * row + 8])
        out.extend(s32(v) for v in vfy.rdecomp(blob[heap + off:heap + off + nelem], N))
    be = array("i", out)
    if sys.byteorder == "little":
        be.byteswap()
    if str(vfy.csum(be.tobytes())) != t["ZDATASUM"]:
        raise vfy.Bad("ZDATASUM")
    return out


def check_fits() -> None:
    blob, want = synthetic_prefix()
    lay, img = vf.decode_chip1(blob, DP)
    if list(img) != want:
        raise SystemExit("selftest: vircam_fits.decode_chip1 mismatch on synthetic prefix")
    if verify_path(blob) != want:
        raise SystemExit("selftest: verify path mismatch on synthetic prefix")
    if lay["extent"] != len(blob):
        raise SystemExit("selftest: extent computation wrong")
    bad_cases = {
        "corrupt DATASUM": ({}, {"DATASUM": "12345"}),
        "corrupt ZDATASUM": ({}, {"ZDATASUM": "12345"}),
        "corrupt CHECKSUM": ({}, {"_corrupt_checksum": True}),
        "ZQUANTIZ present": ({}, {"ZQUANTIZ": "SUBTRACTIVE_DITHER_1"}),
        "BZERO present": ({}, {"BZERO": 0}),
        "BSCALE present": ({}, {"BSCALE": 1}),
        "EXTNAME DET2.CHIP2": ({}, {"EXTNAME": "DET2.CHIP2"}),
        "ZTILE2 2": ({}, {"ZTILE2": 2}),
        "ZBITPIX 16": ({}, {"ZBITPIX": 16}),
        "GZIP_1": ({}, {"ZCMPTYPE": "GZIP_1"}),
        "NDIT 5": ({"ESO DET NDIT": 5}, {}),
        "filter H": ({"ESO INS FILT1 NAME": "H"}, {}),
        "DIT 4": ({"ESO DET DIT": 4.0}, {"ESO DET DIT": 4.0}),
    }
    for label, (pov, eov) in bad_cases.items():
        bad, _ = synthetic_prefix(pov, eov)
        for name, fn in (("vircam_fits", lambda b: vf.decode_chip1(b, DP)), ("verify", verify_path)):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {name} accepted '{label}'")
    print(f"selftest fits ok (synthetic 2048x2048 RICE_1 prefix decoded identically; {len(bad_cases)} violations rejected)")


if __name__ == "__main__":
    check_decoders()
    check_fits()
