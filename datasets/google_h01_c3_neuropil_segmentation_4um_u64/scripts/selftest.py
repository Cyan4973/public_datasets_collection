#!/usr/bin/env python3
"""Synthetic self-test for both H01 decoders (fast build decoder and
independent reference verifier). Run by build.sh before touching real data.

Covers: every encoded_bits width 0/1/2/4/8/16/32, LUT entries above 2^32
(two uint32 words, up to ~2^37 like the real H01 IDs), edge chunks truncated
to the real 1008/697/42 bounds (48 x 57 x 42 remainder; z never fills a
64-deep chunk), compressed Morton codes over the real grid (16,11,1) (where z
contributes no bits) and over unequal grids, and a complete synthetic shard
with absent chunks (background 0) decoded with preshift_bits=8.
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h01_seg as fast  # noqa: E402
import verify_h01 as ref  # noqa: E402

B = 8
BITS_FOR = [(1, 0), (2, 1), (4, 2), (16, 4), (256, 8), (512, 16)]


def needed_bits(n_unique: int) -> int:
    for limit, bits in BITS_FOR:
        if n_unique <= limit:
            return bits
    raise ValueError


def encode_chunk(values, dims, force_bits=None) -> bytes:
    """values[(x,y,z)] for chunk-local coords; returns compressed_segmentation bytes."""
    cx, cy, cz = dims
    gbx, gby, gbz = (cx + B - 1) // B, (cy + B - 1) // B, (cz + B - 1) // B
    nblocks = gbx * gby * gbz
    words = [1] + [0] * (2 * nblocks)
    bi = 0
    for kz in range(gbz):
        for ky in range(gby):
            for kx in range(gbx):
                block = []
                pad = values[(kx * B, ky * B, kz * B)]
                for z in range(B):
                    for y in range(B):
                        for x in range(B):
                            gx, gy, gz = kx * B + x, ky * B + y, kz * B + z
                            block.append(values[(gx, gy, gz)] if gx < cx and gy < cy and gz < cz else pad)
                uniq = sorted(set(block))
                nb = needed_bits(len(uniq))
                if force_bits is not None:
                    fb = force_bits(bi)
                    if fb is not None and fb >= nb:
                        nb = fb
                pos = {v: i for i, v in enumerate(uniq)}
                lut_off = len(words) - 1
                for v in uniq:
                    words += [v & 0xFFFFFFFF, v >> 32]
                val_off = len(words) - 1
                if nb:
                    packed = [0] * (B * B * B * nb // 32)
                    for i, v in enumerate(block):
                        bp = i * nb
                        packed[bp // 32] |= pos[v] << (bp % 32)
                    words += packed
                words[1 + 2 * bi] = lut_off | (nb << 24)
                words[2 + 2 * bi] = val_off if nb else 0
                bi += 1
    return struct.pack(f"<{len(words)}I", *words)


def synth_values(dims, rng, regime):
    cx, cy, cz = dims
    vals = {}
    big = [rng.randrange(1 << 32, 1 << 37) for _ in range(700)] + [rng.randrange(1, 1 << 31) for _ in range(100)]
    for z in range(cz):
        for y in range(cy):
            for x in range(cx):
                kb = (x // B) + 3 * (y // B) + 7 * (z // B)
                mode = (kb + regime) % 8
                if mode == 0:
                    v = 0
                elif mode == 1:
                    v = big[kb % 50]
                elif mode == 2:
                    v = big[(x + y + z) % 2]
                elif mode == 3:
                    v = big[(x * 3 + y) % 4]
                elif mode == 4:
                    v = big[(x + 2 * y + 5 * z) % 13]
                elif mode == 5:
                    v = big[(x * 7 + y * 11 + z * 13) % 200]
                elif mode == 6:
                    v = big[rng.randrange(700)]  # up to 512 distinct -> 16 bits
                else:
                    v = rng.choice((0, big[3], big[701 % 800]))
                vals[(x, y, z)] = v
    return vals


def check_chunk(dims, regime, force=None):
    rng = random.Random(1000 + regime + dims[0])
    vals = synth_values(dims, rng, regime)
    data = encode_chunk(vals, dims, force)
    size = dims
    for name in ("fast", "ref"):
        vol = array("Q", [0]) * (dims[0] * dims[1] * dims[2])
        if name == "fast":
            hist = {}
            fast.decode_chunk_into(data, dims, (0, 0, 0), vol, size, (B, B, B), hist)
        else:
            ref.decode_chunk_ref(data, dims, (0, 0, 0), vol, size)
        for (x, y, z), v in vals.items():
            got = vol[x + dims[0] * (y + dims[1] * z)]
            if got != v:
                raise SystemExit(f"{name} decoder mismatch dims={dims} at {(x, y, z)}: {got} != {v}")
    return hist


def test_chunks():
    seen = {}
    force32 = lambda bi: 32 if bi % 9 == 4 else None  # noqa: E731
    # (64,64,42) = interior chunk of the real volume; (48,57,42) = real corner chunk;
    # (48,64,42) and (64,57,42) = real x- and y-edge chunks.
    for dims, regime, force in [((64, 64, 42), 0, None), ((48, 57, 42), 1, None), ((48, 64, 42), 2, force32),
                                ((64, 57, 42), 3, force32), ((16, 16, 16), 5, lambda bi: 32), ((8, 8, 8), 6, None),
                                ((13, 5, 3), 4, None)]:
        hist = check_chunk(dims, regime, force)
        for k, v in hist.items():
            seen[k] = seen.get(k, 0) + v
    missing = [b for b in (0, 1, 2, 4, 8, 16, 32) if b not in seen]
    if missing:
        raise SystemExit(f"self-test did not exercise encoded_bits {missing}: {seen}")
    print(f"chunk decoders ok; encoded_bits exercised: {dict(sorted(seen.items()))}")


def test_morton():
    # real H01 4096 nm grid (16,11,1): bits (4,4,0) -> pure x/y interleave.
    grid = (16, 11, 1)
    expect = {(0, 0, 0): 0, (1, 0, 0): 1, (0, 1, 0): 2, (2, 0, 0): 4, (0, 2, 0): 8,
              (15, 10, 0): 221, (9, 4, 0): 0b01100001, (15, 0, 0): 0b01010101}
    for pos, code in expect.items():
        for f in (lambda p: fast.compressed_morton_code(p, grid), lambda p: ref.morton_ref(*p, grid)):
            if f(pos) != code:
                raise SystemExit(f"morton {pos} over {grid}: {f(pos)} != {code}")
    # unequal grid (2,5,9): bits (1,3,4); x stops after level 0, y after level 2
    g2 = (2, 5, 9)
    e2 = {(1, 0, 0): 1, (0, 1, 0): 2, (0, 0, 1): 4, (0, 2, 0): 8, (0, 0, 2): 16, (0, 4, 0): 32,
          (0, 0, 4): 64, (0, 0, 8): 128, (1, 4, 8): 161}
    for pos, code in e2.items():
        if fast.compressed_morton_code(pos, g2) != code or ref.morton_ref(*pos, g2) != code:
            raise SystemExit(f"morton {pos} over {g2} != {code}")
    for g in (grid, g2, (1, 3, 7), (3, 1, 2), (5, 5, 6)):
        codes = set()
        nbits = sum(max(0, (d - 1).bit_length()) for d in g)
        for z in range(g[2]):
            for y in range(g[1]):
                for x in range(g[0]):
                    c = fast.compressed_morton_code((x, y, z), g)
                    if c != ref.morton_ref(x, y, z, g) or c >= (1 << nbits):
                        raise SystemExit(f"morton disagreement {g} {(x, y, z)}")
                    codes.add(c)
        if len(codes) != g[0] * g[1] * g[2]:
            raise SystemExit(f"morton not injective over {g}")
    print("compressed Morton codes ok (grids (16,11,1), (2,5,9), (1,3,7), (3,1,2), (5,5,6))")


def build_shard(chunks: dict[int, bytes]) -> bytes:
    ids = sorted(chunks)
    payload = b""
    deltas_id, deltas_off, sizes = [], [], []
    prev_id, prev_end = 0, 0
    for cid in ids:
        comp = gzip.compress(chunks[cid])
        start = len(payload)
        deltas_id.append(cid - prev_id)
        deltas_off.append(start - prev_end)
        sizes.append(len(comp))
        payload += comp
        prev_id, prev_end = cid, start + len(comp)
    mini = gzip.compress(struct.pack(f"<{3 * len(ids)}Q", *(deltas_id + deltas_off + sizes)))
    header = struct.pack("<QQ", len(payload), len(payload) + len(mini))
    return header + payload + mini


def test_shard():
    # chunk 16 over (70,41,11) -> grid (5,3,1): edge remainders 6/9/11, singleton z grid like H01.
    size = (70, 41, 11)
    chunk = 16
    grid = tuple((s + chunk - 1) // chunk for s in size)
    rng = random.Random(7)
    truth = array("Q", [0]) * (size[0] * size[1] * size[2])
    chunks = {}
    absent = 0
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                cid = fast.compressed_morton_code((gx, gy, gz), grid)
                if (gx + gy + gz) % 4 == 3:
                    absent += 1
                    continue
                origin = (gx * chunk, gy * chunk, gz * chunk)
                dims = tuple(min(chunk, s - o) for s, o in zip(size, origin))
                vals = synth_values(dims, rng, gx + 2 * gy + 3 * gz)
                for (x, y, z), v in vals.items():
                    truth[origin[0] + x + size[0] * (origin[1] + y + size[1] * (origin[2] + z))] = v
                chunks[cid] = encode_chunk(vals, dims)
    shard = build_shard(chunks)
    vol, info = fast.decode_volume(shard, size, (chunk,) * 3, (B, B, B), 0, 8)
    if vol != truth or len(info["missing_chunks"]) != absent:
        raise SystemExit("fast shard decode mismatch")
    vref, listed, missing = ref.decode_volume_ref(shard, size, chunk)
    if vref != truth or listed != len(chunks) or missing != absent:
        raise SystemExit("reference shard decode mismatch")
    print(f"synthetic shard ok: grid={grid} listed={len(chunks)} absent={absent} (absent -> 0)")


if __name__ == "__main__":
    test_morton()
    test_chunks()
    test_shard()
    print("selftest passed")
