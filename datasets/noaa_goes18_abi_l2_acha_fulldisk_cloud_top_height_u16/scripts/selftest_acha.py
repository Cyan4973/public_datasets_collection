#!/usr/bin/env python3
"""Synthetic self-test of the HT chunk decoding used by acha_ht.py.

Builds a pseudo-random 1086x1086 uint16 grid (with 65535 fill patches),
splits it into 181x181 chunks, applies the HDF5 shuffle filter (element size
2) and deflate, lays the chunks out in a fake file buffer in a scrambled
order, and checks that both the build and verify assembly routes reproduce
the grid byte-exactly, that both value readers agree, and that malformed
chunk tables (duplicate, missing, misaligned, nonzero filter mask, truncated
inflate) are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import acha_ht as A  # noqa: E402


def make_grid(rng: random.Random) -> list[int]:
    grid = []
    for r in range(A.ROWS):
        for c in range(A.COLS):
            if (r - 543) ** 2 + (c - 543) ** 2 > 540 ** 2 or (r // 37 + c // 53) % 5 == 0:
                grid.append(A.FILL_CODE)
            else:
                grid.append((r * 31 + c * 17 + rng.randrange(4000)) % 60000)
    return grid


def make_chunks(grid: list[int], rng: random.Random) -> tuple[bytes, list]:
    pieces = []
    for sr in range(A.N_CHUNKS_SIDE):
        for sc in range(A.N_CHUNKS_SIDE):
            vals = []
            for r in range(A.CHUNK):
                base = (sr * A.CHUNK + r) * A.COLS + sc * A.CHUNK
                vals.extend(grid[base:base + A.CHUNK])
            plain = struct.pack(f"<{len(vals)}H", *vals)
            shuffled = plain[0::2] + plain[1::2]
            pieces.append(((sr * A.CHUNK, sc * A.CHUNK, 0), zlib.compress(shuffled, 4)))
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
    except A.h5lite.H5Error:
        return
    except zlib.error:
        return
    raise AssertionError(f"{func.__name__} accepted a malformed chunk table")


def main(quiet: bool = False) -> None:
    rng = random.Random(20261220)
    grid = make_grid(rng)
    expected = struct.pack(f"<{len(grid)}H", *grid)
    raw, entries = make_chunks(grid, rng)
    built = A.assemble_build(raw, entries)
    verified = A.assemble_verify(raw, entries)
    assert built == expected, "build route mismatch"
    assert verified == expected, "verify route mismatch"
    pa = A.codes_profile(built, "array")
    ps = A.codes_profile(built, "struct")
    assert pa == ps, "value readers disagree"
    fill = grid.count(A.FILL_CODE)
    assert pa["fill_count"] == fill and pa["valid_count"] == len(grid) - fill
    valid = [v for v in grid if v != A.FILL_CODE]
    assert pa["min"] == min(valid) and pa["max"] == max(valid)
    assert pa["code_sum"] == sum(valid)
    meta = {
        "cloud_pixels": len(valid),
        "file_max_m": max(valid) * A.SCALE,
        "file_mean_m": sum(valid) / len(valid) * A.SCALE,
    }
    assert A.check_policy(pa, meta) is None
    assert A.check_policy(pa, dict(meta, cloud_pixels=len(valid) + 1)) is not None
    assert A.check_policy(pa, dict(meta, file_max_m=meta["file_max_m"] + 1.0)) is not None
    assert A.coverage_start("20250012000219") == "2025-01-01T20:00:21.9Z"
    assert A.coverage_start("20253652000219") == "2025-12-31T20:00:21.9Z"
    for assemble in (A.assemble_build, A.assemble_verify):
        expect_error(assemble, raw, entries[:-1])
        expect_error(assemble, raw, entries[:-1] + [entries[0]])
        e = entries[0]
        expect_error(assemble, raw, [(e[0], 0, (e[2][0] + 1, e[2][1], 0), e[3])] + entries[1:])
        expect_error(assemble, raw, [(e[0], 1, e[2], e[3])] + entries[1:])
        expect_error(assemble, raw, [(e[0] - 5, 0, e[2], e[3])] + entries[1:])
    if not quiet:
        print(f"selftest ok: grid {A.ROWS}x{A.COLS}, fill {fill}, chunks {len(entries)}")


if __name__ == "__main__":
    main()
