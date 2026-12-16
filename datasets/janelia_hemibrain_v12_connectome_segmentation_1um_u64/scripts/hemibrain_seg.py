#!/usr/bin/env python3
"""Build decoder for the Janelia FlyEM hemibrain v1.2 segmentation, 1024 nm level.

Pure standard library. Decodes the single neuroglancer_uint64_sharded_v1 shard
(shard_bits=0, minishard_bits=0, preshift_bits=9, identity hash, gzip data and
minishard index) holding gzip'd neuroglancer compressed_segmentation chunks
(uint64, one channel, 64^3 chunks, 8^3 blocks), assembles the full
269 x 309 x 324 volume (x fastest), and writes each z-section that passes the
tissue-extent rule as one raw little-endian uint64 sample.

This module is the *fast* (table-driven) decoder used by build.sh.
verify_hemibrain.py holds an independent per-voxel reference decoder.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "janelia_hemibrain_v12_connectome_segmentation_1um_u64"
SERIES_ID = "hemibrain_v12_body_id_1024nm_u64"
NATURAL_RECORD_KIND = "hemibrain_v12_segmentation_1024nm_complete_z_section"
SHARD_NAME = "0.shard"
INFO_NAME = "info"
SHARD_SIZE = 21_758_008
SHARD_MD5 = "f48497b172c7bef9eca54a85ec46d414"
INFO_SIZE = 3472
INFO_MD5 = "e37f656ecca8276fdd56788ad4fc2880"
SCALE_KEY = "1024.0x1024.0x1024.0"
VOLUME_SIZE = (269, 309, 324)  # x, y, z
CHUNK_SIZE = (64, 64, 64)
BLOCK_SIZE = (8, 8, 8)
PRESHIFT_BITS = 9
MINISHARD_BITS = 0
SHARD_BITS = 0
EXPECTED_LISTED_CHUNKS = 140
MIN_LABELLED_FRACTION = 0.20  # tissue-extent rule: keep z-sections with >= 20% nonzero voxels
VALID_ENCODED_BITS = (0, 1, 2, 4, 8, 16, 32)

LITTLE = sys.byteorder == "little"


# ----------------------------------------------------------------------------
# geometry helpers


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def grid_shape(volume=VOLUME_SIZE, chunk=CHUNK_SIZE):
    return tuple(ceil_div(v, c) for v, c in zip(volume, chunk))


def compressed_morton_code(position, grid) -> int:
    """neuroglancer compressed Morton code: interleave bits x,y,z per level,
    each dimension only while it still has bits (ceil(log2(grid_d)))."""
    bits = [max(0, (g - 1).bit_length()) for g in grid]
    code = 0
    out_bit = 0
    for level in range(max(bits) if bits else 0):
        for dim in range(len(grid)):
            if level < bits[dim]:
                code |= ((position[dim] >> level) & 1) << out_bit
                out_bit += 1
    return code


def chunk_id_map(volume=VOLUME_SIZE, chunk=CHUNK_SIZE):
    grid = grid_shape(volume, chunk)
    mapping = {}
    for gz in range(grid[2]):
        for gy in range(grid[1]):
            for gx in range(grid[0]):
                code = compressed_morton_code((gx, gy, gz), grid)
                if code in mapping:
                    raise ValueError("compressed Morton code collision")
                mapping[code] = (gx, gy, gz)
    return mapping


# ----------------------------------------------------------------------------
# sharded format


def u64_le(data: bytes) -> array:
    out = array("Q")
    out.frombytes(data)
    if not LITTLE:
        out.byteswap()
    return out


def parse_shard(shard: bytes, minishard_bits=MINISHARD_BITS):
    """Return {chunk_id: (start, size)} with start absolute in the shard bytes."""
    n_mini = 1 << minishard_bits
    header_len = 16 * n_mini
    if len(shard) < header_len:
        raise ValueError("shard shorter than its index")
    index = u64_le(shard[:header_len])
    chunks = {}
    for m in range(n_mini):
        start, end = index[2 * m], index[2 * m + 1]
        if start == end:
            continue
        if not (start < end <= len(shard) - header_len):
            raise ValueError(f"bad minishard range {start}..{end}")
        raw = gzip.decompress(shard[header_len + start: header_len + end])
        if len(raw) % 24:
            raise ValueError("minishard index length not a multiple of 24")
        n = len(raw) // 24
        vals = u64_le(raw)
        chunk_id = 0
        prev_end = 0
        for i in range(n):
            chunk_id += vals[i]
            offset = prev_end + vals[n + i]
            size = vals[2 * n + i]
            if chunk_id in chunks:
                raise ValueError(f"duplicate chunk id {chunk_id}")
            if header_len + offset + size > len(shard):
                raise ValueError(f"chunk {chunk_id} overruns shard")
            chunks[chunk_id] = (header_len + offset, size)
            prev_end = offset + size
    return chunks


# ----------------------------------------------------------------------------
# compressed_segmentation (fast, table-driven)

_UNPACK_TABLES = {}
for _bits in (1, 2, 4):
    _per = 8 // _bits
    _mask = (1 << _bits) - 1
    _UNPACK_TABLES[_bits] = [tuple((b >> (k * _bits)) & _mask for k in range(_per)) for b in range(256)]


def _unpack_indices(buf: bytes, nbits: int, count: int):
    if nbits == 8:
        return list(buf[:count])
    if nbits == 16:
        a = array("H")
        a.frombytes(buf[: 2 * count])
        if not LITTLE:
            a.byteswap()
        return a
    if nbits == 32:
        a = array("I")
        a.frombytes(buf[: 4 * count])
        if not LITTLE:
            a.byteswap()
        return a
    table = _UNPACK_TABLES[nbits]
    out = []
    ext = out.extend
    for b in buf:
        ext(table[b])
    return out


def decode_chunk_into(data: bytes, chunk_dims, origin, vol: array, volume=VOLUME_SIZE, block=BLOCK_SIZE, stats=None):
    """Decode one compressed_segmentation uint64 chunk and write it into vol."""
    cx, cy, cz = chunk_dims
    bx, by, bz = block
    bvox = bx * by * bz
    gbx, gby, gbz = ceil_div(cx, bx), ceil_div(cy, by), ceil_div(cz, bz)
    nwords = len(data) // 4
    if len(data) % 4 or nwords < 1:
        raise ValueError("chunk length not a multiple of 4")
    chan = struct.unpack_from("<I", data, 0)[0]
    if chan != 1:
        raise ValueError(f"unexpected channel offset {chan}")
    X, Y, _ = volume
    ox, oy, oz = origin
    for kz in range(gbz):
        z0 = kz * bz
        wz = min(bz, cz - z0)
        for ky in range(gby):
            y0 = ky * by
            wy = min(by, cy - y0)
            for kx in range(gbx):
                x0 = kx * bx
                wx = min(bx, cx - x0)
                bi = kx + gbx * (ky + gby * kz)
                h = chan + 2 * bi
                if h + 1 >= nwords:
                    raise ValueError("block header beyond chunk")
                w0, voff = struct.unpack_from("<II", data, 4 * h)
                loff = w0 & 0xFFFFFF
                nbits = w0 >> 24
                if nbits not in VALID_ENCODED_BITS:
                    raise ValueError(f"invalid encoded_bits {nbits}")
                lut_byte = 4 * (chan + loff)
                if stats is not None:
                    stats[nbits] = stats.get(nbits, 0) + 1
                if nbits == 0:
                    if lut_byte + 8 > len(data):
                        raise ValueError("LUT beyond chunk")
                    value = u64_le(data[lut_byte: lut_byte + 8])[0]
                    blockvals = array("Q", [value]) * bvox
                else:
                    vbyte = 4 * (chan + voff)
                    nbytes = bvox * nbits // 8
                    if vbyte + nbytes > len(data):
                        raise ValueError("packed values beyond chunk")
                    idx = _unpack_indices(data[vbyte: vbyte + nbytes], nbits, bvox)
                    need = max(idx) + 1
                    if lut_byte + 8 * need > len(data):
                        raise ValueError("LUT index beyond chunk")
                    lut = u64_le(data[lut_byte: lut_byte + 8 * need])
                    blockvals = array("Q", map(lut.__getitem__, idx))
                gx0 = ox + x0
                for zz in range(wz):
                    zrow = Y * (oz + z0 + zz)
                    for yy in range(wy):
                        base = gx0 + X * (oy + y0 + yy + zrow)
                        off = bx * (yy + by * zz)
                        vol[base: base + wx] = blockvals[off: off + wx]


def decode_volume(shard: bytes, volume=VOLUME_SIZE, chunk=CHUNK_SIZE, block=BLOCK_SIZE,
                  minishard_bits=MINISHARD_BITS, preshift_bits=PRESHIFT_BITS):
    chunks = parse_shard(shard, minishard_bits)
    id_map = chunk_id_map(volume, chunk)
    for cid in chunks:
        if cid not in id_map:
            raise ValueError(f"listed chunk id {cid} is outside the chunk grid")
        if ((cid >> preshift_bits) & ((1 << minishard_bits) - 1)) != 0:
            raise ValueError("chunk id hashes to an unexpected minishard")
    X, Y, Z = volume
    vol = array("Q", [0]) * (X * Y * Z)
    missing = []
    enc_stats: dict[int, int] = {}
    for cid in sorted(id_map):
        gx, gy, gz = id_map[cid]
        origin = (gx * chunk[0], gy * chunk[1], gz * chunk[2])
        dims = tuple(min(c, v - o) for c, v, o in zip(chunk, volume, origin))
        if cid not in chunks:
            missing.append([gx, gy, gz])
            continue
        start, size = chunks[cid]
        data = gzip.decompress(shard[start: start + size])
        decode_chunk_into(data, dims, origin, vol, volume, block, enc_stats)
    return vol, {"listed_chunks": len(chunks), "grid_chunks": len(id_map),
                 "missing_chunks": missing, "encoded_bits_histogram": {str(k): v for k, v in sorted(enc_stats.items())}}


# ----------------------------------------------------------------------------
# build


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def validate_sources(download_dir: Path) -> bytes:
    info_path = download_dir / INFO_NAME
    shard_path = download_dir / SHARD_NAME
    for path, size, md5 in ((info_path, INFO_SIZE, INFO_MD5), (shard_path, SHARD_SIZE, SHARD_MD5)):
        if not path.is_file():
            raise SystemExit(f"missing source {path}; run download.sh")
        if path.stat().st_size != size:
            raise SystemExit(f"size mismatch {path}")
        if md5_file(path) != md5:
            raise SystemExit(f"md5 mismatch {path}")
    info = json.loads(info_path.read_text())
    if info.get("data_type") != "uint64" or info.get("type") != "segmentation":
        raise SystemExit("info is not a uint64 segmentation")
    scale = [s for s in info["scales"] if s["key"] == SCALE_KEY]
    if len(scale) != 1:
        raise SystemExit("scale key missing from info")
    s = scale[0]
    sh = s["sharding"]
    ok = (tuple(s["size"]) == VOLUME_SIZE and tuple(s["chunk_sizes"][0]) == CHUNK_SIZE
          and tuple(s["compressed_segmentation_block_size"]) == BLOCK_SIZE
          and s["encoding"] == "compressed_segmentation" and sh["hash"] == "identity"
          and sh["preshift_bits"] == PRESHIFT_BITS and sh["minishard_bits"] == MINISHARD_BITS
          and sh["shard_bits"] == SHARD_BITS and sh["data_encoding"] == "gzip"
          and sh["minishard_index_encoding"] == "gzip" and info.get("num_channels") == 1)
    if not ok:
        raise SystemExit(f"info scale parameters changed: {s}")
    return shard_path.read_bytes()


def plane_bytes(vol: array, z: int, volume=VOLUME_SIZE) -> bytes:
    n = volume[0] * volume[1]
    plane = vol[z * n: (z + 1) * n]
    if not LITTLE:
        plane.byteswap()
    return plane.tobytes()


def plane_stats(vol: array, z: int, volume=VOLUME_SIZE):
    n = volume[0] * volume[1]
    plane = vol[z * n: (z + 1) * n]
    zeros = plane.count(0)
    distinct = set(plane)
    return {
        "z": z,
        "zero_fraction": zeros / n,
        "labelled_fraction": 1 - zeros / n,
        "min": min(plane),
        "max": max(plane),
        "distinct_values": len(distinct),
        "distinct_nonzero": len(distinct - {0}),
        "values_above_2_32": sum(1 for v in distinct if v >= 1 << 32),
    }


def sample_name(z: int) -> str:
    return f"hemibrain_v12_seg1024nm_z{z:03d}.u64le.bin"


def build(args) -> None:
    data_root = args.data_root.resolve()
    shard = validate_sources(args.download_dir.resolve())
    vol, info = decode_volume(shard, VOLUME_SIZE, CHUNK_SIZE, BLOCK_SIZE, MINISHARD_BITS, PRESHIFT_BITS)
    del shard
    if info["listed_chunks"] != EXPECTED_LISTED_CHUNKS:
        raise SystemExit(f"listed chunks {info['listed_chunks']} != {EXPECTED_LISTED_CHUNKS}")
    print(f"decoded volume {VOLUME_SIZE} listed_chunks={info['listed_chunks']} "
          f"grid_chunks={info['grid_chunks']} missing_chunks={len(info['missing_chunks'])} "
          f"(absent chunks are background 0) encoded_bits={info['encoded_bits_histogram']}", flush=True)
    out_root = args.samples_dir.resolve()
    out_dir = out_root / SERIES_ID
    tmp_dir = out_root / f".{SERIES_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    rows = []
    slices = []
    aggregate = hashlib.sha256()
    n = VOLUME_SIZE[0] * VOLUME_SIZE[1]
    for z in range(VOLUME_SIZE[2]):
        st = plane_stats(vol, z, VOLUME_SIZE)
        keep = st["labelled_fraction"] >= MIN_LABELLED_FRACTION
        st["kept"] = keep
        slices.append(st)
        print(f"z={z:03d} zero_fraction={st['zero_fraction']:.4f} distinct_nonzero={st['distinct_nonzero']} "
              f"max={st['max']} kept={keep}", flush=True)
        if not keep:
            continue
        if st["min"] == st["max"]:
            raise SystemExit(f"constant kept plane z={z}")
        payload = plane_bytes(vol, z, VOLUME_SIZE)
        digest = hashlib.sha256(payload).hexdigest()
        aggregate.update(payload)
        name = sample_name(z)
        (tmp_dir / name).write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": (out_dir / name).relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "shape": [VOLUME_SIZE[1], VOLUME_SIZE[0]],
            "axes": ["y", "x"],
            "z_index": z,
            "natural_record_kind": NATURAL_RECORD_KIND,
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": round(st["zero_fraction"], 9),
            "distinct_nonzero": st["distinct_nonzero"],
            "sample_sha256": digest,
        })
    if not rows:
        raise SystemExit("no z-section passed the tissue-extent rule")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.rename(out_dir)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    kept = [s for s in slices if s["kept"]]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_shard_md5": SHARD_MD5,
        "volume_size_xyz": list(VOLUME_SIZE),
        "listed_chunks": info["listed_chunks"],
        "grid_chunks": info["grid_chunks"],
        "missing_chunks_background": info["missing_chunks"],
        "missing_chunk_count": len(info["missing_chunks"]),
        "encoded_bits_histogram": info["encoded_bits_histogram"],
        "min_labelled_fraction_rule": MIN_LABELLED_FRACTION,
        "z_sections_total": VOLUME_SIZE[2],
        "z_sections_kept": len(rows),
        "kept_z_indices": [s["z"] for s in kept],
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "kept_zero_fraction": sum(s["zero_fraction"] for s in kept) / len(kept),
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "aggregate_sha256": aggregate.hexdigest(),
        "per_slice": slices,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"kept {len(rows)}/{VOLUME_SIZE[2]} z-sections bytes={stats['total_size_bytes']} "
          f"values={stats['total_values']} kept_zero_fraction={stats['kept_zero_fraction']:.4f} "
          f"range={stats['min']}..{stats['max']} aggregate_sha256={stats['aggregate_sha256']}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["build"])
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--stats", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    args = p.parse_args()
    build(args)


if __name__ == "__main__":
    main()
