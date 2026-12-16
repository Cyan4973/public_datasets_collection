#!/usr/bin/env python3
"""Synthetic self-test for both tissue-mask decoders (fast build decoder and
independent reference verifier). Run by build.sh before touching real data.

Covers:
  * every compressed_segmentation encoded_bits width 0/1/2/4/8/16/32 (the
    encoder is forced to over-wide widths, which the format allows);
  * LUT entries stored as two uint32 words, labels 0..7, and rejection of any
    referenced label > 7 (8 and > 2^32) so the uint64 -> uint8 narrowing is
    provably lossless or fatal;
  * chunks truncated to the real 512 nm edge remainders (26 x 45 x 7);
  * compressed Morton codes over the real (9,10,11) chunk grid and unequal grids;
  * a complete synthetic shard with minishard_bits=3, preshift_bits=9, the
    identity hash and the real (9,10,11) grid (990 chunk ids, spread over all
    8 minishards), with absent chunks decoded as background 0.
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tissue_mask as fast  # noqa: E402
import verify_tissue_mask as ref  # noqa: E402

B = 8
BITS_FOR = [(1, 0), (2, 1), (4, 2), (16, 4), (256, 8), (65536, 16)]


def needed_bits(n_unique: int) -> int:
    for limit, bits in BITS_FOR:
        if n_unique <= limit:
            return bits
    return 32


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
    """Blocky 0..7 class field with uniform, 2-, 4- and 8-class blocks."""
    cx, cy, cz = dims
    vals = {}
    for z in range(cz):
        for y in range(cy):
            for x in range(cx):
                kb = (x // B) + 3 * (y // B) + 7 * (z // B)
                mode = (kb + regime) % 6
                if mode == 0:
                    v = 7
                elif mode == 1:
                    v = (kb % 7)
                elif mode == 2:
                    v = 6 if (x + y + z) % 3 else 3
                elif mode == 3:
                    v = (x * 3 + y) % 4 + 2
                elif mode == 4:
                    v = rng.randrange(8)
                else:
                    v = (x + 2 * y + 5 * z) % 8
                vals[(x, y, z)] = v
    return vals


def decode_both(data, dims):
    out = []
    hist = {}
    vol = bytearray(dims[0] * dims[1] * dims[2])
    fast.decode_chunk_into(data, dims, (0, 0, 0), vol, dims, (B, B, B), hist)
    out.append(("fast", vol))
    vol2 = bytearray(dims[0] * dims[1] * dims[2])
    ref.decode_chunk_ref(data, dims, (0, 0, 0), vol2, dims)
    out.append(("ref", vol2))
    return out, hist


def check_chunk(dims, regime, force=None):
    rng = random.Random(1000 + regime + dims[0])
    vals = synth_values(dims, rng, regime)
    data = encode_chunk(vals, dims, force)
    decoded, hist = decode_both(data, dims)
    for name, vol in decoded:
        for (x, y, z), v in vals.items():
            got = vol[x + dims[0] * (y + dims[1] * z)]
            if got != v:
                raise SystemExit(f"{name} decoder mismatch dims={dims} at {(x, y, z)}: {got} != {v}")
    return hist


def test_chunks():
    seen = {}
    cycle = (None, 8, 16, 32)
    force_mix = lambda bi: cycle[bi % 4]  # noqa: E731
    cases = [((64, 64, 64), 0, None), ((26, 45, 7), 1, None), ((64, 45, 64), 2, force_mix),
             ((26, 64, 7), 3, force_mix), ((16, 16, 16), 4, lambda bi: 32), ((8, 8, 8), 5, lambda bi: 16),
             ((24, 8, 8), 4, lambda bi: (8, 16, 32)[bi])]
    for dims, regime, force in cases:
        hist = check_chunk(dims, regime, force)
        for k, v in hist.items():
            seen[k] = seen.get(k, 0) + v
    missing = [b for b in (0, 1, 2, 4, 8, 16, 32) if b not in seen]
    if missing:
        raise SystemExit(f"self-test did not exercise encoded_bits {missing}: {seen}")
    print(f"chunk decoders ok; encoded_bits exercised: {dict(sorted(seen.items()))}")


def test_narrowing_rejected():
    dims = (8, 8, 16)
    for bad in (8, (1 << 32) + 3):
        for force in (None, lambda bi: 32):
            vals = {(x, y, z): (bad if (z >= 8 and (x + y) % 2) else 6)
                    for z in range(16) for y in range(8) for x in range(8)}
            data = encode_chunk(vals, dims, force)
            vol = bytearray(8 * 8 * 16)
            try:
                fast.decode_chunk_into(data, dims, (0, 0, 0), vol, dims, (B, B, B))
            except ValueError:
                pass
            else:
                raise SystemExit(f"fast decoder accepted label {bad}")
            try:
                ref.decode_chunk_ref(data, dims, (0, 0, 0), bytearray(8 * 8 * 16), dims)
            except SystemExit:
                pass
            else:
                raise SystemExit(f"reference decoder accepted label {bad}")
        # a uniform block holding the bad label
        vals = {(x, y, z): bad for z in range(8) for y in range(8) for x in range(8)}
        data = encode_chunk(vals, (8, 8, 8))
        try:
            fast.decode_chunk_into(data, (8, 8, 8), (0, 0, 0), bytearray(512), (8, 8, 8), (B, B, B))
            raise SystemExit("fast decoder accepted uniform bad label")
        except ValueError:
            pass
        try:
            ref.decode_chunk_ref(data, (8, 8, 8), (0, 0, 0), bytearray(512), (8, 8, 8))
            raise SystemExit("reference decoder accepted uniform bad label")
        except SystemExit as e:
            if "accepted" in str(e):
                raise
    print("labels > 7 (8 and > 2^32) rejected by both decoders")


def test_morton():
    for g in ((9, 10, 11), (2, 5, 9), (1, 3, 7), (3, 1, 2)):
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
    g = (9, 10, 11)  # 4 bits per dimension, plain 3-way interleave
    expect = {(1, 0, 0): 1, (0, 1, 0): 2, (0, 0, 1): 4, (2, 0, 0): 8, (8, 0, 0): 512,
              (0, 8, 0): 1024, (0, 0, 8): 2048, (8, 9, 10): 512 | 1024 | 2 | 2048 | 32}
    for pos, code in expect.items():
        if fast.compressed_morton_code(pos, g) != code or ref.morton_ref(*pos, g) != code:
            raise SystemExit(f"morton {pos} over {g} != {code}")
    g2 = (2, 5, 9)
    e2 = {(1, 0, 0): 1, (0, 1, 0): 2, (0, 0, 1): 4, (0, 2, 0): 8, (0, 0, 2): 16, (0, 4, 0): 32,
          (0, 0, 4): 64, (0, 0, 8): 128, (1, 4, 8): 161}
    for pos, code in e2.items():
        if fast.compressed_morton_code(pos, g2) != code or ref.morton_ref(*pos, g2) != code:
            raise SystemExit(f"morton {pos} over {g2} != {code}")
    print("compressed Morton codes ok (grids (9,10,11), (2,5,9), (1,3,7), (3,1,2))")


def build_shard(chunks: dict[int, bytes], minishard_bits: int, preshift: int) -> bytes:
    n_mini = 1 << minishard_bits
    groups = {m: [] for m in range(n_mini)}
    for cid in sorted(chunks):
        groups[(cid >> preshift) & (n_mini - 1)].append(cid)
    body = b""
    table = []
    for m in range(n_mini):
        ids = groups[m]
        if not ids:
            table += [len(body), len(body)]
            continue
        d_id, d_off, sizes = [], [], []
        prev_id, prev_end = 0, 0
        for cid in ids:
            comp = gzip.compress(chunks[cid])
            start = len(body)
            d_id.append(cid - prev_id)
            d_off.append(start - prev_end)
            sizes.append(len(comp))
            body += comp
            prev_id, prev_end = cid, start + len(comp)
        mini = gzip.compress(struct.pack(f"<{3 * len(ids)}Q", *(d_id + d_off + sizes)))
        table += [len(body), len(body) + len(mini)]
        body += mini
    return struct.pack(f"<{2 * n_mini}Q", *table) + body


def test_shard():
    size = (66, 77, 87)  # chunk 8 -> grid (9,10,11), edge remainders 2/5/7
    chunk = 8
    grid = tuple((s + chunk - 1) // chunk for s in size)
    rng = random.Random(7)
    truth = bytearray(size[0] * size[1] * size[2])
    chunks = {}
    absent = 0
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                cid = fast.compressed_morton_code((gx, gy, gz), grid)
                if (gx + 2 * gy + gz) % 9 == 4:
                    absent += 1
                    continue
                origin = (gx * chunk, gy * chunk, gz * chunk)
                dims = tuple(min(chunk, s - o) for s, o in zip(size, origin))
                vals = synth_values(dims, rng, gx + 2 * gy + 3 * gz)
                for (x, y, z), v in vals.items():
                    truth[origin[0] + x + size[0] * (origin[1] + y + size[1] * (origin[2] + z))] = v
                chunks[cid] = encode_chunk(vals, dims)
    shard = build_shard(chunks, 3, 9)
    vol, info = fast.decode_volume(shard, size, (chunk,) * 3, (B, B, B), 3, 9)
    if vol != truth or len(info["missing_chunks"]) != absent:
        raise SystemExit("fast shard decode mismatch")
    if sum(1 for c in info["chunks_per_minishard"] if c) < 2:
        raise SystemExit("synthetic shard did not exercise several minishards")
    vref, listed, missing = ref.decode_volume_ref(shard, size, chunk, 3, 9)
    if vref != truth or listed != len(chunks) or missing != absent:
        raise SystemExit("reference shard decode mismatch")
    print(f"synthetic shard ok: grid={grid} listed={len(chunks)} absent={absent} "
          f"per_minishard={info['chunks_per_minishard']} (absent -> 0)")


if __name__ == "__main__":
    test_morton()
    test_chunks()
    test_narrowing_rejected()
    test_shard()
    print("selftest passed")
