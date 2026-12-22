#!/usr/bin/env python3
"""Synthetic self-test of the PQI chunk decoding used by aicef_pqi.py.

Builds a pseudo-random uint32 word grid on a small geometry (96 x 96 in
24 x 24 chunks, 4 x 4 chunk slots) with a circular "disk": outside it the
words are the fill 0 or the off-earth word, and some all-fill chunks are left
unallocated as in the real files.  Chunks are shuffled with element size 4
(HDF5 shuffle filter), deflated, and laid out in a fake file buffer in a
scrambled order.  Checks that both assembly routes reproduce the grid
byte-exactly (unallocated slots = fill 0), that both value readers agree,
that the policy / statistics cross-check accepts consistent and rejects
inconsistent inputs, and that malformed chunk tables (duplicate, misaligned,
out of range, nonzero filter mask, truncated deflate stream) are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import aicef_pqi as A  # noqa: E402

GEOM = A.Geometry(96, 96, 24)


def make_grid(rng: random.Random) -> list[int]:
    words = [0x7D00EE, 0x7D00E2, 0x7D3CFF, 0x7E00EE, 0x7D3CF3, 0x7500E1, 0x7D00EC, 0x7D00E3]
    words += [rng.randrange(1, 1 << 23) for _ in range(150)]
    grid = []
    for r in range(GEOM.rows):
        for c in range(GEOM.cols):
            d2 = (r - 60) ** 2 + (c - 60) ** 2
            if d2 > 40 ** 2:
                grid.append(A.FILL_WORD if (r < 24 and c < 48) or d2 > 55 ** 2 else A.OFF_EARTH_WORD)
            elif (r // 5 + c // 7) % 3 == 0:
                grid.append(words[0])
            else:
                grid.append(rng.choice(words))
    return grid


def make_chunks(grid: list[int], rng: random.Random) -> tuple[bytes, list]:
    c = GEOM.chunk
    pieces = []
    for sr in range(GEOM.side_r):
        for sc in range(GEOM.side_c):
            vals = []
            for r in range(c):
                base = (sr * c + r) * GEOM.cols + sc * c
                vals.extend(grid[base:base + c])
            if all(v == A.FILL_WORD for v in vals):
                continue  # unallocated chunk
            plain = struct.pack(f"<{len(vals)}I", *vals)
            shuffled = b"".join(plain[k::4] for k in range(4))
            pieces.append(((sr * c, sc * c, 0), zlib.compress(shuffled, 4)))
    rng.shuffle(pieces)
    raw = bytearray(b"\0" * 64)
    entries = []
    for offsets, comp in pieces:
        entries.append((len(comp), 0, offsets, len(raw)))
        raw += comp + b"\0" * rng.randrange(8)
    return bytes(raw), entries


def expect_error(func, *args) -> None:
    try:
        func(*args)
    except (A.h5lite.H5Error, zlib.error):
        return
    raise AssertionError(f"{func.__name__} accepted a malformed chunk table")


def main(quiet: bool = False) -> None:
    rng = random.Random(20261221)
    grid = make_grid(rng)
    expected = struct.pack(f"<{len(grid)}I", *grid)
    raw, entries = make_chunks(grid, rng)
    n_slots = GEOM.side_r * GEOM.side_c
    assert 0 < len(entries) < n_slots, "self-test must exercise unallocated chunks"
    built, nb = A.assemble_build(raw, entries, GEOM)
    verified, nv = A.assemble_verify(raw, entries, GEOM)
    assert built == expected, "build route mismatch"
    assert verified == expected, "verify route mismatch"
    assert nb == nv == len(entries)
    pa = A.words_profile(built, "array", GEOM.cols)
    ps = A.words_profile(built, "struct", GEOM.cols)
    assert pa == ps, "value readers disagree"
    fill = grid.count(A.FILL_WORD)
    off = grid.count(A.OFF_EARTH_WORD)
    assert pa["fill_count"] == fill and pa["off_earth_count"] == off
    assert pa["min"] == 0 and pa["max"] == max(grid)
    nonfill = [v for v in grid if v != A.FILL_WORD]
    q = [sum(1 for v in nonfill if v & 3 == k) for k in range(4)]
    assert pa["quality_field_counts"] == q
    assert pa["bit_set_counts"][24] == off
    stats = {
        "number_of_normal_pixels": q[0],
        "number_of_nonretrievable_pixels": q[1],
        "number_of_uncertain_pixels": q[2] - off,
        "number_of_bad_data_pixels": q[3],
    }
    assert A.check_policy(pa, {"stats": stats}) is None, A.check_policy(pa, {"stats": stats})
    for name in stats:
        bad = dict(stats, **{name: stats[name] + 1})
        assert A.check_policy(pa, {"stats": bad}) is not None
    unused = dict(pa, bit_set_counts=[*pa["bit_set_counts"][:23], 1, *pa["bit_set_counts"][24:]])
    assert A.check_policy(unused, {"stats": stats}) is not None
    degenerate = dict(pa, fill_count=int(0.81 * pa["value_count"]))
    assert A.check_policy(degenerate, {"stats": stats}) is not None
    assert A.coverage_start("20250011800219") == "2025-01-01T18:00:21.9Z"
    assert A.coverage_start("20253161800208") == "2025-11-12T18:00:20.8Z"
    for assemble in (A.assemble_build, A.assemble_verify):
        expect_error(assemble, raw, entries + [entries[0]], GEOM)
        e = entries[0]
        expect_error(assemble, raw, [(e[0], 0, (e[2][0] + 1, e[2][1], 0), e[3])] + entries[1:], GEOM)
        expect_error(assemble, raw, [(e[0], 0, (GEOM.rows, e[2][1], 0), e[3])] + entries[1:], GEOM)
        expect_error(assemble, raw, [(e[0], 1, e[2], e[3])] + entries[1:], GEOM)
        expect_error(assemble, raw, [(e[0] - 5, 0, e[2], e[3])] + entries[1:], GEOM)
        expect_error(assemble, raw, [], GEOM)
    if not quiet:
        print(
            f"selftest ok: grid {GEOM.rows}x{GEOM.cols}, chunks {len(entries)}/{n_slots} allocated, "
            f"fill {fill}, off-earth {off}, distinct {pa['distinct_words']}"
        )


if __name__ == "__main__":
    main()
