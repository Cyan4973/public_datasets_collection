#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the G10022 vis_brightness_raw decode.

Builds small NetCDF4-like HDF5 files from scratch that mimic the G10022 film
files: superblock 0 (and 2), a version-2 root object header with an OCHK
continuation holding global attributes, dense links in a fractal heap (root
indirect block) indexed by a name v2 B-tree and a creation-order v2 B-tree,
dense variable attributes, a (1, 53, 47) uint8 dataset split into 10x20
chunks (edge chunks in both axes, stored full-size), chunks written to the
file in scrambled order and indexed by a depth-1 version-1 B-tree, a
shuffle(1 byte)+deflate pipeline, and two decoy uint8 datasets with the same
shape.  Both assemblers must return the exact grid through both link indexes,
and corrupted or out-of-scope variants must be rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

U8 = bytes.fromhex("100000000100000000000800")
I8 = bytes.fromhex("100800000100000000000800")
F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
NY, NX, CR, CC = 53, 47, 10, 20
FILENAME = "poes.ESSA-9.film.north.VIS.1970.01.15.nc"


def fixed_string_type(size: int) -> bytes:
    return bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)


def dataspace(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def alloc(self, size: int) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(b"\x00" * size)
        return addr

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data

    def add(self, data: bytes) -> int:
        addr = self.alloc(len(data))
        self.put(addr, data)
        return addr


def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def message(mtype: int, payload: bytes, with_order: bool, flags: int = 0) -> bytes:
    head = struct.pack("<BHB", mtype, len(payload), flags)
    return head + (b"\x00\x00" if with_order else b"") + payload


def ohdr(messages: list[tuple[int, bytes]], flags: int) -> bytes:
    with_order = bool(flags & 0x04)
    body = b"".join(message(t, p, with_order) for t, p in messages)
    size_len = 1 << (flags & 0x03)
    return checksummed(b"OHDR" + bytes([2, flags]) + len(body).to_bytes(size_len, "little") + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, fixed_string_type(len(raw)), (), raw)


def f32_attr(name: str, value: float) -> bytes:
    return attribute(name, F32, (1,), struct.pack("<f", value))


def heap_header(id_len: int, flags: int, max_managed: int, width: int, start: int, max_direct: int,
                root: int, rows: int, n_objects: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = (b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, flags, max_managed)
            + struct.pack("<12Q", *fields)
            + struct.pack("<HQQHHQH", width, start, max_direct, 32, 1, root, rows))
    return checksummed(body)


def direct_block(heap_addr: int, block_offset: int, size: int, objects: bytes) -> bytes:
    head = b"FHDB" + bytes([0]) + struct.pack("<QI", heap_addr, block_offset)
    block = bytearray(head + b"\x00\x00\x00\x00" + objects)
    if len(block) > size:
        raise AssertionError("synthetic direct block overflow")
    block.extend(b"\x00" * (size - len(block)))
    block[len(head):len(head) + 4] = struct.pack("<I", lookup3(bytes(block)))
    return bytes(block)


def heap_id(offset: int, length: int, id_len: int) -> bytes:
    out = bytes([0]) + struct.pack("<I", offset) + struct.pack("<H", length)
    return out + b"\x00" * (id_len - len(out))


def link_message(name: str, order: int, target: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x04]) + struct.pack("<Q", order) + bytes([len(raw)]) + raw + struct.pack("<Q", target)


def bthd(btype: int, node_size: int, record_size: int, depth: int, root: int, root_n: int, total: int) -> bytes:
    return checksummed(b"BTHD" + bytes([0, btype])
                       + struct.pack("<IHHBBQHQ", node_size, record_size, depth, 100, 40, root, root_n, total))


def btlf(btype: int, records: list[bytes]) -> bytes:
    return checksummed(b"BTLF" + bytes([0, btype]) + b"".join(records))


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def synthetic_grid(seed: int = 0) -> bytes:
    rng = random.Random(seed)
    out = bytearray()
    for y in range(NY):
        for x in range(NX):
            r2 = (x - 23) ** 2 + (y - 26) ** 2
            if r2 > 22 ** 2:
                v = 255 if x < 3 else 40 + rng.randrange(6)  # film border / off-Earth
            elif x % 9 == 0 or y % 11 == 0:
                v = 230  # burned-in grid line
            else:
                v = (60 + 3 * x + 2 * y + rng.randrange(40)) % 256
            out.append(v)
    return bytes(out)


def chunk_tiles(grid: bytes) -> list[tuple[int, int, bytes]]:
    """Full-size (CR x CC) tiles; out-of-range cells filled with junk 0xEE."""
    tiles = []
    for r0 in range(0, NY, CR):
        for c0 in range(0, NX, CC):
            tile = bytearray(b"\xee" * (CR * CC))
            for r in range(CR):
                for c in range(CC):
                    if r0 + r < NY and c0 + c < NX:
                        tile[r * CC + c] = grid[(r0 + r) * NX + c0 + c]
            tiles.append((r0, c0, bytes(tile)))
    return tiles


def build(grid: bytes, *, superblock: int = 0, filters: list | None = None, datatype: bytes = U8,
          stored_cut: int = 0, drop_chunk: bool = False, dup_chunk: bool = False, mask: int = 0,
          long_name: str = "Digitized raw brightness count", license_text: str = "No constraints on data access or use.",
          platform: str = "ESSA-9", shape: tuple[int, int, int] = (1, NY, NX), target_name: str = "vis_brightness_raw",
          extra_fill_attr: bool = False) -> bytes:
    if filters is None:
        filters = [(2, (1,)), (1, (5,))]
    w = Writer()
    sb = w.alloc(48 if superblock == 2 else 96)

    def chunked_dataset(data: bytes, dense_attrs: list[bytes], seed: int, is_target: bool) -> int:
        tiles = chunk_tiles(data)
        order = list(range(len(tiles)))
        random.Random(seed).shuffle(order)  # scrambled on-disk chunk order
        stored_at: dict[int, tuple[int, int]] = {}
        for i in order:
            stored = zlib.compress(tiles[i][2], 5)
            if is_target and stored_cut and i == 4:
                stored = stored[:-stored_cut]
            stored_at[i] = (w.add(stored), len(stored))
        keys = []
        for i, (r0, c0, _tile) in enumerate(tiles):
            if is_target and drop_chunk and i == len(tiles) - 1:
                continue
            m = mask if (is_target and i == 2) else 0
            keys.append((struct.pack("<II4Q", stored_at[i][1], m, 0, r0, c0, 0), stored_at[i][0]))
        if is_target and dup_chunk:
            keys.append(keys[1])
        final_key = struct.pack("<II4Q", 0, 0, 1, CR, CC, 1)
        half = len(keys) // 2
        leaves = []
        for part in (keys[:half], keys[half:]):
            body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(part), UNDEF, UNDEF)
            for key, addr in part:
                body += key + struct.pack("<Q", addr)
            leaves.append((part[0][0], w.add(body + final_key)))
        root_body = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF)
        for key, addr in leaves:
            root_body += key + struct.pack("<Q", addr)
        tree = w.add(root_body + final_key)
        layout = bytes([3, 2, 4]) + struct.pack("<Q", tree) + struct.pack("<4I", 1, CR, CC, 1)
        pipeline = filters_v2(filters) if is_target else filters_v2([(2, (1,)), (1, (5,))])
        dtype = datatype if is_target else U8
        space = dataspace(shape if is_target else (1, NY, NX))
        msgs = [(0x01, space), (0x03, dtype), (0x0B, pipeline), (0x08, layout)]
        heap_addr = w.alloc(146)
        block_size = 1024
        block_addr = w.alloc(block_size)
        objects = b""
        records = []
        position = 21
        for order_i, payload in enumerate(dense_attrs):
            name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
            records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order_i, lookup3(name)))
            objects += payload
            position += len(payload)
        w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
        w.put(heap_addr, heap_header(8, 0x02, 4096, 4, block_size, 65536, block_addr, 0, len(dense_attrs)))
        leaf = w.add(btlf(8, records))
        name_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
        msgs.append((0x15, bytes([0, 0]) + struct.pack("<QQ", heap_addr, name_bt)))
        return w.add(ohdr(msgs, 0x00))

    attrs = [
        string_attr("_Unsigned", "true"),
        string_attr("long_name", long_name),
        f32_attr("icent", 23.0),
        f32_attr("jcent", 26.0),
        f32_attr("image_radius", 22.0),
        f32_attr("rotation_deg", 0.5),
        string_attr("grid_mapping", "crs_raw"),
    ]
    if extra_fill_attr:
        attrs.append(attribute("_FillValue", U8, (1,), b"\xff"))
    flag_attrs = [string_attr("long_name", "quality_good earth_not_viewed_or_dark bad_data"),
                  string_attr("grid_mapping", "crs_raw")]
    target = chunked_dataset(grid, attrs, 7, True)
    decoy_a = chunked_dataset(bytes(v // 128 for v in grid), flag_attrs, 8, False)
    decoy_b = chunked_dataset(bytes(reversed(grid)), [string_attr("_Unsigned", "true"),
                                                      string_attr("long_name", "normalized visible brightness remapped")], 9, False)

    names = ["flag_raw", target_name, "vis_norm_remapped", "x", "y"]
    targets = [decoy_a, target, decoy_b, decoy_b, decoy_b]
    heap_addr = w.alloc(146)
    iblock_addr = w.alloc(53)
    block_size = 128
    groups = [(0, [0, 1, 2]), (2, [3, 4])]
    child_addrs = [UNDEF] * 4
    heap_ids: dict[int, bytes] = {}
    for slot, members in groups:
        objects = b""
        position = 21
        for i in members:
            payload = link_message(names[i], i, targets[i])
            heap_ids[i] = heap_id(slot * block_size + position, len(payload), 7)
            objects += payload
            position += len(payload)
        addr = w.alloc(block_size)
        w.put(addr, direct_block(heap_addr, slot * block_size, block_size, objects))
        child_addrs[slot] = addr
    w.put(iblock_addr, checksummed(b"FHIB" + bytes([0]) + struct.pack("<QI", heap_addr, 0) + struct.pack("<4Q", *child_addrs)))
    w.put(heap_addr, heap_header(7, 0x02, 512, 4, block_size, 1024, iblock_addr, 1, len(names)))
    name_records = sorted((struct.pack("<I", lookup3(n.encode())) + heap_ids[i]) for i, n in enumerate(names))
    name_leaf = w.add(btlf(5, name_records))
    name_bt = w.add(bthd(5, 256, 11, 0, name_leaf, len(names), len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + heap_ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 256, 15, 0, order_leaf, len(names), len(names)))

    globals_a = [
        string_attr("id", FILENAME),
        string_attr("media", "film_or_glossy_print"),
        string_attr("instrument", "AVCS"),
        string_attr("platform", platform),
        string_attr("satellite", "ESSA-9"),
    ]
    globals_b = [
        string_attr("license", license_text),
        string_attr("data", "digitization of film or paper products"),
        string_attr("creator_url", "https://doi.org/10.7265/N5PN93TV"),
        string_attr("time_coverage_start", "1970-01-16T06:00:00Z"),
        string_attr("_NCProperties", "version=1|netcdflibversion=selftest|hdf5libversion=selftest"),
    ]
    ochk_body = b"OCHK" + b"".join(message(0x0C, p, True) for p in globals_b)
    ochk = w.add(checksummed(ochk_body))
    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names), heap_addr, name_bt, order_bt)
    root_msgs = [(0x02, link_info), (0x0A, b"\x00\x00")] + [(0x0C, p) for p in globals_a]
    root_msgs.append((0x10, struct.pack("<QQ", ochk, len(ochk_body) + 4)))
    root = w.add(ohdr(root_msgs, 0x05))

    eof = len(w.buf)
    if superblock == 2:
        w.put(sb, checksummed(b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, eof, root)))
    else:
        w.put(sb, b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
              + struct.pack("<4Q", 0, UNDEF, eof, UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16)
    return bytes(w.buf)


def entry_for(raw: bytes) -> dict:
    return {"filename": FILENAME, "size": len(raw), "ny": NY, "nx": NX, "sha256": "",
            "satellite": "ESSA-9", "date": "1970-01-15"}


def main(quiet: bool = False) -> None:
    import g10022

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161

    grid = synthetic_grid()
    for superblock in (0, 2):
        raw = build(grid, superblock=superblock)
        for mode in ("build", "verify"):
            payload, meta = g10022.decode_file(raw, entry_for(raw), mode)
            if payload != grid:
                raise SystemExit(f"selftest: decoded grid differs (superblock {superblock}, {mode})")
            if meta["chunks"] != 18 or meta["checked_metadata_blocks"] < 10:
                raise SystemExit(f"selftest: unexpected decode metadata {meta}")
            if meta["image_radius"] != 22.0:
                raise SystemExit("selftest: float attribute mismatch")
    g10022.profile(grid, "synthetic")

    def rejects(label: str, raw: bytes, entry: dict | None = None, mode: str = "build") -> None:
        try:
            g10022.decode_file(raw, entry or entry_for(raw), mode)
        except g10022.RecipeError:
            return
        raise SystemExit(f"selftest: {label} was not rejected ({mode})")

    good = build(grid)
    for mode in ("build", "verify"):
        rejects("missing chunk", build(grid, drop_chunk=True), mode=mode)
        rejects("duplicate chunk", build(grid, dup_chunk=True), mode=mode)
        rejects("truncated chunk", build(grid, stored_cut=5), mode=mode)
        rejects("nonzero filter mask", build(grid, mask=1), mode=mode)
        rejects("shuffle element size 2", build(grid, filters=[(2, (2,)), (1, (5,))]), mode=mode)
        rejects("deflate-only pipeline", build(grid, filters=[(1, (5,))]), mode=mode)
        rejects("extra fletcher32", build(grid, filters=[(2, (1,)), (1, (5,)), (3, ())]), mode=mode)
        rejects("signed datatype", build(grid, datatype=I8), mode=mode)
        rejects("wrong long_name", build(grid, long_name="normalized visible brightness remapped"), mode=mode)
        rejects("_FillValue present", build(grid, extra_fill_attr=True), mode=mode)
        rejects("wrong license", build(grid, license_text="All rights reserved"), mode=mode)
        rejects("wrong platform", build(grid, platform="ITOS-1"), mode=mode)
        rejects("missing target link", build(grid, target_name="vis_brightness_raw2"), mode=mode)
        rejects("shape differs from pin", good, {**entry_for(good), "nx": NX + 1}, mode)
        rejects("size differs from pin", good, {**entry_for(good), "size": len(good) + 1}, mode)
        rejects("date far from coverage", good, {**entry_for(good), "date": "1970-01-10"}, mode)
        for marker in (b"FHDB", b"FHIB", b"OCHK", b"FRHP", b"BTHD"):
            corrupt = bytearray(good)
            corrupt[corrupt.find(marker) + 9] ^= 0x55
            rejects(f"corrupted {marker.decode()}", bytes(corrupt), mode=mode)
        corrupt = bytearray(good)
        corrupt[corrupt.find(b"TREE") + 5] ^= 0x07  # node level
        rejects("corrupted chunk B-tree", bytes(corrupt), mode=mode)
    for label, bad in (("constant grid", bytes([200]) * len(grid)),
                       ("few distinct values", bytes(v % 8 for v in grid)),
                       ("dominant fill", bytes([255]) * (len(grid) - 100) + grid[:100])):
        try:
            g10022.profile(bad, label)
        except g10022.RecipeError:
            continue
        raise SystemExit(f"selftest: {label} profile was not rejected")
    if not quiet:
        print("selftest=ok synthetic multi-chunk HDF5 decode (both link indexes, both assemblers) and rejection checks passed")


if __name__ == "__main__":
    main()
