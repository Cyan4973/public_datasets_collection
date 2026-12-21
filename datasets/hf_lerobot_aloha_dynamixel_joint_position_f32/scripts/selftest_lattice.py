"""Synthetic self-test of the 12-bit tick-lattice predicate and joint-major layout.

No data files needed. Checks that aloha_state.on_lattice accepts exactly the
float32 products float32(k) * float32(2*pi/4096) for every 12-bit-range tick k,
rejects their float32 neighbours (one ulp off) and the float64-rounded variant
where it differs, and that joint_major() reorders a synthetic [frames, 14]
matrix into the 12 arm-joint runs without touching the bytes.
"""

from __future__ import annotations

import math
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aloha_state as A  # noqa: E402


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def nextup(x):
    u = struct.unpack("<I", struct.pack("<f", x))[0]
    u = u + 1 if x >= 0 else u - 1
    return struct.unpack("<f", struct.pack("<I", u))[0]


def main():
    t32 = f32(2 * math.pi / 4096)
    assert A.TICK32 == t32
    on = off = diff64 = 0
    for k in range(-4096, 4097):
        v = f32(k * t32)
        assert A.on_lattice(v), k
        on += 1
        if k != 0:
            assert not A.on_lattice(nextup(v)), k
            off += 1
        w = f32(k * (2 * math.pi / 4096))  # float64 product, single rounding: a different lattice
        if w != v:
            assert not A.on_lattice(w), k
            diff64 += 1
    assert diff64 > 1000, diff64  # the two conventions really differ on ~1/3 of ticks
    for x in (0.5, 1e-3, 0.0123, -2.0):
        assert not A.on_lattice(f32(x)) or f32(round(f32(x) / t32) * t32) == f32(x)
    # joint-major layout
    frames = 5
    rows = array("f", [f32(r * 100 + c) for r in range(frames) for c in range(A.DOF)])
    jm = A.joint_major(rows)
    exp = array("f", [f32(r * 100 + c) for c in A.ARM_COLS for r in range(frames)])
    assert jm.tobytes() == exp.tobytes()
    assert len(jm) == frames * 12
    print(f"lattice selftest ok: {on} on-lattice ticks, {off} one-ulp rejections, "
          f"{diff64} float64-convention rejections; joint-major layout ok")


if __name__ == "__main__":
    main()
