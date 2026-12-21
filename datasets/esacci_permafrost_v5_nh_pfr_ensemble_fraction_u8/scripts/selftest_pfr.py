#!/usr/bin/env python3
"""Synthetic self-test for the PFR decode path (h5lite.py + pfr.py).

Builds a small NetCDF4-like HDF5 file from scratch with the same structure as
the ESA Permafrost_cci v5.0 files: superblock v2, version-2 object headers,
dense root links in a fractal heap indexed by name and creation-order v2
B-trees, compact attributes, a uint8 PFR variable of shape (1, 6, 12) chunked
(1, 3, 4, 1) with shuffle(1)+deflate and a TWO-LEVEL version-1 chunk B-tree
(root at level 1, two leaves), one chunk deliberately unallocated, chunks
written in scrambled file order, a decoy PFR_uncertainty grid and chunked
float32 lat/lon axes with shuffle(4)+deflate.  It checks that both decode
routes return the exact grid (unallocated chunk = _FillValue 255) and that
corrupted or out-of-scope variants are rejected.
"""
from __future__ import annotations

import collections
import hashlib
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import pfr  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

U8 = pfr.U8_DATATYPE
I8 = bytes.fromhex("100800000100000000000800")
F32 = pfr.F32_DATATYPE
GEOM = pfr.Geometry(rows=6, cols=12, chunk_rows=3, chunk_cols=4)
MISSING = (1, 2)  # unallocated chunk (row block, col block)
YEAR = 2010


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


def message(mtype: int, payload: bytes, with_order: bool) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), 0) + (b"\x00\x00" if with_order else b"") + payload


def ohdr(messages: list[tuple[int, bytes]], flags: int) -> bytes:
    with_order = bool(flags & 0x04)
    body = b"".join(message(t, p, with_order) for t, p in messages)
    size_len = 1 << (flags & 0x03)
    return checksummed(b"OHDR" + bytes([2, flags]) + len(body).to_bytes(size_len, "little") + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00" + raw_name + datatype + space + data


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, fixed_string_type(len(raw)), (), raw)


def u8_attr(name: str, values: list[int]) -> bytes:
    return attribute(name, U8, (len(values),), bytes(values))


def heap_header(id_len: int, max_managed: int, width: int, start: int, max_direct: int, root: int, rows: int, n: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n, 0, 0, 0, 0]
    body = (
        b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, 0x02, max_managed)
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


def bthd(btype: int, record_size: int, root: int, n: int) -> bytes:
    return checksummed(b"BTHD" + bytes([0, btype]) + struct.pack("<IHHBBQHQ", 512, record_size, 0, 100, 40, root, n, n))


def btlf(btype: int, records: list[bytes]) -> bytes:
    return checksummed(b"BTLF" + bytes([0, btype]) + b"".join(records))


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def tree_node(level: int, entries: list[tuple[bytes, int]], final_key: bytes) -> bytes:
    body = b"TREE" + bytes([1, level]) + struct.pack("<HQQ", len(entries), UNDEF, UNDEF)
    for key, child in entries:
        body += key + struct.pack("<Q", child)
    return body + final_key


def synthetic_grid() -> bytes:
    out = bytearray()
    lattice = pfr.LATTICE
    for r in range(GEOM.rows):
        for c in range(GEOM.cols):
            if (r // GEOM.chunk_rows, c // GEOM.chunk_cols) == MISSING:
                v = pfr.FILL
            elif c == 0 or (r + 2 * c) % 11 == 0:
                v = pfr.FILL
            elif (r * c) % 17 == 5:
                v = 37  # stray off-lattice value
            else:
                v = lattice[(3 * r + c) % 8]
            out.append(v)
    return bytes(out)


def build(grid: bytes, *, year: int = YEAR, shuffle_size: int = 1, datatype: bytes = U8, stored_cut: int = 0,
          misalign: bool = False, duplicate: bool = False, fill_attr: int = 255, extra_attr: bool = False,
          target_name: str = "PFR", lat_shift: float = 0.0, filter_ids: tuple[int, ...] = (2, 1)) -> bytes:
    w = Writer()
    sb = w.alloc(48)

    def filters(element: int) -> bytes:
        ent = []
        for fid in filter_ids:
            ent.append((fid, (element,) if fid == 2 else (9,) if fid == 1 else ()))
        return filters_v2(ent)

    def grid_dataset(data: bytes, attrs: list[bytes]) -> int:
        cr, cc = GEOM.chunk_rows, GEOM.chunk_cols
        chunks = {}
        for bi in range(GEOM.n_row_blocks):
            for bj in range(GEOM.n_col_blocks):
                if (bi, bj) == MISSING:
                    continue
                payload = b"".join(data[(bi * cr + r) * GEOM.cols + bj * cc:(bi * cr + r) * GEOM.cols + (bj + 1) * cc] for r in range(cr))
                if shuffle_size > 1:
                    payload = payload + b"\x00" * ((-len(payload)) % shuffle_size)
                chunks[(bi, bj)] = zlib.compress(payload, 9)
        addrs = {}
        for key in sorted(chunks, key=lambda k: (k[1] * 7 + k[0] * 3) % 5):  # scrambled file order
            stored = chunks[key][:-stored_cut] if stored_cut else chunks[key]
            addrs[key] = (w.add(stored), len(stored))

        def key_bytes(size: int, bi: int, bj: int) -> bytes:
            r, c = bi * cr, bj * cc
            if misalign and (bi, bj) == (0, 1):
                c += 1
            return struct.pack("<II4Q", size, 0, 0, r, c, 0)

        leaves = []
        for bi in range(GEOM.n_row_blocks):
            entries = [(key_bytes(addrs[(bi, bj)][1], bi, bj), addrs[(bi, bj)][0])
                       for bj in range(GEOM.n_col_blocks) if (bi, bj) in addrs]
            if duplicate and bi == 0:
                entries.append(entries[0])
            final = struct.pack("<II4Q", 0, 0, 0, (bi + 1) * cr, 0, 0)
            leaves.append((entries[0][0], w.add(tree_node(0, entries, final))))
        root = w.add(tree_node(1, leaves, struct.pack("<II4Q", 0, 0, 1, GEOM.rows, GEOM.cols, 1)))
        layout = bytes([3, 2, 4]) + struct.pack("<Q", root) + struct.pack("<4I", 1, cr, cc, 1)
        msgs = [(0x01, dataspace((1, GEOM.rows, GEOM.cols))), (0x03, datatype), (0x0B, filters(shuffle_size)), (0x08, layout)]
        msgs += [(0x0C, a) for a in attrs]
        return w.add(ohdr(msgs, 0x01))

    def axis_dataset(values: list[float], chunk: int) -> int:
        n = len(values)
        entries = []
        for o in range(0, n, chunk):
            raw = struct.pack(f"<{chunk}f", *values[o:o + chunk])
            shuffled = b"".join(raw[lane::4] for lane in range(4))
            stored = zlib.compress(shuffled, 6)
            entries.append((struct.pack("<II2Q", len(stored), 0, o, 0), w.add(stored)))
        tree = w.add(tree_node(0, entries, struct.pack("<II2Q", 0, 0, n, 0)))
        layout = bytes([3, 2, 2]) + struct.pack("<Q", tree) + struct.pack("<2I", chunk, 4)
        msgs = [(0x01, dataspace((n,))), (0x03, F32), (0x0B, filters_v2([(2, (4,)), (1, (9,))])), (0x08, layout)]
        return w.add(ohdr(msgs, 0x01))

    attrs = [
        u8_attr("valid_max", [100]),
        u8_attr("_FillValue", [fill_attr]),
        string_attr("standard_name", "permafrost_area_fraction"),
        string_attr("units", "percent"),
        string_attr("grid_mapping", "spatial_ref"),
        u8_attr("valid_min", [0]),
        string_attr("conversion", "no"),
    ]
    if extra_attr:
        attrs.append(attribute("scale_factor", F32, (1,), struct.pack("<f", 0.01)))
    target = grid_dataset(grid, attrs)
    decoy = grid_dataset(bytes(reversed(grid)), attrs[:4])
    lat = axis_dataset([pfr.LAT_FIRST + pfr.STEP * i + lat_shift for i in range(GEOM.rows)], 3)
    lon = axis_dataset([pfr.LON_FIRST + pfr.STEP * j for j in range(GEOM.cols)], 4)

    names = ["spatial_ref", "time", "lat", "lon", target_name, "PFR_uncertainty"]
    targets = [decoy, decoy, lat, lon, target, decoy]
    heap_addr = w.alloc(146)
    block_size = 512
    block_addr = w.alloc(block_size)
    objects = b""
    position = 21
    ids = []
    for i, name in enumerate(names):
        payload = link_message(name, i, targets[i])
        ids.append(heap_id(position, len(payload), 7))
        objects += payload
        position += len(payload)
    w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
    w.put(heap_addr, heap_header(7, 512, 4, block_size, 1024, block_addr, 0, len(names)))
    name_leaf = w.add(btlf(5, sorted(struct.pack("<I", lookup3(n.encode())) + ids[i] for i, n in enumerate(names))))
    name_bt = w.add(bthd(5, 11, name_leaf, len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 15, order_leaf, len(names)))

    globals_ = [string_attr(k, v) for k, v in pfr.expected_globals(year).items()]
    globals_.append(string_attr("source", "MODIS MOD11A1 and MYD11A1 level 3 Collection 6, selftest"))
    globals_.append(string_attr("_NCProperties", "version=2,netcdf=selftest,hdf5=selftest"))
    globals_.append(string_attr("date_created", "2025-08-04T19:49:46"))
    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names), heap_addr, name_bt, order_bt)
    root_msgs = [(0x02, link_info), (0x0A, b"\x00\x00")] + [(0x0C, p) for p in globals_]
    root = w.add(ohdr(root_msgs, 0x05))
    eof = len(w.buf)
    w.put(sb, checksummed(pfr.HDF5_SIGNATURE + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, eof, root)))
    return bytes(w.buf)


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def independent(raw: bytes, year: int = YEAR) -> tuple[bytes, collections.Counter, dict]:
    meta, blocks = pfr.iter_rows_independent(raw, year, GEOM)
    parts, counter = [], collections.Counter()
    for block, counts in blocks:
        parts.append(block)
        counter.update(counts)
    return b"".join(parts), counter, meta


def main(quiet: bool = False) -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    data = bytes((i * 37 + 11) % 256 for i in range(64))
    shuffled = b"".join(data[lane::4] for lane in range(4))
    if pfr.unshuffle_slices(shuffled, 4) != data or pfr.unshuffle_zip(shuffled, 4) != data:
        raise SystemExit("selftest: shuffle inverses disagree")
    if pfr.unshuffle_slices(data, 1) != data or pfr.unshuffle_zip(data, 1) != data:
        raise SystemExit("selftest: element-size-1 shuffle is not the identity")
    expect_failure("deflate trailing bytes", lambda: pfr.inflate_exact(zlib.compress(data) + b"x", 64, "t"))
    expect_failure("deflate short", lambda: pfr.inflate_exact(zlib.compress(data), 65, "t"))

    grid = synthetic_grid()
    raw = build(grid)
    decoded, meta = pfr.decode_grid(raw, YEAR, GEOM)
    if decoded != grid:
        raise SystemExit("selftest: build-route grid differs from synthetic truth")
    if meta["unallocated_chunks"] != 1 or meta["allocated_chunks"] != GEOM.n_chunks - 1 or meta["deflate_level"] != 9:
        raise SystemExit(f"selftest: chunk accounting wrong {meta}")
    blocks, counter, meta2 = independent(raw)
    if blocks != grid or meta2 != meta:
        raise SystemExit("selftest: verify-route grid differs from synthetic truth")
    p1 = pfr.profile_build(decoded)
    p2 = pfr.profile_verify(counter, hashlib.sha256(blocks).hexdigest())
    if p1 != p2:
        raise SystemExit("selftest: build and verify profiles differ")
    truth = collections.Counter(grid)
    if p1["fill_count"] != truth[255] or p1["off_lattice_count"] != truth[37] or p1["value_counts"]["37"] != truth[37]:
        raise SystemExit("selftest: profile counts wrong")
    if p1["fill_count"] < GEOM.chunk_size:
        raise SystemExit("selftest: unallocated chunk not counted as fill")

    expect_failure("profile thresholds on tiny grid", lambda: pfr.check_profile(p1))
    expect_failure("wrong year", lambda: pfr.decode_grid(raw, 2011, GEOM))
    expect_failure("shuffle element size 2", lambda: pfr.decode_grid(build(grid, shuffle_size=2), YEAR, GEOM))
    expect_failure("deflate only", lambda: pfr.decode_grid(build(grid, filter_ids=(1,)), YEAR, GEOM))
    expect_failure("signed datatype", lambda: pfr.decode_grid(build(grid, datatype=I8), YEAR, GEOM))
    expect_failure("truncated chunk", lambda: pfr.decode_grid(build(grid, stored_cut=3), YEAR, GEOM))
    expect_failure("truncated chunk (verify)", lambda: independent(build(grid, stored_cut=3)))
    expect_failure("misaligned chunk key", lambda: pfr.decode_grid(build(grid, misalign=True), YEAR, GEOM))
    expect_failure("duplicate chunk key", lambda: pfr.decode_grid(build(grid, duplicate=True), YEAR, GEOM))
    expect_failure("wrong _FillValue", lambda: pfr.decode_grid(build(grid, fill_attr=0), YEAR, GEOM))
    expect_failure("scale_factor present", lambda: pfr.decode_grid(build(grid, extra_attr=True), YEAR, GEOM))
    expect_failure("missing PFR link", lambda: pfr.decode_grid(build(grid, target_name="PFR2"), YEAR, GEOM))
    expect_failure("lat off lattice", lambda: pfr.decode_grid(build(grid, lat_shift=0.004), YEAR, GEOM))
    bad = bytearray(grid)
    bad[13] = 150
    expect_failure("code 150 (build profile)", lambda: pfr.profile_build(bytes(bad)))
    expect_failure("code 150 (verify profile)", lambda: pfr.profile_verify(collections.Counter(bytes(bad)), ""))
    name_bthd = raw.find(b"BTHD\x00\x05")
    order_bthd = raw.find(b"BTHD\x00\x06")
    for marker, start, routes in (
        (b"FHDB", raw.find(b"FHDB"), ("name", "creation_order")),
        (b"FRHP", raw.find(b"FRHP"), ("name", "creation_order")),
        (b"OHDR", raw.find(b"OHDR"), ("name", "creation_order")),
        (b"BTHD", name_bthd, ("name",)),
        (b"BTHD", order_bthd, ("creation_order",)),
    ):
        corrupt = bytearray(raw)
        corrupt[start + 9] ^= 0x55
        for route in routes:
            expect_failure(f"corrupted {marker.decode()} ({route})",
                           lambda c=bytes(corrupt), r=route: pfr.open_pfr(c, YEAR, r, GEOM))
    corrupt = bytearray(raw)
    corrupt[corrupt.find(b"TREE")] ^= 0x01
    expect_failure("corrupted TREE signature", lambda: pfr.decode_grid(bytes(corrupt), YEAR, GEOM))
    expect_failure("not HDF5", lambda: pfr.decode_grid(b"CDF\x01" + raw[4:], YEAR, GEOM))
    if not quiet:
        print("selftest=ok synthetic two-level chunk B-tree decode, unallocated-chunk fill and rejection checks passed")


if __name__ == "__main__":
    main()
