#!/usr/bin/env python3
"""Pure-stdlib decoder for the MICrONS minnie65 static segmentation shard.

Format chain (Neuroglancer precomputed):
  info JSON -> scale "2048x2048x2560" -> neuroglancer_uint64_sharded_v1 with
  shard_bits=0, minishard_bits=0 (one file, 0.shard, one minishard) ->
  gzip minishard index of 3n uint64 (delta chunk ids, delta offsets, sizes) ->
  gzip chunk payloads -> compressed_segmentation (uint64, one channel).

Subcommands:
  validate-shard  structural check used by download.sh
  build           decode, apply the tissue-extent rule, write samples + index
  verify          independent re-check of the realized output
  selftest        synthetic round-trip of the shard + compressed_segmentation path
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import random
import struct
import sys
from array import array
from itertools import chain
from pathlib import Path

DATASET_ID = "bossdb_microns_minnie65_static_segmentation_2um_u64"
SERIES_ID = "minnie65_v117_static_seg_root_id_2048nm_u64"
SCALE_KEY = "2048x2048x2560"
# Tissue-extent rule: a z-section is kept iff at least this share of its
# voxels carries a nonzero (non-background) root id.
MIN_NONZERO_SHARE = 0.05
# ChunkedGraph root ids carry the layer id in the top 8 bits; the minnie65
# graph has 12 layers, so every nonzero root id is expected to have
# (id >> 56) == 12.
ROOT_LAYER = 12

if sys.byteorder != "little":  # pragma: no cover - output must be LE
    raise SystemExit("this script writes native arrays and requires a little-endian host")


# --------------------------------------------------------------------------
# info / sharding
# --------------------------------------------------------------------------

def load_scale(info_path: Path) -> dict:
    info = json.loads(info_path.read_text(encoding="utf-8"))
    if info.get("@type") != "neuroglancer_multiscale_volume":
        raise SystemExit("info: not a neuroglancer_multiscale_volume")
    if info.get("data_type") != "uint64" or info.get("num_channels") != 1:
        raise SystemExit("info: expected single-channel uint64")
    if info.get("type") != "segmentation":
        raise SystemExit("info: expected type=segmentation")
    scales = [s for s in info["scales"] if s.get("key") == SCALE_KEY]
    if len(scales) != 1:
        raise SystemExit(f"info: scale {SCALE_KEY} missing or duplicated")
    s = scales[0]
    if s.get("encoding") != "compressed_segmentation":
        raise SystemExit("info: expected compressed_segmentation encoding")
    sh = s.get("sharding") or {}
    expect = {
        "@type": "neuroglancer_uint64_sharded_v1",
        "hash": "identity",
        "data_encoding": "gzip",
        "minishard_index_encoding": "gzip",
        "minishard_bits": 0,
        "shard_bits": 0,
    }
    for k, v in expect.items():
        if sh.get(k) != v:
            raise SystemExit(f"info: sharding {k}={sh.get(k)!r}, expected {v!r}")
    if len(s["chunk_sizes"]) != 1:
        raise SystemExit("info: expected exactly one chunk size")
    return {
        "size": tuple(int(v) for v in s["size"]),
        "chunk": tuple(int(v) for v in s["chunk_sizes"][0]),
        "block": tuple(int(v) for v in s["compressed_segmentation_block_size"]),
        "resolution": tuple(s["resolution"]),
        "voxel_offset": tuple(s["voxel_offset"]),
    }


def grid_dims(scale: dict) -> tuple[int, int, int]:
    return tuple(-(-scale["size"][i] // scale["chunk"][i]) for i in range(3))  # type: ignore


def compressed_morton(pos: tuple[int, int, int], grid: tuple[int, int, int]) -> int:
    bits = [max(0, (g - 1).bit_length()) for g in grid]
    code = 0
    j = 0
    for i in range(max(bits)):
        for d in range(3):
            if i < bits[d]:
                code |= ((pos[d] >> i) & 1) << j
                j += 1
    return code


def read_minishard(shard_path: Path) -> dict[int, tuple[int, int]]:
    """Return chunk_id -> (absolute byte offset, byte length)."""
    with open(shard_path, "rb") as fh:
        head = fh.read(16)
        if len(head) != 16:
            raise SystemExit("shard: truncated shard index")
        start, end = struct.unpack("<QQ", head)
        total = os.fstat(fh.fileno()).st_size
        if not (0 <= start < end and 16 + end == total):
            raise SystemExit(f"shard: index range [{start},{end}) inconsistent with size {total}")
        fh.seek(16 + start)
        raw = gzip.decompress(fh.read(end - start))
    if len(raw) % 24:
        raise SystemExit("shard: minishard index length not a multiple of 24")
    n = len(raw) // 24
    vals = struct.unpack(f"<{3 * n}Q", raw)
    out: dict[int, tuple[int, int]] = {}
    cid = 0
    pos = 0
    for i in range(n):
        cid += vals[i]
        off = pos + vals[n + i]
        size = vals[2 * n + i]
        if cid in out:
            raise SystemExit(f"shard: duplicate chunk id {cid}")
        if off + size > start:
            raise SystemExit("shard: chunk data overlaps the minishard index")
        out[cid] = (16 + off, size)
        pos = off + size
    return out


# --------------------------------------------------------------------------
# compressed_segmentation (uint64, single channel)
# --------------------------------------------------------------------------

def _expand_table(bits: int) -> list[tuple[int, ...]]:
    per = 8 // bits
    mask = (1 << bits) - 1
    return [tuple((b >> (k * bits)) & mask for k in range(per)) for b in range(256)]


_TABLES = {1: _expand_table(1), 2: _expand_table(2), 4: _expand_table(4)}


def _block_indices(buf: bytes, word_off: int, bits: int, nvox: int):
    nbytes = -(-nvox * bits // 32) * 4
    start = word_off * 4
    data = buf[start:start + nbytes]
    if len(data) != nbytes:
        raise ValueError("compressed_segmentation: encoded values out of range")
    if bits == 8:
        return data
    if bits == 16:
        return array("H", data)
    if bits == 32:
        return array("I", data)
    if bits in _TABLES:
        t = _TABLES[bits]
        return list(chain.from_iterable(t[b] for b in data))
    raise ValueError(f"compressed_segmentation: invalid encoded bits {bits}")


def decode_cseg_into(buf: bytes, csize: tuple[int, int, int], block: tuple[int, int, int],
                     out: array, base: int, stride_y: int, stride_z: int) -> None:
    """Decode one chunk of size csize into out[base + z*stride_z + y*stride_y + x]."""
    if len(buf) % 4:
        raise ValueError("compressed_segmentation: length not a multiple of 4")
    words = array("I", buf)
    nw = len(words)
    cx, cy, cz = csize
    bx, by, bz = block
    gbx, gby, gbz = -(-cx // bx), -(-cy // by), -(-cz // bz)
    nblocks = gbx * gby * gbz
    chan = words[0]
    if chan != 1:
        raise ValueError(f"compressed_segmentation: channel offset {chan} != 1")
    if chan + 2 * nblocks > nw:
        raise ValueError("compressed_segmentation: header exceeds payload")
    nvox = bx * by * bz
    bi = 0
    for kz in range(gbz):
        z0 = kz * bz
        zn = min(bz, cz - z0)
        for ky in range(gby):
            y0 = ky * by
            yn = min(by, cy - y0)
            for kx in range(gbx):
                x0 = kx * bx
                xn = min(bx, cx - x0)
                h0 = words[chan + 2 * bi]
                h1 = words[chan + 2 * bi + 1]
                bi += 1
                lut_off = chan + (h0 & 0xFFFFFF)
                bits = h0 >> 24
                if bits == 0:
                    if lut_off + 2 > nw:
                        raise ValueError("compressed_segmentation: lut out of range")
                    v = words[lut_off] | (words[lut_off + 1] << 32)
                    row = array("Q", [v]) * xn
                    for z in range(zn):
                        rb = base + (z0 + z) * stride_z + y0 * stride_y + x0
                        for y in range(yn):
                            o = rb + y * stride_y
                            out[o:o + xn] = row
                    continue
                idx = _block_indices(buf, chan + h1, bits, nvox)
                nlut = max(idx) + 1
                if lut_off + 2 * nlut > nw:
                    raise ValueError("compressed_segmentation: lut index out of range")
                lw = words[lut_off:lut_off + 2 * nlut]
                lut = [lw[2 * i] | (lw[2 * i + 1] << 32) for i in range(nlut)]
                vals = array("Q", [lut[i] for i in idx])
                for z in range(zn):
                    rb = base + (z0 + z) * stride_z + y0 * stride_y + x0
                    vb = (z * by) * bx
                    for y in range(yn):
                        o = rb + y * stride_y
                        s = vb + y * bx
                        out[o:o + xn] = vals[s:s + xn]


def point_decode(buf: bytes, csize, block, x: int, y: int, z: int) -> int:
    """Scalar, independent decode of one voxel (used by verify)."""
    cx, cy, cz = csize
    bx, by, bz = block
    gbx, gby = -(-cx // bx), -(-cy // by)
    kx, ky, kz = x // bx, y // by, z // bz
    blk = (kz * gby + ky) * gbx + kx
    chan = struct.unpack_from("<I", buf, 0)[0]
    h0, h1 = struct.unpack_from("<II", buf, 4 * (chan + 2 * blk))
    lut_off = chan + (h0 & 0xFFFFFF)
    bits = h0 >> 24
    if bits == 0:
        index = 0
    else:
        i = ((z % bz) * by + (y % by)) * bx + (x % bx)
        bitpos = i * bits
        word = struct.unpack_from("<I", buf, 4 * (chan + h1 + bitpos // 32))[0]
        index = (word >> (bitpos % 32)) & ((1 << bits) - 1)
    return struct.unpack_from("<Q", buf, 4 * (lut_off + 2 * index))[0]


# --------------------------------------------------------------------------
# volume decode by z chunk-layer
# --------------------------------------------------------------------------

class Volume:
    def __init__(self, info_path: Path, shard_path: Path):
        self.scale = load_scale(info_path)
        self.grid = grid_dims(self.scale)
        self.shard_path = shard_path
        self.index = read_minishard(shard_path)
        valid = {compressed_morton((gx, gy, gz), self.grid)
                 for gx in range(self.grid[0]) for gy in range(self.grid[1]) for gz in range(self.grid[2])}
        extra = set(self.index) - valid
        if extra:
            raise SystemExit(f"shard: {len(extra)} chunk ids outside the grid, e.g. {sorted(extra)[:5]}")
        self.missing = sorted(valid - set(self.index))

    def chunk_size(self, g):
        X, Y, Z = self.scale["size"]
        c = self.scale["chunk"]
        return (min(c[0], X - g[0] * c[0]), min(c[1], Y - g[1] * c[1]), min(c[2], Z - g[2] * c[2]))

    def chunk_bytes(self, fh, g) -> bytes | None:
        cid = compressed_morton(g, self.grid)
        if cid not in self.index:
            return None
        off, size = self.index[cid]
        fh.seek(off)
        raw = fh.read(size)
        if len(raw) != size:
            raise SystemExit("shard: truncated chunk payload")
        return gzip.decompress(raw)

    def layers(self):
        """Yield (z_start, nz, array('Q')) for each z chunk-layer, x fastest then y then z."""
        X, Y, Z = self.scale["size"]
        c = self.scale["chunk"]
        with open(self.shard_path, "rb") as fh:
            for gz in range(self.grid[2]):
                nz = min(c[2], Z - gz * c[2])
                layer = array("Q", bytes(8 * X * Y * nz))
                for gy in range(self.grid[1]):
                    for gx in range(self.grid[0]):
                        g = (gx, gy, gz)
                        buf = self.chunk_bytes(fh, g)
                        if buf is None:
                            continue  # absent chunk = background 0
                        cs = self.chunk_size(g)
                        base = gy * c[1] * X + gx * c[0]
                        try:
                            decode_cseg_into(buf, cs, self.scale["block"], layer, base, X, X * Y)
                        except ValueError as exc:
                            raise SystemExit(f"chunk {g}: {exc}")
                yield gz * c[2], nz, layer


def slice_stats(sl: array) -> dict:
    n = len(sl)
    zeros = sl.count(0)
    distinct = set(sl)
    distinct.discard(0)
    nz = [v for v in distinct]
    layers = {v >> 56 for v in nz}
    return {
        "value_count": n,
        "zero_count": zeros,
        "nonzero_share": (n - zeros) / n,
        "distinct_nonzero": len(distinct),
        "min_nonzero": min(nz) if nz else 0,
        "max": max(nz) if nz else 0,
        "top_byte_values": sorted(layers),
    }


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_validate_shard(a) -> None:
    vol = Volume(Path(a.info), Path(a.shard))
    g = vol.grid
    print(f"scale={SCALE_KEY} size={vol.scale['size']} chunk={vol.scale['chunk']} "
          f"block={vol.scale['block']} grid={g} chunks_present={len(vol.index)} missing={len(vol.missing)}")
    # Decode a few chunks fully (corners + center) to prove the payload decodes.
    probes = {(0, 0, 0), (g[0] - 1, g[1] - 1, g[2] - 1), (g[0] // 2, g[1] // 2, g[2] // 2),
              (g[0] - 1, 0, g[2] - 1)}
    with open(vol.shard_path, "rb") as fh:
        for p in sorted(probes):
            buf = vol.chunk_bytes(fh, p)
            if buf is None:
                print(f"probe chunk {p}: absent")
                continue
            cs = vol.chunk_size(p)
            out = array("Q", bytes(8 * cs[0] * cs[1] * cs[2]))
            decode_cseg_into(buf, cs, vol.scale["block"], out, 0, cs[0], cs[0] * cs[1])
            st = slice_stats(out)
            print(f"probe chunk {p} size={cs} nonzero_share={st['nonzero_share']:.4f} "
                  f"distinct={st['distinct_nonzero']} max={st['max']} top_bytes={st['top_byte_values']}")
            bad = [t for t in st["top_byte_values"] if t != ROOT_LAYER]
            if bad:
                raise SystemExit(f"probe chunk {p}: unexpected root-id layer bytes {bad}")
    print("shard_validation=ok")


def _write_index_row(fh, rel: str, nvals: int) -> None:
    fh.write(json.dumps({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": 8 * nvals,
        "value_count": nvals,
    }, sort_keys=True) + "\n")


def cmd_build(a) -> None:
    data_root = Path(a.data_root).resolve()
    vol = Volume(Path(a.info), Path(a.shard))
    X, Y, Z = vol.scale["size"]
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    per_slice = []
    agg = hashlib.sha256()
    kept = 0
    total_bytes = 0
    with open(a.index + ".tmp", "w", encoding="utf-8") as idx:
        for z0, nz, layer in vol.layers():
            plane = X * Y
            for k in range(nz):
                z = z0 + k
                sl = layer[k * plane:(k + 1) * plane]
                st = slice_stats(sl)
                st["z"] = z
                st["source_z_voxel"] = z + vol.scale["voxel_offset"][2]
                keep = st["nonzero_share"] >= MIN_NONZERO_SHARE
                st["kept"] = keep
                if keep:
                    bad = [t for t in st["top_byte_values"] if t != ROOT_LAYER]
                    if bad:
                        raise SystemExit(f"z={z}: unexpected root-id layer bytes {bad}")
                    if st["distinct_nonzero"] < 2:
                        raise SystemExit(f"z={z}: degenerate kept slice")
                    data = sl.tobytes()
                    path = out_dir / f"z{z:03d}.bin"
                    path.write_bytes(data)
                    st["sha256"] = hashlib.sha256(data).hexdigest()
                    agg.update(bytes.fromhex(st["sha256"]))
                    _write_index_row(idx, str(path.resolve().relative_to(data_root)), len(sl))
                    kept += 1
                    total_bytes += len(data)
                per_slice.append(st)
                print(f"z={z:03d} nonzero_share={st['nonzero_share']:.4f} distinct={st['distinct_nonzero']} "
                      f"kept={int(keep)}", flush=True)
    os.replace(a.index + ".tmp", a.index)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "scale": SCALE_KEY,
        "size_xyz": [X, Y, Z],
        "grid": list(vol.grid),
        "chunks_present": len(vol.index),
        "chunks_missing": vol.missing,
        "min_nonzero_share": MIN_NONZERO_SHARE,
        "slices_total": Z,
        "slices_kept": kept,
        "total_size_bytes": total_bytes,
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
        "per_slice": per_slice,
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build_done kept={kept}/{Z} total_bytes={total_bytes} aggregate={agg.hexdigest()}")


def cmd_verify(a) -> None:
    data_root = Path(a.data_root).resolve()
    vol = Volume(Path(a.info), Path(a.shard))
    X, Y, Z = vol.scale["size"]
    plane = X * Y
    rows = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("value_count", plane), ("sample_size_bytes", 8 * plane)):
            if r.get(k) != v:
                raise SystemExit(f"index row {r.get('sample_path')}: {k}={r.get(k)!r} expected {v!r}")
        p = data_root / r["sample_path"]
        if not p.is_file() or p.stat().st_size != 8 * plane:
            raise SystemExit(f"missing or wrong-size sample {p}")
        by_path[p.name] = p
    on_disk = {p.name for p in (Path(a.samples_dir) / SERIES_ID).glob("*.bin")}
    if on_disk != set(by_path):
        raise SystemExit(f"index/sample mismatch: {sorted(on_disk ^ set(by_path))[:5]}")

    # 1) Full independent re-decode and byte comparison, with the tissue rule
    #    re-applied to every z-section (kept iff nonzero share >= threshold).
    kept = 0
    total = 0
    union = set()
    for z0, nz, layer in vol.layers():
        for k in range(nz):
            z = z0 + k
            sl = layer[k * plane:(k + 1) * plane]
            share = (plane - sl.count(0)) / plane
            name = f"z{z:03d}.bin"
            if share >= MIN_NONZERO_SHARE:
                if name not in by_path:
                    raise SystemExit(f"z={z}: qualifies (share {share:.4f}) but is missing")
                disk = array("Q", by_path[name].read_bytes())
                if disk != sl:
                    raise SystemExit(f"z={z}: sample bytes differ from re-decode")
                d = set(disk)
                d.discard(0)
                if len(d) < 2:
                    raise SystemExit(f"z={z}: constant/degenerate slice")
                if any((v >> 56) != ROOT_LAYER for v in d):
                    raise SystemExit(f"z={z}: nonzero value with top byte != {ROOT_LAYER}")
                union |= d
                kept += 1
                total += 8 * plane
            elif name in by_path:
                raise SystemExit(f"z={z}: below tissue threshold (share {share:.4f}) but emitted")
    if kept != len(rows):
        raise SystemExit(f"kept {kept} != index rows {len(rows)}")

    # 2) Scalar point decoder on a deterministic random voxel sample, read back
    #    from the written files (independent of the block-vectorized decoder).
    rng = random.Random(20261216)
    names = sorted(by_path)
    c = vol.scale["chunk"]
    checked = 0
    # Draw all points first, then group them by chunk so each chunk is
    # gunzipped once (random order with a small cache re-inflated chunks
    # ~170k times).
    by_chunk: dict = {}
    for _ in range(a.point_samples):
        name = names[rng.randrange(len(names))]
        z = int(name[1:4])
        x, y = rng.randrange(X), rng.randrange(Y)
        g = (x // c[0], y // c[1], z // c[2])
        by_chunk.setdefault(g, []).append((name, x, y, z))
    with open(vol.shard_path, "rb") as fh:
        for g in sorted(by_chunk):
            buf = vol.chunk_bytes(fh, g)
            cs = vol.chunk_size(g)
            for name, x, y, z in by_chunk[g]:
                exp = 0 if buf is None else point_decode(buf, cs, vol.scale["block"],
                                                        x - g[0] * c[0], y - g[1] * c[1], z - g[2] * c[2])
                with open(by_path[name], "rb") as sf:
                    sf.seek(8 * (y * X + x))
                    got = struct.unpack("<Q", sf.read(8))[0]
                if got != exp:
                    raise SystemExit(f"point check failed {name} x={x} y={y}: {got} != {exp}")
                checked += 1

    if a.expect_samples is not None and kept != a.expect_samples:
        raise SystemExit(f"sample_count {kept} != manifest {a.expect_samples}")
    if a.expect_bytes is not None and total != a.expect_bytes:
        raise SystemExit(f"total_size_bytes {total} != manifest {a.expect_bytes}")
    print(f"verify_ok samples={kept} bytes={total} distinct_root_ids_union={len(union)} "
          f"point_checks={checked}")


def cmd_selftest(a) -> None:
    rng = random.Random(7)
    work = Path(a.workdir)
    work.mkdir(parents=True, exist_ok=True)
    size = (37, 29, 19)
    chunk = (16, 16, 8)
    block = (8, 8, 8)
    vol = [[[0] * size[0] for _ in range(size[1])] for _ in range(size[2])]
    palette = [(ROOT_LAYER << 56) + rng.randrange(1 << 40) for _ in range(70000)]
    for z in range(size[2]):
        for y in range(size[1]):
            for x in range(size[0]):
                r = rng.random()
                if x < 10 and y < 10 and z < 8:
                    vol[z][y][x] = palette[0]  # constant block -> 0-bit encoding
                else:
                    # Per-block cardinality so every encoded bit width
                    # (1, 2, 4, 8, 16) is exercised; zeros mixed in.
                    span = [1, 3, 12, 200, 65536 + 5][(x // 8 + y // 8 + z // 8) % 5]
                    if r < 0.1:
                        vol[z][y][x] = 0
                    else:
                        vol[z][y][x] = palette[rng.randrange(min(span, len(palette)))]
    grid = tuple(-(-size[i] // chunk[i]) for i in range(3))

    def encode(cs, g):
        gb = [-(-cs[i] // block[i]) for i in range(3)]
        nb = gb[0] * gb[1] * gb[2]
        header = []
        body: list[int] = []
        base = 1 + 2 * nb
        for kz in range(gb[2]):
            for ky in range(gb[1]):
                for kx in range(gb[0]):
                    vals = []
                    for z in range(block[2]):
                        for y in range(block[1]):
                            for x in range(block[0]):
                                X0 = g[0] * chunk[0] + kx * block[0] + x
                                Y0 = g[1] * chunk[1] + ky * block[1] + y
                                Z0 = g[2] * chunk[2] + kz * block[2] + z
                                inside = (kx * block[0] + x < cs[0] and ky * block[1] + y < cs[1]
                                          and kz * block[2] + z < cs[2])
                                vals.append(vol[Z0][Y0][X0] if inside else 0)
                    lut = sorted(set(vals))
                    pos = {v: i for i, v in enumerate(lut)}
                    nbits = next(b for b in (0, 1, 2, 4, 8, 16, 32) if (1 << b) >= len(lut))
                    lut_off = base + len(body)
                    for v in lut:
                        body += [v & 0xFFFFFFFF, v >> 32]
                    val_off = base + len(body)
                    if nbits:
                        nwords = -(-len(vals) * nbits // 32)
                        w = [0] * nwords
                        for i, v in enumerate(vals):
                            bp = i * nbits
                            w[bp // 32] |= pos[v] << (bp % 32)
                        body += w
                    header += [(lut_off - 1) | (nbits << 24), val_off - 1]
        return struct.pack(f"<{1 + len(header) + len(body)}I", 1, *header, *body)

    chunks = {}
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                if (gx, gy, gz) == (1, 0, 1):
                    continue  # absent chunk -> background
                cs = tuple(min(chunk[i], size[i] - (gx, gy, gz)[i] * chunk[i]) for i in range(3))
                chunks[compressed_morton((gx, gy, gz), grid)] = gzip.compress(encode(cs, (gx, gy, gz)))
    # The absent chunk must read back as zeros.
    for z in range(8, 16):
        for y in range(0, 16):
            for x in range(16, 32):
                vol[z][y][x] = 0
    ids = sorted(chunks)
    data = b""
    offs = []
    for cid in ids:
        offs.append(len(data))
        data += chunks[cid]
    sizes = [len(chunks[c]) for c in ids]
    d_ids = [ids[0]] + [ids[i] - ids[i - 1] for i in range(1, len(ids))]
    d_offs = [offs[0]] + [offs[i] - (offs[i - 1] + sizes[i - 1]) for i in range(1, len(ids))]
    msi = gzip.compress(struct.pack(f"<{3 * len(ids)}Q", *d_ids, *d_offs, *sizes))
    shard = struct.pack("<QQ", len(data), len(data) + len(msi)) + data + msi
    (work / "0.shard").write_bytes(shard)
    info = {"@type": "neuroglancer_multiscale_volume", "data_type": "uint64", "num_channels": 1,
            "type": "segmentation", "scales": [{
                "key": SCALE_KEY, "size": list(size), "chunk_sizes": [list(chunk)],
                "compressed_segmentation_block_size": list(block), "encoding": "compressed_segmentation",
                "resolution": [2048, 2048, 2560], "voxel_offset": [0, 0, 0],
                "sharding": {"@type": "neuroglancer_uint64_sharded_v1", "hash": "identity",
                             "data_encoding": "gzip", "minishard_index_encoding": "gzip",
                             "minishard_bits": 0, "shard_bits": 0, "preshift_bits": 9}}]}
    (work / "info").write_text(json.dumps(info))
    v = Volume(work / "info", work / "0.shard")
    got = []
    for z0, nz, layer in v.layers():
        got.extend(layer)
    exp = [vol[z][y][x] for z in range(size[2]) for y in range(size[1]) for x in range(size[0])]
    if got != exp:
        bad = next(i for i in range(len(exp)) if got[i] != exp[i])
        raise SystemExit(f"selftest: vectorized decode mismatch at flat index {bad}")
    with open(work / "0.shard", "rb") as fh:
        for _ in range(3000):
            x, y, z = rng.randrange(size[0]), rng.randrange(size[1]), rng.randrange(size[2])
            g = (x // chunk[0], y // chunk[1], z // chunk[2])
            buf = v.chunk_bytes(fh, g)
            e = 0 if buf is None else point_decode(buf, v.chunk_size(g), block,
                                                  x % chunk[0], y % chunk[1], z % chunk[2])
            if e != vol[z][y][x]:
                raise SystemExit(f"selftest: point decode mismatch at {(x, y, z)}")
    print(f"selftest_ok voxels={len(exp)} chunks={len(chunks)} grid={grid} missing={v.missing}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-shard")
    p.add_argument("--info", required=True)
    p.add_argument("--shard", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--info", required=True)
        p.add_argument("--shard", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--point-samples", type=int, default=200000)
            p.add_argument("--expect-samples", type=int)
            p.add_argument("--expect-bytes", type=int)
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", required=True)
    a = ap.parse_args()
    {"validate-shard": cmd_validate_shard, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
