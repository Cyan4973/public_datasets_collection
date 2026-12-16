#!/usr/bin/env python3
"""Build decoder for the Janelia FlyEM hemibrain tissue-type classification
(mask_normalized_round6) at the published 512 nm pyramid level.

Pure standard library. Decodes the single neuroglancer_uint64_sharded_v1 shard
(shard_bits=0, minishard_bits=3, preshift_bits=9, identity hash, gzip data and
gzip minishard indices) holding gzip'd neuroglancer compressed_segmentation
chunks (uint64, one channel, 64^3 chunks, 8^3 blocks). Every referenced uint64
lookup-table value is asserted to be <= 7 (the classifier's 7-class
dictionary, 0 = unlabelled), so the uint64 -> uint8 narrowing is lossless.
The 538 x 621 x 647 volume is assembled as a uint8 bytearray (x fastest) and
each z-section that passes the tissue-fraction rule is written as one raw
uint8 plane.

This module is the *fast* (byte-table driven) decoder used by build.sh.
verify_tissue_mask.py holds an independent reference decoder.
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

DATASET_ID = "janelia_hemibrain_tissue_type_mask_512nm_u8"
SERIES_ID = "hemibrain_tissue_type_512nm_u8"
NATURAL_RECORD_KIND = "hemibrain_tissue_type_mask_512nm_complete_z_section"
SHARD_NAME = "0.shard"
INFO_NAME = "info"
SHARD_SIZE = 15_861_560
SHARD_MD5 = "7780bf5cf032e5e03e12c0c09529f3db"  # x-goog-hash md5=d4C/XPAy5eA+EsDAlSnz2w==
INFO_SIZE = 6436  # GCS-decoded (stored gzip, 651 bytes on the wire)
INFO_SHA256 = "78207caddcdc42e4dc89539e23072b2cf96efea44d8684230140bcabb9f481d2"
PROPS_NAME = "segment_properties_info"
PROPS_SHA256 = "e29e18ce45637d7730fd1fb0cb73f4ce69d5b9d72378b3f7ac8a75fb13b993f7"
CLASS_NAMES = ("unlabelled", "broken white tissue", "trachea", "cell bodies", "dark matter",
               "large dendrites", "neuropil", "out of bounds")
SCALE_KEY = "512.0x512.0x512.0"
VOLUME_SIZE = (538, 621, 647)  # x, y, z
CHUNK_SIZE = (64, 64, 64)
BLOCK_SIZE = (8, 8, 8)
PRESHIFT_BITS = 9
MINISHARD_BITS = 3
SHARD_BITS = 0
MAX_CLASS = 7  # 1..7 named classes, 0 unlabelled
TISSUE_CLASSES = (1, 2, 3, 4, 5, 6)
MIN_TISSUE_FRACTION = 0.20  # keep z-sections with >= 20% voxels in classes 1..6
MAX_SINGLE_VALUE_FRACTION = 0.80  # every kept plane must have its modal value below this share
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


def parse_shard(shard: bytes, minishard_bits=MINISHARD_BITS, preshift_bits=PRESHIFT_BITS):
    """Return ({chunk_id: (start, size)}, per-minishard counts); start is absolute."""
    n_mini = 1 << minishard_bits
    header_len = 16 * n_mini
    if len(shard) < header_len:
        raise ValueError("shard shorter than its index")
    index = u64_le(shard[:header_len])
    chunks = {}
    per_mini = []
    for m in range(n_mini):
        start, end = index[2 * m], index[2 * m + 1]
        if start == end:
            per_mini.append(0)
            continue
        if not (start < end <= len(shard) - header_len):
            raise ValueError(f"bad minishard range {start}..{end}")
        raw = gzip.decompress(shard[header_len + start: header_len + end])
        if len(raw) % 24:
            raise ValueError("minishard index length not a multiple of 24")
        n = len(raw) // 24
        per_mini.append(n)
        vals = u64_le(raw)
        chunk_id = 0
        prev_end = 0
        for i in range(n):
            chunk_id += vals[i]
            offset = prev_end + vals[n + i]
            size = vals[2 * n + i]
            if chunk_id in chunks:
                raise ValueError(f"duplicate chunk id {chunk_id}")
            if ((chunk_id >> preshift_bits) & (n_mini - 1)) != m:
                raise ValueError(f"chunk {chunk_id} listed in minishard {m} but hashes elsewhere")
            if header_len + offset + size > len(shard):
                raise ValueError(f"chunk {chunk_id} overruns shard")
            chunks[chunk_id] = (header_len + offset, size)
            prev_end = offset + size
    return chunks, per_mini


# ----------------------------------------------------------------------------
# compressed_segmentation (fast, byte-table driven, narrowed to uint8)

_UNPACK_TABLES = {}
for _bits in (1, 2, 4):
    _per = 8 // _bits
    _mask = (1 << _bits) - 1
    _UNPACK_TABLES[_bits] = [bytes((b >> (k * _bits)) & _mask for k in range(_per)) for b in range(256)]


def _unpack_indices(buf: bytes, nbits: int, count: int):
    """Return the `count` LUT indices of one block (bytes for <=8 bits, array otherwise)."""
    if nbits == 8:
        return bytes(buf[:count])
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
    return b"".join([table[b] for b in buf])[:count]


def _narrow(value: int) -> int:
    if value > MAX_CLASS:
        raise ValueError(f"label {value} exceeds {MAX_CLASS}; uint8 narrowing would not be lossless")
    return value


def decode_chunk_into(data: bytes, chunk_dims, origin, vol: bytearray, volume=VOLUME_SIZE,
                      block=BLOCK_SIZE, stats=None):
    """Decode one compressed_segmentation uint64 chunk into the uint8 volume."""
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
                    value = _narrow(u64_le(data[lut_byte: lut_byte + 8])[0])
                    blockvals = bytes((value,)) * bvox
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
                    if nbits <= 8:
                        table = bytearray(256)
                        for i, v in enumerate(lut):
                            table[i] = _narrow(v)
                        blockvals = idx.translate(bytes(table))
                    else:
                        lut8 = [_narrow(v) for v in lut]
                        blockvals = bytes(map(lut8.__getitem__, idx))
                gx0 = ox + x0
                for zz in range(wz):
                    zrow = Y * (oz + z0 + zz)
                    for yy in range(wy):
                        base = gx0 + X * (oy + y0 + yy + zrow)
                        off = bx * (yy + by * zz)
                        vol[base: base + wx] = blockvals[off: off + wx]


def decode_volume(shard: bytes, volume=VOLUME_SIZE, chunk=CHUNK_SIZE, block=BLOCK_SIZE,
                  minishard_bits=MINISHARD_BITS, preshift_bits=PRESHIFT_BITS):
    chunks, per_mini = parse_shard(shard, minishard_bits, preshift_bits)
    id_map = chunk_id_map(volume, chunk)
    for cid in chunks:
        if cid not in id_map:
            raise ValueError(f"listed chunk id {cid} is outside the chunk grid")
    X, Y, Z = volume
    vol = bytearray(X * Y * Z)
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
                 "chunks_per_minishard": per_mini, "missing_chunks": missing,
                 "encoded_bits_histogram": {str(k): v for k, v in sorted(enc_stats.items())}}


# ----------------------------------------------------------------------------
# build


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def validate_sources(download_dir: Path) -> bytes:
    info_path = download_dir / INFO_NAME
    shard_path = download_dir / SHARD_NAME
    for path in (info_path, shard_path):
        if not path.is_file():
            raise SystemExit(f"missing source {path}; run download.sh")
    if info_path.stat().st_size != INFO_SIZE or hashlib.sha256(info_path.read_bytes()).hexdigest() != INFO_SHA256:
        raise SystemExit(f"info identity mismatch {info_path}")
    if shard_path.stat().st_size != SHARD_SIZE or md5_file(shard_path) != SHARD_MD5:
        raise SystemExit(f"shard identity mismatch {shard_path}")
    props_path = download_dir / PROPS_NAME
    if not props_path.is_file() or hashlib.sha256(props_path.read_bytes()).hexdigest() != PROPS_SHA256:
        raise SystemExit(f"segment properties identity mismatch {props_path}")
    props = json.loads(props_path.read_text())["inline"]
    if props["ids"] != [str(i) for i in range(1, MAX_CLASS + 1)] or list(props["properties"][0]["values"]) != list(CLASS_NAMES[1:]):
        raise SystemExit(f"segment properties changed: {props}")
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
          and sh["minishard_index_encoding"] == "gzip" and info.get("num_channels") == 1
          and tuple(s.get("voxel_offset", (0, 0, 0))) == (0, 0, 0))
    if not ok:
        raise SystemExit(f"info scale parameters changed: {s}")
    return shard_path.read_bytes()


def plane_stats(plane: bytes, z: int):
    n = len(plane)
    counts = [plane.count(bytes((c,))) for c in range(MAX_CLASS + 1)]
    if sum(counts) != n:
        raise SystemExit(f"plane z={z} holds values outside 0..{MAX_CLASS}")
    tissue = sum(counts[c] for c in TISSUE_CLASSES)
    present = [c for c in range(MAX_CLASS + 1) if counts[c]]
    return {
        "z": z,
        "class_counts": counts,
        "tissue_fraction": tissue / n,
        "unlabelled_or_oob_fraction": (counts[0] + counts[MAX_CLASS]) / n,
        "modal_fraction": max(counts) / n,
        "min": min(present),
        "max": max(present),
        "distinct_values": len(present),
    }


def sample_name(z: int) -> str:
    return f"hemibrain_tissue512nm_z{z:03d}.u8.bin"


def build(args) -> None:
    data_root = args.data_root.resolve()
    shard = validate_sources(args.download_dir.resolve())
    vol, info = decode_volume(shard)
    del shard
    print(f"decoded volume {VOLUME_SIZE} listed_chunks={info['listed_chunks']} "
          f"grid_chunks={info['grid_chunks']} per_minishard={info['chunks_per_minishard']} "
          f"missing_chunks={len(info['missing_chunks'])} (absent chunks are background 0) "
          f"encoded_bits={info['encoded_bits_histogram']}", flush=True)
    out_root = args.samples_dir.resolve()
    out_dir = out_root / SERIES_ID
    tmp_dir = out_root / f".{SERIES_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    rows = []
    slices = []
    aggregate = hashlib.sha256()
    X, Y, Z = VOLUME_SIZE
    n = X * Y
    volume_counts = [0] * (MAX_CLASS + 1)
    kept_counts = [0] * (MAX_CLASS + 1)
    for z in range(Z):
        plane = bytes(vol[z * n: (z + 1) * n])
        st = plane_stats(plane, z)
        for c in range(MAX_CLASS + 1):
            volume_counts[c] += st["class_counts"][c]
        keep = st["tissue_fraction"] >= MIN_TISSUE_FRACTION
        st["kept"] = keep
        slices.append(st)
        print(f"z={z:03d} tissue={st['tissue_fraction']:.4f} modal={st['modal_fraction']:.4f} "
              f"counts={st['class_counts']} kept={keep}", flush=True)
        if not keep:
            continue
        if st["min"] == st["max"]:
            raise SystemExit(f"constant kept plane z={z}")
        if st["modal_fraction"] >= MAX_SINGLE_VALUE_FRACTION:
            raise SystemExit(f"kept plane z={z} has a single value at {st['modal_fraction']:.4f} >= 0.80")
        for c in range(MAX_CLASS + 1):
            kept_counts[c] += st["class_counts"][c]
        digest = hashlib.sha256(plane).hexdigest()
        aggregate.update(plane)
        name = sample_name(z)
        (tmp_dir / name).write_bytes(plane)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": (out_dir / name).relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(plane),
            "value_count": n,
            "shape": [Y, X],
            "axes": ["y", "x"],
            "z_index": z,
            "natural_record_kind": NATURAL_RECORD_KIND,
            "min": st["min"],
            "max": st["max"],
            "tissue_fraction": round(st["tissue_fraction"], 9),
            "modal_fraction": round(st["modal_fraction"], 9),
            "class_counts": st["class_counts"],
            "sample_sha256": digest,
        })
    if not rows:
        raise SystemExit("no z-section passed the tissue-fraction rule")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.rename(out_dir)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    kept = [s for s in slices if s["kept"]]
    kept_z = [s["z"] for s in kept]
    total_kept = sum(kept_counts)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_shard_md5": SHARD_MD5,
        "volume_size_xyz": list(VOLUME_SIZE),
        "listed_chunks": info["listed_chunks"],
        "grid_chunks": info["grid_chunks"],
        "chunks_per_minishard": info["chunks_per_minishard"],
        "missing_chunks_background": info["missing_chunks"],
        "missing_chunk_count": len(info["missing_chunks"]),
        "encoded_bits_histogram": info["encoded_bits_histogram"],
        "min_tissue_fraction_rule": MIN_TISSUE_FRACTION,
        "tissue_classes": list(TISSUE_CLASSES),
        "z_sections_total": Z,
        "z_sections_kept": len(rows),
        "kept_z_indices": kept_z,
        "kept_z_contiguous": kept_z == list(range(kept_z[0], kept_z[-1] + 1)),
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "volume_class_counts": volume_counts,
        "kept_class_counts": kept_counts,
        "kept_class_fractions": [c / total_kept for c in kept_counts],
        "kept_max_modal_fraction": max(s["modal_fraction"] for s in kept),
        "kept_max_unlabelled_or_oob_fraction": max(s["unlabelled_or_oob_fraction"] for s in kept),
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "aggregate_sha256": aggregate.hexdigest(),
        "per_slice": slices,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"kept {len(rows)}/{Z} z-sections (z={kept_z[0]}..{kept_z[-1]}, contiguous={stats['kept_z_contiguous']}) "
          f"bytes={stats['total_size_bytes']} values={stats['total_values']} "
          f"kept_class_fractions={[round(f, 4) for f in stats['kept_class_fractions']]} "
          f"max_modal={stats['kept_max_modal_fraction']:.4f} "
          f"max_0_or_7={stats['kept_max_unlabelled_or_oob_fraction']:.4f} "
          f"aggregate_sha256={stats['aggregate_sha256']}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["build"])
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--stats", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    build(p.parse_args())


if __name__ == "__main__":
    main()
