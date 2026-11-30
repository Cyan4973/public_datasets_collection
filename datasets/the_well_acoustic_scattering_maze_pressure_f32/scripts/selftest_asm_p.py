#!/usr/bin/env python3
"""Self-test for well_h5.py and the asm_p.py validators (no network, no data).

Writes a tiny synthetic HDF5 file by hand with the structure the pinned
acoustic_scattering_maze chunk files use (superblock v2 + lookup3 checksum, v1
object headers, symbol-table groups, contiguous F32LE /t0_fields/pressure,
/t0_fields/density, /t0_fields/speed_of_sound, /t1_fields/velocity, the
/dimensions time/x/y vectors, int64 n_trajectories / n_spatial_dims root
attributes), checks that the layout validator accepts it and re-derives the
pressure and density addresses and frame offsets, and that it rejects targeted
corruptions. Also exercises the selection plan, the frame/density checks, the
scope rule and the HTTP-header validator.
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asm_p  # noqa: E402
from well_h5 import H5T_IEEE_F32LE, H5T_IEEE_F64LE, UNDEF, lookup3  # noqa: E402

NTRAJ, NT, NX, NY = 3, 5, 4, 4
DIMS_START = 4096
DENS_ADDRESS = 8192
H5T_STD_I64LE = bytes.fromhex("10080000080000000000" "4000")


def pad8(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 8)


def message(mtype: int, payload: bytes, flags: int = 0) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", mtype, len(payload), flags) + payload


def object_header(messages: list[bytes]) -> bytes:
    body = b"".join(messages)
    return struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body


def dataspace(dims: tuple[int, ...]) -> bytes:
    return struct.pack("<BBB5x", 1, len(dims), 0) + b"".join(struct.pack("<Q", d) for d in dims)


def layout_contiguous(address: int, size: int) -> bytes:
    return struct.pack("<BBQQ", 3, 1, address, size)


def attribute(name: str, dtype: bytes, value: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    space = struct.pack("<BBB5x", 1, 0, 0)
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + value)


class Writer:
    def __init__(self, size: int):
        self.buf = bytearray(size)
        self.cursor = 64

    def alloc(self, data: bytes) -> int:
        address = self.cursor
        self.buf[address : address + len(data)] = data
        self.cursor = (address + len(data) + 7) & ~7
        if self.cursor > DIMS_START:
            raise RuntimeError("synthetic metadata overflow")
        return address

    def group(self, children: dict[str, int], extra: list[bytes] | None = None) -> int:
        names = sorted(children)
        heap_data = b"\0" * 8
        offsets = {}
        for name in names:
            offsets[name] = len(heap_data)
            heap_data += pad8(name.encode() + b"\0")
        heap_data_addr = self.alloc(heap_data)
        heap = self.alloc(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
        snod = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(names))
        for name in names:
            snod += struct.pack("<QQII16x", offsets[name], children[name], 0, 0)
        snod_addr = self.alloc(snod)
        tree = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
        tree += struct.pack("<QQQ", 0, snod_addr, offsets[names[-1]])
        tree_addr = self.alloc(tree)
        msgs = [message(0x0011, struct.pack("<QQ", tree_addr, heap))] + (extra or [])
        return self.alloc(object_header(msgs))

    def dataset(self, dims, address, size, dtype=H5T_IEEE_F32LE, extra=None, layout=None) -> int:
        msgs = [message(0x0001, dataspace(dims)), message(0x0003, dtype),
                message(0x0008, layout or layout_contiguous(address, size))] + (extra or [])
        return self.alloc(object_header(msgs))


def synthetic(corrupt: str = "") -> tuple[bytes, dict]:
    snap = NX * NY
    const_size = NTRAJ * snap * 4
    field_size = NTRAJ * NT * snap * 4
    p_address = DENS_ADDRESS + const_size
    c_address = p_address + field_size
    v_address = c_address + const_size
    file_size = v_address + 2 * field_size
    w = Writer(file_size)
    time = [4.0 * i / (NT - 1) for i in range(NT)]
    if corrupt == "time_order":
        time[2] = time[1]
    x = [i / (NX - 1) for i in range(NX)]
    y = [i / (NY - 1) for i in range(NY)]
    if corrupt == "x_extent":
        x = [-1.0 + 2.0 * i / (NX - 1) for i in range(NX)]
    blobs = {}
    cursor = DIMS_START
    for name, values in (("time", time), ("x", x), ("y", y)):
        raw = struct.pack(f"<{len(values)}f", *values)
        w.buf[cursor : cursor + len(raw)] = raw
        blobs[name] = (cursor, len(raw), len(values))
        cursor += len(raw)
    dims_end = cursor - 1
    # density: walls 1000003 / paths 3; pressure: distinct value per (traj, step, cell)
    dens = [1000003.0 if (c % 3 == 0) else 3.0 for _ in range(NTRAJ) for c in range(snap)]
    p_vals = [(tr * 1000 + st * 100 + c) * 1e-5 for tr in range(NTRAJ) for st in range(NT) for c in range(snap)]
    w.buf[DENS_ADDRESS : DENS_ADDRESS + const_size] = struct.pack(f"<{len(dens)}f", *dens)
    w.buf[p_address : p_address + field_size] = struct.pack(f"<{len(p_vals)}f", *p_vals)

    p_extra, p_dtype, p_layout, p_addr, p_dims = [], H5T_IEEE_F32LE, None, p_address, (NTRAJ, NT, NX, NY)
    if corrupt == "filter":
        p_extra = [message(0x000B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<I4x", 4))]
    if corrupt == "dtype":
        p_dtype = H5T_IEEE_F64LE
    if corrupt == "chunked":
        p_layout = struct.pack("<BBBQ", 3, 2, 5, UNDEF) + struct.pack("<5I", 1, 1, NX, NY, 4)
    if corrupt == "address":
        p_addr = p_address + 8
    if corrupt == "shape":
        p_dims = (NTRAJ, NT + 1, NX, NY)
    p_id = w.dataset(p_dims, p_addr, field_size, p_dtype, p_extra, p_layout)
    d_id = w.dataset((NTRAJ, NX, NY), DENS_ADDRESS, const_size)
    c_addr = c_address if corrupt != "overlap" else p_address
    c_id = w.dataset((NTRAJ, NX, NY), c_addr, const_size)
    v_id = w.dataset((NTRAJ, NT, NX, NY, 2), v_address, 2 * field_size)
    ds = {name: w.dataset((count,), addr, size) for name, (addr, size, count) in blobs.items()}
    t0 = w.group({"pressure": p_id, "density": d_id, "speed_of_sound": c_id})
    t1 = w.group({"velocity": v_id})
    dims_group = w.group({k: ds[k] for k in ("time", "x", "y")})
    n_traj = NTRAJ if corrupt != "n_traj" else NTRAJ + 1
    root = w.group({"t0_fields": t0, "t1_fields": t1, "dimensions": dims_group},
                   extra=[message(0x000C, attribute("n_spatial_dims", H5T_STD_I64LE, struct.pack("<q", 2))),
                          message(0x000C, attribute("n_trajectories", H5T_STD_I64LE, struct.pack("<q", n_traj)))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, file_size, root)
    checksum = lookup3(sb)
    if corrupt == "checksum":
        checksum ^= 1
    w.buf[0:48] = sb + struct.pack("<I", checksum)
    expected = dict(asm_p.EXPECTED)
    expected.update({
        "file_size": file_size,
        "head_range": (0, DIMS_START - 1),
        "dims_range": (DIMS_START, dims_end),
        "field_shape": (NTRAJ, NT, NX, NY),
        "field_address": p_address,
        "density_address": DENS_ADDRESS,
        "grid": (NX, NY),
        "n_time": NT,
        "n_traj": NTRAJ,
    })
    return bytes(w.buf), expected


def run_layout(data: bytes, expected: dict) -> dict:
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    return asm_p.inspect_head(data[h0 : h1 + 1], data[d0 : d1 + 1], expected)


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (asm_p.RecipeError, ValueError) as exc:
        print(f"ok   rejects {label}: {str(exc)[:90]}")
        return
    raise SystemExit(f"FAIL: {label} was accepted")


def f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def main() -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    print("ok   lookup3 reference vectors")

    data, expected = synthetic()
    layout = run_layout(data, expected)
    assert layout["field_address"] == expected["field_address"] and layout["density_address"] == DENS_ADDRESS
    assert layout["field_shape"] == [NTRAJ, NT, NX, NY]
    snap = NX * NY
    for tr, st in ((0, 0), (1, 3), (2, 4)):
        off = asm_p.frame_offset(layout, tr, st)
        vals = struct.unpack(f"<{snap}f", data[off : off + snap * 4])
        assert vals[0] == f32((tr * 1000 + st * 100) * 1e-5) and vals[-1] == f32((tr * 1000 + st * 100 + snap - 1) * 1e-5)
    for tr in range(NTRAJ):
        off = asm_p.density_offset(layout, tr)
        vals = struct.unpack(f"<{snap}f", data[off : off + snap * 4])
        assert vals[0] == 1000003.0 and vals[1] == 3.0
    print(f"ok   synthetic layout parsed, pressure at {layout['field_address']}, frame/density offsets decode the right slabs")
    for corrupt in ("checksum", "filter", "dtype", "chunked", "address", "shape", "time_order", "x_extent",
                    "n_traj", "overlap"):
        bad, exp = synthetic(corrupt)
        expect_fail(corrupt, lambda: run_layout(bad, exp))
    expect_fail("truncated head", lambda: asm_p.inspect_head(data[:100], data[DIMS_START:expected["dims_range"][1] + 1],
                                                             expected))
    expect_fail("frame index out of range", lambda: asm_p.frame_offset(layout, 0, NT))
    expect_fail("density index out of range", lambda: asm_p.density_offset(layout, NTRAJ))

    # selection plan on the real shape
    sel = asm_p.plan_chunk()
    assert [s["trajectory"] for s in sel][:3] == [0, 4, 8] and len(sel) == 25 and sel[-1]["trajectory"] == 96
    assert sel[0]["steps"] == [70, 96, 122, 148, 174] and sel[3]["steps"] == [88, 114, 140, 166, 192]
    steps = {s for x in sel for s in x["steps"]}
    assert min(steps) == 70 and max(steps) == 192 and len(steps) == 20
    real_layout = {"field_address": asm_p.EXPECTED["field_address"], "density_address": asm_p.EXPECTED["density_address"],
                   "field_shape": list(asm_p.EXPECTED["field_shape"])}
    plan = asm_p.fetch_plan(real_layout)
    assert len(plan) == 25 * 6 and sum(1 for p in plan if p[0] == "pressure") * len(asm_p.CHUNKS) == asm_p.EXPECTED_FRAMES
    assert plan[1][3] == 50_331_648 + (0 * 202 + 70) * 262_144 and plan[6][3] == 16_777_216 + 4 * 262_144
    print(f"ok   plan: 25 trajectories x 5 steps per chunk, steps 70..192 ({len(steps)} distinct)")

    # frame checks, scope rule and stats on full-size frames
    n = asm_p.FRAME_VALUES
    wall = [i % 2 == 0 for i in range(n)]
    dens_raw = struct.pack(f"<{n}f", *[1000003.0 if w else 3.0 for w in wall])
    assert asm_p.check_density(dens_raw) == wall
    expect_fail("density without walls", lambda: asm_p.check_density(struct.pack(f"<{n}f", *([3.0] * n))))
    expect_fail("non-positive density", lambda: asm_p.check_density(struct.pack(f"<{n}f", *([0.0] + [3.0] * (n - 1)))))
    live = [math.sin(0.001 * i) * (1e-40 if wall[i] else 1.0) for i in range(n)]
    raw = struct.pack(f"<{n}f", *live)
    s = asm_p.frame_stats(raw, wall)
    assert s["zero_values"] == 1 and s["wall_fraction"] == 0.5 and s["path_zero_fraction"] == 0.0
    assert s["max"] == max(map(f32, live)) and s["min"] == min(map(f32, live)) and s["subnormal_values"] > 0
    assert asm_p.in_scope(s)
    asm_p.check_emitted(s)
    mostly_zero = struct.pack(f"<{n}f", *([0.0] * (n // 2 + 1) + live[n // 2 + 1:]))
    s0 = asm_p.frame_stats(mostly_zero, wall)
    assert not asm_p.in_scope(s0)
    expect_fail("emitting a mostly-zero frame", lambda: asm_p.check_emitted(s0))
    half_negzero = struct.pack(f"<{n}f", *([-0.0] * (n // 4) + [0.0] * (n // 4 + 1) + live[n // 2 + 1:]))
    assert not asm_p.in_scope(asm_p.frame_stats(half_negzero, wall))
    expect_fail("constant frame", lambda: asm_p.check_frame(bytes(4 * n)))
    for label, vals in (("nan", [math.nan] + live[1:]), ("inf", [math.inf] + live[1:]),
                        ("value above 32", [40.0] + live[1:]), ("value below -32", [-40.0] + live[1:])):
        bad = struct.pack(f"<{n}f", *vals)
        expect_fail(label, lambda bad=bad: asm_p.check_frame(bad))
    expect_fail("short frame", lambda: asm_p.check_frame(raw[:-4]))
    print("ok   frame stats, density mask, scope rule and plausibility checks")

    ident = "087f5e3759c8ff69e0069d58e1985316ffdb826d14aab091e93fcdc6e96929ff"
    lfs = "93694c368e8bb7cec8bf4dc9524820981e4d02a4dc181a011ec3e41d7031c07e"
    ok = (f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-linked-etag: \"{lfs}\"\r\n"
          f"x-xet-hash: {ident}\r\nlocation: https://cdn/x\r\n\r\n"
          f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 206\r\netag: \"{ident}\"\r\n"
          f"content-range: bytes 100-199/1000\r\n\r\n")
    asm_p.check_headers(ok, 100, 199, 1000, {ident, lfs})
    print("ok   accepts proxied 302 -> 206 header chain")
    expect_fail("HTTP 200", lambda: asm_p.check_headers(ok.replace("HTTP/2 206", "HTTP/2 200"), 100, 199, 1000, {ident}))
    expect_fail("wrong range", lambda: asm_p.check_headers(ok, 100, 198, 1000, {ident}))
    expect_fail("wrong total", lambda: asm_p.check_headers(ok, 100, 199, 999, {ident}))
    expect_fail("wrong identity", lambda: asm_p.check_headers(ok, 100, 199, 1000, {"0" * 64}))
    print("selftest passed")


if __name__ == "__main__":
    main()
