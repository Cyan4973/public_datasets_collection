#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and the NWM CHRTOUT streamflow decode path.

Writer adapted from datasets/esacci_sm_combined_daily_soil_moisture_f32/
scripts/selftest_esacci_sm.py.  Builds small NetCDF4-like HDF5 files from
scratch (superblock v2 and v0) that mirror the structures of the real
CHRTOUT_DOMAIN1 files:

* version-2 object headers, the root header with an OCHK continuation
* dense root links in a fractal heap with a root indirect block, a depth-1
  v2 B-tree name index plus a creation-order index
* a 1-D int32 ``streamflow`` variable, deflate only (no shuffle), split into
  several chunks (the last one an edge chunk) indexed by a rank-2 version-1
  B-tree, with dense attributes (scale_factor, add_offset, _FillValue ...)
* a 1-D int64 ``feature_id`` and a 1-element int32 ``time`` in a 1024-element
  chunk, both with compact attributes
* decoy int32 variables (``velocity``, ``q_lateral``) with identical layout

It checks that both decode routes (name index + one-shot inflate + typed-array
fill removal; creation order + streaming inflate + bit-pattern fill removal)
return the exact stored array and the exact kept sample, that the S3 multipart
ETag helper behaves, and that corrupted or out-of-scope variants are rejected.
"""
from __future__ import annotations

import hashlib
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

I32 = bytes.fromhex("100800000400000000002000")
I32_BE = bytes.fromhex("100900000400000000002000")
U32 = bytes.fromhex("100000000400000000002000")
I64 = bytes.fromhex("100800000800000000004000")
F32 = bytes.fromhex("11201f000400000000002000170800177f000000")
F64 = bytes.fromhex("11203f000800000000004000340b0034ff030000")
N = 5000
CHUNK = 1700
FILL = -999900
VALID_TIME = "2011-04-20T18:00:00"
ROW = {"valid_time": VALID_TIME}
FILL_POSITIONS = [i for i in range(N) if i % 37 == 5 or 2000 <= i < 2040]
FEATURE_IDS = [101 + 3 * i + (i * i) % 2 for i in range(N)]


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


def i32_attr(name: str, *values: int) -> bytes:
    return attribute(name, I32, (len(values),), struct.pack(f"<{len(values)}i", *values))


def f32_attr(name: str, *values: float) -> bytes:
    return attribute(name, F32, (len(values),), struct.pack(f"<{len(values)}f", *values))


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


def synthetic_values(seed: int = 0) -> list[int]:
    """Heavy-tailed non-negative ints with fill at FILL_POSITIONS."""
    out = []
    fill = set(FILL_POSITIONS)
    for i in range(N):
        if i in fill:
            out.append(FILL)
            continue
        h = (i * 2654435761 + seed * 40503) % 4294967296
        if h % 3 == 0:
            out.append(0)
        elif h % 50 == 1:
            out.append(70_000 + h % 4_000_000)
        else:
            out.append(h % 3000)
    return out


def spec_for(values: list[int], ids: list[int] | None = None) -> dict:
    ids = FEATURE_IDS if ids is None else ids
    positions = [i for i, v in enumerate(values) if v == FILL]
    return {
        "reaches": N,
        "fill_count": len(positions),
        "fill_mask_sha256": hashlib.sha256(struct.pack(f"<{len(positions)}I", *positions)).hexdigest(),
        "feature_id_sha256": hashlib.sha256(struct.pack(f"<{len(ids)}q", *ids)).hexdigest(),
        "min_distinct": 1000,
        "min_above_u16": 10,
        "max_zero_fraction": 0.9,
        "max_over_valid_fraction": 0.001,
    }


def build(values: list[int], *, superblock: int = 2, filters: list | None = None, datatype: bytes = I32,
          stored_cut: int = 0, target_name: str = "streamflow", ids: list[int] | None = None,
          time_minutes: int | None = None, var_attrs_override: dict | None = None,
          global_override: dict | None = None, history: str | None = None, chunk: int = CHUNK) -> bytes:
    import nwm_chrtout as m

    if filters is None:
        filters = [(1, (2,))]
    ids = FEATURE_IDS if ids is None else ids
    if time_minutes is None:
        time_minutes = m.minutes_since_epoch(VALID_TIME)
    w = Writer()
    sb = w.alloc(48 if superblock == 2 else 96)

    def chunked(data: bytes, count: int, elem: int, chunk_elems: int, dtype: bytes, pipeline: bytes,
                attrs: list[bytes], dense: bool, cut: int = 0) -> int:
        n_chunks = -(-count // chunk_elems)
        padded = data + b"\x00" * (n_chunks * chunk_elems * elem - len(data))
        keys = []
        addrs = []
        for k in range(n_chunks):
            raw = padded[k * chunk_elems * elem:(k + 1) * chunk_elems * elem]
            stored = zlib.compress(raw, 2)
            if cut and k == n_chunks - 1:
                stored = stored[:-cut]
            addrs.append(w.add(stored))
            keys.append(struct.pack("<II2Q", len(stored), 0, k * chunk_elems, 0))
        keys.append(struct.pack("<II2Q", 0, 0, n_chunks * chunk_elems, elem))
        node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", n_chunks, UNDEF, UNDEF)
        for k in range(n_chunks):
            node += keys[k] + struct.pack("<Q", addrs[k])
        node += keys[-1]
        tree = w.add(node)
        layout = bytes([3, 2, 2]) + struct.pack("<Q", tree) + struct.pack("<2I", chunk_elems, elem)
        msgs = [(0x01, dataspace((count,))), (0x03, dtype), (0x0B, pipeline), (0x08, layout)]
        if dense:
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
            name_bt = w.add(bthd(8, 512, 17, 0, leaf, len(records), len(records)))
            msgs.append((0x15, bytes([0, 0]) + struct.pack("<QQ", heap_addr, name_bt)))
        else:
            msgs += [(0x0C, a) for a in attrs]
        return w.add(ohdr(msgs, 0x00))

    va = {
        "long_name": string_attr("long_name", "River Flow"),
        "units": string_attr("units", "m3 s-1"),
        "_FillValue": i32_attr("_FillValue", FILL),
        "missing_value": i32_attr("missing_value", FILL),
        "scale_factor": f32_attr("scale_factor", 0.01),
        "add_offset": f32_attr("add_offset", 0.0),
        "valid_range": i32_attr("valid_range", 0, 5_000_000),
        "grid_mapping": string_attr("grid_mapping", "crs"),
        "coordinates": string_attr("coordinates", "latitude longitude"),
    }
    va.update(var_attrs_override or {})
    attrs = [a for a in va.values() if a is not None]
    elem = struct.unpack_from("<I", datatype, 4)[0]
    code = {(4, True): "i", (4, False): "I", (8, True): "q"}[(elem, bool(datatype[1] & 0x08))]
    endian = ">" if datatype[1] & 0x01 else "<"
    data = struct.pack(f"{endian}{N}{code}", *[v if code != "I" else v & 0xFFFFFFFF for v in values])
    pipeline = filters_v2(filters)
    if any(fid == 2 for fid, _ in filters):
        data = b"".join(data[j::elem] for j in range(elem))
    target = chunked(data, N, elem, chunk, datatype, pipeline, attrs, True, stored_cut)
    decoy_values = [abs(v) // 3 for v in reversed(values)]
    decoy = chunked(struct.pack(f"<{N}i", *decoy_values), N, 4, CHUNK, I32, filters_v2([(1, (2,))]), attrs[:4], True)
    fid = chunked(struct.pack(f"<{N}q", *ids), N, 8, CHUNK // 2, I64, filters_v2([(1, (2,))]),
                  [string_attr("long_name", "Reach ID")], False)
    tvar = chunked(struct.pack("<i", time_minutes), 1, 4, 1024, I32, filters_v2([(1, (2,))]),
                   [string_attr("units", "minutes since 1970-01-01 00:00:00 UTC")], False)

    names = [target_name, "feature_id", "time", "velocity", "q_lateral"]
    targets = [target, fid, tvar, decoy, decoy]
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

    g = {
        "model_configuration": string_attr("model_configuration", "retrospective"),
        "model_output_type": string_attr("model_output_type", "channel_rt"),
        "station_dimension": string_attr("station_dimension", "feature_id"),
        "featureType": string_attr("featureType", "timeSeries"),
        "dev_NOAH_TIMESTEP": i32_attr("dev_NOAH_TIMESTEP", 3600),
        "model_output_valid_time": string_attr("model_output_valid_time", VALID_TIME.replace("T", "_")),
        "code_version": string_attr("code_version", "v5.3.0-alpha1"),
        "_NCProperties": string_attr("_NCProperties", "version=2,netcdf=selftest,hdf5=selftest"),
        "model_initialization_time": string_attr("model_initialization_time", "2010-10-01_00:00:00"),
        "history": string_attr("history", history if history is not None else
                               "ncap2 -O -s streamflow=pack_int(streamflow,0.01,0.0) -s q_lateral=pack_int(q_lateral,0.1,0.0) in out"),
    }
    g.update(global_override or {})
    gl = [a for a in g.values() if a is not None]
    globals_a, globals_b = gl[:5], gl[5:]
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


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def full_decode(m, raw: bytes, spec: dict, route: str = "build", row: dict = ROW):
    if route == "build":
        payload, _ = m.decode_file(raw, row, "name", m.inflate_oneshot, spec)
        return m.sample_profile(*m.extract_array(payload, spec), spec)
    payload, _ = m.decode_file(raw, row, "creation_order", m.inflate_streaming, spec)
    return m.sample_profile(*m.extract_words(payload, spec), spec)


def main(quiet: bool = False) -> None:
    import nwm_chrtout as m

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert struct.pack("<i", m.FILL) == struct.pack("<I", m.FILL_WORD)
    if m.SCALE_FACTOR_F32 != 0.009999999776482582:
        raise SystemExit("selftest: float32(0.01) mismatch")
    if m.minutes_since_epoch("2018-01-01T00:00:00") != 25_246_080:
        raise SystemExit("selftest: minutes-since-epoch mismatch")
    times = m.selected_times()
    if len(times) != 40 or len({t.month for t in times}) != 12 or len({t.hour for t in times}) != 24:
        raise SystemExit("selftest: selection rule does not cover all months and hours")
    if not (m.dt.datetime(1979, 2, 1, 1) <= times[0] and times[-1] <= m.dt.datetime(2023, 2, 1)):
        raise SystemExit("selftest: selection outside the v3.0 retrospective record")

    # S3 ETag helper: plain MD5 and 8 MiB multipart.
    blob = bytes(range(256)) * (m.S3_PART_SIZE // 256) + b"tail"
    if m.s3_etag(b"abc", 0) != "900150983cd24fb0d6963f7d28e17f72":
        raise SystemExit("selftest: plain ETag mismatch")
    want = hashlib.md5(hashlib.md5(blob[:m.S3_PART_SIZE]).digest() + hashlib.md5(b"tail").digest()).hexdigest() + "-2"
    if m.s3_etag(blob, 2) != want or m.expected_parts(len(blob), want) != 2:
        raise SystemExit("selftest: multipart ETag mismatch")
    expect_failure("wrong ETag part count", lambda: m.expected_parts(len(blob), want[:-1] + "3"))

    values = synthetic_values()
    spec = spec_for(values)
    expected_kept = struct.pack(f"<{N - spec['fill_count']}i", *[v for v in values if v != FILL])
    stored = struct.pack(f"<{N}i", *values)
    for superblock in (0, 2):
        for chunk in (CHUNK, 1250):
            raw = build(values, superblock=superblock, chunk=chunk)
            for index, inflate, extract in (("name", m.inflate_oneshot, m.extract_array),
                                            ("creation_order", m.inflate_streaming, m.extract_words)):
                payload, meta = m.decode_file(raw, ROW, index, inflate, spec)
                if payload != stored:
                    raise SystemExit(f"selftest: decoded array differs (superblock {superblock}, chunk {chunk}, {index})")
                if meta["checked_metadata_blocks"] < 10 or meta["chunk_elements"] != chunk:
                    raise SystemExit("selftest: unexpected decode metadata")
                kept, fill, mask = extract(payload, spec)
                if kept != expected_kept or fill != spec["fill_count"] or mask != spec["fill_mask_sha256"]:
                    raise SystemExit(f"selftest: fill removal differs ({index})")
                profile = m.sample_profile(kept, fill, mask, spec)
                if profile["value_count"] != N - spec["fill_count"] or profile["min"] != 0:
                    raise SystemExit(f"selftest: unexpected profile {profile}")

    good = build(values)
    expect_failure("wrong valid time", lambda: full_decode(m, good, spec, row={"valid_time": "2011-04-20T19:00:00"}))
    expect_failure("time variable mismatch", lambda: full_decode(m, build(values, time_minutes=1), spec))
    expect_failure("other feature_id list", lambda: full_decode(m, build(values, ids=FEATURE_IDS[:-1] + [9]), spec))
    expect_failure("scale_factor 0.1", lambda: full_decode(m, build(values, var_attrs_override={"scale_factor": f32_attr("scale_factor", 0.1)}), spec))
    expect_failure("add_offset 1", lambda: full_decode(m, build(values, var_attrs_override={"add_offset": f32_attr("add_offset", 1.0)}), spec))
    expect_failure("missing scale_factor", lambda: full_decode(m, build(values, var_attrs_override={"scale_factor": None}), spec))
    expect_failure("other fill", lambda: full_decode(m, build(values, var_attrs_override={"_FillValue": i32_attr("_FillValue", -9999)}), spec))
    expect_failure("other valid_range", lambda: full_decode(m, build(values, var_attrs_override={"valid_range": i32_attr("valid_range", 0, 500000)}), spec))
    expect_failure("other units", lambda: full_decode(m, build(values, var_attrs_override={"units": string_attr("units", "ft3 s-1")}), spec))
    expect_failure("analysis configuration", lambda: full_decode(m, build(values, global_override={"model_configuration": string_attr("model_configuration", "analysis_assim")}), spec))
    expect_failure("other output type", lambda: full_decode(m, build(values, global_override={"model_output_type": string_attr("model_output_type", "land")}), spec))
    expect_failure("history without packing", lambda: full_decode(m, build(values, history="ncks in out"), spec))
    expect_failure("big-endian int32", lambda: full_decode(m, build(values, datatype=I32_BE), spec))
    expect_failure("uint32 datatype", lambda: full_decode(m, build(values, datatype=U32), spec))
    expect_failure("int64 datatype", lambda: full_decode(m, build(values, datatype=I64), spec))
    expect_failure("shuffle + deflate", lambda: full_decode(m, build(values, filters=[(2, (4,)), (1, (2,))]), spec))
    expect_failure("extra fletcher32", lambda: full_decode(m, build(values, filters=[(1, (2,)), (3, ())]), spec))
    expect_failure("truncated chunk", lambda: full_decode(m, build(values, stored_cut=5), spec))
    expect_failure("missing target link", lambda: full_decode(m, build(values, target_name="streamflow_x"), spec))
    for route in ("build", "verify"):
        v = list(values)
        v[10] = 5_000_001  # above the nominal valid_range: kept and counted
        v[14] = 200_000_000
        profile = full_decode(m, build(v), spec, route)
        if profile["values_above_valid_range"] != 2 or profile["max"] != 200_000_000:
            raise SystemExit(f"selftest: over-valid_range values not kept/counted ({route}): {profile}")
        v = [5_000_001 + i if i % 500 == 1 and x != FILL else x for i, x in enumerate(values)]
        expect_failure(f"too many values above valid_range ({route})", lambda vv=v, r=route: full_decode(m, build(vv), spec, r))
        for pos, bad in ((10, 200_000_001), (11, -1), (12, FILL), (13, -2147483648), (15, 2147483647)):
            v = list(values)
            v[pos] = bad
            expect_failure(f"value {bad} at {pos} ({route})", lambda vv=v, r=route: full_decode(m, build(vv), spec, r))
        v = list(values)
        v[FILL_POSITIONS[3]] = 7
        expect_failure(f"fill missing at pinned position ({route})", lambda vv=v, r=route: full_decode(m, build(vv), spec, r))
        flat = [FILL if v == FILL else 250 for v in values]
        expect_failure(f"constant sample ({route})", lambda vv=flat, r=route: full_decode(m, build(vv), spec, r))
        small = [FILL if v == FILL else v % 60000 for v in values]
        expect_failure(f"hollow u16 sample ({route})", lambda vv=small, r=route: full_decode(m, build(vv), spec, r))
        zero = [v if v == FILL or i % 20 == 0 else 0 for i, v in enumerate(values)]
        zspec = dict(spec, min_distinct=50, min_above_u16=0)  # isolate the zero-fraction check
        try:
            full_decode(m, build(zero), zspec, route)
        except h5lite.H5Error as error:
            if "zero fraction" not in str(error):
                raise SystemExit(f"selftest: mostly-zero sample rejected for the wrong reason: {error}")
        else:
            raise SystemExit(f"selftest: mostly zero sample ({route}) was not rejected")
    for marker in (b"FHDB", b"FHIB", b"BTIN", b"OCHK", b"FRHP", b"BTHD", b"TREE"):
        corrupt = bytearray(good)
        pos = corrupt.find(marker) + (5 if marker == b"TREE" else 9)
        corrupt[pos] ^= 0x55
        indexes = ("name",) if marker == b"BTIN" else ("name", "creation_order")
        for index in indexes:
            expect_failure(f"corrupted {marker.decode()} ({index})",
                           lambda c=bytes(corrupt), i=index: m.decode_file(c, ROW, i, m.inflate_oneshot, spec))
    corrupt = bytearray(good)
    corrupt[corrupt.find(b"BTLF\x00\x06") + 7] ^= 0x01
    expect_failure("corrupted creation-order leaf",
                   lambda: m.decode_file(bytes(corrupt), ROW, "creation_order", m.inflate_streaming, spec))
    if not quiet:
        print("selftest=ok synthetic HDF5 int32 deflate multi-chunk decode, fill-mask removal and rejection checks passed")


if __name__ == "__main__":
    main()
