#!/usr/bin/env python3
"""Independent verifier for the Male CNS v1.0 2048 nm segmentation recipe.

Re-derives the volume from the local shard with a separate, deliberately
simple per-voxel reference decoder (no shared code with malecns_seg.py),
checks the upper 32-bit word of EVERY decoded voxel is zero, re-applies the
same tissue-extent sample rule (emit a z-section only if at least 5% of its
voxels, i.e. >= 5631 of 112,608, are nonzero; absent chunks are background 0), and checks every sample file byte-for-byte, plus the
index, stats (incl. id-width statistics), manifest totals and non-degeneracy.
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
from collections import Counter
from pathlib import Path

DATASET_ID = "janelia_malecns_v10_connectome_segmentation_2um_u32"
SERIES_ID = "malecns_v10_body_id_2048nm_u32"
SHARD_SIZE = 10_628_468
SHARD_MD5 = "a9e872bcb9b2f8e5d225212879dcf1db"
INFO_SIZE = 7606
INFO_MD5 = "fbb0954aa9cbc273ec1c46a210c3f3c6"
SX, SY, SZ = 368, 306, 526
C = 64
B = 8
MINISHARD_BITS = 1
PRESHIFT_BITS = 9
EXPECTED_LISTED = 113
SHARD_SHA256 = "88e884532edee0a5035d2edff82028e1f093b8ccc9df671d673b5b43cfe0e43e"
TISSUE_MIN_NONZERO = 5631  # 5% of 368 * 306 = 112,608 voxels, rounded up


class RefHighWord(Exception):
    pass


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


def read_shard_ref(shard: bytes, minishard_bits=MINISHARD_BITS, preshift_bits=PRESHIFT_BITS):
    nm = 2 ** minishard_bits
    hdr = 16 * nm
    pairs = struct.unpack_from(f"<{2 * nm}Q", shard, 0)
    out = {}
    for m in range(nm):
        start, end = pairs[2 * m], pairs[2 * m + 1]
        if start == end:
            continue
        raw = gzip.decompress(shard[hdr + start: hdr + end])
        n = len(raw) // 24
        assert n * 24 == len(raw)
        ids = struct.unpack_from(f"<{n}Q", raw, 0)
        offs = struct.unpack_from(f"<{n}Q", raw, 8 * n)
        sizes = struct.unpack_from(f"<{n}Q", raw, 16 * n)
        cid = 0
        pos = hdr
        for i in range(n):
            cid += ids[i]
            pos += offs[i]
            if (cid // (2 ** preshift_bits)) % nm != m:
                raise SystemExit(f"chunk {cid} in wrong minishard {m}")
            if cid in out:
                raise SystemExit(f"duplicate chunk {cid}")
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
                if words[lut + 2 * k + 1] != 0:
                    raise RefHighWord(f"voxel {(origin[0] + x, origin[1] + y, origin[2] + z)} high word "
                                      f"{words[lut + 2 * k + 1]}")
                vol[row + x] = words[lut + 2 * k]


def decode_volume_ref(shard: bytes, size=(SX, SY, SZ), chunk=C, minishard_bits=MINISHARD_BITS,
                      preshift_bits=PRESHIFT_BITS):
    grid = tuple((s + chunk - 1) // chunk for s in size)
    chunks = read_shard_ref(shard, minishard_bits, preshift_bits)
    vol = array("I", [0]) * (size[0] * size[1] * size[2])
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
    if hashlib.sha256(shard_path.read_bytes()).hexdigest() != SHARD_SHA256:
        raise SystemExit("shard sha256 mismatch")
    if -(-5 * SX * SY // 100) != TISSUE_MIN_NONZERO:
        raise SystemExit("tissue threshold is not ceil(5% of plane)")
    try:
        vol, listed, missing = decode_volume_ref(shard_path.read_bytes())
    except RefHighWord as exc:
        raise SystemExit(f"uint64 label with nonzero upper word; uint32 narrowing invalid: {exc}")
    if listed != EXPECTED_LISTED:
        raise SystemExit(f"listed chunks {listed}")
    print(f"reference decode listed_chunks={listed} missing_chunks={missing}; every voxel high word == 0", flush=True)

    n = SX * SY
    expected = {}
    all_counts: Counter = Counter()
    kept_counts: Counter = Counter()
    empty_z, below_z = [], []
    for z in range(SZ):
        plane = vol[z * n: (z + 1) * n]
        cnt = Counter(plane)
        all_counts.update(cnt)
        zeros = cnt.get(0, 0)
        if zeros == n:
            empty_z.append(z)
        elif n - zeros < TISSUE_MIN_NONZERO:
            below_z.append(z)
        else:
            kept_counts.update(cnt)
            if sys.byteorder != "little":
                plane.byteswap()
            payload = plane.tobytes()
            expected[z] = (payload, min(cnt), max(cnt), zeros / n, len(cnt) - (1 if zeros else 0))
    rows = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    if len(rows) != len(expected):
        raise SystemExit(f"index rows {len(rows)} != expected z-sections meeting the tissue rule {len(expected)}")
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
            raise SystemExit(f"z={z} has < {TISSUE_MIN_NONZERO} labelled voxels and should not be emitted")
        payload, mn, mx, zf, dnz = expected.pop(z)
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                         ("value_count", n), ("sample_size_bytes", 4 * n), ("min", mn), ("max", mx),
                         ("distinct_nonzero", dnz), ("role", "primary")):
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
        if round((1 - zf) * n) < TISSUE_MIN_NONZERO:
            raise SystemExit(f"emitted plane z={z} is below the tissue threshold")
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row["sample_sha256"] or digest in digests:
            raise SystemExit(f"sha mismatch or duplicate sample z={z}")
        digests.add(digest)
        total_bytes += len(actual)
        gmin = mn if gmin is None else min(gmin, mn)
        gmax = mx if gmax is None else max(gmax, mx)
    if expected:
        raise SystemExit(f"z-sections meeting the tissue rule missing from index: {sorted(expected)[:5]}")

    def width_stats(cnt: Counter):
        nzv = sum(c for v, c in cnt.items() if v)
        return {
            "max_id": max(cnt),
            "distinct_nonzero_ids": len(cnt) - (1 if 0 in cnt else 0),
            "nonzero_voxels": nzv,
            "frac16": sum(c for v, c in cnt.items() if v > 0xFFFF) / nzv,
            "frac24": sum(c for v, c in cnt.items() if v > 0xFFFFFF) / nzv,
        }

    vol_ws = width_stats(all_counts)
    emi_ws = width_stats(kept_counts)
    if emi_ws["max_id"] != gmax:
        raise SystemExit("emitted max id disagrees with sample maxima")
    if gmax <= 0xFFFF:
        raise SystemExit("no emitted body IDs above 65535; 32-bit width would be hollow")

    stats = json.loads(args.stats.read_text())
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total_bytes \
            or stats["missing_chunk_count"] != missing \
            or stats["tissue_min_nonzero"] != TISSUE_MIN_NONZERO \
            or stats["dropped_all_background_z"] != empty_z \
            or stats["dropped_below_tissue_threshold_z"] != below_z:
        raise SystemExit("stats header disagrees with reference")
    for key, ws in (("id_stats", emi_ws), ("id_stats_volume", vol_ws)):
        ids = stats[key]
        if ids["max_id"] != ws["max_id"] or ids["distinct_nonzero_ids"] != ws["distinct_nonzero_ids"] \
                or ids["nonzero_voxels"] != ws["nonzero_voxels"] \
                or abs(ids["frac_nonzero_voxels_above_65535"] - ws["frac16"]) > 1e-12 \
                or abs(ids["frac_nonzero_voxels_above_2_24"] - ws["frac24"]) > 1e-12:
            raise SystemExit(f"{key} disagrees with reference")
    kept_flags = [z for z, s in enumerate(stats["per_slice"]) if s["kept"]]
    if kept_flags != sorted(r["z_index"] for r in rows):
        raise SystemExit("per_slice kept flags disagree with emitted planes")
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes must be {len(rows)}/{total_bytes}")
    for label, ws in (("emitted planes", emi_ws), ("whole volume", vol_ws)):
        print(f"id-width report ({label}): max_id={ws['max_id']} distinct_nonzero_ids={ws['distinct_nonzero_ids']} "
              f"nonzero_voxels={ws['nonzero_voxels']} frac_nonzero_voxels>65535={ws['frac16']:.4f} "
              f"frac_nonzero_voxels>2^24={ws['frac24']:.4f}")
    print(f"dropped all-background={len(empty_z)} below-threshold={len(below_z)}; "
          f"emitted labelled-voxel share={emi_ws['nonzero_voxels'] / vol_ws['nonzero_voxels']:.4f}")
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
