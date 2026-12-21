#!/usr/bin/env python3
"""Synthetic self-test for both Male CNS decoders (fast build decoder and
independent reference verifier). Run by build.sh before touching real data.

Covers: every encoded_bits width 0/1/2/4/8/16/32; uint64 LUT entries whose
upper word is zero, with values up to 2^32-1 (decoded to uint32); rejection of
any LUT entry with a nonzero upper word by both decoders (lossless-narrowing
guard); edge chunks truncated to the real 368/306/526 remainders (48 x 50 x 14);
compressed Morton codes over the real grid (6,5,9) and over unequal grids; and
complete synthetic shards with minishard_bits=1 (both minishards populated,
identity hash with preshift) and absent chunks (background 0).
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import malecns_seg as fast  # noqa: E402
import verify_malecns as ref  # noqa: E402

B = 8
BITS_FOR = [(1, 0), (2, 1), (4, 2), (16, 4), (256, 8), (512, 16)]


def needed_bits(n_unique: int) -> int:
    for limit, bits in BITS_FOR:
        if n_unique <= limit:
            return bits
    raise ValueError


def encode_chunk(values, dims, force_bits=None) -> bytes:
    """values[(x,y,z)] for chunk-local coords; returns compressed_segmentation bytes (uint64 LUT)."""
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
    pool = ([rng.randrange(1 << 24, 1 << 32) for _ in range(400)] + [(1 << 32) - 1]
            + [rng.randrange(1, 1 << 16) for _ in range(200)] + [rng.randrange(1 << 16, 1 << 24) for _ in range(199)])
    for z in range(cz):
        for y in range(cy):
            for x in range(cx):
                kb = (x // B) + 3 * (y // B) + 7 * (z // B)
                mode = (kb + regime) % 8
                if mode == 0:
                    v = 0
                elif mode == 1:
                    v = pool[kb % 50]
                elif mode == 2:
                    v = pool[(x + y + z) % 2]
                elif mode == 3:
                    v = pool[(x * 3 + y) % 4]
                elif mode == 4:
                    v = pool[(x + 2 * y + 5 * z) % 13]
                elif mode == 5:
                    v = pool[(x * 7 + y * 11 + z * 13) % 200]
                elif mode == 6:
                    v = pool[rng.randrange(800)]  # up to 512 distinct -> 16 bits
                else:
                    v = rng.choice((0, pool[400], pool[3]))
                vals[(x, y, z)] = v
    return vals


def decode_both(data, dims):
    out = {}
    for name in ("fast", "ref"):
        vol = array("I", [0]) * (dims[0] * dims[1] * dims[2])
        hist = {}
        if name == "fast":
            fast.decode_chunk_into(data, dims, (0, 0, 0), vol, dims, (B, B, B), hist)
        else:
            ref.decode_chunk_ref(data, dims, (0, 0, 0), vol, dims)
        out[name] = (vol, hist)
    return out


def check_chunk(dims, regime, force=None):
    rng = random.Random(1000 + regime + dims[0])
    vals = synth_values(dims, rng, regime)
    data = encode_chunk(vals, dims, force)
    res = decode_both(data, dims)
    for name, (vol, _) in res.items():
        for (x, y, z), v in vals.items():
            got = vol[x + dims[0] * (y + dims[1] * z)]
            if got != v:
                raise SystemExit(f"{name} decoder mismatch dims={dims} at {(x, y, z)}: {got} != {v}")
    return res["fast"][1]


def test_chunks():
    seen = {}
    force32 = lambda bi: 32 if bi % 9 == 4 else None  # noqa: E731
    for dims, regime, force in [((64, 64, 64), 0, None), ((48, 50, 14), 1, None), ((64, 50, 64), 2, force32),
                                ((48, 64, 14), 3, force32), ((16, 16, 16), 5, lambda bi: 32), ((8, 8, 8), 6, None)]:
        hist = check_chunk(dims, regime, force)
        for k, v in hist.items():
            seen[k] = seen.get(k, 0) + v
    missing = [b for b in (0, 1, 2, 4, 8, 16, 32) if b not in seen]
    if missing:
        raise SystemExit(f"self-test did not exercise encoded_bits {missing}: {seen}")
    print(f"chunk decoders ok; encoded_bits exercised: {dict(sorted(seen.items()))}")


def test_high_word_rejection():
    """A single voxel whose uint64 label is >= 2^32 must abort both decoders."""
    rng = random.Random(42)
    for dims, regime, bad_value in [((16, 16, 16), 2, 1 << 32), ((16, 16, 16), 6, (5 << 32) | 7),
                                    ((8, 8, 8), 0, 1 << 40)]:
        vals = synth_values(dims, rng, regime)
        vals[(3, 5, 6)] = bad_value
        data = encode_chunk(vals, dims)
        vol = array("I", [0]) * (dims[0] * dims[1] * dims[2])
        try:
            fast.decode_chunk_into(data, dims, (0, 0, 0), vol, dims, (B, B, B), {})
        except fast.HighWordError:
            pass
        else:
            raise SystemExit(f"fast decoder accepted label {bad_value} >= 2^32")
        try:
            ref.decode_chunk_ref(data, dims, (0, 0, 0), vol, dims)
        except ref.RefHighWord:
            pass
        else:
            raise SystemExit(f"reference decoder accepted label {bad_value} >= 2^32")
    # constant (encoded_bits 0) block with a high word
    vals = {(x, y, z): (1 << 33) for x in range(8) for y in range(8) for z in range(8)}
    data = encode_chunk(vals, (8, 8, 8))
    vol = array("I", [0]) * 512
    for f, exc in ((lambda: fast.decode_chunk_into(data, (8, 8, 8), (0, 0, 0), vol, (8, 8, 8), (B, B, B), {}),
                    fast.HighWordError),
                   (lambda: ref.decode_chunk_ref(data, (8, 8, 8), (0, 0, 0), vol, (8, 8, 8)), ref.RefHighWord)):
        try:
            f()
        except exc:
            continue
        raise SystemExit("constant block with nonzero high word was accepted")
    print("high-word guard ok (labels >= 2^32 rejected by both decoders)")


def test_morton():
    grid = (6, 5, 9)  # real 2048 nm grid; bits (3,3,4)
    # (5,4,8): x=101b -> out bits 0 (level 0) and 6 (level 2); y=100b -> out bit 7; z=1000b -> out bit 9
    expect = {(0, 0, 0): 0, (1, 0, 0): 1, (0, 1, 0): 2, (0, 0, 1): 4, (2, 0, 0): 8, (0, 0, 8): 512,
              (5, 4, 8): 1 + 64 + 128 + 512, (1, 1, 1): 7, (4, 0, 0): 64, (0, 4, 0): 128, (0, 0, 4): 256}
    for pos, code in expect.items():
        for f in (lambda p: fast.compressed_morton_code(p, grid), lambda p: ref.morton_ref(*p, grid)):
            if f(pos) != code:
                raise SystemExit(f"morton {pos} over {grid}: {f(pos)} != {code}")
    g2 = (2, 5, 9)
    e2 = {(1, 0, 0): 1, (0, 1, 0): 2, (0, 0, 1): 4, (0, 2, 0): 8, (0, 0, 2): 16, (0, 4, 0): 32,
          (0, 0, 4): 64, (0, 0, 8): 128, (1, 4, 8): 161}
    for pos, code in e2.items():
        if fast.compressed_morton_code(pos, g2) != code or ref.morton_ref(*pos, g2) != code:
            raise SystemExit(f"morton {pos} over {g2} != {code}")
    for g in (grid, g2, (1, 3, 7), (3, 1, 2)):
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
    print("compressed Morton codes ok (grids (6,5,9), (2,5,9), (1,3,7), (3,1,2))")


def build_shard(chunks: dict[int, bytes], minishard_bits: int, preshift_bits: int) -> bytes:
    nm = 1 << minishard_bits
    payload = b""
    minis = []
    for m in range(nm):
        ids = sorted(c for c in chunks if (c >> preshift_bits) & (nm - 1) == m)
        deltas_id, deltas_off, sizes = [], [], []
        prev_id, prev_end = 0, 0  # spec: offset deltas restart at 0 in every minishard
        for cid in ids:
            comp = gzip.compress(chunks[cid])
            start = len(payload)
            deltas_id.append(cid - prev_id)
            deltas_off.append(start - prev_end)
            sizes.append(len(comp))
            payload += comp
            prev_id, prev_end = cid, start + len(comp)
        minis.append(gzip.compress(struct.pack(f"<{3 * len(ids)}Q", *(deltas_id + deltas_off + sizes))) if ids else b"")
    # Layout like the real shard: all chunk data, then the minishard indices.
    header = []
    pos = len(payload)
    tail = b""
    for mi in minis:
        header += [pos, pos + len(mi)]
        pos += len(mi)
        tail += mi
    return struct.pack(f"<{2 * nm}Q", *header) + payload + tail


def run_shard_case(size, chunk, minishard_bits, preshift_bits, label):
    grid = tuple((s + chunk - 1) // chunk for s in size)
    rng = random.Random(7 + chunk)
    truth = array("I", [0]) * (size[0] * size[1] * size[2])
    chunks = {}
    absent = 0
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                cid = fast.compressed_morton_code((gx, gy, gz), grid)
                if (gx + gy + gz) % 7 == 3:
                    absent += 1
                    continue
                origin = (gx * chunk, gy * chunk, gz * chunk)
                dims = tuple(min(chunk, s - o) for s, o in zip(size, origin))
                vals = synth_values(dims, rng, gx + 2 * gy + 3 * gz)
                for (x, y, z), v in vals.items():
                    truth[origin[0] + x + size[0] * (origin[1] + y + size[1] * (origin[2] + z))] = v
                chunks[cid] = encode_chunk(vals, dims)
    shard = build_shard(chunks, minishard_bits, preshift_bits)
    vol, info = fast.decode_volume(shard, size, (chunk,) * 3, (B, B, B), minishard_bits, preshift_bits)
    counts = info["minishard_chunk_counts"]
    if vol != truth or len(info["missing_chunks"]) != absent or sum(counts) != len(chunks):
        raise SystemExit(f"fast shard decode mismatch ({label})")
    if minishard_bits and min(counts) == 0:
        raise SystemExit(f"synthetic shard did not populate every minishard ({label}): {counts}")
    vref, listed, missing = ref.decode_volume_ref(shard, size, chunk, minishard_bits, preshift_bits)
    if vref != truth or listed != len(chunks) or missing != absent:
        raise SystemExit(f"reference shard decode mismatch ({label})")
    if minishard_bits:
        # Decoding with a wrong preshift puts chunks in the "wrong" minishard: both parsers must refuse.
        wrong = preshift_bits + 1
        ok_fast = ok_ref = False
        try:
            fast.parse_shard(shard, minishard_bits, wrong)
        except ValueError:
            ok_fast = True
        try:
            ref.read_shard_ref(shard, minishard_bits, wrong)
        except SystemExit:
            ok_ref = True
        if not (ok_fast and ok_ref):
            raise SystemExit(f"minishard hash check not enforced ({label})")
    print(f"synthetic shard ok ({label}): grid={grid} listed={len(chunks)} minishards={counts} "
          f"absent={absent} (absent -> 0)")


def test_shards():
    # Real-geometry analogue: chunk 16 with the real remainders 48/64*16=12, 50/64*16~13, 14->4,
    # giving the real (6,5,9) grid; preshift 9 sends the gz=8 layer to minishard 1, as in the real shard.
    run_shard_case((92, 77, 132), 16, 1, 9, "grid (6,5,9), minishard_bits=1, preshift=9")
    run_shard_case((20, 70, 140), 16, 1, 5, "grid (2,5,9), minishard_bits=1, preshift=5")
    run_shard_case((20, 70, 140), 16, 0, 9, "grid (2,5,9), minishard_bits=0")


if __name__ == "__main__":
    test_morton()
    test_chunks()
    test_high_word_rejection()
    test_shards()
    print("selftest passed")
