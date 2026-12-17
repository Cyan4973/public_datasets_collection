#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the acspo_dt decode path.

Builds small NetCDF4-like HDF5 files from scratch that mirror the ACSPO ABI
L2P layout (superblock v0 and v2, version-2 object headers with an OCHK
continuation, dense root links in a fractal heap with a root indirect block,
a depth-1 v2 B-tree name index plus a creation-order index, dense variable
attributes, an int8 dt_analysis variable split into 2x2 chunks with
shuffle(1)+deflate and a version-1 chunk B-tree, and an int32 time variable
with shuffle(4)+deflate).  It checks that both decode paths (build: chunk
paste through the name index; verify: row-wise concatenation through the
creation-order index) return the exact grid, that a chunk whose deflate
filter is masked off decodes, and that corrupted or out-of-scope variants
are rejected.  The statistics/degeneracy profile is exercised on a
full-size 5424x5424 synthetic disk.
"""
from __future__ import annotations

import datetime as dt
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import acspo_dt as ad  # noqa: E402
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

U8 = bytes.fromhex("100000000100000000000800")
I8 = ad.I8_DATATYPE
I32 = ad.I32_DATATYPE
F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
NJ, NI, CJ, CI = 8, 12, 4, 6
NAME = "20240115210000" + ad.FILENAME_SUFFIX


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


def i8_attr(name: str, value: int) -> bytes:
    return attribute(name, I8, (1,), struct.pack("<b", value))


def f32_attr(name: str, value: float) -> bytes:
    return attribute(name, F32, (1,), struct.pack("<f", value))


def heap_header(id_len: int, flags: int, max_managed: int, width: int, start: int, max_direct: int,
                root: int, rows: int, n_objects: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = (b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, flags, max_managed)
            + struct.pack("<12Q", *fields) + struct.pack("<HQQHHQH", width, start, max_direct, 32, 1, root, rows))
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


def btin(btype: int, records: list[bytes], children: list[tuple[int, int]]) -> bytes:
    pointers = b"".join(struct.pack("<QB", addr, n) for addr, n in children)
    return checksummed(b"BTIN" + bytes([0, btype]) + b"".join(records) + pointers)


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def synthetic_grid() -> bytes:
    out = bytearray()
    for j in range(NJ):
        for i in range(NI):
            if (j, i) in ((0, 0), (0, NI - 1), (NJ - 1, 0), (NJ - 1, NI - 1)) or (i + 2 * j) % 7 == 0:
                out.append(ad.FILL_BYTE)
            else:
                out.append((((i * 5 + j * 11) % 41) - 15) & 0xFF)
    return bytes(out)


def shuffle(data: bytes, size: int) -> bytes:
    n = len(data) // size
    return b"".join(data[b::size] for b in range(size)) if size > 1 else data[:n * size]


def build(grid: bytes, *, superblock: int = 0, globals_override: dict | None = None,
          var_override: dict | None = None, datatype: bytes = I8,
          filters: list | None = None, masked_chunk: int | None = None, bad_mask: bool = False,
          stored_cut: int = 0, drop_chunk: bool = False, dup_chunk: bool = False, extra_bytes: int = 0,
          time_value: int | None = None, target_name: str = "dt_analysis") -> bytes:
    if filters is None:
        filters = [(2, (1,)), (1, (4,))]
    w = Writer()
    sb = w.alloc(48 if superblock == 2 else 96)

    def dense_attrs(payloads: list[bytes]) -> bytes:
        heap_addr = w.alloc(146)
        block_size = 2048
        block_addr = w.alloc(block_size)
        objects = b""
        records = []
        position = 21
        for order, payload in enumerate(payloads):
            name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
            records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order, lookup3(name)))
            objects += payload
            position += len(payload)
        w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
        w.put(heap_addr, heap_header(8, 0x02, 4096, 4, block_size, 65536, block_addr, 0, len(payloads)))
        leaf = w.add(btlf(8, records))
        name_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
        return bytes([0, 0]) + struct.pack("<QQ", heap_addr, name_bt)

    # dt_analysis-like int8 variable: 2x2 chunks of CJ x CI.
    entries = []
    tiles = [(r, c) for r in range(0, NJ, CJ) for c in range(0, NI, CI)]
    for k, (r0, c0) in enumerate(tiles):
        tile = b"".join(grid[(r0 + row) * NI + c0:(r0 + row) * NI + c0 + CI] for row in range(CJ))
        tile += b"\x00" * extra_bytes
        mask = 0
        if masked_chunk == k:
            stored, mask = tile, 0b10  # deflate (pipeline position 1) skipped for this chunk
        else:
            stored = zlib.compress(tile, 4)
        if bad_mask and k == 0:
            mask |= 0b100
        if stored_cut and k == 1:
            stored = stored[:-stored_cut]
        entries.append((len(stored), mask, (0, r0, c0, 0), w.add(stored)))
    if drop_chunk:
        entries = entries[:-1]
    if dup_chunk:
        entries[-1] = entries[-1][:2] + (entries[0][2],) + entries[-1][3:]
    keys = b"".join(struct.pack("<II4Q", s, m, *o) + struct.pack("<Q", a) for s, m, o, a in entries)
    tree = w.add(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF) + keys
                 + struct.pack("<II4Q", 0, 0, 1, 0, 0, 0))
    layout = bytes([3, 2, 4]) + struct.pack("<Q", tree) + struct.pack("<4I", 1, CJ, CI, 1)
    var_attrs = {
        "long_name": string_attr("long_name", "deviation from SST reference"),
        "units": string_attr("units", "kelvin"),
        "_FillValue": i8_attr("_FillValue", -128),
        "add_offset": f32_attr("add_offset", 0.0),
        "scale_factor": f32_attr("scale_factor", 0.1),
        "valid_min": i8_attr("valid_min", -127),
        "valid_max": i8_attr("valid_max", 127),
        "source": string_attr("source", "CMC0.1deg-CMC-L4-GLOB-v2.0"),
        "comment": string_attr("comment", "Deviation from reference SST, i.e., dt_analysis = SST - reference SST"),
    }
    var_attrs.update(var_override or {})
    dt_msgs = [(0x01, dataspace((1, NJ, NI))), (0x03, datatype), (0x0B, filters_v2(filters)), (0x08, layout),
               (0x15, dense_attrs([p for p in var_attrs.values() if p is not None]))]
    target = w.add(ohdr(dt_msgs, 0x00))

    # time: int32, one chunk (1,4) with shuffle(4)+deflate.
    stamp = dt.datetime(2024, 1, 15, 21)
    tval = int((stamp - ad.EPOCH_1981).total_seconds()) if time_value is None else time_value
    tstored = zlib.compress(shuffle(struct.pack("<i", tval), 4), 6)
    taddr = w.add(tstored)
    ttree = w.add(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                  + struct.pack("<II2Q", len(tstored), 0, 0, 0) + struct.pack("<Q", taddr)
                  + struct.pack("<II2Q", 0, 0, 1, 0))
    tlayout = bytes([3, 2, 2]) + struct.pack("<Q", ttree) + struct.pack("<2I", 1, 4)
    time_obj = w.add(ohdr([(0x01, dataspace((1,))), (0x03, I32), (0x0B, filters_v2([(2, (4,)), (1, (1,))])),
                           (0x08, tlayout), (0x0C, string_attr("units", "seconds since 1981-01-01 00:00:00"))], 0x00))

    # Decoy int8 variable with the same layout but reversed data.
    dentries = []
    for k, (r0, c0) in enumerate(tiles):
        tile = bytes(reversed(b"".join(grid[(r0 + row) * NI + c0:(r0 + row) * NI + c0 + CI] for row in range(CJ))))
        stored = zlib.compress(tile, 1)
        dentries.append((len(stored), 0, (0, r0, c0, 0), w.add(stored)))
    dkeys = b"".join(struct.pack("<II4Q", s, m, *o) + struct.pack("<Q", a) for s, m, o, a in dentries)
    dtree = w.add(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 4, UNDEF, UNDEF) + dkeys
                  + struct.pack("<II4Q", 0, 0, 1, 0, 0, 0))
    dlayout = bytes([3, 2, 4]) + struct.pack("<Q", dtree) + struct.pack("<4I", 1, CJ, CI, 1)
    decoy = w.add(ohdr([(0x01, dataspace((1, NJ, NI))), (0x03, I8), (0x0B, filters_v2([(2, (1,)), (1, (4,))])),
                        (0x08, dlayout), (0x0C, string_attr("long_name", "SSES bias"))], 0x00))

    names = [target_name, "time", "sea_surface_temperature", "quality_level", "l2p_flags", "sses_bias", "wind_speed"]
    targets = [target, time_obj, decoy, decoy, decoy, decoy, decoy]
    heap_addr = w.alloc(146)
    iblock_addr = w.alloc(53)
    block_size = 256
    groups = [(0, [0, 1, 2, 3]), (2, [4, 5, 6])]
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
    w.put(heap_addr, heap_header(7, 0x02, 512, 4, block_size, 2048, iblock_addr, 1, len(names)))
    name_records = sorted((struct.pack("<I", lookup3(n.encode())) + heap_ids[i]) for i, n in enumerate(names))
    leaf_a = w.add(btlf(5, name_records[:3]))
    leaf_b = w.add(btlf(5, name_records[4:]))
    root_node = w.add(btin(5, name_records[3:4], [(leaf_a, 3), (leaf_b, 3)]))
    name_bt = w.add(bthd(5, 256, 11, 1, root_node, 1, len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + heap_ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 256, 15, 0, order_leaf, len(names), len(names)))

    gvals = dict(ad.EXPECTED_GLOBALS)
    gvals.update({"start_time": "20240115T210020Z", "time_coverage_start": "20240115T210020Z",
                  "stop_time": "20240115T210952Z"})
    gvals.update(globals_override or {})
    gpayloads = [string_attr(k, v) for k, v in gvals.items() if isinstance(v, str)]
    gpayloads.append(attribute("SSP_longitude", F32, (1,), struct.pack("<f", gvals.get("SSP_longitude", -75.2))))
    globals_a, globals_b = gpayloads[:5], gpayloads[5:]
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


def small_decode(raw: bytes, name: str = NAME, path: str = "paste", index: str = "name") -> bytes:
    fn = ad.decode if path == "paste" else ad.decode_rowwise
    return fn(raw, name, index, grid=(NJ, NI), chunk=(CJ, CI))[0]


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, ad.DecodeError, struct.error, KeyError, IndexError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def full_disk_grid(seed: int = 0) -> bytes:
    """5424x5424 synthetic: space outside a disk, a fill band (land/cloud) and valid ramps."""
    n = ad.GRID[0]
    pattern = bytes(((((k * 7 + seed) % 61) - 18) & 0xFF) if k % 5 else ad.FILL_BYTE for k in range(4096))
    rows = []
    half = n // 2
    radius = half - 20
    fill_row = bytes([ad.FILL_BYTE]) * n
    for j in range(n):
        dy = j - half
        if abs(dy) >= radius:
            rows.append(fill_row)
            continue
        w = int((radius * radius - dy * dy) ** 0.5)
        a, b = half - w, half + w
        start = (j * 13) % 1000
        body = (pattern * 3)[start:start + (b - a)]
        row = fill_row[:a] + body + fill_row[b:]
        if j % 3 == 0:
            row = fill_row[:a] + bytes([ad.FILL_BYTE]) * ((b - a) // 2) + body[(b - a) // 2:] + fill_row[b:]
        rows.append(row)
    return b"".join(rows)


def main() -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161

    grid = synthetic_grid()
    for superblock in (0, 2):
        raw = build(grid, superblock=superblock)
        for index in ("name", "creation_order"):
            for path in ("paste", "rowwise"):
                if small_decode(raw, path=path, index=index) != grid:
                    raise SystemExit(f"selftest: decoded grid differs (sb {superblock}, {index}, {path})")
    meta = ad.decode(build(grid), NAME, grid=(NJ, NI), chunk=(CJ, CI))[1]
    if meta["checked_metadata_blocks"] < 10 or meta["chunk_filter_masks"] != [0]:
        raise SystemExit(f"selftest: unexpected meta {meta}")
    for k in range(4):
        masked = build(grid, masked_chunk=k)
        if small_decode(masked) != grid or small_decode(masked, path="rowwise", index="creation_order") != grid:
            raise SystemExit("selftest: masked-deflate chunk decode differs")
    if ad.decode(build(grid, masked_chunk=2), NAME, grid=(NJ, NI), chunk=(CJ, CI))[1]["chunk_filter_masks"] != [0, 2]:
        raise SystemExit("selftest: filter masks not reported")

    cases = {
        "wrong platform": dict(globals_override={"platform": "GOES-18"}),
        "wrong id": dict(globals_override={"id": "ABI_G17-STAR-L2P-v2.7"}),
        "wrong product version": dict(globals_override={"product_version": "2.80"}),
        "wrong start hour": dict(globals_override={"start_time": "20240115T200020Z"}),
        "GOES-West slot": dict(globals_override={"SSP_longitude": -137.2}),
        "time outside hour": dict(time_value=int((dt.datetime(2024, 1, 15, 22) - ad.EPOCH_1981).total_seconds())),
        "scale 0.01": dict(var_override={"scale_factor": f32_attr("scale_factor", 0.01)}),
        "nonzero offset": dict(var_override={"add_offset": f32_attr("add_offset", 273.15)}),
        "fill -127": dict(var_override={"_FillValue": i8_attr("_FillValue", -127)}),
        "valid_min -128": dict(var_override={"valid_min": i8_attr("valid_min", -128)}),
        "missing units": dict(var_override={"units": None}),
        "wrong units": dict(var_override={"units": string_attr("units", "celsius")}),
        "uint8 datatype": dict(datatype=U8),
        "shuffle element size 2": dict(filters=[(2, (2,)), (1, (4,))]),
        "deflate only": dict(filters=[(1, (4,))]),
        "extra fletcher32": dict(filters=[(2, (1,)), (1, (4,)), (3, ())]),
        "truncated chunk": dict(stored_cut=5),
        "missing chunk": dict(drop_chunk=True),
        "duplicate chunk offset": dict(dup_chunk=True),
        "oversized chunk": dict(extra_bytes=3),
        "mask beyond pipeline": dict(bad_mask=True),
        "missing target link": dict(target_name="dt_analysis_x"),
    }
    for label, kwargs in cases.items():
        bad = build(grid, **kwargs)
        expect_failure(label, lambda b=bad: small_decode(b))
        expect_failure(f"{label} (verify path)", lambda b=bad: small_decode(b, path="rowwise", index="creation_order"))
    good = build(grid)
    expect_failure("wrong granule name", lambda: small_decode(good, name="20240115200000" + ad.FILENAME_SUFFIX))
    expect_failure("off-hour granule", lambda: small_decode(good, name="20240115213000" + ad.FILENAME_SUFFIX))
    expect_failure("GOES-18 file name", lambda: small_decode(good, name="20240115210000" + ad.FILENAME_SUFFIX.replace("G16", "G18")))
    for marker in (b"FHDB", b"FHIB", b"BTIN", b"OCHK", b"FRHP", b"BTHD"):
        corrupt = bytearray(good)
        corrupt[corrupt.find(marker) + 9] ^= 0x55
        for index in ("name", "creation_order"):
            if marker == b"BTIN" and index == "creation_order":
                continue  # the creation-order index does not use the internal name node
            expect_failure(f"corrupted {marker.decode()} ({index})", lambda c=bytes(corrupt), i=index: small_decode(c, index=i))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"OHDR") + 12] ^= 0x01
    expect_failure("corrupted object header", lambda: small_decode(bytes(corrupt)))

    # Profile on a full-size synthetic disk.
    disk = full_disk_grid()
    stats = ad.profile(disk)
    if not (0.3 < stats["fill_fraction"] < 0.9) or stats["valid_min"] != -18 or stats["valid_max"] != 42:
        raise SystemExit(f"selftest: full-disk profile unexpected {stats}")
    if stats["min"] != -128 or stats["fill_count"] != disk.count(bytes([ad.FILL_BYTE])):
        raise SystemExit("selftest: stored min / fill count wrong")
    n = ad.GRID[0]
    expect_failure("all fill", lambda: ad.profile(bytes([ad.FILL_BYTE]) * (n * n)))
    expect_failure("constant valid", lambda: ad.profile(bytes([ad.FILL_BYTE]) + bytes([3]) * (n * n - 2) + bytes([ad.FILL_BYTE])))
    no_corner = bytearray(disk)
    no_corner[0] = 5
    expect_failure("corner not fill", lambda: ad.profile(bytes(no_corner)))
    narrow = disk.translate(bytes((b if b == ad.FILL_BYTE else (0 if b < 128 and b > 1 else 1)) for b in range(256)))
    expect_failure("narrow valid range", lambda: ad.profile(narrow))
    expect_failure("wrong size", lambda: ad.profile(disk[:-1]))
    print("selftest=ok synthetic HDF5 decode (2 superblocks x 2 link indexes x 2 stitch paths, masked chunks), "
          f"{len(cases) * 2 + 3 + 11 + 1} rejection cases, full-disk profile checks passed")


if __name__ == "__main__":
    main()
