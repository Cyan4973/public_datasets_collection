#!/usr/bin/env python3
"""Synthetic self-test for the STOFS-3D hotstart dfv decode path.

Builds a small HDF5 file shaped like stofs_3d_atl.t12z.restart.nc from
scratch: superblock v0, a version-2 root object header whose 27 links live in
dense storage (Link Info message -> fractal heap with a checksummed root
direct block, plus version-2 B-tree name (type 5) and creation-order (type 6)
indexes), version-2 dataset object headers with Dataspace / Datatype /
version-3 contiguous Data Layout messages, scalar time/iths/ifile/nsteps
values inside the header prefix and node-major (node, 49) float64 arrays
(q2, xl, dfv, dfh, ...) in the body.  The geometry constants of
stofs3d_dfv are shrunk for the test (60 nodes instead of 2,926,236).

Checks: both link indexes resolve dfv to the same address from a header
prefix only; the header-derived slab byte range returns exactly the doubles
written for those nodes; corrupted or out-of-scope variants (checksum damage,
big-endian type, wrong shape, chunked layout, filter pipeline, wrong object
size, missing link, overlapping extent) are rejected; and the value policy
rejects NaN, out-of-range, constant, floor-dominated and low-entropy slabs
while the two independent statistics routines agree.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import stofs3d_dfv as s  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

T_N_NODE = 60
T_HEADER = 8192
F32_LE = bytes([0x11, 0x20, 0x1F, 0x00]) + struct.pack("<IHHBBBBI", 4, 0, 32, 23, 8, 0, 23, 127)
I32_LE = s.I32_LE_DATATYPE_PREFIX + struct.pack("<HH", 0, 32)
F64_LE = s.F64_LE_DATATYPE
F64_BE = bytes([0x11, 0x21]) + F64_LE[2:]
BIG = ("we", "tr_el", "su2", "sv2", "tr_nd", "tr_nd0")
PROFILE = ("q2", "xl", "dfv", "dfh", "dfq1", "dfq2")


def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(struct.pack("<BHB", t, len(p), 0) + p for t, p in messages)
    return checksummed(b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body)) + body)


def dataspace(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


def layout_contig(addr: int, size: int) -> bytes:
    return bytes([3, 1]) + struct.pack("<QQ", addr, size)


def link_payload(name: str, corder: int, target: int) -> bytes:
    nb = name.encode()
    return bytes([1, 0x04]) + struct.pack("<Q", corder) + bytes([len(nb)]) + nb + struct.pack("<Q", target)


def build_file(variant: str = "") -> tuple[bytes, dict]:
    rng = random.Random(1234)
    buf = bytearray(T_HEADER)
    cursor = [128]

    def place(data: bytes) -> int:
        addr = (cursor[0] + 7) & ~7
        if addr + len(data) > T_HEADER:
            raise AssertionError("synthetic header overflow")
        buf[addr:addr + len(data)] = data
        cursor[0] = addr + len(data)
        return addr

    def reserve(size: int) -> int:
        return place(b"\x00" * size)

    # scalar values inside the header
    time_addr = place(struct.pack("<d", 0.0))
    iths_addr = place(struct.pack("<i", 576))
    ifile_addr = place(struct.pack("<i", 1))
    nsteps_addr = place(struct.pack("<i", 34560))

    # body layout: profile arrays laid out consecutively after the header
    body_parts: list[bytes] = []
    body_addr: dict[str, int] = {}
    pos = T_HEADER
    profile_values: dict[str, list[float]] = {}
    for name in PROFILE:
        vals = [max(1e-6, min(1.0, rng.random() ** 3)) for _ in range(T_N_NODE * s.N_LEVEL)]
        profile_values[name] = vals
        raw = struct.pack(f"<{len(vals)}d", *vals)
        body_addr[name] = pos
        body_parts.append(raw)
        pos += len(raw)
    total = pos

    dfv_size = T_N_NODE * s.PROFILE_BYTES
    targets: dict[str, int] = {}
    for corder, name in enumerate(s.ROOT_LINKS):
        if variant == "missing_link" and name == "ifile":
            continue
        if name == "time":
            msgs = [(1, dataspace(())), (3, F64_LE), (8, layout_contig(time_addr, 8))]
        elif name in ("iths", "ifile", "nsteps_from_cold"):
            addr = {"iths": iths_addr, "ifile": ifile_addr, "nsteps_from_cold": nsteps_addr}[name]
            msgs = [(1, dataspace((1,))), (3, I32_LE), (8, layout_contig(addr, 4))]
        elif name == "node":
            msgs = [(1, dataspace((T_N_NODE,))), (3, F32_LE), (8, layout_contig(UNDEF, 4 * T_N_NODE))]
        elif name == "nVert":
            msgs = [(1, dataspace((s.N_LEVEL,))), (3, F32_LE), (8, layout_contig(UNDEF, 4 * s.N_LEVEL))]
        elif name in PROFILE:
            shape = (T_N_NODE, s.N_LEVEL)
            dtype = F64_LE
            addr, size = body_addr[name], dfv_size
            lay = layout_contig(addr, size)
            extra = []
            if name == "dfv":
                if variant == "big_endian":
                    dtype = F64_BE
                if variant == "wrong_shape":
                    shape = (T_N_NODE, s.N_LEVEL - 1)
                if variant == "wrong_size":
                    lay = layout_contig(addr, size - 8)
                if variant == "overlap":
                    lay = layout_contig(body_addr["xl"] + 392, size)
                if variant == "chunked":
                    lay = bytes([3, 2, 3]) + struct.pack("<Q", UNDEF) + struct.pack("<3I", 10, s.N_LEVEL, 8)
                if variant == "filtered":
                    extra = [(0x0B, bytes([2, 1]) + struct.pack("<HHH", 2, 1, 1) + struct.pack("<I", 4))]
            msgs = [(1, dataspace(shape)), (3, dtype)] + extra + [(8, lay)]
        elif name in BIG:
            msgs = [(1, dataspace((3, s.N_LEVEL))), (3, F64_LE), (8, layout_contig(UNDEF, 3 * s.PROFILE_BYTES))]
        else:
            msgs = [(1, dataspace((5,))), (3, I32_LE), (8, layout_contig(UNDEF, 20))]
        targets[name] = place(ohdr(msgs))
        targets.setdefault("_corder_" + name, corder)

    # fractal heap holding the link messages (root direct block)
    start_block, max_direct, width, max_heap_bits = 2048, 65536, 4, 32
    off_size = (max_heap_bits + 7) // 8
    max_managed = 1024
    len_size = min(((max_direct.bit_length() - 1) + 7) // 8, h5lite.limit_enc_size(max_managed))
    id_len = 1 + off_size + len_size
    names = [n for n in s.ROOT_LINKS if n in targets]
    heap_hdr_addr = reserve(4 + 1 + 4 + 1 + 4 + 96 + 2 + 16 + 4 + 8 + 2 + 4)
    db_addr = reserve(start_block)
    block = bytearray(start_block)
    block[0:4] = b"FHDB"
    block[4] = 0
    struct.pack_into("<Q", block, 5, heap_hdr_addr)
    block[13:13 + off_size] = (0).to_bytes(off_size, "little")
    obj_pos = 13 + off_size + 4
    heap_ids = {}
    for name in names:
        payload = link_payload(name, targets["_corder_" + name], targets[name])
        block[obj_pos:obj_pos + len(payload)] = payload
        heap_ids[name] = bytes([0x00]) + obj_pos.to_bytes(off_size, "little") + len(payload).to_bytes(len_size, "little")
        obj_pos += len(payload)
    struct.pack_into("<I", block, 13 + off_size, lookup3(bytes(block)))
    buf[db_addr:db_addr + start_block] = block
    fields = [0, UNDEF, 0, UNDEF, start_block, start_block, obj_pos, len(names), 0, 0, 0, 0]
    hdr = (
        b"FRHP" + bytes([0]) + struct.pack("<HH", id_len, 0) + bytes([0x02]) + struct.pack("<I", max_managed)
        + struct.pack("<12Q", *fields) + struct.pack("<H", width) + struct.pack("<QQ", start_block, max_direct)
        + struct.pack("<HH", max_heap_bits, 0) + struct.pack("<Q", db_addr) + struct.pack("<H", 0)
    )
    hdr = checksummed(hdr)
    buf[heap_hdr_addr:heap_hdr_addr + len(hdr)] = hdr

    def btree(kind: int, records: list[bytes], record_size: int) -> int:
        leaf = checksummed(b"BTLF" + bytes([0, kind]) + b"".join(records))
        leaf_addr = place(leaf)
        head = checksummed(
            b"BTHD" + bytes([0, kind]) + struct.pack("<IHH", 512, record_size, 0) + bytes([100, 40])
            + struct.pack("<QHQ", leaf_addr, len(records), len(records))
        )
        return place(head)

    by_hash = sorted(names, key=lambda n: lookup3(n.encode()))
    name_bt = btree(5, [struct.pack("<I", lookup3(n.encode())) + heap_ids[n] for n in by_hash], 4 + id_len)
    order_bt = btree(6, [struct.pack("<Q", targets["_corder_" + n]) + heap_ids[n] for n in names], 8 + id_len)
    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names) - 1, heap_hdr_addr, name_bt, order_bt)
    root_addr = place(ohdr([(2, link_info)]))

    # superblock v0
    sb = bytearray(96)
    sb[0:8] = h5lite.HDF5_SIGNATURE
    sb[8:16] = bytes([0, 0, 0, 0, 0, 8, 8, 0])
    struct.pack_into("<HHI", sb, 16, 4, 16, 0)
    struct.pack_into("<4Q", sb, 24, 0, UNDEF, total, UNDEF)
    struct.pack_into("<QQ", sb, 56, 0, root_addr)
    buf[0:96] = sb
    if variant == "corrupt":
        buf[targets["dfv"] + 20] ^= 0xFF
    full = bytes(buf) + b"".join(body_parts)
    assert len(full) == total
    return full, {"dfv_values": profile_values["dfv"], "dfv_addr": body_addr["dfv"], "total": total}


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except s.RecipeError:
        print(f"  rejected as expected: {label}")
        return
    raise AssertionError(f"{label}: expected RecipeError")


def main() -> None:
    saved = {k: getattr(s, k) for k in ("N_NODE", "DFV_BYTES", "HEADER_BYTES", "FILE_SIZE", "MIN_DISTINCT")}
    try:
        s.N_NODE = T_N_NODE
        s.DFV_BYTES = T_N_NODE * s.PROFILE_BYTES
        s.HEADER_BYTES = T_HEADER
        full, meta = build_file()
        s.FILE_SIZE = meta["total"]
        prefix = full[:T_HEADER]
        a = s.parse_header(prefix, meta["total"], index="name")
        b = s.parse_header(prefix, meta["total"], index="creation_order")
        assert a == b, (a, b)
        assert a["dfv_address"] == meta["dfv_addr"] and a["dfv_size"] == s.DFV_BYTES
        assert (a["time"], a["iths"], a["ifile"], a["nsteps_from_cold"]) == (0.0, 576, 1, 34560)
        row = {"node_start": 7, "node_count": 5}
        start, end = s.slab_range(a, row)
        got = struct.unpack(f"<{5 * s.N_LEVEL}d", full[start:end + 1])
        want = tuple(meta["dfv_values"][7 * s.N_LEVEL:12 * s.N_LEVEL])
        assert got == want, "slab bytes differ from the written dfv doubles"
        expect_fail("slab past end", lambda: s.slab_range(a, {"node_start": T_N_NODE - 2, "node_count": 5}))
        print(f"  dense-link header parse ok (dfv @ {a['dfv_address']}, {a['checked_metadata_blocks']} checksummed blocks)")
        for variant in ("corrupt", "big_endian", "wrong_shape", "wrong_size", "overlap", "chunked", "filtered", "missing_link"):
            bad, bmeta = build_file(variant)
            for index in ("name", "creation_order"):
                expect_fail(f"{variant}/{index}", lambda: s.parse_header(bad[:T_HEADER], bmeta["total"], index=index))
        expect_fail("object size mismatch", lambda: s.parse_header(prefix, meta["total"] + 1))
        expect_fail("short prefix", lambda: s.parse_header(prefix[:4096], meta["total"]))

        # value policy
        s.MIN_DISTINCT = 1000
        rng = random.Random(7)
        vals = [max(1e-6, min(1.0, rng.random() ** 4)) for _ in range(49 * 100)]
        vals[3] = 1e-6
        vals[9] = 1.0
        good = struct.pack(f"<{len(vals)}d", *vals)
        st1 = s.value_stats(good)
        st2 = s.independent_stats(good)
        for key in ("value_count", "min", "max", "floor_count", "cap_count", "distinct_count", "top_value"):
            assert st1[key] == st2[key], (key, st1[key], st2[key])
        assert abs(st1["mean"] - st2["mean"]) < 1e-15
        bad_vals = {
            "nan": vals[:10] + [float("nan")] + vals[11:],
            "below floor": vals[:10] + [5e-7] + vals[11:],
            "above cap": vals[:10] + [1.5] + vals[11:],
            "constant": [0.01] * len(vals),
            "floor dominated": [1e-6] * (len(vals) * 3 // 5) + vals[: len(vals) - len(vals) * 3 // 5],
            "few distinct": [1e-6 + (i % 50) * 1e-4 for i in range(len(vals))],
        }
        for label, bv in bad_vals.items():
            raw = struct.pack(f"<{len(bv)}d", *bv)
            expect_fail(f"value_stats {label}", lambda: s.value_stats(raw))
            expect_fail(f"independent {label}", lambda: s.check_policy(s.independent_stats(raw)))
    finally:
        for k, v in saved.items():
            setattr(s, k, v)
    print("selftest ok")


if __name__ == "__main__":
    main()
