#!/usr/bin/env python3
"""Self-test for well_h5.py and the trl_density.py validators (no network, no data).

Writes a tiny synthetic HDF5 file by hand with the structure the pinned
turbulent_radiative_layer_2D files use (superblock v2 + lookup3 checksum, v1
object headers, symbol-table groups, contiguous F32LE /t0_fields/density,
/t0_fields/pressure and /t1_fields/velocity, the /dimensions time/x/y vectors
and /scalars/tcool inside the dims range, int64 n_trajectories /
n_spatial_dims and float64 tcool root attributes) on a NON-square grid (so an
x/y transposition would be caught), checks that the layout validator accepts
it and re-derives the density address and frame offsets, and that it rejects
targeted corruptions. Also exercises the selection plan on the pinned
sources, the frame checks, the scope and mode floors, the anomaly
near-duplicate rule (both fingerprint implementations) and the HTTP-header
validator.
"""

from __future__ import annotations

import math
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trl_density as td  # noqa: E402
from well_h5 import H5T_IEEE_F32LE, H5T_IEEE_F64LE, UNDEF, lookup3  # noqa: E402

NTRAJ, NT, NX, NY = 2, 5, 4, 6
DIMS_START = 4096
RHO_ADDRESS = 8192
TCOOL = 0.32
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


def rval(tr: int, st: int, c: int) -> float:
    return 1.0 + tr * 10.0 + st * 1.0 + c * 0.01


def synthetic(corrupt: str = "") -> tuple[bytes, dict]:
    snap = NX * NY
    field_size = NTRAJ * NT * snap * 4
    p_address = RHO_ADDRESS + field_size
    v_address = p_address + field_size
    file_size = v_address + 2 * field_size
    w = Writer(file_size)
    time = [td.f32(td.DT_SAVE * i) for i in range(NT)]
    if corrupt == "time_grid":
        time[2] = 3.5
    x = [-0.5 + i / (NX - 1) for i in range(NX)]
    y = [-1.0 + 3.0 * i / (NY - 1) for i in range(NY)]
    if corrupt == "y_extent":
        y = [-1.0 + 2.0 * i / (NY - 1) for i in range(NY)]
    tcool_scalar = TCOOL if corrupt != "scalar_tcool" else 0.56
    blobs = {}
    cursor = DIMS_START
    for name, values in (("time", time), ("x", x), ("y", y), ("tcool", [tcool_scalar])):
        raw = struct.pack(f"<{len(values)}f", *values)
        w.buf[cursor : cursor + len(raw)] = raw
        blobs[name] = (cursor, len(raw), len(values))
        cursor += len(raw)
    dims_end = cursor - 1
    vals = [rval(tr, st, c) for tr in range(NTRAJ) for st in range(NT) for c in range(snap)]
    w.buf[RHO_ADDRESS : RHO_ADDRESS + field_size] = struct.pack(f"<{len(vals)}f", *vals)

    r_extra, r_dtype, r_layout, r_addr, r_dims = [], H5T_IEEE_F32LE, None, RHO_ADDRESS, (NTRAJ, NT, NX, NY)
    if corrupt == "filter":
        r_extra = [message(0x000B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<I4x", 4))]
    if corrupt == "dtype":
        r_dtype = H5T_IEEE_F64LE
    if corrupt == "chunked":
        r_layout = struct.pack("<BBBQ", 3, 2, 5, UNDEF) + struct.pack("<5I", 1, 1, NX, NY, 4)
    if corrupt == "address":
        r_addr = RHO_ADDRESS + 8
    if corrupt == "shape":
        r_dims = (NTRAJ, NT + 1, NX, NY)
    if corrupt == "transposed":
        r_dims = (NTRAJ, NT, NY, NX)
    rho_id = w.dataset(r_dims, r_addr, field_size, r_dtype, r_extra, r_layout)
    p_addr = p_address if corrupt != "overlap" else RHO_ADDRESS
    p_id = w.dataset((NTRAJ, NT, NX, NY), p_addr, field_size)
    v_dims = (NTRAJ, NT, NX, NY, 2) if corrupt != "v_shape" else (NTRAJ, NT, NX, NY, 3)
    v_size = 2 * field_size if corrupt != "v_shape" else 3 * field_size
    v_id = w.dataset(v_dims, v_address, v_size)
    vec = {name: w.dataset((count,), addr, size) for name, (addr, size, count) in blobs.items()
           if name in ("time", "x", "y")}
    sca = {"tcool": w.dataset((), blobs["tcool"][0], blobs["tcool"][1])}
    t0_children = {"density": rho_id, "pressure": p_id}
    if corrupt == "no_pressure":
        t0_children = {"density": rho_id}
    t0 = w.group(t0_children)
    t1 = w.group({"velocity": v_id})
    dims_group = w.group(vec)
    scalars_group = w.group(sca)
    n_traj = NTRAJ if corrupt != "n_traj" else NTRAJ + 1
    tcool_attr = TCOOL if corrupt != "tcool_attr" else 1.0
    root = w.group({"t0_fields": t0, "t1_fields": t1, "dimensions": dims_group, "scalars": scalars_group},
                   extra=[message(0x000C, attribute("n_spatial_dims", H5T_STD_I64LE, struct.pack("<q", 2))),
                          message(0x000C, attribute("n_trajectories", H5T_STD_I64LE, struct.pack("<q", n_traj))),
                          message(0x000C, attribute("tcool", H5T_IEEE_F64LE, struct.pack("<d", tcool_attr)))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, file_size, root)
    checksum = lookup3(sb)
    if corrupt == "checksum":
        checksum ^= 1
    w.buf[0:48] = sb + struct.pack("<I", checksum)
    expected = dict(td.EXPECTED)
    expected.update({
        "file_size": file_size,
        "head_range": (0, DIMS_START - 1),
        "dims_range": (DIMS_START, dims_end),
        "field_address": RHO_ADDRESS,
        "grid": (NX, NY),
        "n_time": NT,
        "n_traj": NTRAJ,
        "tcool": TCOOL,
    })
    return bytes(w.buf), expected


def run_layout(data: bytes, expected: dict) -> dict:
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    return td.inspect_head(data[h0 : h1 + 1], data[d0 : d1 + 1], expected)


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (td.RecipeError, ValueError) as exc:
        print(f"ok   rejects {label}: {str(exc)[:90]}")
        return
    raise SystemExit(f"FAIL: {label} was accepted")


def pack(vals) -> bytes:
    return struct.pack(f"<{len(vals)}f", *vals)


def layer_field(seed: int | None, amp: float, width: float = 0.08, shift: float = 0.0) -> list[float]:
    """Two-phase layer on the real grid: rho = 100 at y < 0.5 (cold), 1 above
    (hot), tanh transition, times exp(perturbation) with seeded modes."""
    modes = []
    if seed is not None:
        r = random.Random(seed)
        modes = [(r.randint(1, 8), r.randint(1, 24), r.uniform(0, 6.283), r.uniform(-1, 1)) for _ in range(12)]
    out = []
    for i in range(td.NX):
        for j in range(td.NY):
            yy = -1.0 + 3.0 * j / (td.NY - 1)
            base = math.log(100.0) * 0.5 * (1.0 - math.tanh((yy - 0.5 - shift) / width))
            pert = sum(a * math.sin(2 * math.pi * (kx * i / td.NX + ky * j / td.NY) + ph) for kx, ky, ph, a in modes)
            out.append(math.exp(base + amp * pert))
    return out


def block_raw_corr(a: list[float], b: list[float]) -> float:
    """Pearson correlation of plain 8 x 8 block means of rho (no anomaly)."""
    def fp(v):
        by = td.NY // 8
        acc = [0.0] * ((td.NX // 8) * by)
        for i in range(td.NX):
            for j in range(td.NY):
                acc[(i // 8) * by + j // 8] += v[i * td.NY + j]
        m = sum(acc) / len(acc)
        c = [x - m for x in acc]
        n = math.sqrt(sum(x * x for x in c))
        return [x / n for x in c]
    return sum(x * y for x, y in zip(fp(a), fp(b)))


def main() -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    print("ok   lookup3 reference vectors")

    data, expected = synthetic()
    layout = run_layout(data, expected)
    assert layout["field_address"] == RHO_ADDRESS and layout["field_shape"] == [NTRAJ, NT, NX, NY]
    assert layout["tcool"] == TCOOL and len(layout["time"]) == NT
    snap = NX * NY
    for tr, st in ((0, 0), (1, 3), (1, 4)):
        off = td.frame_offset(layout, tr, st)
        vals = struct.unpack(f"<{snap}f", data[off : off + snap * 4])
        assert vals[0] == td.f32(rval(tr, st, 0)) and vals[-1] == td.f32(rval(tr, st, snap - 1))
        assert vals[NY] == td.f32(rval(tr, st, NY))  # first value of the second x row
    print(f"ok   synthetic layout parsed, density at {layout['field_address']}, frame offsets decode the right slabs")
    for corrupt in ("checksum", "filter", "dtype", "chunked", "address", "shape", "transposed", "time_grid",
                    "y_extent", "n_traj", "overlap", "v_shape", "tcool_attr", "scalar_tcool", "no_pressure"):
        bad, exp = synthetic(corrupt)
        expect_fail(corrupt, lambda: run_layout(bad, exp))
    wrong = dict(expected, tcool=0.18)
    expect_fail("file-name tcool mismatch", lambda: run_layout(data, wrong))
    expect_fail("truncated head", lambda: td.inspect_head(data[:100], data[DIMS_START:expected["dims_range"][1] + 1],
                                                          expected))
    expect_fail("frame index out of range", lambda: td.frame_offset(layout, 0, NT))
    expect_fail("trajectory index out of range", lambda: td.frame_offset(layout, NTRAJ, 0))

    # selection plan on the pinned sources
    sources = td.load_sources(Path(__file__).resolve().parent.parent / "sources.tsv")
    assert len(sources) == 9 and [s["tcool_label"] for s in sources] == list(td.TCOOLS)
    assert td.time_steps(0, 0) == [1, 11, 21, 31, 41, 51, 61, 71, 81, 91]
    assert td.time_steps(0, 1) == [2, 12, 22, 32, 42, 52, 62, 72, 82, 92]
    assert td.time_steps(3, 0) == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert td.time_steps(3, 1) == td.time_steps(0, 0)
    for k in range(td.N_TRAJ):
        offsets = [td.time_steps(i, k)[0] for i in range(9)]
        assert len(set(offsets)) == 9, (k, offsets)  # one seed never repeats a step across t_cool files
    real = {"field_address": td.EXPECTED["field_address"]}
    total, steps = 0, set()
    for s in sources:
        lay = dict(real, field_shape=[td.N_TRAJ, td.NT, td.NX, td.NY])
        plan = td.fetch_plan(lay, s["file_index"])
        assert len(plan) == 10 * td.N_TRAJ
        assert len({p[2] for p in plan}) == len(plan) and len({p[4] for p in plan}) == len(plan)
        total += len(plan)
        steps |= {p[1] for p in plan}
    assert total == 720 and min(steps) == 1 and max(steps) == 100 and len(steps) == 100
    lay = dict(real, field_shape=[8, 101, 128, 384])
    assert td.frame_offset(lay, 2, 40) == 16_777_216 + (2 * 101 + 40) * 49_152 * 4
    print(f"ok   plan: 72 trajectories x 10 steps = {total} frames, steps 1..100 ({len(steps)} distinct)")

    # frame checks, scope / mode floors on full-size frames
    n = td.FRAME_VALUES
    live = layer_field(1, 0.05)
    raw = pack(live)
    s = td.frame_stats(raw)
    assert s["max"] == max(map(td.f32, live)) and s["min"] == min(map(td.f32, live))
    assert s["distinct_values"] >= td.MIN_DISTINCT and td.in_scope(s)
    assert abs(s["hot_fraction_rho_lt_3"] + s["cold_fraction_rho_gt_30"] + s["mixed_fraction"] - 1.0) < 1e-5
    td.check_emitted(s)
    quantized = [round(v, 0) + 0.5 for v in live]
    sq = td.frame_stats(pack(quantized))
    assert not td.in_scope(sq)
    expect_fail("emitting a low-distinct frame", lambda: td.check_emitted(sq))
    moded = [50.0] * 1000 + live[1000:]
    sm = td.frame_stats(pack(moded))
    assert td.in_scope(sm)
    expect_fail("modal value over 1%", lambda: td.check_emitted(sm))
    expect_fail("constant frame", lambda: td.check_frame(pack([1.0] * n)))
    for label, vals in (("nan", [math.nan] + live[1:]), ("inf", [math.inf] + live[1:]),
                        ("value 0", [0.0] + live[1:]), ("negative value", [-0.5] + live[1:]),
                        ("value 5000", [5000.0] + live[1:]), ("no cold phase", [min(v, 20.0) for v in live]),
                        ("no hot phase", [max(v, 5.0) for v in live])):
        bad = pack(vals)
        expect_fail(label, lambda bad=bad: td.check_frame(bad))
    expect_fail("short frame", lambda: td.check_frame(raw[:-4]))
    print("ok   frame stats, scope / mode floors and plausibility checks")

    # anomaly near-duplicate rule
    fp = td.fingerprint(raw)
    assert len(fp) == 16 * 48
    by = 48
    for j in range(by):  # every block column of the anomaly has zero x-mean
        assert abs(math.fsum(fp[i * by + j] for i in range(16))) < 1e-9
    base_fp = td.normalize_fp(fp)
    ind_base = td.independent_fingerprint(raw)
    assert max(abs(a - b) for a, b in zip(base_fp, ind_base)) < 1e-9
    assert abs(td.corr(base_fp, base_fp) - 1.0) < 1e-12
    assert td.normalize_fp(td.fingerprint(pack(layer_field(None, 0.0)))) is None  # pure profile -> degenerate
    # same seed (same turbulent pattern) on a thicker, shifted layer: near-copy
    shifted = layer_field(1, 0.05, width=0.12, shift=0.05)
    c_shift = td.corr(base_fp, td.normalize_fp(td.fingerprint(pack(shifted))))
    assert c_shift >= td.NEAR_DUP_CORR, c_shift
    # same seed, 2x amplitude: log-anomaly scales, correlation unchanged
    c_amp = td.corr(base_fp, td.normalize_fp(td.fingerprint(pack(layer_field(1, 0.10)))))
    assert c_amp >= td.NEAR_DUP_CORR, c_amp
    # independent seed: kept, although the raw block correlation is ~1 (shared layering)
    other = layer_field(2, 0.05)
    c_ind = td.corr(base_fp, td.normalize_fp(td.fingerprint(pack(other))))
    c_raw = block_raw_corr(live, other)
    assert c_ind < 0.5 and c_raw > td.NEAR_DUP_CORR, (c_ind, c_raw)
    ind_other = td.independent_fingerprint(pack(other))
    assert abs(td.corr(ind_base, ind_other) - c_ind) < 1e-9
    print(f"ok   near-duplicate rule: shifted-layer same-seed copy {c_shift:.4f} and 2x-amplitude copy "
          f"{c_amp:.4f} dropped; independent seed {c_ind:.3f} kept (raw block corr {c_raw:.4f}); "
          f"both fingerprint implementations agree")

    ident = "e7ff3bbc098517c3282ab120f3e796b8f5ff2b478a5786fbdb58182f76520496"
    lfs = "4ea15b3238bc1389411d0fd9a425216df3fe1756e2e98330e1ccd5976734a7bb"
    ok = (f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-linked-etag: \"{lfs}\"\r\n"
          f"x-xet-hash: {ident}\r\nlocation: https://cdn/x\r\n\r\n"
          f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 206\r\netag: \"{ident}\"\r\n"
          f"content-range: bytes 100-199/1000\r\n\r\n")
    td.check_headers(ok, 100, 199, 1000, {ident, lfs})
    print("ok   accepts proxied 302 -> 206 header chain")
    expect_fail("HTTP 200", lambda: td.check_headers(ok.replace("HTTP/2 206", "HTTP/2 200"), 100, 199, 1000, {ident}))
    expect_fail("wrong range", lambda: td.check_headers(ok, 100, 198, 1000, {ident}))
    expect_fail("wrong total", lambda: td.check_headers(ok, 100, 199, 999, {ident}))
    expect_fail("wrong identity", lambda: td.check_headers(ok, 100, 199, 1000, {"0" * 64}))
    print("selftest passed")


if __name__ == "__main__":
    main()
