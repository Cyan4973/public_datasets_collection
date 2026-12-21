"""Minimal pure-stdlib OpenVDB reader for uncompressed half-float float grids.

Scope (fail loudly on anything else):
  * OpenVDB file format version 222..224, grid offsets present
  * grid type ``Tree_float_5_4_3_HalfFloat`` (saved as IEEE binary16)
  * per-grid compression flags == 0 (no zip / blosc / active-mask compression)
  * every node's per-node metadata byte == 6 (NO_MASK_AND_ALL_VALS)

Layout reference: openvdb/io/{Archive,GridDescriptor,Compression}.cc,
tree/{RootNode,InternalNode,LeafNode}.h.  Root background and root tile
values are stored as 4-byte float32 even in half mode; InternalNode tile
value arrays and LeafNode voxel buffers are stored as binary16.
"""
from __future__ import annotations

import struct

MAGIC = 0x56444220
NO_MASK_AND_ALL_VALS = 6
LEAF_MASK_BYTES = 64          # NodeMask<3>: 512 bits
LEAF_VALUES = 512
INT4_LOG2, INT5_LOG2 = 4, 5   # InternalNode<Leaf,4>, InternalNode<.,5>


class VDBError(ValueError):
    pass


class Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.d = data
        self.p = pos

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.d):
            raise VDBError(f"truncated read of {n} bytes at {self.p} (size {len(self.d)})")
        b = self.d[self.p:self.p + n]
        self.p += n
        return b

    def u8(self) -> int:
        return self.take(1)[0]

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def i64(self) -> int:
        return struct.unpack("<q", self.take(8))[0]

    def f32(self) -> float:
        return struct.unpack("<f", self.take(4))[0]

    def string(self) -> str:
        n = self.u32()
        if n > 1 << 20:
            raise VDBError(f"implausible string length {n} at {self.p - 4}")
        return self.take(n).decode("utf-8")


def popcount(b: bytes) -> int:
    return int.from_bytes(b, "little").bit_count()


def set_bits(b: bytes):
    v = int.from_bytes(b, "little")
    i = 0
    while v:
        if v & 1:
            yield i
        v >>= 1
        i += 1


def read_metamap(r: Reader) -> dict:
    out = {}
    count = r.i32()
    if count < 0 or count > 10000:
        raise VDBError(f"implausible metadata count {count}")
    for _ in range(count):
        name = r.string()
        typ = r.string()
        size = r.u32()
        raw = r.take(size)
        if typ == "string":
            val = raw.decode("utf-8")
        elif typ == "bool":
            if size != 1:
                raise VDBError("bool metadata size != 1")
            val = bool(raw[0])
        elif typ == "vec3i" and size == 12:
            val = struct.unpack("<3i", raw)
        elif typ == "int64" and size == 8:
            val = struct.unpack("<q", raw)[0]
        elif typ == "int32" and size == 4:
            val = struct.unpack("<i", raw)[0]
        elif typ == "float" and size == 4:
            val = struct.unpack("<f", raw)[0]
        elif typ == "double" and size == 8:
            val = struct.unpack("<d", raw)[0]
        else:
            val = raw
        out[name] = (typ, val)
    return out


def read_header(data: bytes):
    r = Reader(data)
    magic = r.i64()
    if magic != MAGIC:
        raise VDBError(f"bad magic {magic:#x}")
    version = r.u32()
    if not (222 <= version <= 224):
        raise VDBError(f"unsupported file version {version}")
    lib = (r.u32(), r.u32())
    has_offsets = r.u8()
    if has_offsets != 1:
        raise VDBError("file has no grid offsets")
    uuid = r.take(36).decode("ascii")
    file_meta = read_metamap(r)
    grid_count = r.i32()
    if grid_count < 1 or grid_count > 64:
        raise VDBError(f"implausible grid count {grid_count}")
    grids = []
    for _ in range(grid_count):
        name = r.string()
        gtype = r.string()
        parent = r.string()
        grid_pos, block_pos, end_pos = r.i64(), r.i64(), r.i64()
        if not (r.p == grid_pos < block_pos <= end_pos <= len(data)):
            raise VDBError(f"inconsistent grid offsets for {name!r}: {r.p} {grid_pos} {block_pos} {end_pos}")
        grids.append({"name": name, "type": gtype, "instance_parent": parent,
                      "grid_pos": grid_pos, "block_pos": block_pos, "end_pos": end_pos})
        r.p = end_pos
    if r.p != len(data):
        raise VDBError(f"trailing bytes after last grid: {len(data) - r.p}")
    return {"version": version, "library": lib, "uuid": uuid, "file_meta": file_meta, "grids": grids}


def _read_node_values_half(r: Reader, count: int) -> bytes:
    meta = r.u8()
    if meta != NO_MASK_AND_ALL_VALS:
        raise VDBError(f"per-node metadata byte {meta} != 6 at {r.p - 1}; selective-mask encodings unsupported")
    return r.take(2 * count)


def _child_origin(origin, i: int, log2: int, child_extent: int):
    dim = 1 << log2
    x = i >> (2 * log2)
    y = (i >> log2) & (dim - 1)
    z = i & (dim - 1)
    return (origin[0] + x * child_extent, origin[1] + y * child_extent, origin[2] + z * child_extent)


def _read_internal_topology(r: Reader, log2: int, origin, stats: dict):
    nvals = 1 << (3 * log2)
    mbytes = nvals // 8
    child_mask = r.take(mbytes)
    value_mask = r.take(mbytes)
    tiles = _read_node_values_half(r, nvals)
    if log2 == INT4_LOG2:
        child_extent = 8
    elif log2 == INT5_LOG2:
        child_extent = 8 << INT4_LOG2
    else:
        raise VDBError(f"unexpected internal node log2dim {log2}")
    if int.from_bytes(child_mask, "little") & int.from_bytes(value_mask, "little"):
        raise VDBError(f"internal node at {origin} has overlapping child and value masks")
    stats["internal_tile_values"].append((log2, tiles, value_mask, child_mask))
    # active tiles: constant-valued child-sized regions (pruned uniform leaves / subtrees)
    for i in set_bits(value_mask):
        o = _child_origin(origin, i, log2, child_extent)
        stats["active_tiles"].append((o, child_extent, tiles[2 * i:2 * i + 2]))
    leaves = []
    for i in set_bits(child_mask):
        o = _child_origin(origin, i, log2, child_extent)
        if log2 == INT4_LOG2:
            leaves.append((r.take(LEAF_MASK_BYTES), o))
        else:
            leaves.extend(_read_internal_topology(r, log2 - 1, o, stats))
    return leaves


def read_half_float_grid(data: bytes, grid: dict, want_tiles: bool = False, want_bbox: bool = False):
    """Return dict with raw binary16 leaf bytes (file order) and grid stats."""
    if grid["type"] != "Tree_float_5_4_3_HalfFloat":
        raise VDBError(f"grid {grid['name']!r} has type {grid['type']!r}")
    r = Reader(data, grid["grid_pos"])
    compression = r.u32()
    if compression != 0:
        raise VDBError(f"grid compression flags {compression} != 0")
    meta = read_metamap(r)
    if meta.get("is_saved_as_half_float") != ("bool", True):
        raise VDBError(f"is_saved_as_half_float not true: {meta.get('is_saved_as_half_float')!r}")
    fc = meta.get("file_compression")
    if fc is not None and fc[1] != "none":
        raise VDBError(f"file_compression metadata {fc!r}")
    map_type = r.string()
    if map_type == "UniformScaleTranslateMap" or map_type == "ScaleTranslateMap":
        xf = struct.unpack("<18d", r.take(144))
        transform = {"map": map_type, "translation": xf[0:3], "scale": xf[3:6], "voxel_size": xf[6:9]}
    elif map_type == "UniformScaleMap" or map_type == "ScaleMap":
        xf = struct.unpack("<15d", r.take(120))
        transform = {"map": map_type, "translation": (0.0, 0.0, 0.0), "scale": xf[0:3], "voxel_size": xf[3:6]}
    else:
        raise VDBError(f"unsupported transform map {map_type!r}")
    buffer_count = r.i32()
    if buffer_count != 1:
        raise VDBError(f"tree buffer count {buffer_count} != 1")
    background = r.f32()
    n_tiles = r.u32()
    n_children = r.u32()
    root_tiles = []
    for _ in range(n_tiles):
        xyz = struct.unpack("<3i", r.take(12))
        val = r.f32()
        active = r.u8()
        root_tiles.append((xyz, val, active))
    stats = {"internal_tile_values": [], "active_tiles": []}
    topo_leaf_masks = []
    for _ in range(n_children):
        origin = struct.unpack("<3i", r.take(12))
        topo_leaf_masks.extend(_read_internal_topology(r, INT5_LOG2, origin, stats))
    if r.p != grid["block_pos"]:
        raise VDBError(f"topology ended at {r.p}, block_pos is {grid['block_pos']}")
    n_leaves = len(topo_leaf_masks)
    expected = grid["block_pos"] + n_leaves * (LEAF_MASK_BYTES + 1 + 2 * LEAF_VALUES)
    if expected != grid["end_pos"]:
        raise VDBError(f"size self-check failed: block_pos+leaves*1089={expected} != end_pos={grid['end_pos']}")
    out = bytearray()
    active_voxels = 0
    bbmin = [None, None, None]
    bbmax = [None, None, None]
    for i in range(n_leaves):
        mask = r.take(LEAF_MASK_BYTES)
        tmask, origin = topo_leaf_masks[i]
        if mask != tmask:
            raise VDBError(f"leaf {i} buffer mask differs from topology mask")
        active_voxels += popcount(mask)
        out += _read_node_values_half(r, LEAF_VALUES)
        if want_bbox:
            for j in set_bits(mask):
                c = (origin[0] + (j >> 6), origin[1] + ((j >> 3) & 7), origin[2] + (j & 7))
                for a in range(3):
                    if bbmin[a] is None or c[a] < bbmin[a]:
                        bbmin[a] = c[a]
                    if bbmax[a] is None or c[a] > bbmax[a]:
                        bbmax[a] = c[a]
    if r.p != grid["end_pos"]:
        raise VDBError("buffer section did not end at end_pos")
    tile_voxels = 0
    for o, ext, _ in stats["active_tiles"]:
        tile_voxels += ext ** 3
        if want_bbox:
            for a in range(3):
                lo, hi = o[a], o[a] + ext - 1
                if bbmin[a] is None or lo < bbmin[a]:
                    bbmin[a] = lo
                if bbmax[a] is None or hi > bbmax[a]:
                    bbmax[a] = hi
    res = {
        "leaf_half_bytes": bytes(out),
        "n_leaves": n_leaves,
        "active_voxels": active_voxels,
        "active_tile_count": len(stats["active_tiles"]),
        "active_tile_voxels": tile_voxels,
        "active_tile_half_words": [t[2] for t in stats["active_tiles"]],
        "active_tile_extents": sorted({t[1] for t in stats["active_tiles"]}),
        "active_bbox": (tuple(bbmin), tuple(bbmax)) if want_bbox else None,
        "leaf_masks": [m for m, _ in topo_leaf_masks],
        "background": background,
        "root_tiles": len(root_tiles),
        "root_children": n_children,
        "internal_nodes": len(stats["internal_tile_values"]),
        "transform": transform,
        "meta": {k: v[1] for k, v in meta.items() if not isinstance(v[1], bytes)},
    }
    if want_tiles:
        res["internal_tile_values"] = stats["internal_tile_values"]
        res["root_tile_list"] = root_tiles
    return res


def density_grid(data: bytes, name: str = "density", want_bbox: bool = False):
    hdr = read_header(data)
    matches = [g for g in hdr["grids"] if g["name"] == name]
    if len(matches) != 1:
        raise VDBError(f"expected exactly one {name!r} grid, found {[g['name'] for g in hdr['grids']]}")
    return hdr, read_half_float_grid(data, matches[0], want_bbox=want_bbox)
