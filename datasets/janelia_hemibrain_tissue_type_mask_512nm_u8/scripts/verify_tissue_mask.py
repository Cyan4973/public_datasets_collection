#!/usr/bin/env python3
"""Independent verifier for the hemibrain tissue-type 512 nm recipe.

Re-derives the volume from the local shard with a separate reference decoder
that shares no code with tissue_mask.py:
  * chunk lookup goes the other way round: for each grid position the
    compressed Morton code is computed bit by bit, hashed (identity >> preshift)
    to its minishard, and searched only in that minishard's index;
  * packed indices are unpacked from one arbitrary-precision integer per block
    (int.from_bytes, shift and mask) instead of byte lookup tables;
  * LUT entries are read as two little-endian uint32 words.
It then re-applies the same tissue-fraction rule (keep z-sections with >= 20%
of voxels in classes 1..6; absent chunks are background 0), checks every
sample byte for byte, and re-checks index fields, class counts, the < 80%
modal-value bound, duplicates, the stats file and the manifest totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import tomllib
from pathlib import Path

DATASET_ID = "janelia_hemibrain_tissue_type_mask_512nm_u8"
SERIES_ID = "hemibrain_tissue_type_512nm_u8"
SHARD_SIZE = 15_861_560
SHARD_MD5 = "7780bf5cf032e5e03e12c0c09529f3db"
INFO_SIZE = 6436
INFO_SHA256 = "78207caddcdc42e4dc89539e23072b2cf96efea44d8684230140bcabb9f481d2"
SX, SY, SZ = 538, 621, 647
C = 64
B = 8
PRESHIFT = 9
MINISHARD_BITS = 3
MIN_TISSUE_FRACTION = 0.20
MAX_MODAL = 0.80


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


def read_minishards_ref(shard: bytes, minishard_bits: int):
    """List of per-minishard dicts {chunk_id: chunk bytes}."""
    n_mini = 2 ** minishard_bits
    hdr = 16 * n_mini
    table = struct.unpack_from(f"<{2 * n_mini}Q", shard, 0)
    minis = []
    for m in range(n_mini):
        start, end = table[2 * m], table[2 * m + 1]
        entries = {}
        if end > start:
            raw = gzip.decompress(shard[hdr + start: hdr + end])
            n = len(raw) // 24
            if n * 24 != len(raw):
                raise SystemExit("minishard index size")
            ids = struct.unpack_from(f"<{n}Q", raw, 0)
            offs = struct.unpack_from(f"<{n}Q", raw, 8 * n)
            sizes = struct.unpack_from(f"<{n}Q", raw, 16 * n)
            cid = 0
            pos = hdr
            for i in range(n):
                cid += ids[i]
                pos += offs[i]
                entries[cid] = shard[pos: pos + sizes[i]]
                if len(entries[cid]) != sizes[i]:
                    raise SystemExit("chunk truncated")
                pos += sizes[i]
        minis.append(entries)
    return minis


def decode_chunk_ref(data: bytes, dims, origin, vol: bytearray, size, max_label=7):
    cx, cy, cz = dims
    X, Y, _ = size
    nwords = len(data) // 4
    words = struct.unpack(f"<{nwords}I", data)
    base = words[0]
    gbx, gby, gbz = (cx + B - 1) // B, (cy + B - 1) // B, (cz + B - 1) // B
    for bzi in range(gbz):
        for byi in range(gby):
            for bxi in range(gbx):
                bi = bxi + gbx * (byi + gby * bzi)
                w0 = words[base + 2 * bi]
                voff = words[base + 2 * bi + 1]
                lut = base + (w0 & 0xFFFFFF)
                nb = w0 >> 24
                if nb not in (0, 1, 2, 4, 8, 16, 32):
                    raise SystemExit(f"bad encoded bits {nb}")
                if nb == 0:
                    ks = [0] * (B * B * B)
                else:
                    nw = B * B * B * nb // 32
                    s = base + voff
                    if s + nw > nwords:
                        raise SystemExit("packed values beyond chunk")
                    big = int.from_bytes(data[4 * s: 4 * (s + nw)], "little")
                    mask = (1 << nb) - 1
                    ks = [(big >> (i * nb)) & mask for i in range(B * B * B)]
                labels = {}
                for k in set(ks):
                    lo, hi = words[lut + 2 * k], words[lut + 2 * k + 1]
                    v = lo | (hi << 32)
                    if v > max_label:
                        raise SystemExit(f"label {v} > {max_label}: uint8 narrowing not lossless")
                    labels[k] = v
                for z in range(min(B, cz - bzi * B)):
                    for y in range(min(B, cy - byi * B)):
                        gy_ = origin[1] + byi * B + y
                        gz_ = origin[2] + bzi * B + z
                        row = origin[0] + bxi * B + X * (gy_ + Y * gz_)
                        i0 = B * (y + B * z)
                        w = min(B, cx - bxi * B)
                        vol[row: row + w] = bytes(labels[k] for k in ks[i0: i0 + w])


def decode_volume_ref(shard: bytes, size=(SX, SY, SZ), chunk=C, minishard_bits=MINISHARD_BITS, preshift=PRESHIFT):
    grid = tuple((s + chunk - 1) // chunk for s in size)
    minis = read_minishards_ref(shard, minishard_bits)
    vol = bytearray(size[0] * size[1] * size[2])
    used = 0
    missing = 0
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                cid = morton_ref(gx, gy, gz, grid)
                m = (cid >> preshift) % (2 ** minishard_bits)
                data = minis[m].get(cid)
                if data is None:
                    missing += 1
                    continue
                used += 1
                origin = (gx * chunk, gy * chunk, gz * chunk)
                dims = tuple(min(chunk, s - o) for s, o in zip(size, origin))
                decode_chunk_ref(gzip.decompress(data), dims, origin, vol, size)
    listed = sum(len(m) for m in minis)
    if listed != used:
        raise SystemExit(f"{listed - used} listed chunks are outside the grid or in the wrong minishard")
    return vol, listed, missing


def verify(args) -> None:
    dl = args.download_dir.resolve()
    data_root = args.data_root.resolve()
    shard_path, info_path = dl / "0.shard", dl / "info"
    if shard_path.stat().st_size != SHARD_SIZE or hashlib.md5(shard_path.read_bytes()).hexdigest() != SHARD_MD5:
        raise SystemExit("shard identity mismatch")
    if info_path.stat().st_size != INFO_SIZE or hashlib.sha256(info_path.read_bytes()).hexdigest() != INFO_SHA256:
        raise SystemExit("info identity mismatch")
    vol, listed, missing = decode_volume_ref(shard_path.read_bytes())
    print(f"reference decode listed_chunks={listed} missing_chunks={missing}", flush=True)

    n = SX * SY
    expected = {}
    for z in range(SZ):
        plane = bytes(vol[z * n: (z + 1) * n])
        counts = [0] * 8
        for c in range(8):
            counts[c] = plane.count(bytes((c,)))
        if sum(counts) != n:
            raise SystemExit(f"z={z}: values outside 0..7")
        tissue = n - counts[0] - counts[7]
        if tissue / n >= MIN_TISSUE_FRACTION:
            expected[z] = (plane, counts)
    rows = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    if len(rows) != len(expected):
        raise SystemExit(f"index rows {len(rows)} != expected kept z-sections {len(expected)}")
    out_dir = args.samples_dir.resolve() / SERIES_ID
    files_on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(files_on_disk) != len(rows):
        raise SystemExit("unexpected extra/missing sample files")
    digests = set()
    total_bytes = 0
    zs = []
    for row in rows:
        z = row["z_index"]
        if z not in expected:
            raise SystemExit(f"z={z} should have been dropped by the tissue-fraction rule")
        payload, counts = expected.pop(z)
        present = [c for c in range(8) if counts[c]]
        mn, mx = min(present), max(present)
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                         ("value_count", n), ("sample_size_bytes", n), ("min", mn), ("max", mx),
                         ("class_counts", counts), ("shape", [SY, SX])):
            if row.get(key) != val:
                raise SystemExit(f"index field {key} mismatch at z={z}: {row.get(key)} != {val}")
        modal = max(counts) / n
        if modal >= MAX_MODAL:
            raise SystemExit(f"z={z}: modal value share {modal:.4f} >= 0.80")
        if len(present) < 2:
            raise SystemExit(f"constant sample z={z}")
        actual = (data_root / row["sample_path"]).read_bytes()
        if actual != payload:
            raise SystemExit(f"sample bytes differ from reference decode at z={z}")
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row["sample_sha256"] or digest in digests:
            raise SystemExit(f"sha mismatch or duplicate sample z={z}")
        digests.add(digest)
        total_bytes += len(actual)
        zs.append(z)
    if expected:
        raise SystemExit(f"kept z-sections missing from index: {sorted(expected)[:5]}")
    if zs != sorted(zs):
        raise SystemExit("index rows are not in native z order")

    stats = json.loads(args.stats.read_text())
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total_bytes \
            or stats["missing_chunk_count"] != missing or stats["listed_chunks"] != listed:
        raise SystemExit("stats disagree with reference")
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes must be {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} z={zs[0]}..{zs[-1]} "
          f"listed_chunks={listed} missing_chunks={missing}")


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
