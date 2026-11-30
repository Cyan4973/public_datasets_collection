#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the GLM event_energy decode path.

Builds small NetCDF4-like HDF5 files from scratch (superblock v2):

* version-2 object headers, root globals split over an OCHK continuation
* dense root links in a fractal heap with a name-index and a creation-order
  v2 B-tree, including decoy variables (group_energy, flash_energy) with the
  same layout
* dense event_energy attributes (fractal heap + attribute-name v2 B-tree)
* event_energy stored as unfiltered 256-element chunks of signed 16-bit
  fixed-point, indexed by a two-level version-1 B-tree (rank-2 keys), the
  last chunk padded past the dataspace length, exactly as in the real files
* an unlimited 1-D dataspace with a maximum-dimension field
* a contiguous scalar int32 event_count and a same-length event_id

It checks that both decode routes return the exact codes, that the two value
readers agree, and that corrupted or out-of-scope variants are rejected.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

I16 = bytes.fromhex("100800000200000000001000")
U16 = bytes.fromhex("100000000200000000001000")
I16_BE = bytes.fromhex("100900000200000000001000")
I32 = bytes.fromhex("100800000400000000002000")
F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
START = "20241401701000"
KEY = "GLM-L2-LCFA/2024/140/17/OR_GLM-L2-LCFA_G16_s20241401701000_e20241401701200_c20241401701219.nc"
ROW = {"start": START, "key": KEY}


def fixed_string_type(size: int) -> bytes:
    return bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)


def dataspace(dims: tuple[int, ...], unlimited: bool = False) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 1])
    out = bytes([2, len(dims), 1 if unlimited else 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)
    if unlimited:
        out += struct.pack(f"<{len(dims)}Q", *([UNDEF] * len(dims)))
    return out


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
    space = dataspace(dims) if dims else bytes([2, 0, 0, 0])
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


def i16_attr(name: str, value: int) -> bytes:
    return attribute(name, I16, (1,), struct.pack("<h", value))


def f32_attr(name: str, value: float) -> bytes:
    return attribute(name, F32, (1,), struct.pack("<f", value))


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


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def synthetic_codes(n: int, seed: int = 0) -> list[int]:
    out = []
    state = 12345 + seed
    for i in range(n):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        out.append(18 + (state >> 8) % (300 if i % 5 else 30000))
    return out


def chunk_tree(w: Writer, chunk_addrs: list[tuple[int, int]], chunk_bytes: int, order: list[int] | None = None,
               bad_mask: bool = False) -> int:
    """Two-level v1 B-tree (leaves of at most two chunks) over rank-2 keys."""
    entries = [(k * 256, addr) for k, addr in chunk_addrs]
    if order is not None:
        entries = [entries[i] for i in order]

    def key(offset: int, mask: int = 0) -> bytes:
        return struct.pack("<II2Q", chunk_bytes, mask, offset, 0)

    leaves = []
    for i in range(0, len(entries), 2):
        group = entries[i:i + 2]
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(group), UNDEF, UNDEF)
        for j, (offset, addr) in enumerate(group):
            mask = 1 if bad_mask and i == 0 and j == 0 else 0
            body += key(offset, mask) + struct.pack("<Q", addr)
        body += key(len(entries) * 256)
        leaves.append((group[0][0], w.add(body)))
    body = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", len(leaves), UNDEF, UNDEF)
    for offset, addr in leaves:
        body += key(offset) + struct.pack("<Q", addr)
    body += key(len(entries) * 256)
    return w.add(body)


def build(codes: list[int], *, datatype: bytes = I16, var_attrs: dict | None = None,
          global_attrs: dict | None = None, filters: list | None = None, chunk_elements: int = 256,
          drop_chunk: bool = False, order: list[int] | None = None, bad_mask: bool = False,
          event_count: int | None = None, event_id_n: int | None = None, target_name: str = "event_energy",
          truncate: int = 0) -> bytes:
    import glm_energy as ge

    n = len(codes)
    w = Writer()
    sb = w.alloc(48)

    def energy_dataset(values: list[int], attrs: list[bytes]) -> int:
        stored = struct.pack(f"<{len(values)}H", *values)
        chunk_bytes = chunk_elements * 2
        n_chunks = -(-len(values) // chunk_elements)
        chunk_addrs = []
        for k in range(n_chunks):
            piece = stored[k * chunk_bytes:(k + 1) * chunk_bytes]
            piece += b"\xab" * (chunk_bytes - len(piece))
            chunk_addrs.append((k, w.add(piece)))
        if drop_chunk:
            chunk_addrs = chunk_addrs[:-1]
        tree = chunk_tree(w, chunk_addrs, chunk_bytes, order, bad_mask) if chunk_addrs else UNDEF
        layout = bytes([3, 2, 2]) + struct.pack("<Q", tree) + struct.pack("<2I", chunk_elements, 2)
        msgs = [(0x01, dataspace((len(values),), unlimited=True)), (0x03, datatype)]
        if filters:
            msgs.append((0x0B, filters_v2(filters)))
        msgs.append((0x08, layout))
        heap_addr = w.alloc(146)
        block_size = 2048
        block_addr = w.alloc(block_size)
        objects = b""
        records = []
        position = 21
        for idx, payload in enumerate(attrs):
            name = payload[9:9 + struct.unpack_from("<H", payload, 2)[0] - 1]
            records.append((lookup3(name), heap_id(position, len(payload), 8) + bytes([0]) + struct.pack("<II", idx, lookup3(name))))
            objects += payload
            position += len(payload)
        records.sort()
        w.put(block_addr, direct_block(heap_addr, 0, block_size, objects))
        w.put(heap_addr, heap_header(8, 0x02, 4096, 4, block_size, 65536, block_addr, 0, len(attrs)))
        leaf = w.add(btlf(8, [r for _h, r in records]))
        name_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
        msgs.append((0x15, bytes([0, 0]) + struct.pack("<QQ", heap_addr, name_bt)))
        return w.add(ohdr(msgs, 0x00))

    expected_attrs = dict(ge.EXPECTED_VARIABLE_ATTRS)
    expected_attrs.update(var_attrs or {})
    attrs = []
    for key, value in expected_attrs.items():
        if value is None:
            continue
        if key == "_FillValue":
            attrs.append(i16_attr(key, value[0]))
        elif key in ("scale_factor", "add_offset"):
            attrs.append(f32_attr(key, value[0]))
        else:
            attrs.append(string_attr(key, value))
    target = energy_dataset(codes, attrs)
    decoy = energy_dataset(list(reversed(codes)) or [7], attrs[:4])

    id_n = n if event_id_n is None else event_id_n
    id_layout = bytes([3, 2, 2]) + struct.pack("<Q", UNDEF) + struct.pack("<2I", 256, 4)
    event_id = w.add(ohdr([(0x01, dataspace((id_n,), unlimited=True)), (0x03, I32), (0x08, id_layout)], 0x00))
    count_addr = w.add(struct.pack("<i", n if event_count is None else event_count))
    count_layout = bytes([3, 1]) + struct.pack("<QQ", count_addr, 4)
    count_obj = w.add(ohdr([(0x01, dataspace(())), (0x03, I32), (0x08, count_layout)], 0x00))

    names = [target_name, "group_energy", "event_id", "event_count", "flash_energy"]
    targets = [target, decoy, event_id, count_obj, decoy]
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
    w.put(heap_addr, heap_header(7, 0x02, 512, 4, block_size, 1024, block_addr, 0, len(names)))
    name_records = sorted(struct.pack("<I", lookup3(n_.encode())) + ids[i] for i, n_ in enumerate(names))
    name_leaf = w.add(btlf(5, name_records))
    name_bt = w.add(bthd(5, 256, 11, 0, name_leaf, len(names), len(names)))
    order_leaf = w.add(btlf(6, [struct.pack("<Q", i) + ids[i] for i in range(len(names))]))
    order_bt = w.add(bthd(6, 256, 15, 0, order_leaf, len(names), len(names)))

    g = dict(ge.EXPECTED_GLOBAL_ATTRS)
    g["dataset_name"] = Path(KEY).name
    g["time_coverage_start"] = "2024-05-19T17:01:00.0Z"
    g["date_created"] = "2024-05-19T17:01:21.9Z"
    g.update(global_attrs or {})
    items = [string_attr(k, v) for k, v in g.items() if v is not None]
    globals_a, globals_b = items[:4], items[4:]
    ochk_body = b"OCHK" + b"".join(message(0x0C, p, True) for p in globals_b)
    ochk = w.add(checksummed(ochk_body))
    link_info = bytes([0, 0x03]) + struct.pack("<QQQQ", len(names), heap_addr, name_bt, order_bt)
    root_msgs = [(0x02, link_info), (0x0A, b"\x00\x00")] + [(0x0C, p) for p in globals_a]
    root_msgs.append((0x10, struct.pack("<QQ", ochk, len(ochk_body) + 4)))
    root = w.add(ohdr(root_msgs, 0x05))
    eof = len(w.buf)
    w.put(sb, checksummed(b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, eof, root)))
    raw = bytes(w.buf)
    return raw[:len(raw) - truncate] if truncate else raw


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main(quiet: bool = False) -> None:
    import glm_energy as ge

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    assert ge.slot_code(ge.WINDOW_START) == "20241401700000"
    assert ge.coverage_start("20241410321400") == "2024-05-20T03:21:40.0Z"
    assert len(ge.window_slots()) == 4320 and ge.window_slots()[-1] == "20241411659400"
    assert ge.hour_prefixes()[0] == "GLM-L2-LCFA/2024/140/17/" and ge.hour_prefixes()[-1] == "GLM-L2-LCFA/2024/141/16/"

    def decode(raw: bytes, route: str = "build") -> bytes:
        if route == "build":
            return ge.decode_energy(raw, ROW, "name", ge.assemble_concat)[0]
        return ge.decode_energy(raw, ROW, "creation_order", ge.assemble_place)[0]

    for n in (1000, 1300, 1536, 5):
        codes = synthetic_codes(n, seed=n)
        raw = build(codes)
        expected = struct.pack(f"<{n}H", *codes)
        for route in ("build", "verify"):
            if decode(raw, route) != expected:
                raise SystemExit(f"selftest: decoded codes differ (n={n}, {route})")
        a, b = ge.codes_profile(expected, "array"), ge.codes_profile(expected, "struct")
        if a != b or a["min"] != min(codes) or a["max"] != max(codes) or a["value_count"] != n:
            raise SystemExit(f"selftest: profile readers disagree or wrong (n={n})")
        verdict = ge.keep_policy(a)
        if (verdict is None) != (n >= ge.MIN_EVENTS) or (n < ge.MIN_EVENTS and verdict != "drop"):
            raise SystemExit(f"selftest: keep policy wrong for n={n}: {verdict}")
    meta = ge.decode_energy(build(synthetic_codes(1300)), ROW, "name", ge.assemble_concat)[1]
    if meta["chunks"] != 6 or meta["event_count"] != 1300 or meta["checked_metadata_blocks"] < 10:
        raise SystemExit(f"selftest: unexpected meta {meta}")
    if decode(build([]), "build") != b"" or decode(build([]), "verify") != b"":
        raise SystemExit("selftest: empty file did not decode to an empty vector")

    # Out-of-order chunk keys: the build route rejects them, the placement
    # route reassembles the true order.
    codes = synthetic_codes(1300)
    shuffled = build(codes, order=[1, 0, 2, 3, 5, 4])
    expect_failure("out-of-order chunk keys (build route)", lambda: decode(shuffled, "build"))
    if decode(shuffled, "verify") != struct.pack("<1300H", *codes):
        raise SystemExit("selftest: placement route failed on permuted keys")

    cases = {
        "wrong scale_factor": dict(var_attrs={"scale_factor": [2e-17]}),
        "wrong add_offset": dict(var_attrs={"add_offset": [0.0]}),
        "missing _Unsigned": dict(var_attrs={"_Unsigned": None}),
        "_Unsigned false": dict(var_attrs={"_Unsigned": "false"}),
        "wrong _FillValue": dict(var_attrs={"_FillValue": [0]}),
        "wrong units": dict(var_attrs={"units": "fJ"}),
        "unsigned storage type": dict(datatype=U16),
        "big-endian storage type": dict(datatype=I16_BE),
        "deflate filter": dict(filters=[(1, (4,))]),
        "512-element chunks": dict(chunk_elements=512),
        "missing chunk": dict(drop_chunk=True),
        "nonzero filter mask": dict(bad_mask=True),
        "event_count mismatch": dict(event_count=1299),
        "event_id length mismatch": dict(event_id_n=1301),
        "missing target link": dict(target_name="event_energy_x"),
        "GOES-17 platform": dict(global_attrs={"platform_ID": "G17"}),
        "GOES-West slot": dict(global_attrs={"orbital_slot": "GOES-West"}),
        "wrong dataset_name": dict(global_attrs={"dataset_name": "other.nc"}),
        "wrong coverage start": dict(global_attrs={"time_coverage_start": "2024-05-19T17:01:20.0Z"}),
        "truncated file": dict(truncate=100),
    }
    for label, kwargs in cases.items():
        raw = build(codes, **kwargs)
        for route in ("build", "verify"):
            expect_failure(f"{label} ({route})", lambda r=raw, rt=route: decode(r, rt))

    good = build(codes)
    for marker in (b"FHDB", b"FRHP", b"BTHD", b"BTLF", b"OCHK", b"OHDR"):
        corrupt = bytearray(good)
        corrupt[corrupt.find(marker) + 9] ^= 0x55
        for route in ("build", "verify"):
            expect_failure(f"corrupted {marker.decode()} ({route})", lambda c=bytes(corrupt), rt=route: decode(c, rt))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"BTLF\x00\x06") + 7] ^= 0x01
    expect_failure("corrupted creation-order leaf", lambda: decode(bytes(corrupt), "verify"))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"TREE") + 4] = 0
    expect_failure("chunk B-tree of the wrong node type", lambda: decode(bytes(corrupt), "build"))

    def profile_of(values: list[int]) -> dict:
        return ge.codes_profile(struct.pack(f"<{len(values)}H", *values), "array")

    if ge.keep_policy(profile_of([500] * 2000)) is None:
        raise SystemExit("selftest: constant vector was kept")
    if ge.keep_policy(profile_of([18 + i % 40 for i in range(2000)])) is None:
        raise SystemExit("selftest: 40-code vector was kept")
    filled = synthetic_codes(2000)
    filled[:3] = [0xFFFF] * 3
    if ge.keep_policy(profile_of(filled)) is None:
        raise SystemExit("selftest: vector with 0.15% fill was kept")
    filled = synthetic_codes(2000)
    filled[0] = 0xFFFF
    profile = profile_of(filled)
    if ge.keep_policy(profile) is not None or profile["fill_count"] != 1 or profile["max"] == 0xFFFF:
        raise SystemExit("selftest: single fill code mishandled")
    if not quiet:
        print("selftest=ok synthetic HDF5 chunked uint16 event_energy decode and rejection checks passed")


if __name__ == "__main__":
    main()
