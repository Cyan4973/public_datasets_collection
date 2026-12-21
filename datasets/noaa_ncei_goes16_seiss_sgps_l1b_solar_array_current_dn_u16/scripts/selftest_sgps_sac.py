#!/usr/bin/env python3
"""Synthetic self-test for the SGPS solar_array_current decode paths.

Builds small NetCDF4-like HDF5 files from scratch with the same structures as
the real ops_seis-l1b-sgps files (superblock v2 variant): dense root links in
a fractal heap indexed by name and creation-order v2 B-trees, dense root
attributes, compact variable attributes, a rank-2 (86400, 4) uint16 variable
split into 43 shuffle+deflate chunks of (2048, 4) indexed by a version-1
chunk B-tree with rank-3 keys, a (R, 2) float64 product_time variable and a
(4, 25) fixed-string label variable.  A decoy variable with an identical
layout must never be selected.  Checks that build and verify decoders return
the exact column-0 payload, that fill / lattice accounting and the day policy
are right, and that corrupted or out-of-scope variants are rejected.
"""
from __future__ import annotations

import datetime as dt
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import sgps_sac as sx  # noqa: E402
import verify_sgps_sac as vx  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

N = sx.N_ROWS
U16 = sx.U16_TYPE
U16_BE = bytes([0x10, 0x01]) + U16[2:]
I16 = bytes([0x10, 0x08]) + U16[2:]
F64 = sx.F64_TYPE
STR1 = sx.STR1_TYPE
DATE = "2022-03-01"
NAME = "ops_seis-l1b-sgps_g16_d20220301_v0-0-0.nc"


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
    body = b"".join(message(t, p, bool(flags & 0x04)) for t, p in messages)
    size_len = 1 << (flags & 0x03)
    return checksummed(b"OHDR" + bytes([2, flags]) + len(body).to_bytes(size_len, "little") + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(raw)), (), raw)


def heap_header(id_len: int, max_managed: int, start: int, max_direct: int, root: int, n_objects: int) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = (b"FRHP" + bytes([0]) + struct.pack("<HHBI", id_len, 0, 0x02, max_managed)
            + struct.pack("<12Q", *fields) + struct.pack("<HQQHHQH", 4, start, max_direct, 32, 1, root, 0))
    return checksummed(body)


def direct_block(heap_addr: int, size: int, objects: bytes) -> bytes:
    head = b"FHDB" + bytes([0]) + struct.pack("<QI", heap_addr, 0)
    block = bytearray(head + b"\x00\x00\x00\x00" + objects)
    if len(block) > size:
        raise AssertionError("synthetic direct block overflow")
    block.extend(b"\x00" * (size - len(block)))
    block[len(head):len(head) + 4] = struct.pack("<I", lookup3(bytes(block)))
    return bytes(block)


def heap_id(offset: int, length: int, id_len: int) -> bytes:
    out = bytes([0]) + struct.pack("<I", offset) + struct.pack("<H", length)
    return out + b"\x00" * (id_len - len(out))


def bthd(btype: int, record_size: int, root: int, total: int) -> bytes:
    return checksummed(b"BTHD" + bytes([0, btype])
                       + struct.pack("<IHHBBQHQ", 512, record_size, 0, 100, 40, root, total, total))


def btlf(btype: int, records: list[bytes]) -> bytes:
    return checksummed(b"BTLF" + bytes([0, btype]) + b"".join(records))


def shuffle(data: bytes, element: int) -> bytes:
    return b"".join(data[lane::element] for lane in range(element))


def synthetic_table(seed: int, n_fill: int) -> tuple[bytes, bytes]:
    """(86400, 4) uint16 table and its column 0: 16-DN lattice, 4-s hold, eclipse dip."""
    rows = []
    for i in range(N):
        held = i - i % 4
        base = 30704 + ((held * 7 + seed * 13) % 37) * 16
        if 14000 <= i < 16000:
            base = 1488 + ((held // 4) % 5) * 16
        rows.append([base] + [base + 32 * (1 + g) + 16 * ((held // 8 + g) % 3) for g in range(3)])
    for k in range(n_fill):
        rows[(k * 37 + 1000) % N][0] = sx.FILL
    flat = [v for row in rows for v in row]
    table = struct.pack(f"<{4 * N}H", *flat)
    column = struct.pack(f"<{N}H", *[row[0] for row in rows])
    return table, column


def synthetic_time(date: str, rows: int = 1440, shift: float = 0.0) -> bytes:
    day0 = (dt.datetime.fromisoformat(date) - sx.EPOCH).total_seconds() + shift
    values = []
    for i in range(rows):
        values += [day0 + 60 * i, day0 + 60 * i + 59]
    return struct.pack(f"<{2 * rows}d", *values)


def labels(first: str = "EPS_SA_CHAN_1_4_RETRN_I") -> bytes:
    names = [first, "EPS_SA_CHAN_5_8_RETRN_I", "EPS_SA_CHAN_9_12_RETRN_I", "EPS_SA_CHAN_13_16_RETRN_I"]
    return b"".join(n.encode().ljust(25, b"\x00") for n in names)


def build(*, table: bytes, decoy: bytes, time: bytes, date: str = DATE, filename: str = NAME,
          license_attr: str = sx.LICENSE_ATTR, platform: str = "G16", sac_type: bytes = U16,
          sac_shuffle: int = 2, stored_cut: int = 0, drop_chunk: bool = False, drop_sac: bool = False,
          label_bytes: bytes | None = None, fill_attr: int = sx.FILL) -> bytes:
    w = Writer()
    sb = w.alloc(48)
    label_bytes = labels() if label_bytes is None else label_bytes

    def variable(data: bytes, datatype: bytes, rows: int, cols: int, element: int, chunk_rows: int,
                 attrs: list[bytes], shuffle_elem: int, cut: int = 0, drop: bool = False) -> int:
        row_bytes = cols * element
        n_chunks = (rows + chunk_rows - 1) // chunk_rows
        keys = []
        for k in range(n_chunks):
            piece = data[k * chunk_rows * row_bytes:(k + 1) * chunk_rows * row_bytes]
            piece = piece + b"\x00" * (chunk_rows * row_bytes - len(piece))
            stored = zlib.compress(shuffle(piece, element), 4)
            if cut and k == n_chunks - 1:
                stored = stored[:-cut]
            if drop and k == 7:
                continue
            addr = w.add(stored)
            keys.append((struct.pack("<II3Q", len(stored), 0, k * chunk_rows, 0, 0), addr))
        final = struct.pack("<II3Q", 0, 0, n_chunks * chunk_rows, cols, element)
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), UNDEF, UNDEF)
        for key, addr in keys:
            body += key + struct.pack("<Q", addr)
        tree = w.add(body + final)
        layout = bytes([3, 2, 3]) + struct.pack("<Q", tree) + struct.pack("<3I", chunk_rows, cols, element)
        pipeline = bytes([2, 2]) + struct.pack("<HHHI", 2, 1, 1, shuffle_elem) + struct.pack("<HHHI", 1, 1, 1, 7)
        msgs = [(0x01, dataspace((rows, cols))), (0x03, datatype), (0x0B, pipeline), (0x08, layout)]
        msgs += [(0x0C, a) for a in attrs]
        return w.add(ohdr(msgs, 0x01))

    sac_attrs = [string_attr("units", "count"), string_attr("long_name", sx.LONG_NAME),
                 attribute("_FillValue", U16, (1,), struct.pack("<H", fill_attr)),
                 attribute("valid_range", U16, (2,), struct.pack("<2H", 0, 65534))]
    t_rows = len(time) // 16
    targets = {
        # decoy with an identical layout: must never be selected
        "sgps_decoy_current": variable(decoy, U16, N, 4, 2, 2048, sac_attrs, 2),
        "product_time": variable(time, F64, t_rows, 2, 8, 256, [string_attr("units", "seconds since 2000-01-01 12:00:00")], 8),
        "solar_array_current_channel_index_label": variable(label_bytes, STR1, 4, 25, 1, 4, [], 1),
    }
    if not drop_sac:
        targets["solar_array_current"] = variable(table, sac_type, N, 4, 2, 2048, sac_attrs, sac_shuffle,
                                                  stored_cut, drop_chunk)
    names = list(targets)

    heap_addr = w.alloc(146)
    block_size = 1024
    block_addr = w.alloc(block_size)
    objects = b""
    position = 21
    ids = {}
    for order, name in enumerate(names):
        raw_name = name.encode()
        payload = bytes([1, 0x04]) + struct.pack("<Q", order) + bytes([len(raw_name)]) + raw_name + struct.pack("<Q", targets[name])
        ids[name] = heap_id(position, len(payload), 7)
        objects += payload
        position += len(payload)
    w.put(block_addr, direct_block(heap_addr, block_size, objects))
    w.put(heap_addr, heap_header(7, 1024, block_size, 4096, block_addr, len(names)))
    name_records = sorted(struct.pack("<I", lookup3(n.encode())) + ids[n] for n in names)
    name_bt = w.add(bthd(5, 11, w.add(btlf(5, name_records)), len(names)))
    order_bt = w.add(bthd(6, 15, w.add(btlf(6, [struct.pack("<Q", i) + ids[n] for i, n in enumerate(names)])), len(names)))

    globals_ = [string_attr("dataset_name", filename), string_attr("platform_ID", platform),
                string_attr("orbital_slot", "GOES-East"), string_attr("license", license_attr),
                string_attr("time_coverage_start", f"{date}T00:00:00.000Z"),
                string_attr("title", "SEISS SGPS L1b Solar and Galactic Protons"),
                string_attr("institution", "DOC/NOAA/NESDIS> U.S. Department of Commerce")]
    a_heap = w.alloc(146)
    a_block = w.alloc(2048)
    a_objects = b""
    a_records = []
    position = 21
    for order, payload in enumerate(globals_):
        attr_name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
        a_records.append(heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", order, lookup3(attr_name)))
        a_objects += payload
        position += len(payload)
    w.put(a_block, direct_block(a_heap, 2048, a_objects))
    w.put(a_heap, heap_header(8, 4096, 2048, 65536, a_block, len(globals_)))
    a_bt = w.add(bthd(8, 17, w.add(btlf(8, a_records)), len(globals_)))

    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names), heap_addr, name_bt, order_bt)
    attr_info = bytes([0, 0]) + struct.pack("<QQ", a_heap, a_bt)
    root = w.add(ohdr([(0x02, link_info), (0x0A, b"\x00\x00"), (0x15, attr_info)], 0x05))
    w.put(sb, checksummed(b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, len(w.buf), root)))
    return bytes(w.buf)


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, sx.RecipeError, struct.error, KeyError, IndexError, ValueError, zlib.error, SystemExit):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main() -> None:
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    table, column = synthetic_table(1, 300)
    decoy, decoy_col = synthetic_table(2, 0)
    time = synthetic_time(DATE)
    kw = {"table": table, "decoy": decoy, "time": time}
    good = build(**kw)

    if sx.unshuffle(shuffle(table, 2), 2) != table:
        raise SystemExit("selftest: unshuffle is not the inverse of shuffle")
    if column == decoy_col:
        raise SystemExit("selftest: decoy is not distinguishable")

    for index in ("name", "creation_order"):
        payload, meta = sx.decode_day(good, NAME, DATE, index)
        if payload != column:
            raise SystemExit(f"selftest: build decode differs ({index})")
        if meta["checked_metadata_blocks"] < 10 or meta["product_minutes"] != 1440:
            raise SystemExit("selftest: metadata checks not exercised")
    if vx.decode(good, NAME, DATE) != column:
        raise SystemExit("selftest: verify decode differs")
    # a partial day (fewer product minutes) and the 2025-style zero-padded label decode too
    partial = build(**{**kw, "time": synthetic_time(DATE, rows=1179)}, label_bytes=labels("EPS_SA_CHAN_01_04_RETRN_I"))
    if sx.decode_day(partial, NAME, DATE)[0] != column:
        raise SystemExit("selftest: partial-day decode differs")

    prof = sx.profile(column)
    cls = vx.classify(column)
    if prof["fill_count"] != 300 or cls["fill"] != 300:
        raise SystemExit("selftest: fill accounting wrong")
    if (prof["min"], prof["max"], prof["distinct_valid"], prof["off_lattice_count"]) != (
            cls["min"], cls["max"], cls["distinct"], cls["off"]) or prof["off_lattice_count"] != 0:
        raise SystemExit("selftest: build/verify profiles disagree")
    if prof["min"] != 1488:
        raise SystemExit("selftest: eclipse dip not preserved")
    off = bytearray(column)
    off[2:4] = struct.pack("<H", 30001)
    if sx.profile(bytes(off))["off_lattice_count"] != 1 or vx.classify(bytes(off))["off"] != 1:
        raise SystemExit("selftest: off-lattice accounting wrong")
    if not sx.day_is_kept(prof)[0]:
        raise SystemExit("selftest: normal day rejected")
    mostly_fill = struct.pack("<H", sx.FILL) * (N // 2 + 1) + column[2 * (N // 2 + 1):]
    if sx.day_is_kept(sx.profile(mostly_fill))[0]:
        raise SystemExit("selftest: fill-dominated day kept")
    if sx.day_is_kept(sx.profile(struct.pack("<2H", 30000, 30016) * (N // 2)))[0]:
        raise SystemExit("selftest: two-valued day kept")

    expect_failure("wrong date", lambda: sx.decode_day(good, NAME, "2022-03-02"))
    expect_failure("verify wrong date", lambda: vx.decode(good, NAME, "2022-03-02"))
    expect_failure("wrong filename", lambda: sx.decode_day(good, NAME.replace("0301", "0302"), DATE))
    expect_failure("wrong license", lambda: sx.decode_day(build(**kw, license_attr="x"), NAME, DATE))
    expect_failure("GOES-17 platform", lambda: sx.decode_day(build(**kw, platform="G17"), NAME, DATE))
    expect_failure("verify GOES-17 platform", lambda: vx.decode(build(**kw, platform="G17"), NAME, DATE))
    expect_failure("big-endian uint16", lambda: sx.decode_day(build(**kw, sac_type=U16_BE), NAME, DATE))
    expect_failure("verify big-endian uint16", lambda: vx.decode(build(**kw, sac_type=U16_BE), NAME, DATE))
    expect_failure("signed int16", lambda: sx.decode_day(build(**kw, sac_type=I16), NAME, DATE))
    expect_failure("shuffle element 4", lambda: sx.decode_day(build(**kw, sac_shuffle=4), NAME, DATE))
    expect_failure("verify shuffle element 4", lambda: vx.decode(build(**kw, sac_shuffle=4), NAME, DATE))
    expect_failure("truncated chunk", lambda: sx.decode_day(build(**kw, stored_cut=9), NAME, DATE))
    expect_failure("verify truncated chunk", lambda: vx.decode(build(**kw, stored_cut=9), NAME, DATE))
    expect_failure("missing chunk", lambda: sx.decode_day(build(**kw, drop_chunk=True), NAME, DATE))
    expect_failure("verify missing chunk", lambda: vx.decode(build(**kw, drop_chunk=True), NAME, DATE))
    expect_failure("missing solar_array_current", lambda: sx.decode_day(build(**kw, drop_sac=True), NAME, DATE))
    expect_failure("verify missing solar_array_current", lambda: vx.decode(build(**kw, drop_sac=True), NAME, DATE))
    expect_failure("wrong _FillValue", lambda: sx.decode_day(build(**kw, fill_attr=0), NAME, DATE))
    expect_failure("verify wrong _FillValue", lambda: vx.decode(build(**kw, fill_attr=0), NAME, DATE))
    expect_failure("wrong group-1 label", lambda: sx.decode_day(
        build(**kw, label_bytes=labels("EPS_SA_CHAN_5_8_RETRN_I")), NAME, DATE))
    backwards = struct.pack(f"<{2 * 1440}d", *reversed(struct.unpack(f"<{2 * 1440}d", time)))
    expect_failure("decreasing product_time", lambda: sx.decode_day(build(**{**kw, "time": backwards}), NAME, DATE))
    expect_failure("product_time outside day", lambda: sx.decode_day(
        build(**{**kw, "time": synthetic_time(DATE, shift=86400.0)}), NAME, DATE))
    for marker in (b"FHDB", b"FRHP", b"BTHD", b"BTLF", b"TREE", b"OHDR"):
        corrupt = bytearray(good)
        pos = corrupt.rfind(marker) + (5 if marker == b"TREE" else 9)
        corrupt[pos] ^= 0x55
        for index in ("name", "creation_order"):
            expect_failure(f"corrupted {marker.decode()} ({index})",
                           lambda c=bytes(corrupt), i=index: sx.decode_day(c, NAME, DATE, i))
    print("selftest=ok synthetic SGPS HDF5 decode, column-0 extraction, fill/lattice policy and rejection checks passed")


if __name__ == "__main__":
    main()
