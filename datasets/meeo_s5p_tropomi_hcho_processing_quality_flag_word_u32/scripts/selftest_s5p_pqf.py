#!/usr/bin/env python3
"""Synthetic self-test for s5p_pqf.py (run by build.sh before decoding).

Covers: HDF5 shuffle reversal for 4-byte elements against a naive
per-element reference (including through zlib), chunk assembly with padded
edge chunks on the row axis and full key coverage, the sparse byte-range
source and the struct shim used by h5lite, the content rule boundaries, the
strict processor-020401 filename filter and the slot selection rule.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import s5p_pqf as P  # noqa: E402


def shuffle4_naive(words: list[int]) -> bytes:
    raw = struct.pack(f"<{len(words)}I", *words)
    return bytes(raw[i * 4 + k] for k in range(4) for i in range(len(words)))


def expect_error(fn, *args) -> None:
    try:
        fn(*args)
    except h5lite.H5Error:
        return
    raise AssertionError(f"{fn.__name__} did not raise")


def test_unshuffle(rng: random.Random) -> None:
    for n in (1, 2, 3, 17, 1000):
        words = [rng.choice((0, 0x80000, 0x8000, 0x1000802F, 0xFFFFFFFF, rng.getrandbits(32))) for _ in range(n)]
        planes = shuffle4_naive(words)
        # plane k holds byte k of each element
        assert planes[:n] == bytes(w & 0xFF for w in words)
        assert planes[3 * n:] == bytes(w >> 24 for w in words)
        out = P.unshuffle4(zlib.decompress(zlib.compress(planes, 9)))
        assert struct.unpack(f"<{n}I", out) == tuple(words), n
    expect_error(P.unshuffle4, b"\x00" * 7)


def test_assemble(rng: random.Random) -> None:
    # 7 rows / chunk 3: three row chunks, last one padded (1 valid row);
    # 5 rows / chunk 3 = ceil(5/2): the 4173-scanline layout in miniature
    # (2 row chunks, one padded row); 4 rows / chunk 2: the 4172 layout.
    for rows, ncols, cr, cc in ((7, 6, 3, 3), (5, 6, 3, 3), (4, 6, 2, 3)):
        _assemble_case(rng, rows, ncols, cr, cc)


def _assemble_case(rng: random.Random, rows: int, ncols: int, cr: int, cc: int) -> None:
    full = [[rng.getrandbits(32) for _ in range(ncols)] for _ in range(rows)]
    chunks = {}
    for r0 in range(0, rows, cr):
        for c0 in range(0, ncols, cc):
            block = []
            for r in range(cr):
                for c in range(cc):
                    rr, ccol = r0 + r, c0 + c
                    block.append(full[rr][ccol] if rr < rows else 0xDEADBEEF)  # padding must be dropped
            chunks[(r0, c0)] = P.unshuffle4(shuffle4_naive(block))
    out = P.assemble(rows, ncols, cr, cc, chunks)
    assert list(struct.unpack(f"<{rows * ncols}I", out)) == [v for row in full for v in row]
    missing = dict(chunks)
    del missing[max(chunks)]
    expect_error(P.assemble, rows, ncols, cr, cc, missing)
    extra = dict(chunks)
    extra[(9, 0)] = chunks[(0, 0)]
    expect_error(P.assemble, rows, ncols, cr, cc, extra)
    short = dict(chunks)
    short[(0, 0)] = chunks[(0, 0)][:-4]
    expect_error(P.assemble, rows, ncols, cr, cc, short)


def test_sparse_source() -> None:
    blob = bytes(range(256)) * 4
    src = P.SparseSource(1000, segments=[(10, blob[10:60]), (500, blob[500:520])])
    assert len(src) == 1000
    assert src[10:60] == blob[10:60] and src[15] == blob[15] and src[500:520] == blob[500:520]
    assert P._StructShim.unpack_from("<I", src, 20) == struct.unpack_from("<I", blob, 20)
    assert P._StructShim.unpack_from("<I", blob, 21) == struct.unpack_from("<I", blob, 21)
    expect_error(src.read, 55, 65)       # crosses the end of a segment
    expect_error(src.read, 100, 101)     # not pinned
    expect_error(src.read, 990, 1001)    # beyond the object
    assert h5lite.struct.unpack_from("<H", src, 30) == struct.unpack_from("<H", blob, 30)


def test_content_rule() -> None:
    values = list(range(56)) + list(range(64, 100))
    base = [0x80000] * 60 + [0x8000] * 20 + [0x1000802F] * 10 + list(range(10)) + [0x2000002F] * 10
    base += [0x0800002F + (i << 8) * 0 for i in range(10)] + [((i + 1) << 16) | 1 for i in range(10)]
    sample = struct.pack(f"<{len(base)}I", *base)
    prof = P.profile(sample, values)
    assert P.content_problems(prof) == [], P.content_problems(prof)
    assert prof["distinct_words"] == 25 and prof["fill_count"] == 0
    few = struct.pack("<100I", *([0x80000] * 90 + [0] * 10))
    assert any("distinct" in p for p in P.content_problems(P.profile(few, values)))
    modal = struct.pack(f"<{len(base) * 3}I", *(base + [0x80000] * len(base) * 2))
    assert any("modal" in p for p in P.content_problems(P.profile(modal, values)))
    fill = struct.pack(f"<{len(base) + 30}I", *(base + [P.FILL] * 30))
    assert P.profile(fill, values)["fill_count"] == 30
    assert any("fill" in p for p in P.content_problems(P.profile(fill, values)))
    low = struct.pack(f"<{len(base)}I", *(base[:-1] + [0x80038]))  # low byte 56 is not a declared code
    assert any("low-byte" in p for p in P.content_problems(P.profile(low, values)))
    top = struct.pack(f"<{len(base)}I", *(base[:-1] + [0x80000000]))  # bit 31 is not a declared flag
    assert any("bit 31" in p for p in P.content_problems(P.profile(top, values)))
    noupper = struct.pack(f"<{len(base)}I", *[w & 0xFFFF for w in base])
    assert any("upper" in p for p in P.content_problems(P.profile(noupper, values)))


def test_selection() -> None:
    ok = "RPRO/L2__HCHO__/2020/06/15/S5P_RPRO_L2__HCHO___20200615T110235_20200615T124404_13848_03_020401_20230115T212106.nc"
    assert P.KEY_RE.match(ok)
    for bad in (ok.replace("_020401_", "_010105_"), ok.replace("S5P_RPRO", "S5P_OFFL"),
                ok[:-3] + ".json", ok.replace("L2__HCHO__/", "L2__NO2___/")):
        m = P.KEY_RE.match(bad)
        assert not m or m.group(1) != m.group(6), bad
    slots = P.selected_slots()
    assert len(slots) == 48
    assert slots[0][1:] == (2019, 8, "RPRO") and slots[-1][1:] == (2023, 7, "OFFL")
    assert all((s == "OFFL") == ((y, m) >= (2022, 8)) for _i, y, m, s in slots)
    assert len({(y, m) for _i, y, m, _s in slots}) == 48


def main(quiet: bool = False) -> None:
    rng = random.Random(20261223)
    test_unshuffle(rng)
    test_assemble(rng)
    test_sparse_source()
    test_content_rule()
    test_selection()
    if not quiet:
        print("selftest_s5p_pqf: all tests passed")
    else:
        print("selftest ok")


if __name__ == "__main__":
    main()
