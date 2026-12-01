#!/usr/bin/env python3
"""Self-test of both lidar-record decoders on synthetic CANOE-style scans.

Builds 131,072-record '<dddHQHH' scans in the documented staggered beam-major
layout (1024 column timestamps repeated on every row, file-name timestamp at
column 511), with random ambient values (including 0 and 65535), random and
zero/negative-zero xyz, and checks that canoe_build (byte slicing) and
canoe_verify (full struct records) both return exactly the planted ambient
values in point order with identical statistics. Then checks that malformed
scans are rejected by both layout checks.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_build as cb  # noqa: E402
import canoe_common as cc  # noqa: E402
import canoe_verify as cv  # noqa: E402


def make_scan(rng: random.Random, name_ts: int, ambient: list[int], ts_override=None) -> bytes:
    if ts_override is None:
        cols = [0] * cc.COLS
        cols[cc.NAME_COLUMN] = name_ts
        for c in range(cc.NAME_COLUMN + 1, cc.COLS):
            cols[c] = cols[c - 1] + rng.randint(83, 110)
        for c in range(cc.NAME_COLUMN - 1, -1, -1):
            cols[c] = cols[c + 1] - rng.randint(83, 110)
        ts = [cols[k % cc.COLS] for k in range(cc.POINTS)]
    else:
        ts = ts_override
    out = bytearray()
    for k in range(cc.POINTS):
        kind = k % 3
        if kind == 0:
            x = y = z = 0.0
        elif kind == 1:
            x, y, z = -0.0, 0.0, -0.0
        else:
            x, y, z = rng.uniform(-90, 90), rng.uniform(-90, 90), rng.uniform(-10, 10)
        out += struct.pack(cc.RECORD_FMT, x, y, z, rng.randint(0, 450), ts[k], rng.randint(0, 123), ambient[k])
    return bytes(out), ts


def expect_reject(label: str, buf: bytes, name_ts: int) -> None:
    try:
        cb.check_layout(buf, name_ts)
    except cb.LayoutError:
        pass
    else:
        raise SystemExit(f"SELFTEST FAILED: build accepted malformed scan ({label})")
    try:
        cv.rederive(buf, name_ts, label)
    except SystemExit:
        pass
    else:
        raise SystemExit(f"SELFTEST FAILED: verify accepted malformed scan ({label})")


def main() -> None:
    rng = random.Random(20261130)
    name_ts = 1755706569045990
    # Smooth-ish ambient image plus the extreme codes.
    ambient = [(1000 + 37 * (k % 1024) + 211 * (k // 1024) + rng.randint(0, 999)) % 65536 for k in range(cc.POINTS)]
    ambient[0], ambient[1], ambient[-1] = 0, 65535, 65535
    buf, ts = make_scan(rng, name_ts, ambient)
    assert len(buf) == cc.FILE_SIZE

    cb.check_layout(buf, name_ts)
    p1 = cb.extract_ambient(buf)
    p2, amb = cv.rederive(buf, name_ts, "synthetic")
    planted = struct.pack(f"<{cc.POINTS}H", *ambient)
    if p1 != planted or p2 != planted or amb != ambient:
        raise SystemExit("SELFTEST FAILED: decoded ambient differs from planted values")
    s1, s2 = cb.scan_stats(p1), cv.stats(amb)
    if s1 != s2:
        raise SystemExit(f"SELFTEST FAILED: stats differ {s1} vs {s2}")
    if (s1["min"], s1["max"]) != (0, 65535) or s1["saturated_fraction"] != round(2 / cc.POINTS, 6):
        raise SystemExit(f"SELFTEST FAILED: unexpected stats {s1}")
    if abs(cb.no_return_fraction(buf) - (2 * ((cc.POINTS + 2) // 3) - (1 if cc.POINTS % 3 == 1 else 0)) / cc.POINTS) > 1e-4:
        raise SystemExit("SELFTEST FAILED: no-return fraction")

    # Modal tie-break must agree (smallest value among ties).
    tie = [5, 5, 3, 3, 9] * 10
    tp = struct.pack(f"<{len(tie)}H", *tie)
    if cb.scan_stats(tp)["modal_value"] != 3 or cv.stats(tie)["modal_value"] != 3:
        raise SystemExit("SELFTEST FAILED: modal tie-break")

    rejects = 0
    expect_reject("truncated", buf[:-38], name_ts); rejects += 1
    expect_reject("wrong name timestamp", buf, name_ts + 1); rejects += 1
    # Destaggered-like: row 7 shifted by 12 columns.
    bad = list(ts)
    for c in range(cc.COLS):
        bad[7 * cc.COLS + c] = ts[(c + 12) % cc.COLS]
    b2, _ = make_scan(rng, name_ts, ambient, bad)
    expect_reject("row timestamps shifted", b2, name_ts); rejects += 1
    # Non-increasing column timestamps (swap two columns on every row).
    bad = list(ts)
    for r in range(cc.ROWS):
        bad[r * cc.COLS + 100], bad[r * cc.COLS + 101] = bad[r * cc.COLS + 101], bad[r * cc.COLS + 100]
    b3, _ = make_scan(rng, name_ts, ambient, bad)
    expect_reject("non-increasing columns", b3, name_ts); rejects += 1
    # Revolution span too long (last column far in the future).
    bad = list(ts)
    for r in range(cc.ROWS):
        bad[r * cc.COLS + cc.COLS - 1] += 50_000
    b4, _ = make_scan(rng, name_ts, ambient, bad)
    expect_reject("revolution span", b4, name_ts); rejects += 1
    print(f"selftest ok: synthetic scan round-trip through both decoders, {rejects} malformed scans rejected")


if __name__ == "__main__":
    main()
