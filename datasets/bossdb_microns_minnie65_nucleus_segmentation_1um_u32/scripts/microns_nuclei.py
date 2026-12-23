#!/usr/bin/env python3
"""Pure-stdlib decoder for the MICrONS minnie65 nucleus segmentation (BossDB
'nuclei' Neuroglancer precomputed layer), scale 1024_1024_640.

Format chain:
  info JSON -> scale "1024_1024_640" (size, voxel_offset, chunk 512x512x64,
  compressed_segmentation block 8x8x8) -> unsharded chunk objects named
  "x0-x1_y0-y1_z0-z1" in ABSOLUTE voxel coordinates (voxel_offset-based),
  each served with Content-Encoding: gzip -> compressed_segmentation, uint32,
  one channel.

compressed_segmentation (uint32, 1 channel):
  word 0            channel offset (must be 1)
  2 words / block   h0 = lut_offset (24 bit) | encoded_bits << 24,
                    h1 = encoded-values offset   (both relative to channel start)
  encoded values    LSB-first packed palette indices, x fastest, then y, then z
                    within the 8x8x8 block (always the full block, even at edges)
  lookup table      one uint32 word per entry
  Blocks are ordered x fastest, then y, then z over the block grid of the
  (clipped) chunk.

Subcommands:
  validate   structural check of every downloaded chunk (used by download.sh)
  build      decode the selected z-sections, apply the tissue rule, write samples
  verify     independent re-check of the realized output
  selftest   synthetic round-trip covering every encoded width and edge chunks
"""
from __future__ import annotations

import argparse
import csv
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

DATASET_ID = "bossdb_microns_minnie65_nucleus_segmentation_1um_u32"
SERIES_ID = "minnie65_nucleus_seg_id_1024nm_u32"
SCALE_KEY = "1024_1024_640"
# Deterministic section selection: every Z_STEP-th z-section of the scale,
# starting at local z = 0 (neighbouring 640 nm sections repeat the same nuclei).
Z_STEP = 8
# Tissue-extent rule: a selected section is kept iff at least this share of
# its voxels carries a nonzero nucleus id.
MIN_NONZERO_SHARE = 0.005

if sys.byteorder != "little":  # pragma: no cover
    raise SystemExit("this script writes native arrays and requires a little-endian host")


# --------------------------------------------------------------------------
# info / chunk grid
# --------------------------------------------------------------------------

def load_scale(info_path: Path, scale_key: str = SCALE_KEY) -> dict:
    info = json.loads(Path(info_path).read_text(encoding="utf-8"))
    if info.get("data_type") != "uint32" or info.get("num_channels") != 1:
        raise SystemExit("info: expected single-channel uint32")
    if info.get("type") != "segmentation":
        raise SystemExit("info: expected type=segmentation")
    scales = [s for s in info["scales"] if s.get("key") == scale_key]
    if len(scales) != 1:
        raise SystemExit(f"info: scale {scale_key} missing or duplicated")
    s = scales[0]
    if s.get("encoding") != "compressed_segmentation":
        raise SystemExit("info: expected compressed_segmentation encoding")
    if "sharding" in s:
        raise SystemExit("info: expected an unsharded scale")
    if len(s["chunk_sizes"]) != 1:
        raise SystemExit("info: expected exactly one chunk size")
    return {
        "size": tuple(int(v) for v in s["size"]),
        "voxel_offset": tuple(int(v) for v in s["voxel_offset"]),
        "chunk": tuple(int(v) for v in s["chunk_sizes"][0]),
        "block": tuple(int(v) for v in s["compressed_segmentation_block_size"]),
        "resolution": tuple(s["resolution"]),
    }


def chunk_key(scale: dict, g) -> str:
    """Absolute-coordinate chunk key for grid position g."""
    parts = []
    for d in range(3):
        lo = scale["voxel_offset"][d] + g[d] * scale["chunk"][d]
        hi = min(lo + scale["chunk"][d], scale["voxel_offset"][d] + scale["size"][d])
        parts.append(f"{lo}-{hi}")
    return "_".join(parts)


def grid_dims(scale: dict):
    return tuple(-(-scale["size"][d] // scale["chunk"][d]) for d in range(3))


def chunk_size(scale: dict, g):
    return tuple(min(scale["chunk"][d], scale["size"][d] - g[d] * scale["chunk"][d]) for d in range(3))


def parse_key(key: str):
    """'x0-x1_y0-y1_z0-z1' -> ((x0,y0,z0),(x1,y1,z1))."""
    parts = key.split("_")
    if len(parts) != 3:
        raise ValueError(f"bad chunk key {key!r}")
    lo, hi = [], []
    for p in parts:
        a, b = p.split("-")
        lo.append(int(a))
        hi.append(int(b))
    return tuple(lo), tuple(hi)


def load_chunk_table(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
    return rows


def read_chunk(chunk_dir: Path, key: str) -> bytes:
    raw = (Path(chunk_dir) / (key + ".gz")).read_bytes()
    try:
        return gzip.decompress(raw)
    except (OSError, EOFError) as exc:
        raise SystemExit(f"chunk {key}: not a valid gzip stream ({exc})")


# --------------------------------------------------------------------------
# compressed_segmentation (uint32, single channel)
# --------------------------------------------------------------------------

def _expand_table(bits: int):
    per = 8 // bits
    mask = (1 << bits) - 1
    return [tuple((b >> (k * bits)) & mask for k in range(per)) for b in range(256)]


_TABLES = {1: _expand_table(1), 2: _expand_table(2), 4: _expand_table(4)}


def _indices(buf: bytes, byte_start: int, bits: int, n: int):
    """n packed indices of width bits starting at a word-aligned byte offset."""
    nbytes = -(-n * bits // 32) * 4
    data = buf[byte_start:byte_start + nbytes]
    if len(data) != nbytes:
        raise ValueError("encoded values out of range")
    if bits == 8:
        return data[:n]
    if bits == 16:
        return array("H", data)[:n]
    if bits == 32:
        return array("I", data)[:n]
    if bits in _TABLES:
        t = _TABLES[bits]
        return list(chain.from_iterable(t[b] for b in data))[:n]
    raise ValueError(f"invalid encoded bits {bits}")


def check_header(buf: bytes, csize, block) -> dict:
    """Structural checks of one chunk; returns summary numbers."""
    if len(buf) % 4:
        raise ValueError("payload length not a multiple of 4")
    words = array("I", buf)
    nw = len(words)
    gb = [-(-csize[d] // block[d]) for d in range(3)]
    nblocks = gb[0] * gb[1] * gb[2]
    if words[0] != 1:
        raise ValueError(f"channel offset {words[0]} != 1")
    if 1 + 2 * nblocks > nw:
        raise ValueError("block header table exceeds payload")
    nvox = block[0] * block[1] * block[2]
    widths = {}
    min_ref = nw
    for bi in range(nblocks):
        h0 = words[1 + 2 * bi]
        h1 = words[2 + 2 * bi]
        bits = h0 >> 24
        lut = 1 + (h0 & 0xFFFFFF)
        if bits not in (0, 1, 2, 4, 8, 16, 32):
            raise ValueError(f"block {bi}: invalid encoded bits {bits}")
        if lut >= nw:
            raise ValueError(f"block {bi}: lut offset out of range")
        min_ref = min(min_ref, lut)
        if bits:
            end = 1 + h1 + -(-nvox * bits // 32)
            if end > nw:
                raise ValueError(f"block {bi}: encoded values out of range")
            min_ref = min(min_ref, 1 + h1)
        widths[bits] = widths.get(bits, 0) + 1
    # Data starts right after the header table: the smallest referenced offset
    # must be exactly 1 + 2*nblocks, which pins the (clipped) chunk geometry.
    if min_ref != 1 + 2 * nblocks:
        raise ValueError(f"first data word {min_ref} != header end {1 + 2 * nblocks} "
                         f"(chunk geometry {csize} mismatch)")
    return {"words": nw, "blocks": nblocks, "widths": widths}


def decode_plane_into(buf: bytes, csize, block, lz: int, out: array, base: int, stride_y: int) -> None:
    """Decode local z-plane lz of one chunk into out[base + y*stride_y + x]."""
    words = array("I", buf)
    nw = len(words)
    cx, cy, cz = csize
    bx, by, bz = block
    if not (0 <= lz < cz):
        raise ValueError("plane outside chunk")
    gbx, gby = -(-cx // bx), -(-cy // by)
    kz, zz = divmod(lz, bz)
    plane_n = bx * by
    for ky in range(gby):
        y0 = ky * by
        yn = min(by, cy - y0)
        for kx in range(gbx):
            x0 = kx * bx
            xn = min(bx, cx - x0)
            bi = (kz * gby + ky) * gbx + kx
            h0 = words[1 + 2 * bi]
            h1 = words[2 + 2 * bi]
            bits = h0 >> 24
            lut = 1 + (h0 & 0xFFFFFF)
            if bits == 0:
                row = array("I", [words[lut]]) * xn
                for y in range(yn):
                    o = base + (y0 + y) * stride_y + x0
                    out[o:o + xn] = row
                continue
            # Index of (x, y, zz) within the block is (zz*by + y)*bx + x, so the
            # plane occupies plane_n consecutive indices from zz*plane_n.
            bitpos = zz * plane_n * bits
            if bitpos % 32 == 0:
                idx = _indices(buf, 4 * (1 + h1) + bitpos // 8, bits, plane_n)
            else:  # generic path (block dims whose plane is not word aligned)
                full = _indices(buf, 4 * (1 + h1), bits, bx * by * bz)
                idx = full[zz * plane_n:(zz + 1) * plane_n]
            top = lut + max(idx)
            if top >= nw:
                raise ValueError("lut index out of range")
            vals = array("I", [words[lut + i] for i in idx])
            for y in range(yn):
                o = base + (y0 + y) * stride_y + x0
                s = y * bx
                out[o:o + xn] = vals[s:s + xn]


def point_decode(buf: bytes, csize, block, x: int, y: int, z: int) -> int:
    """Scalar, independent decode of one voxel via struct (used by verify)."""
    cx, cy, cz = csize
    bx, by, bz = block
    gbx, gby = -(-cx // bx), -(-cy // by)
    blk = ((z // bz) * gby + (y // by)) * gbx + (x // bx)
    chan = struct.unpack_from("<I", buf, 0)[0]
    h0, h1 = struct.unpack_from("<II", buf, 4 * (chan + 2 * blk))
    lut = chan + (h0 & 0xFFFFFF)
    bits = h0 >> 24
    if bits == 0:
        index = 0
    else:
        i = ((z % bz) * by + (y % by)) * bx + (x % bx)
        bp = i * bits
        word = struct.unpack_from("<I", buf, 4 * (chan + h1 + bp // 32))[0]
        index = (word >> (bp % 32)) & ((1 << bits) - 1)
    return struct.unpack_from("<I", buf, 4 * (lut + index))[0]


# --------------------------------------------------------------------------
# volume access
# --------------------------------------------------------------------------

class Volume:
    def __init__(self, info_path: Path, chunk_dir: Path, table_path: Path):
        self.scale = load_scale(info_path)
        self.grid = grid_dims(self.scale)
        self.chunk_dir = Path(chunk_dir)
        table = load_chunk_table(table_path)
        expected = {chunk_key(self.scale, (gx, gy, gz))
                    for gx in range(self.grid[0]) for gy in range(self.grid[1]) for gz in range(self.grid[2])}
        listed = {r["key"] for r in table}
        if listed != expected:
            raise SystemExit(f"chunk table does not match the info grid: "
                             f"{sorted(listed ^ expected)[:5]}")
        self._cache: dict = {}

    def chunk(self, g) -> bytes:
        key = chunk_key(self.scale, g)
        if key not in self._cache:
            if len(self._cache) > 12:
                self._cache.clear()
            self._cache[key] = read_chunk(self.chunk_dir, key)
        return self._cache[key]

    def section(self, z: int) -> array:
        X, Y, _ = self.scale["size"]
        c = self.scale["chunk"]
        gz, lz = divmod(z, c[2])
        out = array("I", bytes(4 * X * Y))
        for gy in range(self.grid[1]):
            for gx in range(self.grid[0]):
                g = (gx, gy, gz)
                try:
                    decode_plane_into(self.chunk(g), chunk_size(self.scale, g), self.scale["block"],
                                      lz, out, gy * c[1] * X + gx * c[0], X)
                except ValueError as exc:
                    raise SystemExit(f"chunk {chunk_key(self.scale, g)} z={z}: {exc}")
        return out


def selected_sections(scale: dict) -> list[int]:
    return list(range(0, scale["size"][2], Z_STEP))


def section_stats(sl: array) -> dict:
    n = len(sl)
    zeros = sl.count(0)
    d = set(sl)
    d.discard(0)
    return {
        "value_count": n,
        "zero_count": zeros,
        "nonzero_share": (n - zeros) / n,
        "distinct_nonzero": len(d),
        "min_nonzero": min(d) if d else 0,
        "max": max(d) if d else 0,
    }


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_validate(a) -> None:
    scale = load_scale(Path(a.info))
    vol = Volume(Path(a.info), Path(a.chunk_dir), Path(a.table))
    widths_total: dict = {}
    for gz in range(vol.grid[2]):
        for gy in range(vol.grid[1]):
            for gx in range(vol.grid[0]):
                g = (gx, gy, gz)
                key = chunk_key(scale, g)
                lo, hi = parse_key(key)
                cs = chunk_size(scale, g)
                if tuple(hi[d] - lo[d] for d in range(3)) != cs:
                    raise SystemExit(f"chunk {key}: key extent != clipped size {cs}")
                buf = read_chunk(vol.chunk_dir, key)
                try:
                    st = check_header(buf, cs, scale["block"])
                except ValueError as exc:
                    raise SystemExit(f"chunk {key}: {exc}")
                for k, v in st["widths"].items():
                    widths_total[k] = widths_total.get(k, 0) + v
    print(f"chunks_ok n={vol.grid[0] * vol.grid[1] * vol.grid[2]} grid={vol.grid} "
          f"block_widths={dict(sorted(widths_total.items()))}")
    # Decode two probe sections (first and last z) to prove the payload decodes.
    for z in (0, scale["size"][2] - 1):
        st = section_stats(vol.section(z))
        print(f"probe z={z} nonzero_share={st['nonzero_share']:.4f} distinct={st['distinct_nonzero']} "
              f"max={st['max']}")
    print("validation=ok")


def _index_row(rel: str, n: int) -> str:
    return json.dumps({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * n,
        "value_count": n,
    }, sort_keys=True) + "\n"


def cmd_build(a) -> None:
    data_root = Path(a.data_root).resolve()
    vol = Volume(Path(a.info), Path(a.chunk_dir), Path(a.table))
    X, Y, Z = vol.scale["size"]
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    per = []
    excluded = []
    agg = hashlib.sha256()
    kept = 0
    total = 0
    union: set = set()
    zeros_total = 0
    with open(a.index + ".tmp", "w", encoding="utf-8") as idx:
        for z in selected_sections(vol.scale):
            sl = vol.section(z)
            st = section_stats(sl)
            st["z"] = z
            st["source_z_voxel"] = z + vol.scale["voxel_offset"][2]
            keep = st["nonzero_share"] >= MIN_NONZERO_SHARE
            st["kept"] = keep
            if keep:
                if st["distinct_nonzero"] < 2:
                    raise SystemExit(f"z={z}: degenerate kept section")
                data = sl.tobytes()
                path = out_dir / f"z{z:03d}.bin"
                path.write_bytes(data)
                st["sha256"] = hashlib.sha256(data).hexdigest()
                agg.update(bytes.fromhex(st["sha256"]))
                idx.write(_index_row(str(path.resolve().relative_to(data_root)), len(sl)))
                kept += 1
                total += len(data)
                zeros_total += st["zero_count"]
                d = set(sl)
                d.discard(0)
                union |= d
            else:
                excluded.append(z)
            per.append(st)
            print(f"z={z:03d} nonzero_share={st['nonzero_share']:.4f} distinct={st['distinct_nonzero']} "
                  f"max={st['max']} kept={int(keep)}", flush=True)
    os.replace(a.index + ".tmp", a.index)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "scale": SCALE_KEY,
        "size_xyz": [X, Y, Z],
        "voxel_offset": list(vol.scale["voxel_offset"]),
        "z_step": Z_STEP,
        "min_nonzero_share": MIN_NONZERO_SHARE,
        "sections_selected": len(per),
        "sections_kept": kept,
        "excluded_z": excluded,
        "total_size_bytes": total,
        "zero_share_kept": zeros_total / max(1, total // 4),
        "distinct_ids_union": len(union),
        "max_id": max(union) if union else 0,
        "ids_above_65535": sum(1 for v in union if v > 65535),
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
        "per_section": per,
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build_done kept={kept}/{len(per)} excluded={excluded} total_bytes={total} "
          f"zero_share={stats['zero_share_kept']:.4f} distinct_union={len(union)} max_id={stats['max_id']} "
          f"aggregate={agg.hexdigest()}")


def cmd_verify(a) -> None:
    data_root = Path(a.data_root).resolve()
    vol = Volume(Path(a.info), Path(a.chunk_dir), Path(a.table))
    X, Y, Z = vol.scale["size"]
    plane = X * Y
    rows = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_name = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                     ("value_count", plane), ("sample_size_bytes", 4 * plane)):
            if r.get(k) != v:
                raise SystemExit(f"index row {r.get('sample_path')}: {k}={r.get(k)!r} expected {v!r}")
        p = data_root / r["sample_path"]
        if not p.is_file() or p.stat().st_size != 4 * plane:
            raise SystemExit(f"missing or wrong-size sample {p}")
        if p.name in by_name:
            raise SystemExit(f"duplicate index row {p.name}")
        by_name[p.name] = p
    on_disk = {p.name for p in (Path(a.samples_dir) / SERIES_ID).glob("*.bin")}
    if on_disk != set(by_name):
        raise SystemExit(f"index/sample mismatch: {sorted(on_disk ^ set(by_name))[:5]}")

    # 1) Re-derive every selected section, re-apply the tissue rule, compare bytes.
    kept = 0
    total = 0
    union: set = set()
    for z in selected_sections(vol.scale):
        sl = vol.section(z)
        n0 = sl.count(0)
        share = (plane - n0) / plane
        name = f"z{z:03d}.bin"
        if share >= MIN_NONZERO_SHARE:
            if name not in by_name:
                raise SystemExit(f"z={z}: qualifies (share {share:.4f}) but is missing")
            disk = array("I", by_name[name].read_bytes())
            if disk != sl:
                raise SystemExit(f"z={z}: sample bytes differ from re-decode")
            d = set(disk)
            d.discard(0)
            if len(d) < 2:
                raise SystemExit(f"z={z}: constant/degenerate section")
            union |= d
            kept += 1
            total += 4 * plane
        elif name in by_name:
            raise SystemExit(f"z={z}: below tissue threshold (share {share:.4f}) but emitted")
    if kept != len(rows):
        raise SystemExit(f"kept {kept} != index rows {len(rows)}")
    if max(union) <= 65535:
        raise SystemExit("all ids fit in uint16: 32-bit width would be hollow")

    # 2) Scalar point decoder on deterministic random voxels, read back from
    #    the written files (independent of the plane decoder).
    rng = random.Random(20261222)
    names = sorted(by_name)
    c = vol.scale["chunk"]
    groups: dict = {}
    for _ in range(a.point_samples):
        name = names[rng.randrange(len(names))]
        z = int(name[1:4])
        x, y = rng.randrange(X), rng.randrange(Y)
        groups.setdefault((x // c[0], y // c[1], z // c[2]), []).append((name, x, y, z))
    checked = 0
    nonzero_checked = 0
    for g in sorted(groups):
        buf = read_chunk(vol.chunk_dir, chunk_key(vol.scale, g))
        cs = chunk_size(vol.scale, g)
        for name, x, y, z in groups[g]:
            exp = point_decode(buf, cs, vol.scale["block"], x - g[0] * c[0], y - g[1] * c[1], z - g[2] * c[2])
            with open(by_name[name], "rb") as sf:
                sf.seek(4 * (y * X + x))
                got = struct.unpack("<I", sf.read(4))[0]
            if got != exp:
                raise SystemExit(f"point check failed {name} x={x} y={y}: {got} != {exp}")
            checked += 1
            nonzero_checked += exp != 0

    if a.expect_samples is not None and kept != a.expect_samples:
        raise SystemExit(f"sample_count {kept} != manifest {a.expect_samples}")
    if a.expect_bytes is not None and total != a.expect_bytes:
        raise SystemExit(f"total_size_bytes {total} != manifest {a.expect_bytes}")
    print(f"verify_ok samples={kept} bytes={total} distinct_ids_union={len(union)} max_id={max(union)} "
          f"point_checks={checked} nonzero_point_checks={nonzero_checked}")


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _encode_chunk(vol, origin, cs, block, rng, force_bits) -> bytes:
    """Reference encoder. force_bits(block_idx, nlut) may return a wider legal width."""
    gb = [-(-cs[d] // block[d]) for d in range(3)]
    nb = gb[0] * gb[1] * gb[2]
    header: list[int] = []
    body: list[int] = []
    base = 1 + 2 * nb
    bi = 0
    for kz in range(gb[2]):
        for ky in range(gb[1]):
            for kx in range(gb[0]):
                vals = []
                for z in range(block[2]):
                    for y in range(block[1]):
                        for x in range(block[0]):
                            lx, ly, lz = kx * block[0] + x, ky * block[1] + y, kz * block[2] + z
                            if lx < cs[0] and ly < cs[1] and lz < cs[2]:
                                vals.append(vol[origin[2] + lz][origin[1] + ly][origin[0] + lx])
                            else:
                                vals.append(0)  # padding (value irrelevant to decode)
                lut = sorted(set(vals))
                pos = {v: i for i, v in enumerate(lut)}
                nbits = next(b for b in (0, 1, 2, 4, 8, 16, 32) if (1 << b) >= len(lut))
                nbits = force_bits(bi, nbits)
                bi += 1
                lut_off = base + len(body)
                body += lut
                val_off = base + len(body)
                if nbits:
                    w = [0] * (-(-len(vals) * nbits // 32))
                    for i, v in enumerate(vals):
                        bp = i * nbits
                        w[bp // 32] |= pos[v] << (bp % 32)
                    body += w
                header += [(lut_off - 1) | (nbits << 24), val_off - 1]
    return struct.pack(f"<{1 + len(header) + len(body)}I", 1, *header, *body)


def cmd_selftest(a) -> None:
    rng = random.Random(11)
    work = Path(a.workdir)
    chunk_dir = work / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    for old in chunk_dir.glob("*.gz"):
        old.unlink()
    size = (40, 21, 28)            # x/y not multiples of chunk or block; z edge chunk 12 deep
    chunk = (16, 16, 16)
    block = (8, 8, 8)
    offset = (187, 236, 926)        # absolute-coordinate keys, as upstream
    ids = [rng.randrange(1, 1 << 32) for _ in range(600)] + [0xFFFFFFFF, 65536, 70000]
    vol = [[[0] * size[0] for _ in range(size[1])] for _ in range(size[2])]
    for z in range(size[2]):
        for y in range(size[1]):
            for x in range(size[0]):
                card = [1, 2, 4, 16, 256, 600][(x // 8 + 2 * (y // 8) + 3 * (z // 8)) % 6]
                v = ids[rng.randrange(card)]
                vol[z][y][x] = 0 if rng.random() < 0.15 and card > 1 else v
    # Force every encoded width to appear, including 32 (legal but over-wide).
    seq = [32, 16, 8, 4, 2, 1, 0]
    counter = [0]

    def force(bi, nbits):
        if nbits == 0:
            return 0
        counter[0] += 1
        return max(seq[counter[0] % len(seq)], nbits)

    info = {"@type": "neuroglancer_multiscale_volume", "data_type": "uint32", "num_channels": 1,
            "type": "segmentation", "scales": [{
                "key": SCALE_KEY, "size": list(size), "voxel_offset": list(offset),
                "chunk_sizes": [list(chunk)], "compressed_segmentation_block_size": list(block),
                "encoding": "compressed_segmentation", "resolution": [1024, 1024, 640]}]}
    (work / "info").write_text(json.dumps(info))
    scale = load_scale(work / "info")
    grid = grid_dims(scale)
    rows = ["key\tsize_bytes\tmd5"]
    used_widths: set = set()
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                g = (gx, gy, gz)
                cs = chunk_size(scale, g)
                origin = tuple(g[d] * chunk[d] for d in range(3))
                buf = _encode_chunk(vol, origin, cs, block, rng, force)
                st = check_header(buf, cs, block)
                used_widths |= set(st["widths"])
                key = chunk_key(scale, g)
                lo, hi = parse_key(key)
                assert lo == tuple(offset[d] + origin[d] for d in range(3)), key
                assert tuple(hi[d] - lo[d] for d in range(3)) == cs, key
                gzb = gzip.compress(buf)
                (chunk_dir / (key + ".gz")).write_bytes(gzb)
                rows.append(f"{key}\t{len(gzb)}\t{hashlib.md5(gzb).hexdigest()}")
    (work / "chunks.tsv").write_text("\n".join(rows) + "\n")
    if used_widths != {0, 1, 2, 4, 8, 16, 32}:
        raise SystemExit(f"selftest: widths covered {sorted(used_widths)}")
    # A wrong (unclipped) geometry must be rejected by the header check.
    edge = (2, 1, 1)
    try:
        check_header(read_chunk(chunk_dir, chunk_key(scale, edge)), chunk, block)
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: unclipped geometry not rejected")
    v = Volume(work / "info", chunk_dir, work / "chunks.tsv")
    for z in range(size[2]):
        got = v.section(z)
        exp = array("I", [vol[z][y][x] for y in range(size[1]) for x in range(size[0])])
        if got != exp:
            bad = next(i for i in range(len(exp)) if got[i] != exp[i])
            raise SystemExit(f"selftest: plane decode mismatch z={z} flat={bad}")
    for _ in range(4000):
        x, y, z = rng.randrange(size[0]), rng.randrange(size[1]), rng.randrange(size[2])
        g = (x // chunk[0], y // chunk[1], z // chunk[2])
        e = point_decode(read_chunk(chunk_dir, chunk_key(scale, g)), chunk_size(scale, g), block,
                         x % chunk[0], y % chunk[1], z % chunk[2])
        if e != vol[z][y][x]:
            raise SystemExit(f"selftest: point decode mismatch at {(x, y, z)}")
    print(f"selftest_ok voxels={size[0] * size[1] * size[2]} grid={grid} widths={sorted(used_widths)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--info", required=True)
        p.add_argument("--chunk-dir", required=True)
        p.add_argument("--table", required=True)
        if name != "validate":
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
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
