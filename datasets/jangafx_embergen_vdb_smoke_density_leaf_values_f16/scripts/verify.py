"""Independent re-derivation of the EmberGen density samples.

Does NOT use vdb_half.py's tree walk. It re-reads the VDB header and grid
descriptors itself, jumps straight to the density grid's buffer block
(block_pos .. end_pos), and slices fixed-size leaf records
(64-byte value mask + 1 metadata byte + 512 binary16 values) sequentially.
The result must equal each emitted sample byte-for-byte.

Usage: verify.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATA = Path(sys.argv[1]).resolve()
RECIPE = Path(sys.argv[2]).resolve()
DATASET_ID = "jangafx_embergen_vdb_smoke_density_leaf_values_f16"
SERIES_ID = "embergen_ground_explosion_density_f16"
DL = DATA / "downloads" / DATASET_ID / "ground_explosion_VDB"
SAMPLES = DATA / "samples" / DATASET_ID / SERIES_ID
INDEX = DATA / "index" / DATASET_ID / "samples.jsonl"
LEAF_REC = 64 + 1 + 1024
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rd_str(d, p):
    n = struct.unpack_from("<I", d, p)[0]
    return d[p + 4:p + 4 + n].decode(), p + 4 + n


def density_block(d):
    if struct.unpack_from("<q", d, 0)[0] != 0x56444220:
        fail("bad VDB magic")
    version = struct.unpack_from("<I", d, 8)[0]
    p = 8 + 4 + 8 + 1 + 36
    nmeta = struct.unpack_from("<i", d, p)[0]
    p += 4
    for _ in range(nmeta):
        _, p = rd_str(d, p)
        _, p = rd_str(d, p)
        p += 4 + struct.unpack_from("<I", d, p)[0]
    ngrids = struct.unpack_from("<i", d, p)[0]
    p += 4
    found = []
    for _ in range(ngrids):
        name, p = rd_str(d, p)
        gtype, p = rd_str(d, p)
        _, p = rd_str(d, p)
        gpos, bpos, epos = struct.unpack_from("<3q", d, p)
        if name == "density":
            found.append((gtype, gpos, bpos, epos))
        p = epos
    if len(found) != 1:
        fail(f"expected one density grid, found {len(found)}")
    gtype, gpos, bpos, epos = found[0]
    # grid compression flags + grid metadata (only scalars we need)
    comp = struct.unpack_from("<I", d, gpos)[0]
    q = gpos + 4
    nm = struct.unpack_from("<i", d, q)[0]
    q += 4
    meta = {}
    for _ in range(nm):
        k, q = rd_str(d, q)
        t, q = rd_str(d, q)
        sz = struct.unpack_from("<I", d, q)[0]
        v = d[q + 4:q + 4 + sz]
        q += 4 + sz
        if t == "bool":
            meta[k] = bool(v[0])
        elif t == "int64":
            meta[k] = struct.unpack("<q", v)[0]
        elif t == "string":
            meta[k] = v.decode()
    return version, gtype, comp, meta, bpos, epos


def main():
    man = tomllib.loads((RECIPE / "manifest.toml").read_text())
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]
    rows = [json.loads(line) for line in INDEX.read_text().splitlines() if line.strip()]
    pinned = {}
    for line in (RECIPE / "scripts" / "members.tsv").read_text().splitlines():
        if line.startswith("#") or not line.endswith(tuple("0123456789")):
            continue
        name, crc, cs, us, a, b = line.split("\t")
        if name.endswith(".vdb"):
            pinned[name] = (int(crc, 16), int(us))
    if len(rows) != len(pinned) or len(rows) != ser["sample_count"]:
        fail(f"index rows {len(rows)} / pinned frames {len(pinned)} / manifest {ser['sample_count']} disagree")
    on_disk = sorted(p.name for p in SAMPLES.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from index")
    total = 0
    sizes = []
    gmin, gmax = math.inf, -math.inf
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (DATASET_ID, SERIES_ID, "float", 16, "little", 2, "ieee754"):
            fail(f"bad index row typing: {r['sample_path']}")
        member = r["source_member"]
        if member not in pinned:
            fail(f"unpinned member {member}")
        src = (DL / Path(member).name).read_bytes()
        crc, us = pinned[member]
        if len(src) != us or zlib.crc32(src) & 0xFFFFFFFF != crc:
            fail(f"{member}: source CRC/size mismatch")
        version, gtype, comp, meta, bpos, epos = density_block(src)
        if version != 224 or gtype != "Tree_float_5_4_3_HalfFloat" or comp != 0:
            fail(f"{member}: version/type/compression {version}/{gtype}/{comp}")
        if meta.get("is_saved_as_half_float") is not True or meta.get("file_compression") != "none":
            fail(f"{member}: half/compression metadata {meta}")
        if (epos - bpos) % LEAF_REC:
            fail(f"{member}: buffer block not a whole number of leaf records")
        nleaf = (epos - bpos) // LEAF_REC
        derived = bytearray()
        active = 0
        for i in range(nleaf):
            o = bpos + i * LEAF_REC
            active += int.from_bytes(src[o:o + 64], "little").bit_count()
            if src[o + 64] != 6:
                fail(f"{member}: leaf {i} metadata byte {src[o + 64]}")
            derived += src[o + 65:o + LEAF_REC]
        # Active 8^3 tiles on InternalNode<4> (pruned uniform bricks) live in the topology,
        # not in the buffer block; build.py counts them by walking the tree. Here only
        # check that the remainder is a whole number of 512-voxel tiles and agrees.
        tile_vox = meta.get("file_voxel_count", -1) - active
        if tile_vox < 0 or tile_vox % 512 or tile_vox != r.get("active_tile_voxels"):
            fail(f"{member}: leaf-active {active} vs file_voxel_count {meta.get('file_voxel_count')} "
                 f"inconsistent with index active_tile_voxels {r.get('active_tile_voxels')}")
        sample = (DATA / r["sample_path"]).read_bytes()
        if hashlib.sha256(sample).digest() != hashlib.sha256(derived).digest():
            fail(f"{r['sample_path']}: bytes differ from independent leaf slicing of {member}")
        if len(sample) != r["sample_size_bytes"] or r["value_count"] * 2 != len(sample) or r["leaf_count"] != nleaf:
            fail(f"{r['sample_path']}: size/value_count/leaf_count mismatch")
        vals = struct.unpack(f"<{len(sample) // 2}e", sample)
        if any(not math.isfinite(v) for v in vals):
            fail(f"{r['sample_path']}: non-finite values")
        if any(v < 0 for v in vals):
            fail(f"{r['sample_path']}: negative density values")
        mn, mx = min(vals), max(vals)
        if mn != r["min"] or mx != r["max"]:
            fail(f"{r['sample_path']}: index min/max {r['min']}/{r['max']} != stored {mn}/{mx}")
        nz = sum(1 for v in vals if v != 0)
        if mx <= mn or len(set(sample[i:i + 2] for i in range(0, len(sample), 2))) < 64 or nz < 0.05 * len(vals):
            fail(f"{r['sample_path']}: degenerate sample (range/distinct/nonzero fraction)")
        gmin, gmax = min(gmin, mn), max(gmax, mx)
        total += len(sample)
        sizes.append(r["value_count"])
        print(f"ok {Path(r['sample_path']).name} leaves={nleaf} values={len(vals)} nonzero={nz} max={mx:.5g}")
    if total != ser["total_size_bytes"]:
        fail(f"realized total {total} != manifest total_size_bytes {ser['total_size_bytes']}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total < 100_000 or median < 1000:
        fail("below acceptance floor")
    digests = {hashlib.sha256((DATA / r["sample_path"]).read_bytes()).hexdigest() for r in rows}
    if len(digests) != len(rows):
        fail("duplicate samples")
    print(f"verify_summary samples={len(rows)} total_size_bytes={total} median_values={median} "
          f"min={gmin} max={gmax}")


if __name__ == "__main__":
    main()
