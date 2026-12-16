#!/usr/bin/env python3
"""Synthetic self-test for the Cloudnet target_classification decode path.

Builds small NetCDF4/HDF5 files shaped like a CloudnetPy classification
product from scratch: superblock v2 (lookup3-checksummed), version-2 object
headers with compact links and attributes, a (time, height) int32
``target_classification`` dataset chunked (16, 10) over a (37, 23) array, so
3 x 3 chunks including padded edge chunks (whose padding carries random bytes,
including nonzero high bytes), filtered [shuffle(4), deflate] and indexed by a
two-level version-1 B-tree whose leaves carry sibling pointers, plus float32
``time`` (multi-chunk) and ``height`` axes.  It checks that both decode routes
(build: descent + slice unshuffle + int32 narrowing; verify: sibling chain +
streamed inflate + byte-lane-0 extraction) return exactly the original codes
as uint8, and that fill values, out-of-range codes, foreign instrument sets,
other height grids, corrupted or out-of-scope structures and constant samples
are rejected.
"""
from __future__ import annotations

import hashlib
import os
import random
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import classif as cl  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

N_TIME, N_HEIGHT = 37, 23
CHUNK = (16, 10)
TIME_CHUNK = 16
DATE = "2021-06-01"
UUID = "00000000-1111-2222-3333-444444444444"
CAT_UUID = "55555555-6666-7777-8888-999999999999"
HEIGHTS = [254.904 + 35.976 * i for i in range(N_HEIGHT)]
ROW = {"date": DATE, "uuid": UUID, "filename": "x.nc", "size": 0, "sha256": "",
       "coverage": N_TIME / 2880, "categorize_uuid": CAT_UUID, "radar_uuid": ""}


def f32bytes(vals) -> bytes:
    return struct.pack(f"<{len(vals)}f", *vals)


def spec() -> dict:
    s = dict(cl.REAL_SPEC)
    s["n_height"] = N_HEIGHT
    s["height_sha256"] = hashlib.sha256(f32bytes(HEIGHTS)).hexdigest()
    return s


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


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(struct.pack("<BHB", t, len(p), 0) + p for t, p in messages)
    return checksummed(b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body)) + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def attr_str(name: str, value: str) -> bytes:
    raw = value.encode("utf-8")
    return attribute(name, fixed_string_type(len(raw)), (), raw)


def link_message(name: str, target: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x00, len(raw)]) + raw + struct.pack("<Q", target)


def filters_v2(entries: list[tuple[int, tuple[int, ...]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


def naive_shuffle(values: bytes, size: int = 4) -> bytes:
    count = len(values) // size
    out = bytearray(len(values))
    for k in range(count):
        for j in range(size):
            out[j * count + k] = values[k * size + j]
    out[count * size:] = values[count * size:]
    return bytes(out)


def synthetic_codes(kind: str = "normal") -> list[int]:
    rng = random.Random(413)
    vals = []
    for t in range(N_TIME):
        for g in range(N_HEIGHT):
            v = 0
            if g < 4 and t % 5:
                v = 8
            elif 6 <= g <= 9 and t % 7 < 4:
                v = rng.choice([1, 4, 5])
            elif g == 12 and t > 20:
                v = rng.choice([2, 3, 6, 7, 9, 10])
            vals.append(v)
    if kind == "fill":
        vals[5 * N_HEIGHT + 4] = cl.NC_FILL_INT
    elif kind == "code11":
        vals[3 * N_HEIGHT + 20] = 11
    elif kind == "code256":
        vals[36 * N_HEIGHT + 22] = 256  # last element, inside a padded edge chunk
    elif kind == "negative":
        vals[100] = -1
    elif kind == "constant":
        vals = [0] * len(vals)
    return vals


def build(codes: list[int], *, filters=None, drop_chunk=False, mask_chunk=None, break_sibling=False,
          datatype=None, file_uuid=UUID, cat_uuid=CAT_UUID, dt_s=30.0, corrupt_ohdr=False,
          fill_attr=None, source=None, heights=None) -> bytes:
    if filters is None:
        filters = [(2, (4,)), (1, (4,))]
    dtype = datatype or cl.I32_LE
    w = Writer()
    sb = w.alloc(48)
    rng = random.Random(7)

    def chunk_payload(raw_values: bytes) -> bytes:
        data = raw_values
        for fid, _cd in filters:
            if fid == 2:
                data = naive_shuffle(data)
            elif fid == 1:
                data = zlib.compress(data, 4)
        return data

    payload = struct.pack(f"<{len(codes)}i", *codes)
    entries = []
    for r0 in range(0, N_TIME, CHUNK[0]):
        for c0 in range(0, N_HEIGHT, CHUNK[1]):
            block = bytearray(rng.getrandbits(8) for _ in range(CHUNK[0] * CHUNK[1] * 4))
            for r in range(CHUNK[0]):
                for c in range(CHUNK[1]):
                    if r0 + r < N_TIME and c0 + c < N_HEIGHT:
                        src = ((r0 + r) * N_HEIGHT + c0 + c) * 4
                        dst = (r * CHUNK[1] + c) * 4
                        block[dst:dst + 4] = payload[src:src + 4]
            stored = chunk_payload(bytes(block))
            mask = 1 if mask_chunk == len(entries) else 0
            entries.append((len(stored), mask, (r0, c0, 0), w.add(stored)))
    if drop_chunk:
        entries.pop(4)

    def key(size: int, mask: int, offsets: tuple[int, ...]) -> bytes:
        return struct.pack(f"<II{len(offsets)}Q", size, mask, *offsets)

    leaves = [entries[i:i + 4] for i in range(0, len(entries), 4)]
    leaf_addrs = [w.alloc(24 + 4 * 40 + 32) for _ in leaves]
    for i, group in enumerate(leaves):
        left = leaf_addrs[i - 1] if i else UNDEF
        right = leaf_addrs[i + 1] if i + 1 < len(leaves) else UNDEF
        if break_sibling and i == 1:
            right = UNDEF
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(group), left, right)
        for size, mask, offsets, addr in group:
            body += key(size, mask, offsets) + struct.pack("<Q", addr)
        body += key(0, 0, (N_TIME, N_HEIGHT, 4))
        w.put(leaf_addrs[i], body)
    root_body = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", len(leaves), UNDEF, UNDEF)
    for group, addr in zip(leaves, leaf_addrs):
        root_body += key(0, 0, group[0][2]) + struct.pack("<Q", addr)
    root_body += key(0, 0, (N_TIME, N_HEIGHT, 4))
    tree = w.add(root_body)
    fv = cl.NC_FILL_INT if fill_attr is None else fill_attr
    tattrs = [attr_str(k, v) for k, v in cl.REAL_SPEC["target_attrs"].items()]
    tattrs.append(attribute("_FillValue", cl.I32_LE, (1,), struct.pack("<i", fv)))
    target_obj = w.add(ohdr(
        [(0x01, dataspace((N_TIME, N_HEIGHT))), (0x03, dtype), (0x0B, filters_v2(filters)),
         (0x08, bytes([3, 2, 3]) + struct.pack("<Q", tree) + struct.pack("<3I", CHUNK[0], CHUNK[1], 4))]
        + [(0x0C, a) for a in tattrs]
    ))

    def axis(values: list[float], chunk: int, units: str) -> int:
        n = len(values)
        nchunks = -(-n // chunk)
        padded = values + [0.0] * (nchunks * chunk - n)
        tentries = []
        for k in range(nchunks):
            stored = chunk_payload(f32bytes(padded[k * chunk:(k + 1) * chunk]))
            tentries.append((len(stored), w.add(stored), k * chunk))
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(tentries), UNDEF, UNDEF)
        for size, addr, off in tentries:
            body += key(size, 0, (off, 0)) + struct.pack("<Q", addr)
        body += key(0, 0, (nchunks * chunk, 4))
        t = w.add(body)
        msgs = [(0x01, dataspace((n,))), (0x03, cl.F32_LE), (0x0B, filters_v2(filters)),
                (0x08, bytes([3, 2, 2]) + struct.pack("<Q", t) + struct.pack("<2I", chunk, 4)),
                (0x0C, attr_str("units", units))]
        return w.add(ohdr(msgs))

    times = [(15.0 + dt_s * i + (dt_s if i > 20 else 0.0)) / 3600.0 for i in range(N_TIME)]  # one gap
    time_obj = axis(times, TIME_CHUNK, f"hours since {DATE} 00:00:00 +00:00")
    height_obj = axis(heights or HEIGHTS, N_HEIGHT, "m")

    globals_ = dict(cl.REAL_SPEC["globals"])
    if source is not None:
        globals_["source"] = source
    y, m, d = DATE.split("-")
    globals_.update({"file_uuid": file_uuid, "source_file_uuids": cat_uuid, "year": y, "month": m, "day": d})
    link_info = bytes([0, 0x00]) + struct.pack("<QQ", UNDEF, UNDEF)
    root_msgs = [(0x02, link_info)]
    root_msgs += [(0x06, link_message(n, a)) for n, a in
                  (("height", height_obj), ("target_classification", target_obj), ("time", time_obj))]
    root_msgs += [(0x0C, attr_str(k, v)) for k, v in globals_.items()]
    root = w.add(ohdr(root_msgs))
    if corrupt_ohdr:
        w.buf[root + 20] ^= 0x01
    eof = len(w.buf)
    head = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, eof, root)
    w.put(sb, head + struct.pack("<I", lookup3(head)))
    return bytes(w.buf)


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (cl.RecipeError,) + cl.DECODE_ERRORS:
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main(quiet: bool = False) -> None:
    assert lookup3(b"", 0) == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago", 0) == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161

    rnd = random.Random(3)
    for n in (0, 1, 4, 5, 4097, 40003):
        buf = bytes(rnd.getrandbits(8) for _ in range(n))
        sh = naive_shuffle(buf)
        assert cl.unshuffle_slices(sh) == buf, n
        assert cl.unshuffle_lanes(sh) == buf, n
    comp = zlib.compress(os.urandom(1 << 20), 4)
    assert cl.inflate_streamed(comp) == zlib.decompress(comp)

    sp = spec()
    vals = synthetic_codes()
    raw = build(vals)
    want = bytes(vals)
    for route in ("descent", "siblings"):
        info = cl.decode_file(raw, ROW, sp, route)
        assert info["codes"] == want, route
        assert (info["n_time"], info["n_height"]) == (N_TIME, N_HEIGHT)
        assert info["chunk_dims"] == list(CHUNK)
        assert abs(info["max_gap_s"] - 60.0) < 0.01, info["max_gap_s"]
    stats = cl.sample_stats(want)
    assert stats["class_counts"] == [vals.count(k) for k in range(11)]
    assert stats["min"] == 0 and stats["max"] == max(vals)

    normal = synthetic_codes()
    for kind in ("fill", "code11", "code256", "negative"):
        bad = build(synthetic_codes(kind))
        for route in ("descent", "siblings"):
            expect_failure(f"{kind} value ({route})", lambda b=bad, r=route: cl.decode_file(b, ROW, sp, r))
    expect_failure("constant sample", lambda: cl.sample_stats(bytes(synthetic_codes("constant"))))
    expect_failure("code byte > 10 in stats", lambda: cl.sample_stats(bytes([0, 1, 11])))
    rpg = sp["globals"]["source"].replace("METEK MIRA-35\n", "") + "\nRPG-Radiometer Physics RPG-FMCW-94"
    expect_failure("other instrument set", lambda: cl.decode_file(build(normal, source=rpg), ROW, sp, "descent"))
    expect_failure("other height grid", lambda: cl.decode_file(
        build(normal, heights=[h + 0.5 for h in HEIGHTS]), ROW, sp, "siblings"))
    expect_failure("wrong file_uuid", lambda: cl.decode_file(build(normal, file_uuid="other"), ROW, sp, "descent"))
    expect_failure("wrong categorize uuid", lambda: cl.decode_file(build(normal, cat_uuid="other"), ROW, sp, "descent"))
    expect_failure("coverage/row mismatch", lambda: cl.decode_file(raw, dict(ROW, coverage=40 / 2880), sp, "descent"))
    expect_failure("OHDR checksum corruption", lambda: cl.decode_file(build(normal, corrupt_ohdr=True), ROW, sp, "descent"))
    expect_failure("deflate-only pipeline", lambda: cl.decode_file(build(normal, filters=[(1, (4,))]), ROW, sp, "descent"))
    expect_failure("missing chunk", lambda: cl.decode_file(build(normal, drop_chunk=True), ROW, sp, "descent"))
    expect_failure("missing chunk (siblings)", lambda: cl.decode_file(build(normal, drop_chunk=True), ROW, sp, "siblings"))
    expect_failure("filter mask", lambda: cl.decode_file(build(normal, mask_chunk=2), ROW, sp, "descent"))
    expect_failure("broken sibling chain", lambda: cl.decode_file(build(normal, break_sibling=True), ROW, sp, "siblings"))
    expect_failure("float32 datatype", lambda: cl.decode_file(build(normal, datatype=cl.F32_LE), ROW, sp, "descent"))
    expect_failure("15 s profiles", lambda: cl.decode_file(build(normal, dt_s=15.0), ROW, sp, "descent"))
    expect_failure("non-default _FillValue", lambda: cl.decode_file(build(normal, fill_attr=-999), ROW, sp, "descent"))
    if not quiet:
        print("selftest_classif: all checks passed")


if __name__ == "__main__":
    main()
