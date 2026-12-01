#!/usr/bin/env python3
"""Self-test for well_h5.py and the am_c.py validators (no network, no data).

Writes a tiny synthetic HDF5 file by hand with the structure the pinned
active_matter files use (superblock v2 + lookup3 checksum, v1 object headers,
symbol-table groups, contiguous F32LE /t0_fields/concentration,
/t1_fields/velocity, /t2_fields/D and /t2_fields/E, the /dimensions time/x/y
vectors and /scalars L/alpha/zeta inside the dims range, int64
n_trajectories / n_spatial_dims and float64 zeta / alpha / L root
attributes), checks that the layout validator accepts it and re-derives the
concentration address and frame offsets, and that it rejects targeted
corruptions. Also exercises the selection plan on the pinned sources, the
frame checks, the scope, mode and near-duplicate rules, and the HTTP-header
validator.
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import am_c  # noqa: E402
from well_h5 import H5T_IEEE_F32LE, H5T_IEEE_F64LE, UNDEF, lookup3  # noqa: E402

NTRAJ, NT, NX, NY = 2, 5, 4, 4
DIMS_START = 4096
C_ADDRESS = 8192
ZETA, ALPHA = 7.0, -3.0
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


def cval(tr: int, st: int, c: int) -> float:
    return 1.0 + (tr * 1000 + st * 100 + c) * 1e-6


def synthetic(corrupt: str = "") -> tuple[bytes, dict]:
    snap = NX * NY
    field_size = NTRAJ * NT * snap * 4
    v_address = C_ADDRESS + field_size
    d_address = v_address + 2 * field_size
    e_address = d_address + 4 * field_size
    file_size = e_address + 4 * field_size
    w = Writer(file_size)
    time = [0.25 * i for i in range(NT)]
    if corrupt == "time_grid":
        time[2] = 0.6
    x = [10.0 * i / (NX - 1) for i in range(NX)]
    y = [10.0 * i / (NY - 1) for i in range(NY)]
    if corrupt == "x_extent":
        x = [1.0 * i / (NX - 1) for i in range(NX)]
    scal = {"L": 10.0, "alpha": ALPHA, "zeta": ZETA}
    if corrupt == "scalar_alpha":
        scal["alpha"] = -4.0
    blobs = {}
    cursor = DIMS_START
    for name, values in (("time", time), ("x", x), ("y", y), ("L", [scal["L"]]), ("alpha", [scal["alpha"]]),
                         ("zeta", [scal["zeta"]])):
        raw = struct.pack(f"<{len(values)}f", *values)
        w.buf[cursor : cursor + len(raw)] = raw
        blobs[name] = (cursor, len(raw), len(values))
        cursor += len(raw)
    dims_end = cursor - 1
    c_vals = [cval(tr, st, c) for tr in range(NTRAJ) for st in range(NT) for c in range(snap)]
    w.buf[C_ADDRESS : C_ADDRESS + field_size] = struct.pack(f"<{len(c_vals)}f", *c_vals)

    c_extra, c_dtype, c_layout, c_addr, c_dims = [], H5T_IEEE_F32LE, None, C_ADDRESS, (NTRAJ, NT, NX, NY)
    if corrupt == "filter":
        c_extra = [message(0x000B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<I4x", 4))]
    if corrupt == "dtype":
        c_dtype = H5T_IEEE_F64LE
    if corrupt == "chunked":
        c_layout = struct.pack("<BBBQ", 3, 2, 5, UNDEF) + struct.pack("<5I", 1, 1, NX, NY, 4)
    if corrupt == "address":
        c_addr = C_ADDRESS + 8
    if corrupt == "shape":
        c_dims = (NTRAJ, NT + 1, NX, NY)
    c_id = w.dataset(c_dims, c_addr, field_size, c_dtype, c_extra, c_layout)
    v_addr = v_address if corrupt != "overlap" else C_ADDRESS
    v_id = w.dataset((NTRAJ, NT, NX, NY, 2), v_addr, 2 * field_size)
    d_id = w.dataset((NTRAJ, NT, NX, NY, 2, 2), d_address, 4 * field_size)
    e_dims = (NTRAJ, NT, NX, NY, 2, 2) if corrupt != "e_shape" else (NTRAJ, NT, NX, NY, 3)
    e_size = 4 * field_size if corrupt != "e_shape" else 3 * field_size
    e_id = w.dataset(e_dims, e_address, e_size)
    vec = {name: w.dataset((count,), addr, size) for name, (addr, size, count) in blobs.items()
           if name in ("time", "x", "y")}
    sca = {name: w.dataset((), addr, size) for name, (addr, size, _) in blobs.items()
           if name in ("L", "alpha", "zeta")}
    t0 = w.group({"concentration": c_id})
    t1 = w.group({"velocity": v_id})
    t2 = w.group({"D": d_id, "E": e_id})
    dims_group = w.group(vec)
    scalars_group = w.group(sca)
    n_traj = NTRAJ if corrupt != "n_traj" else NTRAJ + 1
    zeta_attr = ZETA if corrupt != "zeta_attr" else 9.0
    root = w.group({"t0_fields": t0, "t1_fields": t1, "t2_fields": t2, "dimensions": dims_group,
                    "scalars": scalars_group},
                   extra=[message(0x000C, attribute("n_spatial_dims", H5T_STD_I64LE, struct.pack("<q", 2))),
                          message(0x000C, attribute("n_trajectories", H5T_STD_I64LE, struct.pack("<q", n_traj))),
                          message(0x000C, attribute("L", H5T_IEEE_F64LE, struct.pack("<d", 10.0))),
                          message(0x000C, attribute("alpha", H5T_IEEE_F64LE, struct.pack("<d", ALPHA))),
                          message(0x000C, attribute("zeta", H5T_IEEE_F64LE, struct.pack("<d", zeta_attr)))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, file_size, root)
    checksum = lookup3(sb)
    if corrupt == "checksum":
        checksum ^= 1
    w.buf[0:48] = sb + struct.pack("<I", checksum)
    expected = dict(am_c.EXPECTED)
    expected.update({
        "file_size": file_size,
        "head_range": (0, DIMS_START - 1),
        "dims_range": (DIMS_START, dims_end),
        "field_address": C_ADDRESS,
        "grid": (NX, NY),
        "n_time": NT,
        "n_traj": NTRAJ,
        "zeta": ZETA,
        "alpha": ALPHA,
    })
    return bytes(w.buf), expected


def run_layout(data: bytes, expected: dict) -> dict:
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    return am_c.inspect_head(data[h0 : h1 + 1], data[d0 : d1 + 1], expected)


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (am_c.RecipeError, ValueError) as exc:
        print(f"ok   rejects {label}: {str(exc)[:90]}")
        return
    raise SystemExit(f"FAIL: {label} was accepted")


def f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def pack(vals) -> bytes:
    return struct.pack(f"<{len(vals)}f", *vals)


def main() -> None:
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    print("ok   lookup3 reference vectors")

    data, expected = synthetic()
    layout = run_layout(data, expected)
    assert layout["field_address"] == C_ADDRESS and layout["field_shape"] == [NTRAJ, NT, NX, NY]
    assert layout["time"] == [0.25 * i for i in range(NT)] and layout["zeta"] == ZETA
    snap = NX * NY
    for tr, st in ((0, 0), (1, 3), (1, 4)):
        off = am_c.frame_offset(layout, tr, st)
        vals = struct.unpack(f"<{snap}f", data[off : off + snap * 4])
        assert vals[0] == f32(cval(tr, st, 0)) and vals[-1] == f32(cval(tr, st, snap - 1))
    print(f"ok   synthetic layout parsed, concentration at {layout['field_address']}, frame offsets decode the right slabs")
    for corrupt in ("checksum", "filter", "dtype", "chunked", "address", "shape", "time_grid", "x_extent",
                    "n_traj", "overlap", "e_shape", "zeta_attr", "scalar_alpha"):
        bad, exp = synthetic(corrupt)
        expect_fail(corrupt, lambda: run_layout(bad, exp))
    wrong = dict(expected, alpha=-2.0)
    expect_fail("file-name alpha mismatch", lambda: run_layout(data, wrong))
    expect_fail("truncated head", lambda: am_c.inspect_head(data[:100], data[DIMS_START:expected["dims_range"][1] + 1],
                                                            expected))
    expect_fail("frame index out of range", lambda: am_c.frame_offset(layout, 0, NT))
    expect_fail("trajectory index out of range", lambda: am_c.frame_offset(layout, NTRAJ, 0))

    # selection plan on the pinned sources
    sources = am_c.load_sources(Path(__file__).resolve().parent.parent / "sources.tsv")
    assert len(sources) == 45 and sum(s["n_trajectories"] for s in sources) == am_c.TOTAL_TRAJECTORIES
    assert am_c.time_steps(0, 0) == [10, 22, 34, 46, 58, 70] and am_c.time_steps(0, 1) == [12, 24, 36, 48, 60, 72]
    assert am_c.time_steps(5, 0) == [20, 32, 44, 56, 68, 80] and am_c.time_steps(4, 2) == [10, 22, 34, 46, 58, 70]
    real = {"field_address": am_c.EXPECTED["field_address"]}
    total = 0
    steps = set()
    for s in sources:
        lay = dict(real, field_shape=[s["n_trajectories"], am_c.NT, am_c.NX, am_c.NY])
        plan = am_c.fetch_plan(lay, s["file_index"])
        assert len(plan) == 6 * s["n_trajectories"]
        assert len({p[2] for p in plan}) == len(plan) and len({p[4] for p in plan}) == len(plan)
        total += len(plan)
        steps |= {p[1] for p in plan}
    assert total == 1050 and min(steps) == 10 and max(steps) == 80 and len(steps) == 36
    lay = dict(real, field_shape=[3, 81, 256, 256])
    assert am_c.frame_offset(lay, 2, 40) == 16_777_216 + (2 * 81 + 40) * 262_144
    print(f"ok   plan: 175 trajectories x 6 steps = {total} frames, steps 10..80 ({len(steps)} distinct)")

    # frame checks, scope / mode / near-duplicate rules on full-size frames
    n = am_c.FRAME_VALUES
    live = [1.0 + 1e-3 * math.sin(0.001 * i) * math.cos(0.0007 * i) for i in range(n)]
    raw = pack(live)
    s = am_c.frame_stats(raw)
    assert s["max"] == max(map(f32, live)) and s["min"] == min(map(f32, live))
    assert s["distinct_values"] >= am_c.MIN_DISTINCT and am_c.in_scope(s)
    am_c.check_emitted(s)
    quantized = [1.0 + round((v - 1.0) * 2e6) / 2e6 for v in live]  # ~4,000 levels
    sq = am_c.frame_stats(pack(quantized))
    assert sq["distinct_values"] < am_c.MIN_DISTINCT and not am_c.in_scope(sq)
    expect_fail("emitting a low-distinct frame", lambda: am_c.check_emitted(sq))
    ones = [1.0] * 1000 + live[1000:]
    so = am_c.frame_stats(pack(ones))
    assert so["ones_count"] >= 1000 and not am_c.in_scope(so)
    moded = [1.000123] * 1000 + live[1000:]
    sm = am_c.frame_stats(pack(moded))
    assert am_c.in_scope(sm)
    expect_fail("modal value over 1%", lambda: am_c.check_emitted(sm))
    expect_fail("constant frame", lambda: am_c.check_frame(pack([1.0] * n)))
    for label, vals in (("nan", [math.nan] + live[1:]), ("inf", [math.inf] + live[1:]),
                        ("value 2.5", [2.5] + live[1:]), ("value 0", [0.0] + live[1:]),
                        ("negative value", [-0.5] + live[1:]), ("mean off 1", [v + 0.01 for v in live])):
        bad = pack(vals)
        expect_fail(label, lambda bad=bad: am_c.check_frame(bad))
    expect_fail("short frame", lambda: am_c.check_frame(raw[:-4]))
    fp = am_c.fingerprint(raw)
    assert len(fp) == 32 * 32
    blk = [sum(f32(live[r * 256 + j]) for r in range(8) for j in range(8)) / 64 - 1.0]
    assert abs(fp[0] - blk[0]) < 1e-9
    nfp = am_c.normalize_fp(fp)
    assert abs(am_c.corr(nfp, nfp) - 1.0) < 1e-12 and abs(math.fsum(nfp)) < 1e-9
    assert am_c.normalize_fp([0.25] * 1024) is None  # constant block means -> degenerate
    print("ok   frame stats, scope / mode floors and plausibility checks")

    # scale-invariant near-duplicate rule on a synthetic 2-D field
    import random
    rng = random.Random(12345)

    def smooth_field(seed: int, amp: float) -> list[float]:
        r = random.Random(seed)
        modes = [(r.randint(1, 6), r.randint(1, 6), r.uniform(0, 6.283), r.uniform(-1, 1)) for _ in range(8)]
        return [1.0 + amp * sum(a * math.sin(2 * math.pi * (kx * x + ky * y) / 256 + ph) for kx, ky, ph, a in modes)
                for x in range(256) for y in range(256)]

    base = smooth_field(1, 1e-3)
    nb = am_c.normalize_fp(am_c.fingerprint(pack(base)))
    scaled = [1.0 + 0.5 * (v - 1.0) for v in base]
    ns = am_c.normalize_fp(am_c.fingerprint(pack(scaled)))
    c_scaled = am_c.corr(nb, ns)
    assert c_scaled >= am_c.NEAR_DUP_CORR, c_scaled
    flipped = [1.0 - (v - 1.0) for v in base]
    c_flip = am_c.corr(nb, am_c.normalize_fp(am_c.fingerprint(pack(flipped))))
    assert c_flip < am_c.NEAR_DUP_CORR, c_flip
    indep = smooth_field(2, 1e-3)
    c_indep = am_c.corr(nb, am_c.normalize_fp(am_c.fingerprint(pack(indep))))
    assert c_indep < am_c.NEAR_DUP_CORR, c_indep
    noise = [1.0 + rng.gauss(0.0, 1e-3) for _ in range(n)]
    c_noise = am_c.corr(nb, am_c.normalize_fp(am_c.fingerprint(pack(noise))))
    assert c_noise < am_c.NEAR_DUP_CORR, c_noise
    noisy_copy = [v + rng.gauss(0.0, 1e-5) for v in scaled]
    c_noisy = am_c.corr(nb, am_c.normalize_fp(am_c.fingerprint(pack(noisy_copy))))
    assert c_noisy >= am_c.NEAR_DUP_CORR, c_noisy
    print(f"ok   near-duplicate rule: 0.5x scaled copy corr {c_scaled:.6f} and noisy scaled copy "
          f"{c_noisy:.6f} dropped; sign flip {c_flip:.3f}, independent field {c_indep:.3f}, "
          f"random noise {c_noise:.3f} kept")

    ident = "e7ff3bbc098517c3282ab120f3e796b8f5ff2b478a5786fbdb58182f76520496"
    lfs = "4ea15b3238bc1389411d0fd9a425216df3fe1756e2e98330e1ccd5976734a7bb"
    ok = (f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-linked-etag: \"{lfs}\"\r\n"
          f"x-xet-hash: {ident}\r\nlocation: https://cdn/x\r\n\r\n"
          f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 206\r\netag: \"{ident}\"\r\n"
          f"content-range: bytes 100-199/1000\r\n\r\n")
    am_c.check_headers(ok, 100, 199, 1000, {ident, lfs})
    print("ok   accepts proxied 302 -> 206 header chain")
    expect_fail("HTTP 200", lambda: am_c.check_headers(ok.replace("HTTP/2 206", "HTTP/2 200"), 100, 199, 1000, {ident}))
    expect_fail("wrong range", lambda: am_c.check_headers(ok, 100, 198, 1000, {ident}))
    expect_fail("wrong total", lambda: am_c.check_headers(ok, 100, 199, 999, {ident}))
    expect_fail("wrong identity", lambda: am_c.check_headers(ok, 100, 199, 1000, {"0" * 64}))
    print("selftest passed")


if __name__ == "__main__":
    main()
