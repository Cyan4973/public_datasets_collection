#!/usr/bin/env python3
"""Independent verifier for the hemibrain v1.2 1024 nm segmentation recipe.

Re-derives the volume from the local shard with a separate, deliberately
simple per-voxel reference decoder (no shared code with hemibrain_seg.py),
re-applies the same tissue-extent rule (keep z-sections with >= 20% nonzero
voxels; absent chunks are background 0), and checks every sample file
byte-for-byte, plus the index, stats, manifest totals and non-degeneracy.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "janelia_hemibrain_v12_connectome_segmentation_1um_u64"
SERIES_ID = "hemibrain_v12_body_id_1024nm_u64"
SHARD_SIZE = 21_758_008
SHARD_MD5 = "f48497b172c7bef9eca54a85ec46d414"
INFO_SIZE = 3472
INFO_MD5 = "e37f656ecca8276fdd56788ad4fc2880"
SX, SY, SZ = 269, 309, 324
C = 64
B = 8
MIN_LABELLED_FRACTION = 0.20
EXPECTED_LISTED = 140


def morton_ref(gx, gy, gz, grid):
    """Reference compressed Morton code, written bit-by-bit from the spec."""
    bits = []
    for g in grid:
        nb = 0
        while (1 << nb) < g:
            nb += 1
        bits.append(nb)
    pos = (gx, gy, gz)
    out = []
    for level in range(max(bits)):
        for d in range(3):
            if level < bits[d]:
                out.append((pos[d] >> level) & 1)
    return sum(bit << i for i, bit in enumerate(out))


def read_shard_ref(shard: bytes):
    start, end = struct.unpack_from("<QQ", shard, 0)
    raw = gzip.decompress(shard[16 + start: 16 + end])
    n = len(raw) // 24
    assert n * 24 == len(raw)
    ids = struct.unpack_from(f"<{n}Q", raw, 0)
    offs = struct.unpack_from(f"<{n}Q", raw, 8 * n)
    sizes = struct.unpack_from(f"<{n}Q", raw, 16 * n)
    out = {}
    cid = 0
    pos = 16
    for i in range(n):
        cid += ids[i]
        pos += offs[i]
        out[cid] = shard[pos: pos + sizes[i]]
        if len(out[cid]) != sizes[i]:
            raise SystemExit("chunk truncated")
        pos += sizes[i]
    return out


def decode_chunk_ref(data: bytes, dims, origin, vol: array, size):
    cx, cy, cz = dims
    X, Y, _ = size
    nwords = len(data) // 4
    words = struct.unpack(f"<{nwords}I", data)
    base = words[0]
    gbx, gby = (cx + B - 1) // B, (cy + B - 1) // B
    for z in range(cz):
        for y in range(cy):
            row = origin[0] + X * (origin[1] + y + Y * (origin[2] + z))
            for x in range(cx):
                bi = x // B + gbx * (y // B + gby * (z // B))
                w0 = words[base + 2 * bi]
                voff = words[base + 2 * bi + 1]
                lut = base + (w0 & 0xFFFFFF)
                nb = w0 >> 24
                if nb not in (0, 1, 2, 4, 8, 16, 32):
                    raise SystemExit(f"bad encoded bits {nb}")
                if nb == 0:
                    k = 0
                else:
                    i = (x % B) + B * ((y % B) + B * (z % B))
                    bitpos = i * nb
                    word = words[base + voff + bitpos // 32]
                    k = (word >> (bitpos % 32)) & ((1 << nb) - 1)
                vol[row + x] = words[lut + 2 * k] | (words[lut + 2 * k + 1] << 32)


def decode_volume_ref(shard: bytes, size=(SX, SY, SZ), chunk=C):
    grid = tuple((s + chunk - 1) // chunk for s in size)
    chunks = read_shard_ref(shard)
    vol = array("Q", [0]) * (size[0] * size[1] * size[2])
    seen = set()
    missing = 0
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                cid = morton_ref(gx, gy, gz, grid)
                seen.add(cid)
                if cid not in chunks:
                    missing += 1
                    continue
                origin = (gx * chunk, gy * chunk, gz * chunk)
                dims = tuple(min(chunk, s - o) for s, o in zip(size, origin))
                decode_chunk_ref(gzip.decompress(chunks[cid]), dims, origin, vol, size)
    extra = set(chunks) - seen
    if extra:
        raise SystemExit(f"listed chunks outside grid: {sorted(extra)[:5]}")
    return vol, len(chunks), missing


def md5_file(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def verify(args) -> None:
    dl = args.download_dir.resolve()
    data_root = args.data_root.resolve()
    shard_path, info_path = dl / "0.shard", dl / "info"
    for p, sz, md5 in ((shard_path, SHARD_SIZE, SHARD_MD5), (info_path, INFO_SIZE, INFO_MD5)):
        if p.stat().st_size != sz or md5_file(p) != md5:
            raise SystemExit(f"source identity mismatch {p}")
    vol, listed, missing = decode_volume_ref(shard_path.read_bytes())
    if listed != EXPECTED_LISTED:
        raise SystemExit(f"listed chunks {listed}")
    print(f"reference decode listed_chunks={listed} missing_chunks={missing}", flush=True)

    n = SX * SY
    expected = {}
    for z in range(SZ):
        plane = vol[z * n: (z + 1) * n]
        zeros = plane.count(0)
        if (n - zeros) / n >= MIN_LABELLED_FRACTION:
            if sys.byteorder != "little":
                plane.byteswap()
            payload = plane.tobytes()
            if sys.byteorder != "little":
                plane.byteswap()
            expected[z] = (payload, min(plane), max(plane), zeros / n)
    rows = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    if len(rows) != len(expected):
        raise SystemExit(f"index rows {len(rows)} != expected kept z-sections {len(expected)}")
    out_dir = args.samples_dir.resolve() / SERIES_ID
    files_on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(files_on_disk) != len(rows):
        raise SystemExit("unexpected extra/missing sample files")
    digests = set()
    total_bytes = 0
    gmin, gmax = None, None
    for row in rows:
        z = row["z_index"]
        if z not in expected:
            raise SystemExit(f"z={z} should have been dropped by the tissue-extent rule")
        payload, mn, mx, zf = expected.pop(z)
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                         ("value_count", n), ("sample_size_bytes", 8 * n), ("min", mn), ("max", mx)):
            if row.get(key) != val:
                raise SystemExit(f"index field {key} mismatch at z={z}: {row.get(key)} != {val}")
        if abs(row["zero_fraction"] - zf) > 1e-8:
            raise SystemExit(f"zero_fraction mismatch z={z}")
        path = data_root / row["sample_path"]
        actual = path.read_bytes()
        if actual != payload:
            raise SystemExit(f"sample bytes differ from reference decode at z={z}")
        if mn == mx:
            raise SystemExit(f"constant sample z={z}")
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row["sample_sha256"] or digest in digests:
            raise SystemExit(f"sha mismatch or duplicate sample z={z}")
        digests.add(digest)
        total_bytes += len(actual)
        gmin = mn if gmin is None else min(gmin, mn)
        gmax = mx if gmax is None else max(gmax, mx)
    if expected:
        raise SystemExit(f"kept z-sections missing from index: {sorted(expected)[:5]}")
    if gmax < (1 << 32):
        raise SystemExit("no body IDs above 2^32; 64-bit width would be hollow")

    stats = json.loads(args.stats.read_text())
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total_bytes \
            or stats["missing_chunk_count"] != missing:
        raise SystemExit("stats disagree with reference")
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes must be {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} range={gmin}..{gmax} missing_chunks={missing}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--stats", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    verify(p.parse_args())


if __name__ == "__main__":
    main()
