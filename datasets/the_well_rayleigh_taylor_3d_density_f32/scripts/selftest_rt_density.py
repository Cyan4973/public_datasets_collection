#!/usr/bin/env python3
"""Self-test for well_h5.py and the rt_density.py validators (no network, no data).

Writes a tiny synthetic HDF5 file by hand with the structure the pinned
rayleigh_taylor_instability_At_25.hdf5 uses (superblock v2 + lookup3 checksum,
v1 object headers, symbol-table groups, contiguous F32LE /t0_fields/density
(traj, t, x, y, z) and /t1_fields/velocity (..., 3), the /dimensions
time/x/y/z vectors, the /scalars/At scalar, root attributes At,
n_trajectories and n_spatial_dims), checks that the layout validator accepts
it and re-derives the density address and cube offsets from the parsed
header, and that it rejects targeted corruptions. Also exercises the plan,
the cube checks, the mixing-zone floor and the HTTP-header validator.
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rt_density as rt  # noqa: E402
from well_h5 import H5T_IEEE_F32LE, H5T_IEEE_F64LE, UNDEF, lookup3  # noqa: E402

NTRAJ, NT, NG = 2, 3, 4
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


def cube_value(tr: int, t: int, c: int) -> float:
    return 0.6 + 0.4 * ((tr * 1000 + t * 100 + c) % 997) / 997.0


def synthetic(corrupt: str = "") -> tuple[bytes, dict]:
    cube = NG ** 3
    dens_size = NTRAJ * NT * cube * 4
    vel_address = DENS_ADDRESS + dens_size
    vel_size = dens_size * 3
    file_size = vel_address + vel_size
    w = Writer(file_size)
    time = [rt.TIME_T_MAX * i / (NT - 1) for i in range(NT)]
    if corrupt == "time_order":
        time[1] = time[0]
    grid = [i / (NG - 1) for i in range(NG)]
    zgrid = list(grid)
    if corrupt == "z_extent":
        zgrid = [2.0 * g for g in grid]
    at_value = rt.ATWOOD if corrupt != "atwood" else 0.5
    blobs = {}
    cursor = DIMS_START
    for name, values, fmt in (("time", time, "f"), ("x", grid, "f"), ("y", grid, "f"), ("z", zgrid, "f"),
                              ("At", [at_value], "f")):
        raw = struct.pack(f"<{len(values)}{fmt}", *values)
        w.buf[cursor : cursor + len(raw)] = raw
        blobs[name] = (cursor, len(raw), len(values))
        cursor += len(raw)
    dims_end = cursor - 1
    vals = [cube_value(tr, t, c) for tr in range(NTRAJ) for t in range(NT) for c in range(cube)]
    w.buf[DENS_ADDRESS : DENS_ADDRESS + dens_size] = struct.pack(f"<{len(vals)}f", *vals)

    d_extra, d_dtype, d_layout, d_addr, d_dims = [], H5T_IEEE_F32LE, None, DENS_ADDRESS, (NTRAJ, NT, NG, NG, NG)
    if corrupt == "filter":
        d_extra = [message(0x000B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<I4x", 4))]
    if corrupt == "dtype":
        d_dtype = H5T_IEEE_F64LE
    if corrupt == "chunked":
        d_layout = struct.pack("<BBBQ", 3, 2, 6, UNDEF) + struct.pack("<6I", 1, 1, NG, NG, NG, 4)
    if corrupt == "address":
        d_addr = DENS_ADDRESS + 8
    if corrupt == "shape":
        d_dims = (NTRAJ, NT + 1, NG, NG, NG)
    d_id = w.dataset(d_dims, d_addr, dens_size, d_dtype, d_extra, d_layout)
    v_addr = vel_address if corrupt != "overlap" else DENS_ADDRESS + 4 * cube
    v_id = w.dataset((NTRAJ, NT, NG, NG, NG, 3), v_addr, vel_size)
    ds = {name: w.dataset((count,) if name != "At" else (), addr, size) for name, (addr, size, count) in blobs.items()}
    t0 = w.group({"density": d_id})
    t1 = w.group({"velocity": v_id})
    dims_group = w.group({k: ds[k] for k in ("time", "x", "y", "z")})
    scalars = w.group({"At": ds["At"]})
    n_traj = NTRAJ if corrupt != "n_traj" else NTRAJ + 1
    root = w.group({"t0_fields": t0, "t1_fields": t1, "dimensions": dims_group, "scalars": scalars},
                   extra=[message(0x000C, attribute("At", H5T_IEEE_F64LE, struct.pack("<d", rt.ATWOOD))),
                          message(0x000C, attribute("n_spatial_dims", H5T_STD_I64LE, struct.pack("<q", 3))),
                          message(0x000C, attribute("n_trajectories", H5T_STD_I64LE, struct.pack("<q", n_traj)))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, file_size, root)
    checksum = lookup3(sb)
    if corrupt == "checksum":
        checksum ^= 1
    w.buf[0:48] = sb + struct.pack("<I", checksum)
    expected = dict(rt.EXPECTED)
    expected.update({
        "file_size": file_size,
        "head_range": (0, DIMS_START - 1),
        "dims_range": (DIMS_START, dims_end),
        "density_shape": (NTRAJ, NT, NG, NG, NG),
        "velocity_shape": (NTRAJ, NT, NG, NG, NG, 3),
        "density_address": DENS_ADDRESS,
        "velocity_address": vel_address,
    })
    return bytes(w.buf), expected


def run_layout(data: bytes, expected: dict) -> dict:
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    return rt.inspect_head(data[h0 : h1 + 1], data[d0 : d1 + 1], expected)


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (rt.RecipeError, ValueError) as exc:
        print(f"ok   rejects {label}: {str(exc)[:90]}")
        return
    raise SystemExit(f"FAIL: {label} was accepted")


def f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def rt_cube(width: float, n: int = rt.N) -> bytes:
    """Synthetic RT-like cube: light 0.6 below, heavy 1.0 above, a tanh mixing
    zone of half-width `width` (in cells) around z = n/2 with an x/y-dependent
    displacement, and ulp-level noise on the plateaus."""
    vals = []
    for x in range(n):
        for y in range(n):
            shift = 6.0 * math.sin(2 * math.pi * x / n) * math.cos(2 * math.pi * y / n)
            for z in range(n):
                s = (z - n / 2 + shift) / width
                if s <= -3.0:
                    v = 0.6 + ((x + y + z) % 3 - 1) * 6e-8
                elif s >= 3.0:
                    v = 1.0 - ((x + y + z) % 2) * 6e-8
                else:
                    v = 0.8 + 0.2 * math.tanh(s) + 1e-4 * math.sin(x * 0.37 + y * 0.11 + z * 0.73)
                vals.append(v)
    return struct.pack(f"<{len(vals)}f", *vals)


def main() -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    print("ok   lookup3 reference vectors")

    data, expected = synthetic()
    layout = run_layout(data, expected)
    assert layout["density_address"] == DENS_ADDRESS and layout["density_shape"] == [NTRAJ, NT, NG, NG, NG]
    assert layout["density_layout_class"] == 1 and layout["density_filters"] == [] and layout["atwood"] == rt.ATWOOD
    cube = NG ** 3
    assert rt.cube_bytes(layout) == cube * 4
    for tr, t in ((0, 0), (1, 1), (1, 2)):
        off = rt.cube_offset(layout, tr, t)
        vals = struct.unpack(f"<{cube}f", data[off : off + cube * 4])
        assert vals[0] == f32(cube_value(tr, t, 0)) and vals[-1] == f32(cube_value(tr, t, cube - 1))
    print(f"ok   synthetic layout parsed, density at {layout['density_address']}, cube offsets decode the right cubes")
    for corrupt in ("checksum", "filter", "dtype", "chunked", "address", "shape", "time_order", "z_extent",
                    "atwood", "n_traj", "overlap"):
        bad, exp = synthetic(corrupt)
        expect_fail(corrupt, lambda: run_layout(bad, exp))
    expect_fail("truncated head", lambda: rt.inspect_head(data[:100], data[DIMS_START:expected["dims_range"][1] + 1],
                                                          expected))
    expect_fail("cube index out of range", lambda: rt.cube_offset(layout, 0, NT))
    expect_fail("trajectory out of range", lambda: rt.cube_offset(layout, NTRAJ, 0))
    expect_fail("chunked layout record", lambda: rt.cube_offset(dict(layout, density_layout_class=2), 0, 0))

    # plan on the real shape
    real = {"density_address": rt.EXPECTED["density_address"], "density_shape": list(rt.EXPECTED["density_shape"]),
            "density_layout_class": 1, "density_filters": []}
    plan = rt.fetch_plan(real)
    assert len(plan) == rt.EXPECTED_CUBES == 45
    assert plan[0][:4] == (0, 86, 16_777_216 + 86 * 8_388_608, 8_388_608)
    assert plan[-1][:3] == (8, 118, 16_777_216 + (8 * 119 + 118) * 8_388_608)
    assert all(p[2] + p[3] <= rt.EXPECTED["density_address"] + 9 * 119 * 8_388_608 for p in plan)
    print("ok   plan: 9 trajectories x t = 86, 94, 102, 110, 118, offsets 16777216 + (traj*119+t)*8388608")

    # cube checks and mixing floor on full-size cubes
    developed = rt_cube(width=20.0)
    s = rt.cube_stats(developed)
    assert s["light_plateau_values"] > 0 and s["heavy_plateau_values"] > 0
    assert 0.45 < s["mixing_fraction"] < 0.95, s["mixing_fraction"]
    assert s["top_layer_mean"] > s["bottom_layer_mean"]
    rt.check_cube(developed)
    rt.check_emitted(s)
    print(f"ok   developed synthetic cube: mixing {s['mixing_fraction']:.3f}, distinct {s['distinct_values']}")
    early = rt_cube(width=2.0)
    se = rt.cube_stats(early)
    assert se["mixing_fraction"] < rt.MIN_MIXING_FRACTION
    rt.check_cube(early)
    expect_fail("nearly two-valued early cube", lambda: rt.check_emitted(se))
    n3 = rt.N ** 3
    vals = list(struct.unpack(f"<{n3}f", developed))
    for label, bad in (("nan", [math.nan] + vals[1:]), ("inf", [math.inf] + vals[1:]),
                       ("density below 0.59", [0.5] + vals[1:]), ("density above 1.01", [1.2] + vals[1:])):
        raw = struct.pack(f"<{n3}f", *bad)
        expect_fail(label, lambda raw=raw: rt.check_cube(raw))
    expect_fail("constant cube", lambda: rt.check_cube(struct.pack("<f", 0.8) * n3))
    expect_fail("short cube", lambda: rt.check_cube(developed[:-4]))
    print("ok   cube plausibility checks and mixing-zone floor")

    ident = "087f5e3759c8ff69e0069d58e1985316ffdb826d14aab091e93fcdc6e96929ff"
    lfs = "93694c368e8bb7cec8bf4dc9524820981e4d02a4dc181a011ec3e41d7031c07e"
    ok = (f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-linked-etag: \"{lfs}\"\r\n"
          f"x-xet-hash: {ident}\r\nlocation: https://cdn/x\r\n\r\n"
          f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 206\r\netag: \"{ident}\"\r\n"
          f"content-range: bytes 100-199/1000\r\n\r\n")
    rt.check_headers(ok, 100, 199, 1000, {ident, lfs})
    print("ok   accepts proxied 302 -> 206 header chain")
    expect_fail("HTTP 200", lambda: rt.check_headers(ok.replace("HTTP/2 206", "HTTP/2 200"), 100, 199, 1000, {ident}))
    expect_fail("wrong range", lambda: rt.check_headers(ok, 100, 198, 1000, {ident}))
    expect_fail("wrong total", lambda: rt.check_headers(ok, 100, 199, 999, {ident}))
    expect_fail("wrong identity", lambda: rt.check_headers(ok, 100, 199, 1000, {"0" * 64}))
    print("selftest passed")


if __name__ == "__main__":
    main()
