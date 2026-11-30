#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the ESA CCI SM sm decode path.

Adapted from datasets/noaa_cdr_oisst_v21_sst_i16/scripts/selftest_oisst.py.
Builds small NetCDF4-like HDF5 files from scratch, with superblock v0 and v2:

* version-2 object headers with an OCHK continuation
* dense links in a fractal heap with a root indirect block, a depth-1 v2
  B-tree name index plus a creation-order index
* dense variable attributes; contiguous float32 lat/lon axis datasets
* a decoy float32 dataset (sm_uncertainty) with an identical layout
* a float32 1x720x1440 variable stored as one shuffle(4)+deflate chunk indexed
  by a rank-4 version-1 B-tree, exactly as in the real files

It checks that both decode routes (name index + slice unshuffle + typed-array
fill removal; creation order + zip unshuffle + bit-pattern fill removal) return
the exact grid and the exact valid-cell sample, and that corrupted or
out-of-scope variants are rejected.
"""
from __future__ import annotations

import array
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
F32_BE = bytes.fromhex("11211f000400000000002000170800177f000000")
F64 = bytes.fromhex("11203f000800000000004000340b0034ff030000")
ROWS, COLS = 720, 1440
DATE = "2020-07-15"
NAME = "ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-20200715000000-fv09.2.nc"
ROW = {"date": DATE, "name": NAME}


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
    return (
        bytes([3, 0])
        + struct.pack("<HHH", len(raw_name), len(datatype), len(space))
        + b"\x00"
        + raw_name
        + datatype
        + space
        + data
    )


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, fixed_string_type(len(raw)), (), raw)


def f32_attr(name: str, *values: float) -> bytes:
    return attribute(name, F32, (len(values),), struct.pack(f"<{len(values)}f", *values))


def heap_header(id_len: int, flags: int, max_managed: int, width: int, start: int, max_direct: int,
                root: int, rows: int, n_objects: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = (
        b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, flags, max_managed)
        + struct.pack("<12Q", *fields)
        + struct.pack("<HQQHHQH", width, start, max_direct, 32, 1, root, rows)
    )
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
    return checksummed(
        b"BTHD" + bytes([0, btype]) + struct.pack("<IHHBBQHQ", node_size, record_size, depth, 100, 40, root, root_n, total)
    )


def btlf(btype: int, records: list[bytes]) -> bytes:
    return checksummed(b"BTLF" + bytes([0, btype]) + b"".join(records))


def btin(btype: int, records: list[bytes], children: list[tuple[int, int]]) -> bytes:
    pointers = b"".join(struct.pack("<QB", addr, n) for addr, n in children)
    return checksummed(b"BTIN" + bytes([0, btype]) + b"".join(records) + pointers)


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def shuffle(data: bytes, element: int) -> bytes:
    """HDF5 shuffle filter (forward): byte j of element i goes to j * n + i."""
    return b"".join(data[j::element] for j in range(element))


def synthetic_grid(seed: int = 0, valid_every: int = 7, nan_cells: int = 0) -> tuple[bytes, bytes]:
    """A 720x1440 float32 grid with fill everywhere except every
    ``valid_every``-th cell, plus the expected valid-cell sample."""
    values = array.array("f", [-9999.0]) * (ROWS * COLS)
    kept = array.array("f")
    for i in range(seed % valid_every, ROWS * COLS, valid_every):
        y, x = divmod(i, COLS)
        v = ((y * 7919 + x * 104729 + seed) % 600_001) / 1_000_000.0
        values[i] = v
    for k in range(nan_cells):
        values[1 + k * valid_every] = float("nan")
    for v in values:
        if v == v and v != -9999.0:
            kept.append(v)
    if sys.byteorder == "big":
        values.byteswap()
        kept.byteswap()
    return values.tobytes(), kept.tobytes()


def build(grid: bytes, *, superblock: int = 2, filters: list | None = None, datatype: bytes = F32,
          stored_cut: int = 0, target_name: str = "sm", title: str | None = None, extra_attr: bytes | None = None,
          fill: float = -9999.0, date: str = DATE, element: int = 4, lat0: float = 89.875) -> bytes:
    import esacci_sm as esm

    if filters is None:
        filters = [(2, (4,)), (1, (6,))]
    w = Writer()
    sb = w.alloc(48 if superblock == 2 else 96)

    def chunked_dataset(data: bytes, pipeline: bytes, dense_attrs: list[bytes]) -> int:
        stored = zlib.compress(shuffle(data, element), 6)
        if stored_cut:
            stored = stored[:-stored_cut]
        chunk_addr = w.add(stored)
        key0 = struct.pack("<II4Q", len(stored), 0, 0, 0, 0, 0)
        key1 = struct.pack("<II4Q", 0, 0, 1, ROWS, COLS, 4)
        tree = w.add(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + key0 + struct.pack("<Q", chunk_addr) + key1)
        layout = bytes([3, 2, 4]) + struct.pack("<Q", tree) + struct.pack("<4I", 1, ROWS, COLS, 4)
        msgs = [(0x01, dataspace((1, ROWS, COLS))), (0x03, datatype), (0x0B, pipeline), (0x08, layout)]
        if dense_attrs:
            heap_addr = w.alloc(146)
            block_size = 1024
            block_addr = w.alloc(block_size)
            objects = b""
            records = []
            position = 21
            for order, payload in enumerate(dense_attrs):
                name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
                records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order, lookup3(name)))
                objects += payload
                position += len(payload)
            w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
            w.put(heap_addr, heap_header(8, 0x02, 4096, 4, block_size, 65536, block_addr, 0, len(dense_attrs)))
            leaf = w.add(btlf(8, records))
            name_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
            msgs.append((0x15, bytes([0, 0]) + struct.pack("<QQ", heap_addr, name_bt)))
        return w.add(ohdr(msgs, 0x00))

    attrs = [
        string_attr("long_name", "Volumetric Soil Moisture"),
        string_attr("units", "m3 m-3"),
        f32_attr("_FillValue", fill),
        f32_attr("valid_range", 0.0, 1.0),
        string_attr("dtype", "float32"),
    ]
    if extra_attr is not None:
        attrs.append(extra_attr)
    target = chunked_dataset(grid, filters_v2(filters), attrs)
    decoy_grid = bytes(reversed(grid))
    decoy = chunked_dataset(decoy_grid, filters_v2([(2, (4,)), (1, (9,))]), attrs[:3])

    def axis(start: float, step: float, count: int, units: str) -> int:
        data = w.add(struct.pack(f"<{count}f", *(start + step * i for i in range(count))))
        layout = bytes([3, 1]) + struct.pack("<QQ", data, 4 * count)
        msgs = [(0x01, dataspace((count,))), (0x03, F32), (0x08, layout), (0x0C, string_attr("units", units))]
        return w.add(ohdr(msgs, 0x00))

    names = [target_name, "sm_uncertainty", "lat", "lon", "flag"]
    targets = [target, decoy, axis(lat0, -0.25, ROWS, "degrees_north"), axis(-179.875, 0.25, COLS, "degrees_east"), decoy]
    # Link heap: root indirect block, one row of four 128-byte direct blocks,
    # slots 0 and 2 populated, slots 1 and 3 unallocated.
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
    leaf_a = w.add(btlf(5, name_records[:2]))
    leaf_b = w.add(btlf(5, name_records[3:]))
    root_node = w.add(btin(5, name_records[2:3], [(leaf_a, 2), (leaf_b, 2)]))
    name_bt = w.add(bthd(5, 256, 11, 1, root_node, 1, len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + heap_ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 256, 15, 0, order_leaf, len(names), len(names)))

    g = dict(esm.EXPECTED_GLOBAL_ATTRS)
    if title is not None:
        g["title"] = title
    items = list(g.items())
    globals_a = [string_attr(k, v) for k, v in items[:5]]
    day = date.replace("-", "")
    globals_b = [string_attr(k, v) for k, v in items[5:]] + [
        string_attr("id", f"ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-{day}000000-fv09.2.nc"),
        string_attr("time_coverage_start", f"{day}T000000Z"),
        string_attr("time_coverage_end", f"{day}T235959Z"),
        string_attr("_NCProperties", "version=2,netcdf=selftest,hdf5=selftest"),
        string_attr("date_created", "File created: selftest"),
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
        w.put(
            sb,
            b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
            + struct.pack("<4Q", 0, UNDEF, eof, UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16,
        )
    return bytes(w.buf)


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def full_decode(esm, raw: bytes, route: str = "build"):
    if route == "build":
        payload, _ = esm.decode_grid(raw, ROW, "name", esm.unshuffle_slices)
        return esm.sample_profile(*esm.extract_valid_array(payload))
    payload, _ = esm.decode_grid(raw, ROW, "creation_order", esm.unshuffle_zip)
    return esm.sample_profile(*esm.extract_valid_bits(payload))


def main(quiet: bool = False) -> None:
    import esacci_sm as esm

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161

    # Shuffle inverses against a hand-computed 4-byte example.
    sample = struct.pack("<2I", 0x04030201, 0xC61C3C00)
    shuffled = shuffle(sample, 4)
    if shuffled != bytes([0x01, 0x00, 0x02, 0x3C, 0x03, 0x1C, 0x04, 0xC6]):
        raise SystemExit("selftest: forward shuffle reference mismatch")
    if esm.unshuffle_slices(shuffled) != sample or esm.unshuffle_zip(shuffled) != sample:
        raise SystemExit("selftest: unshuffle reference mismatch")
    if esm.FILL_BITS != bytes.fromhex("003c1cc6"):
        raise SystemExit("selftest: -9999.0f bit pattern mismatch")

    grid, expected = synthetic_grid(nan_cells=5)
    for superblock in (0, 2):
        raw = build(grid, superblock=superblock)
        for index, unshuffle, extract in (("name", esm.unshuffle_slices, esm.extract_valid_array),
                                          ("creation_order", esm.unshuffle_zip, esm.extract_valid_bits)):
            payload, meta = esm.decode_grid(raw, ROW, index, unshuffle)
            if payload != grid:
                raise SystemExit(f"selftest: decoded grid differs (superblock {superblock}, {index})")
            if meta["checked_metadata_blocks"] < 10:
                raise SystemExit("selftest: too few checksummed blocks visited")
            kept, fill, nan = extract(payload)
            if kept != expected or nan != 5 or fill + nan + len(kept) // 4 != ROWS * COLS:
                raise SystemExit(f"selftest: valid-cell extraction differs ({index}) nan={nan}")
            profile = esm.sample_profile(kept, fill, nan)
            if profile["value_count"] != len(expected) // 4 or profile["nan_cells"] != 5:
                raise SystemExit(f"selftest: unexpected profile {profile}")

    good = build(grid)
    bad_row = dict(ROW, date="2020-07-16", name=NAME.replace("0715", "0716"))
    expect_failure("wrong date", lambda: esm.decode_grid(good, bad_row, "name", esm.unshuffle_slices))
    expect_failure("other product title", lambda: full_decode(esm, build(grid, title="ESA CCI Surface Soil Moisture ACTIVE Product")))
    expect_failure("scale_factor present", lambda: full_decode(esm, build(grid, extra_attr=f32_attr("scale_factor", 0.01))))
    expect_failure("add_offset present", lambda: full_decode(esm, build(grid, extra_attr=f32_attr("add_offset", 0.0))))
    expect_failure("other fill value", lambda: full_decode(esm, build(grid, fill=-999.0)))
    expect_failure("flipped lat axis", lambda: full_decode(esm, build(grid, lat0=-89.875)))
    expect_failure("shuffle element size 2", lambda: full_decode(esm, build(grid, filters=[(2, (2,)), (1, (4,))], element=2)))
    expect_failure("deflate without shuffle", lambda: full_decode(esm, build(grid, filters=[(1, (4,))], element=1)))
    expect_failure("extra fletcher32 filter", lambda: full_decode(esm, build(grid, filters=[(2, (4,)), (1, (4,)), (3, ())])))
    expect_failure("big-endian datatype", lambda: full_decode(esm, build(grid, datatype=F32_BE)))
    expect_failure("float64 datatype", lambda: full_decode(esm, build(grid, datatype=F64)))
    expect_failure("truncated chunk", lambda: full_decode(esm, build(grid, stored_cut=7)))
    expect_failure("missing target link", lambda: full_decode(esm, build(grid, target_name="sm_x")))
    for route in ("build", "verify"):
        for bad in (1.5, -0.01, float("inf"), float("-inf")):
            arr = bytearray(grid)
            pos = 4 * 7 * 1000  # a valid cell (every 7th from 0)
            arr[pos:pos + 4] = struct.pack("<f", bad)
            expect_failure(f"value {bad} ({route})", lambda a=bytes(arr), r=route: full_decode(esm, build(a), r))
        sparse, _ = synthetic_grid(valid_every=1100)
        expect_failure(f"too few valid cells ({route})", lambda s=sparse, r=route: full_decode(esm, build(s), r))
        flat = array.array("f", [-9999.0 if i % 3 else 0.25 for i in range(ROWS * COLS)])
        if sys.byteorder == "big":
            flat.byteswap()
        expect_failure(f"constant valid cells ({route})", lambda f=flat.tobytes(), r=route: full_decode(esm, build(f), r))
        allfill = struct.pack("<f", -9999.0) * (ROWS * COLS)
        expect_failure(f"all-fill grid ({route})", lambda a=allfill, r=route: full_decode(esm, build(a), r))
    for marker in (b"FHDB", b"FHIB", b"BTIN", b"OCHK", b"FRHP", b"BTHD", b"TREE"):
        corrupt = bytearray(good)
        pos = corrupt.find(marker) + (5 if marker == b"TREE" else 9)
        corrupt[pos] ^= 0x55
        indexes = ("name",) if marker == b"BTIN" else ("name", "creation_order")
        for index in indexes:
            expect_failure(f"corrupted {marker.decode()} ({index})",
                           lambda c=bytes(corrupt), i=index: esm.decode_grid(c, ROW, i, esm.unshuffle_slices))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"BTLF\x00\x06") + 7] ^= 0x01
    expect_failure("corrupted creation-order leaf", lambda: esm.decode_grid(bytes(corrupt), ROW, "creation_order", esm.unshuffle_zip))
    if not quiet:
        print("selftest=ok synthetic HDF5 float32 shuffle(4)+deflate decode, fill removal and rejection checks passed")


if __name__ == "__main__":
    main()
