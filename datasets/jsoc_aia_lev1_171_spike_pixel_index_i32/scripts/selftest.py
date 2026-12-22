#!/usr/bin/env python3
"""Synthetic self-test of both RICE_1 BYTEPIX=4 decoders and both FITS paths.

1. A port of CFITSIO fits_rcomp (32-bit ints: FSBITS 5, FSMAX 25, BBITS 32)
   encodes synthetic int32 rows covering fs = -1 (constant blocks), small and
   large fs levels, fs = 25 (verbatim 32-bit differences), 32-bit wraparound
   (INT32_MIN <-> INT32_MAX jumps), negative values, AIA-like ascending
   address lists with +1 / +4096 track steps and 3 ascending runs, and rows
   whose final block is shorter than 32 pixels (nx = 1, 31, 33, 1001).
   aia_spikes.rice_decode_tile and verify.rdecomp must both return the input
   exactly and must reject truncated and over-long tiles.
2. Synthetic spikes-like tile-compressed FITS files (empty primary HDU,
   RICE_1 BINTABLE with 1PB descriptors, 3 rows of NSPIKES int32, heap,
   DATASUM, valid CHECKSUM, BLANK) are decoded by aia_spikes.decode_spikes
   and verify.decode and must match; corrupted DATASUM / CHECKSUM, ZBITPIX 16,
   BYTEPIX 2, ZNAXIS2 4, ZTILE2 3 and a stray BZERO must be rejected by both.
3. The shared record policy (build vs verify) agrees on synthetic edge cases.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aia_spikes  # noqa: E402
import verify as vfy  # noqa: E402

M32 = 0xFFFFFFFF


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
            pdiff = s32(nextpix - lastpix)                       # C int wraparound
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


def aia_like_addresses(rng: random.Random, n: int) -> list[int]:
    """Three ascending runs of CCD addresses with particle-track +1/+4096 steps."""
    runs = []
    sizes = [max(1, int(n * 0.8)), max(0, int(n * 0.15))]
    sizes.append(max(0, n - sum(sizes)))
    for size in sizes:
        pts = set()
        while len(pts) < size:
            a = rng.randrange(0, 4096 * 4096)
            pts.add(a)
            for _ in range(rng.choice((0, 0, 1, 2, 4))):
                a = a + rng.choice((1, 4096, 4095, 4097))
                if a < 4096 * 4096 and len(pts) < size:
                    pts.add(a)
        runs.append(sorted(pts))
    return [v for r in runs for v in r]


def synthetic_rows(rng: random.Random, nx: int) -> list[list[int]]:
    rows = [[123456] * nx]                                                        # fs -1
    rows.append([-5] * nx)                                                         # negative constant
    rows.append([rng.randint(-3, 3) for _ in range(nx)])                           # small fs
    rows.append([rng.randint(-2**31, 2**31 - 1) for _ in range(nx)])               # fs 25 verbatim
    rows.append([(-2**31 if i % 2 else 2**31 - 1) for i in range(nx)])             # wrap every pixel
    rows.append([(-2**31 if (i // 32) % 2 else 2**31 - 1) for i in range(nx)])     # block-wise wrap
    rows.append(sorted(rng.sample(range(4096 * 4096), nx)))                        # sparse ascending
    rows.append([7 + rng.randint(0, 2000) for _ in range(nx)])                     # spike DN-like
    graded = []
    for i in range(nx):                                                            # every fs level
        spread = 1 << ((i // 32) % 31)
        graded.append(rng.randint(-spread, spread))
    rows.append(graded)
    return rows


def check_decoders() -> None:
    rng = random.Random(20261222)
    seen = set()
    short_tail = 0
    for nx in (1, 31, 32, 33, 64, 1001, 2017):
        for row in synthetic_rows(rng, nx):
            tile, codes = rcomp_int(row)
            seen.update(codes)
            if nx % 32:
                short_tail += 1
            a = aia_spikes.rice_decode_tile(tile, nx)
            b = vfy.rdecomp(tile, nx)
            if a != row or b != row:
                raise SystemExit(f"selftest: decoder mismatch (nx={nx}) codes={codes[:8]}")
            for label, bad in (("truncated", tile[:-1]), ("over-long", tile + b"\x00")):
                for fn in (aia_spikes.rice_decode_tile, vfy.rdecomp):
                    try:
                        fn(bad, nx)
                    except Exception:
                        continue
                    raise SystemExit(f"selftest: {fn.__name__} accepted a {label} tile (nx={nx})")
    need = {-1, 0, 1, 5, 10, 15, 20, 24, 25}
    if not need <= seen:
        raise SystemExit(f"selftest: block codes never exercised: {sorted(need - seen)}")
    print(f"selftest decoders ok block_codes={sorted(seen)} rows_with_short_final_block={short_tail}")


# ------------------------------------------------- synthetic FITS
def card(key: str, value) -> bytes:
    if isinstance(value, bool):
        v = f"{'T' if value else 'F':>20}"
    elif isinstance(value, int):
        v = f"{value:>20d}"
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


def synthetic_spikes(rng: random.Random, n: int, overrides: dict | None = None) -> tuple[bytes, list[list[int]]]:
    addr = aia_like_addresses(rng, n)
    orig = [rng.randint(7, 2047) for _ in range(n)]
    repl = [rng.randint(-1, 800) for _ in range(n)]
    rows = [addr, orig, repl]
    tiles = [rcomp_int(r)[0] for r in rows]
    heap = b"".join(tiles)
    desc = b""
    off = 0
    for t in tiles:
        desc += struct.pack(">ii", len(t), off)
        off += len(t)
    data = desc + heap
    data += b"\0" * (-len(data) % 2880)
    cards = {
        "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": 3,
        "PCOUNT": len(heap), "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
        "TFORM1": f"1PB({max(len(t) for t in tiles)})",
        "ZIMAGE": True, "ZSIMPLE": True, "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": n, "ZNAXIS2": 3,
        "ZTILE1": n, "ZTILE2": 1, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
        "ZNAME2": "BYTEPIX", "ZVAL2": 4, "BLANK": -2147483648,
        "CHECKSUM": "0000000000000000", "DATASUM": str(aia_spikes.ones_complement_sum(data)),
    }
    ov = dict(overrides or {})
    corrupt_checksum = bool(ov.pop("_corrupt_checksum", False))
    cards.update(ov)
    prim = header_bytes([card("SIMPLE", True), card("BITPIX", 16), card("NAXIS", 0), card("EXTEND", True)])
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    total = aia_spikes.ones_complement_sum(ext + data)
    cards["CHECKSUM"] = encode_checksum((~total) & M32)
    if corrupt_checksum:
        c0 = cards["CHECKSUM"]
        cards["CHECKSUM"] = ("A" if c0[0] != "A" else "B") + c0[1:]
    ext = header_bytes([card(k, v) for k, v in cards.items()])
    return prim + ext + data, rows


def check_fits() -> None:
    for n in (1, 40, 1000, 5003):
        blob, want = synthetic_spikes(random.Random(n), n)
        a, an, _ = aia_spikes.decode_spikes(blob)
        b, bn = vfy.decode(blob)
        if a != want or b != want or an != n or bn != n:
            raise SystemExit(f"selftest: synthetic spikes decode mismatch (n={n})")
        if aia_spikes.policy_reason(a[0], n) != "" or vfy.policy(b[0], n) != "":
            raise SystemExit(f"selftest: synthetic record rejected by policy (n={n})")
    bad_cases = {
        "corrupt DATASUM": {"DATASUM": "12345"},
        "corrupt CHECKSUM": {"_corrupt_checksum": True},
        "ZBITPIX 16": {"ZBITPIX": 16},
        "BYTEPIX 2": {"ZVAL2": 2},
        "ZNAXIS2 4": {"ZNAXIS2": 4},
        "ZTILE2 3": {"ZTILE2": 3},
        "stray BZERO": {"BZERO": 0},
    }
    for label, ov in bad_cases.items():
        bad, _ = synthetic_spikes(random.Random(3), 777, ov)
        for fn in (aia_spikes.decode_spikes, vfy.decode):
            try:
                fn(bad)
            except Exception:
                continue
            raise SystemExit(f"selftest: {fn.__module__}.{fn.__name__} accepted '{label}'")
    print(f"selftest fits ok (4 synthetic spikes files decoded identically; {len(bad_cases)} violations rejected)")


def check_policy() -> None:
    cases = {
        "ok": ([5, 9, 70000, 3, 8, 1, 2], 7, ""),
        "nspikes_mismatch": ([1, 2, 3], 4, "nspikes_mismatch"),
        "blank": ([1, -2147483648, 3], 3, "blank_in_address_row"),
        "range_hi": ([1, 2, 4096 * 4096], 3, "address_out_of_range"),
        "range_lo": ([-1, 2, 3], 3, "address_out_of_range"),
        "four_runs": ([5, 4, 3, 2], 4, "despike_run_structure"),
    }
    for label, (addr, n, want) in cases.items():
        a, b = aia_spikes.policy_reason(addr, n), vfy.policy(addr, n)
        if a != want or b != want:
            raise SystemExit(f"selftest: policy case {label}: build={a!r} verify={b!r} want={want!r}")
    print(f"selftest policy ok ({len(cases)} cases agree between build and verify)")


if __name__ == "__main__":
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    check_decoders()
    check_fits()
    check_policy()
