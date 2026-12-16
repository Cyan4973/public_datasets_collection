#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the CPC Unified CONUS precip decode.

Adapted from datasets/esacci_sm_combined_daily_soil_moisture_f32/scripts/
selftest_esacci_sm.py.  Builds small NetCDF4-like HDF5 files from scratch
(superblock v0 and v2) that mirror the layout of the real PSL V1.0 files:

* version-2 object headers with an OCHK continuation (global attributes)
* dense links in a fractal heap with a root indirect block, a depth-1 v2
  B-tree name index plus a creation-order index
* contiguous float32 lat (20.125 + 0.25 i) / lon (230.125 + 0.25 j) axes
* a float64 time axis stored as one unfiltered 8-byte chunk per day
* precip float32 (ndays, 120, 300), one shuffle(4)+deflate chunk per day,
  indexed by a two-level rank-4 version-1 B-tree; float32 missing_value
  0xFCF00000 on a static mask, exact zeros and continuous positive amounts

It checks that both decode routes (name index + slice unshuffle + typed-array
classification; creation order + zip unshuffle + bit-pattern classification)
return the exact daily grids and identical profiles, and that corrupted or
out-of-scope variants are rejected.
"""
from __future__ import annotations

import array
import datetime as dt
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
ROWS, COLS = 120, 300
N = ROWS * COLS
START = dt.date(2000, 2, 28)  # spans the leap day
NDAYS = 3
FILL_BYTES = bytes.fromhex("0000f0fc")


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


def v1_tree(level: int, entries: list[tuple[bytes, int]], final_key: bytes) -> bytes:
    body = b"".join(key + struct.pack("<Q", child) for key, child in entries)
    return b"TREE" + bytes([1, level]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF) + body + final_key


def synthetic_day(seed: int) -> bytes:
    """120x300 float32 grid: static fill on 5/8 of the cells, zeros on ~1/4
    of the rest, distinct positive amounts elsewhere."""
    values = array.array("f", [0.0]) * N
    fill = struct.unpack("<f", FILL_BYTES)[0]
    for i in range(N):
        y, x = divmod(i, COLS)
        if (y * 3 + x) % 8 < 5:
            values[i] = fill
        elif (x * x + y * 7 + seed) % 5 == 0:
            values[i] = 0.0
        else:
            values[i] = ((y * 7919 + x * 104729 + seed * 13) % 250_000) / 2500.0 + 0.001
    if sys.byteorder == "big":
        values.byteswap()
    return values.tobytes()


def build(grids: list[bytes], *, superblock: int = 2, filters: list | None = None, datatype: bytes = F32,
          stored_cut: int = 0, title: str | None = None, extra_attr: bytes | None = None,
          missing: bytes | None = None, start: dt.date = START, element: int = 4, lat0: float = 20.125,
          extra_link: bool = False, drop_chunk: int | None = None, time_step: float = 24.0) -> bytes:
    import cpc_precip as cp

    if filters is None:
        filters = [(2, (4,)), (1, (2,))]
    ndays = len(grids)
    w = Writer()
    sb = w.alloc(48 if superblock == 2 else 96)

    # time: one unfiltered 8-byte chunk per day, single-leaf v1 B-tree.
    first = (start - cp.EPOCH).days * 24
    t_entries = []
    for d in range(ndays):
        addr = w.add(struct.pack("<d", first + time_step * d))
        t_entries.append((struct.pack("<II2Q", 8, 0, d, 0), addr))
    t_tree = w.add(v1_tree(0, t_entries, struct.pack("<II2Q", 0, 0, ndays, 0)))
    t_layout = bytes([3, 2, 2]) + struct.pack("<Q", t_tree) + struct.pack("<2I", 1, 8)
    time_obj = w.add(ohdr([(0x01, dataspace((ndays,))), (0x03, F64), (0x08, t_layout),
                           (0x0C, string_attr("units", cp.TIME_UNITS))], 0x00))

    # precip: one shuffle+deflate chunk per day, two-level v1 B-tree.
    leaf_entries = []
    for d, grid in enumerate(grids):
        if d == drop_chunk:
            continue
        stored = zlib.compress(shuffle(grid, element), 6)
        if stored_cut and d == ndays - 1:
            stored = stored[:-stored_cut]
        addr = w.add(stored)
        leaf_entries.append((struct.pack("<II4Q", len(stored), 0, d, 0, 0, 0), addr))
    split = max(1, len(leaf_entries) - 1)
    end_key = struct.pack("<II4Q", 0, 0, ndays, ROWS, COLS, 4)
    groups = [leaf_entries[:split], leaf_entries[split:]]
    root_entries = []
    for group in groups:
        if not group:
            continue
        leaf = w.add(v1_tree(0, group, end_key))
        root_entries.append((group[0][0], leaf))
    p_tree = w.add(v1_tree(1, root_entries, end_key))
    p_layout = bytes([3, 2, 4]) + struct.pack("<Q", p_tree) + struct.pack("<4I", 1, ROWS, COLS, 4)
    attrs = [
        string_attr("long_name", "Daily Accumulated Precipitation"),
        string_attr("units", "mm"),
        f32_attr("valid_range", 0.0, 700.0),
        attribute("missing_value", F32, (1,), FILL_BYTES) if missing is None else missing,
        string_attr("dataset", "CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS"),
        f32_attr("actual_range", 0.0, 222.7),
    ]
    if extra_attr is not None:
        attrs.append(extra_attr)
    heap_addr = w.alloc(146)
    block_size = 1024
    block_addr = w.alloc(block_size)
    objects = b""
    records = []
    position = 21
    for order, payload in enumerate(attrs):
        name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
        records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order, lookup3(name)))
        objects += payload
        position += len(payload)
    w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
    w.put(heap_addr, heap_header(8, 0x02, 4096, 4, block_size, 65536, block_addr, 0, len(attrs)))
    leaf = w.add(btlf(8, records))
    attr_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
    precip_obj = w.add(ohdr([
        (0x01, dataspace((ndays, ROWS, COLS))), (0x0B, filters_v2(filters)), (0x08, p_layout),
        (0x15, bytes([0, 0]) + struct.pack("<QQ", heap_addr, attr_bt)), (0x03, datatype),
    ], 0x00))

    def axis(start_value: float, step: float, count: int, units: str) -> int:
        data = w.add(struct.pack(f"<{count}f", *(start_value + step * i for i in range(count))))
        layout = bytes([3, 1]) + struct.pack("<QQ", data, 4 * count)
        msgs = [(0x01, dataspace((count,))), (0x03, F32), (0x08, layout), (0x0C, string_attr("units", units))]
        return w.add(ohdr(msgs, 0x00))

    names = ["lon", "time", "lat", "precip"]
    targets = [axis(230.125, 0.25, COLS, "degrees_east"), time_obj, axis(lat0, 0.25, ROWS, "degrees_north"), precip_obj]
    if extra_link:
        names.append("precip_rt")
        targets.append(precip_obj)
    heap_addr = w.alloc(146)
    iblock_addr = w.alloc(53)
    block_size = 128
    slot_groups = [(0, [0, 1]), (2, list(range(2, len(names))))]
    child_addrs = [UNDEF] * 4
    heap_ids: dict[int, bytes] = {}
    for slot, members in slot_groups:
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
    root_node = w.add(btin(5, name_records[2:3], [(leaf_a, 2), (leaf_b, len(name_records) - 3)]))
    name_bt = w.add(bthd(5, 256, 11, 1, root_node, 1, len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + heap_ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 256, 15, 0, order_leaf, len(names), len(names)))

    g = dict(cp.EXPECTED_GLOBAL_ATTRS)
    if title is not None:
        g["title"] = title
    items = list(g.items())
    globals_a = [string_attr(k, v) for k, v in items[:2]]
    globals_b = [string_attr(k, v) for k, v in items[2:]] + [
        string_attr("_NCProperties", "version=2,netcdf=selftest,hdf5=selftest"),
        string_attr("history", "selftest"),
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


def full_decode(cp, raw: bytes, route: str = "build", start: dt.date = START, ndays: int = NDAYS):
    if route == "build":
        grids, _ = cp.decode_file(raw, start, ndays, "name", cp.unshuffle_slices)
        return [cp.day_profile(g, *cp.classify_array(g)) for g in grids]
    grids, _ = cp.decode_file(raw, start, ndays, "creation_order", cp.unshuffle_zip)
    return [cp.day_profile(g, *cp.classify_bits(g)) for g in grids]


def main(quiet: bool = False) -> None:
    import cpc_precip as cp

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161

    sample = struct.pack("<2I", 0x04030201, 0xFCF00000)
    shuffled = shuffle(sample, 4)
    if shuffled != bytes([0x01, 0x00, 0x02, 0x00, 0x03, 0xF0, 0x04, 0xFC]):
        raise SystemExit("selftest: forward shuffle reference mismatch")
    if cp.unshuffle_slices(shuffled) != sample or cp.unshuffle_zip(shuffled) != sample:
        raise SystemExit("selftest: unshuffle reference mismatch")
    if cp.FILL_BYTES != FILL_BYTES or struct.pack("<f", cp.FILL_FLOAT) != FILL_BYTES:
        raise SystemExit("selftest: missing_value bit pattern mismatch")
    if abs(cp.FILL_FLOAT + 9.969209968386869e36) > 1e30:
        raise SystemExit("selftest: missing_value float mismatch")
    if len(cp.year_dates(2000)) != 366 or len(cp.year_dates(2004)) != 366 or len(cp.year_dates(1997)) != 365:
        raise SystemExit("selftest: leap-year day counts wrong")
    cp.check_pins()

    grids = [synthetic_day(s) for s in range(NDAYS)]
    for superblock in (0, 2):
        raw = build(grids, superblock=superblock)
        profiles = {}
        for index, unshuffle, classify in (("name", cp.unshuffle_slices, cp.classify_array),
                                           ("creation_order", cp.unshuffle_zip, cp.classify_bits)):
            decoded, meta = cp.decode_file(raw, START, NDAYS, index, unshuffle)
            if decoded != grids:
                raise SystemExit(f"selftest: decoded grids differ (superblock {superblock}, {index})")
            if meta["checked_metadata_blocks"] < 10:
                raise SystemExit("selftest: too few checksummed blocks visited")
            profiles[index] = [cp.day_profile(g, *classify(g)) for g in decoded]
        if profiles["name"] != profiles["creation_order"]:
            raise SystemExit("selftest: build and verify routes disagree on profiles")
        p = profiles["name"][0]
        if p["fill_cells"] != N * 5 // 8 or p["zero_cells"] == 0 or p["min"] != 0.0 or p["positive_cells"] == 0 or p["distinct_nonfill_values"] < 1000:
            raise SystemExit(f"selftest: unexpected profile {p}")

    good = build(grids)
    expect_failure("wrong start date", lambda: full_decode(cp, good, start=START + dt.timedelta(days=1)))
    expect_failure("wrong day count", lambda: full_decode(cp, good, ndays=NDAYS + 1))
    expect_failure("non-daily time step", lambda: full_decode(cp, build(grids, time_step=12.0)))
    expect_failure("RT product title", lambda: full_decode(cp, build(grids, title="CPC Unified Gauge-Based Analysis of Daily Precipitation over CONUS RT at PSD")))
    expect_failure("scale_factor present", lambda: full_decode(cp, build(grids, extra_attr=f32_attr("scale_factor", 0.01))))
    expect_failure("add_offset present", lambda: full_decode(cp, build(grids, extra_attr=f32_attr("add_offset", 0.0))))
    expect_failure("other _FillValue", lambda: full_decode(cp, build(grids, extra_attr=f32_attr("_FillValue", -999.0))))
    expect_failure("float64 missing_value", lambda: full_decode(cp, build(grids, missing=attribute("missing_value", F64, (1,), struct.pack("<d", -9.969209968386869e36)))))
    expect_failure("other missing_value", lambda: full_decode(cp, build(grids, missing=f32_attr("missing_value", -999.0))))
    expect_failure("no missing_value", lambda: full_decode(cp, build(grids, missing=string_attr("comment", "none"))))
    expect_failure("flipped lat axis", lambda: full_decode(cp, build(grids, lat0=49.875)))
    expect_failure("extra root link", lambda: full_decode(cp, build(grids, extra_link=True)))
    expect_failure("missing day chunk", lambda: full_decode(cp, build(grids, drop_chunk=1)))
    expect_failure("shuffle element size 2", lambda: full_decode(cp, build(grids, filters=[(2, (2,)), (1, (4,))], element=2)))
    expect_failure("deflate without shuffle", lambda: full_decode(cp, build(grids, filters=[(1, (4,))], element=1)))
    expect_failure("extra fletcher32 filter", lambda: full_decode(cp, build(grids, filters=[(2, (4,)), (1, (4,)), (3, ())])))
    expect_failure("big-endian datatype", lambda: full_decode(cp, build(grids, datatype=F32_BE)))
    expect_failure("float64 datatype", lambda: full_decode(cp, build(grids, datatype=F64)))
    expect_failure("truncated chunk", lambda: full_decode(cp, build(grids, stored_cut=7)))
    fill_float = struct.unpack("<f", FILL_BYTES)[0]
    for route in ("build", "verify"):
        for bad in (-0.01, -0.0, 700.5, float("inf"), float("-inf"), float("nan"), -fill_float):
            arr = bytearray(grids[1])
            pos = 4 * 5  # (y=0, x=5): a non-fill cell
            arr[pos:pos + 4] = struct.pack("<f", bad)
            expect_failure(f"value {bad} ({route})",
                           lambda a=bytes(arr), r=route: full_decode(cp, build([grids[0], a, grids[2]]), r))
        flat = array.array("f", [fill_float if i % 8 < 5 else 1.25 for i in range(N)])
        if sys.byteorder == "big":
            flat.byteswap()
        expect_failure(f"constant non-fill ({route})",
                       lambda f=flat.tobytes(), r=route: full_decode(cp, build([grids[0], f, grids[2]]), r))
        heavy = bytearray(grids[0])
        for i in range(int(N * 0.81)):
            heavy[4 * i:4 * i + 4] = FILL_BYTES
        expect_failure(f"fill >= 80% ({route})",
                       lambda h=bytes(heavy), r=route: full_decode(cp, build([h, grids[1], grids[2]]), r))
    for marker in (b"FHDB", b"FHIB", b"BTIN", b"OCHK", b"FRHP", b"BTHD"):
        corrupt = bytearray(good)
        pos = corrupt.find(marker) + 9
        corrupt[pos] ^= 0x55
        indexes = ("name",) if marker == b"BTIN" else ("name", "creation_order")
        for index in indexes:
            expect_failure(f"corrupted {marker.decode()} ({index})",
                           lambda c=bytes(corrupt), i=index: cp.decode_file(c, START, NDAYS, i, cp.unshuffle_slices))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"BTLF\x00\x06") + 7] ^= 0x01
    expect_failure("corrupted creation-order leaf",
                   lambda: cp.decode_file(bytes(corrupt), START, NDAYS, "creation_order", cp.unshuffle_zip))
    if not quiet:
        print("selftest=ok synthetic HDF5 float32 shuffle(4)+deflate per-day chunk decode, fill classification and rejection checks passed")


if __name__ == "__main__":
    main()
