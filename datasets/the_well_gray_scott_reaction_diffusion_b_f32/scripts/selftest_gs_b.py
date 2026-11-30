#!/usr/bin/env python3
"""Self-test for well_h5.py and the gs_b.py validators (no network, no data).

Writes a tiny synthetic HDF5 file by hand with the structure the pinned Gray-
Scott files use (superblock v2 + lookup3 checksum, v1 object headers,
symbol-table groups, contiguous F32LE /t0_fields/A and /t0_fields/B, the
/dimensions and /scalars vectors, float64 F/k and int64 n_trajectories root
attributes), checks that the layout validator accepts it and re-derives the B
address and snapshot offsets, and that it rejects targeted corruptions. Also
exercises the card stationary-list parser, the selection plan, the snapshot,
liveness and near-duplicate rules, and the HTTP-header validator.
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gs_b  # noqa: E402
from well_h5 import H5T_IEEE_F32LE, H5T_IEEE_F64LE, UNDEF, lookup3  # noqa: E402

NTRAJ, NT, NX, NY = 3, 5, 4, 4
DIMS_START = 4096
A_ADDRESS = 8192
F_VAL, K_VAL = 0.03, 0.062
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
    field_size = NTRAJ * NT * snap * 4
    b_address = A_ADDRESS + field_size
    file_size = b_address + field_size
    w = Writer(file_size)
    time = [10.0 * i for i in range(NT)]
    if corrupt == "time_order":
        time[2] = time[1]
    x = [-1.0 + 2.0 * i / (NX - 1) for i in range(NX)]
    y = [-1.0 + 2.0 * i / (NY - 1) for i in range(NY)]
    f_scalar = F_VAL if corrupt != "scalar_F" else 0.05
    blobs = {}
    cursor = DIMS_START
    for name, values in (("time", time), ("x", x), ("y", y), ("F", [f_scalar]), ("k", [K_VAL])):
        raw = struct.pack(f"<{len(values)}f", *values)
        w.buf[cursor : cursor + len(raw)] = raw
        blobs[name] = (cursor, len(raw), len(values))
        cursor += len(raw)
    dims_end = cursor - 1
    # A: 1 - small, B: distinct value per (traj, step, cell) = traj*1000 + step*100 + cell
    a_vals = [1.0 - 1e-4 * i for i in range(NTRAJ * NT * snap)]
    b_vals = [(tr * 1000 + st * 100 + c) * 1e-5 for tr in range(NTRAJ) for st in range(NT) for c in range(snap)]
    w.buf[A_ADDRESS : A_ADDRESS + field_size] = struct.pack(f"<{len(a_vals)}f", *a_vals)
    w.buf[b_address : b_address + field_size] = struct.pack(f"<{len(b_vals)}f", *b_vals)

    b_extra, b_dtype, b_layout, b_addr, b_dims = [], H5T_IEEE_F32LE, None, b_address, (NTRAJ, NT, NX, NY)
    if corrupt == "filter":
        b_extra = [message(0x000B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<I4x", 4))]
    if corrupt == "dtype":
        b_dtype = H5T_IEEE_F64LE
    if corrupt == "chunked":
        b_layout = struct.pack("<BBBQ", 3, 2, 5, UNDEF) + struct.pack("<5I", 1, 1, NX, NY, 4)
    if corrupt == "address":
        b_addr = b_address + 8
    if corrupt == "shape":
        b_dims = (NTRAJ, NT + 1, NX, NY)
    b_id = w.dataset(b_dims, b_addr, field_size, b_dtype, b_extra, b_layout)
    a_id = w.dataset((NTRAJ, NT, NX, NY), A_ADDRESS, field_size)
    ds = {name: w.dataset((count,) if name not in ("F", "k") else (), addr, size)
          for name, (addr, size, count) in blobs.items()}
    t0 = w.group({"A": a_id, "B": b_id})
    dims_group = w.group({k: ds[k] for k in ("time", "x", "y")})
    scalars = w.group({k: ds[k] for k in ("F", "k")})
    n_traj = NTRAJ if corrupt != "n_traj" else NTRAJ + 1
    root = w.group({"t0_fields": t0, "dimensions": dims_group, "scalars": scalars},
                   extra=[message(0x000C, attribute("F", H5T_IEEE_F64LE, struct.pack("<d", F_VAL))),
                          message(0x000C, attribute("k", H5T_IEEE_F64LE, struct.pack("<d", K_VAL))),
                          message(0x000C, attribute("n_trajectories", H5T_STD_I64LE, struct.pack("<q", n_traj)))])
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, file_size, root)
    checksum = lookup3(sb)
    if corrupt == "checksum":
        checksum ^= 1
    w.buf[0:48] = sb + struct.pack("<I", checksum)
    expected = {
        "file_size": file_size,
        "head_range": (0, DIMS_START - 1),
        "dims_range": (DIMS_START, dims_end),
        "field_path": "/t0_fields/B",
        "other_field_path": "/t0_fields/A",
        "field_shape": (NTRAJ, NT, NX, NY),
        "field_address": b_address,
        "other_field_address": A_ADDRESS,
        "grid": (NX, NY),
        "n_time": NT,
        "n_traj": NTRAJ,
        "time_step": 10.0,
    }
    return bytes(w.buf), expected


def run_layout(data: bytes, expected: dict, F: float = F_VAL, k: float = K_VAL) -> dict:
    h0, h1 = expected["head_range"]
    d0, d1 = expected["dims_range"]
    return gs_b.inspect_head(data[h0 : h1 + 1], data[d0 : d1 + 1], F, k, expected)


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (gs_b.RecipeError, ValueError) as exc:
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
    assert layout["field_address"] == expected["field_address"]
    assert layout["field_shape"] == [NTRAJ, NT, NX, NY] and layout["F"] == F_VAL and layout["k"] == K_VAL
    snap = NX * NY
    for tr, st in ((0, 0), (1, 3), (2, 4)):
        off = gs_b.snapshot_offset(layout, tr, st)
        vals = struct.unpack(f"<{snap}f", data[off : off + snap * 4])
        assert vals[0] == f32((tr * 1000 + st * 100) * 1e-5) and vals[-1] == f32((tr * 1000 + st * 100 + snap - 1) * 1e-5)
    print(f"ok   synthetic layout parsed, B at {layout['field_address']}, snapshot offsets decode the right slabs")
    for corrupt in ("checksum", "filter", "dtype", "chunked", "address", "shape", "time_order", "scalar_F", "n_traj"):
        bad, exp = synthetic(corrupt)
        expect_fail(corrupt, lambda: run_layout(bad, exp))
    expect_fail("wrong regime parameters", lambda: run_layout(data, expected, F=0.029))
    expect_fail("truncated head", lambda: gs_b.inspect_head(data[:100], data[DIMS_START:expected["dims_range"][1] + 1],
                                                            F_VAL, K_VAL, expected))
    expect_fail("snapshot index out of range", lambda: gs_b.snapshot_offset(layout, 0, NT))

    # card stationary-list parser and selection plan
    sources = [{"regime": r, "F_value": f, "k_value": k} for r, f, k in
               (("bubbles", 0.098, 0.057), ("gliders", 0.014, 0.054), ("maze", 0.029, 0.057),
                ("spirals", 0.018, 0.051), ("spots", 0.03, 0.062), ("worms", 0.058, 0.065))]
    glid = list(range(88, 158))  # 70 entries
    card = ("- Validation set:\n    - \\\\(f=0.014, k=0.054\\\\) :\n        - Trajectory 7, time = 123\n"
            "- Training set:\n    - \\\\(f=0.014,k=0.054\\\\) :\n"
            + "".join(f"        - Trajectory {t}, time = 125\n" for t in glid)
            + "    - \\\\(f=0.018,k=0.051\\\\):\n"
            + "".join(f"        - Trajectory {t}, time = 109\n" for t in (97, 134, 147, 153))
            + "- Test set:\n    - \\\\(f=0.014,k=0.054\\\\):\n        - Trajectory 12, time = 127\n")
    st = gs_b.card_stationary(card, sources)
    assert st["gliders"] == set(glid) and st["spirals"] == {97, 134, 147, 153} and not st["spots"]
    extra = card.replace("Trajectory 153, time = 109\n", "Trajectory 153, time = 109\n        - Trajectory 154, time = 109\n")
    expect_fail("card count drift", lambda: gs_b.card_stationary(extra, sources))
    expect_fail("duplicate card entry", lambda: gs_b.card_stationary(card.replace("Trajectory 134,", "Trajectory 97,"), sources))
    expect_fail("unknown card parameters", lambda: gs_b.card_stationary(card.replace("f=0.018", "f=0.019"), sources))
    sel, skipped = gs_b.plan_regime(st["gliders"])
    assert [s["trajectory"] for s in sel][:3] == [0, 4, 8] and 88 in skipped and 84 not in skipped
    assert len(sel) + len(skipped) == 40
    assert sel[1]["steps"] == [80 + 120 * m for m in range(8)]
    assert all(50 <= s for x in sel for s in x["steps"]) and max(s for x in sel for s in x["steps"]) == 980
    print(f"ok   card parser + plan: gliders keeps {len(sel)} of 40 trajectories, steps 50..980 staggered")

    # snapshot checks, liveness and near-duplicate rules on full-size snapshots
    n = gs_b.SNAPSHOT_VALUES
    live = [0.3 * (i % 997) / 997 + 1e-7 * i for i in range(n)]
    raw = struct.pack(f"<{n}f", *live)
    s = gs_b.snapshot_stats(raw)
    assert gs_b.is_alive(s) and s["distinct_values"] == n and s["negative_values"] == 0
    assert s["max"] == max(map(f32, live)) and s["min"] == f32(live[0])
    gs_b.check_emitted(s)
    neg = struct.pack(f"<{n}f", *([-0.0, -0.001] + live[2:]))
    s2 = gs_b.snapshot_stats(neg)
    assert s2["negative_values"] == 1 and s2["zero_values"] == 1 and s2["min"] == f32(-0.001)
    dead = struct.pack(f"<{n}f", *[1e-26 * (1 + i) for i in range(n)])
    assert not gs_b.is_alive(gs_b.snapshot_stats(dead))
    zeros = bytes(4 * n)
    assert not gs_b.is_alive(gs_b.snapshot_stats(zeros))
    expect_fail("emitting a dead snapshot", lambda: gs_b.check_emitted(gs_b.snapshot_stats(zeros)))
    moded = struct.pack(f"<{n}f", *([0.2] * 200 + live[200:]))
    expect_fail("modal value > 1%", lambda: gs_b.check_emitted(gs_b.snapshot_stats(moded)))
    for label, vals in (("nan", [math.nan] + live[1:]), ("inf", [math.inf] + live[1:]),
                        ("value above 1.05", [1.2] + live[1:]), ("value below -0.05", [-0.1] + live[1:])):
        bad = struct.pack(f"<{n}f", *vals)
        expect_fail(label, lambda bad=bad: gs_b.check_snapshot(bad))
    expect_fail("short snapshot", lambda: gs_b.check_snapshot(raw[:-4]))
    near = struct.pack(f"<{n}f", *[v + 1e-5 for v in live])
    far = struct.pack(f"<{n}f", *[v * 0.5 for v in live])
    assert gs_b.rel_mad(raw, near) < gs_b.NEAR_DUP_REL_MAD < gs_b.rel_mad(raw, far)
    print("ok   snapshot stats, liveness, mode floor and near-duplicate metric")

    ident = "d2d5c2c87205ef0a50529a7388ff25260c202b5b07386349d63527029c206340"
    lfs = "7a51b17891a51d68ccae81777a2f7af6e22c6c7871ab7d6299d2ecf3f764ee72"
    ok = (f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-linked-etag: \"{lfs}\"\r\n"
          f"x-xet-hash: {ident}\r\nlocation: https://cdn/x\r\n\r\n"
          f"HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 206\r\netag: \"{ident}\"\r\n"
          f"content-range: bytes 100-199/1000\r\n\r\n")
    gs_b.check_headers(ok, 100, 199, 1000, {ident, lfs})
    print("ok   accepts proxied 302 -> 206 header chain")
    expect_fail("HTTP 200", lambda: gs_b.check_headers(ok.replace("HTTP/2 206", "HTTP/2 200"), 100, 199, 1000, {ident}))
    expect_fail("wrong range", lambda: gs_b.check_headers(ok, 100, 198, 1000, {ident}))
    expect_fail("wrong total", lambda: gs_b.check_headers(ok, 100, 199, 999, {ident}))
    expect_fail("wrong identity", lambda: gs_b.check_headers(ok, 100, 199, 1000, {"0" * 64}))
    print("selftest passed")


if __name__ == "__main__":
    main()
