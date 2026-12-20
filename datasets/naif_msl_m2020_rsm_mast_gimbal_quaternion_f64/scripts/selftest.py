#!/usr/bin/env python3
"""Synthetic self-test for ck_rsm.py (no network, no local data needed).

Builds complete DAF/CK files (file record, comment records, one summary
record, one name record, type-3 segments) in both BIG-IEEE and LTL-IEEE,
with azimuth (rotation about Z) and elevation (rotation about Y) segments of
several (N, NINTS) shapes, out-of-order descriptors and directory edge
cases. Checks that q0 comes back bit-exact and in SCLK order, and that
malformed files and segments are rejected.
"""
from __future__ import annotations

import math
from pathlib import Path
import random
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ck_rsm as ck  # noqa: E402


def gimbal_records(n: int, axis: int, rng: random.Random, start_tick: float):
    records, epochs = [], []
    tick = start_tick
    angle = rng.uniform(0.1, 6.0)
    for i in range(n):
        if rng.random() < 0.5:  # piecewise constant like the real mast
            angle = rng.uniform(0.0, 2 * math.pi)
        q = [math.cos(angle / 2), 0.0, 0.0, 0.0]
        q[axis] = math.sin(angle / 2)
        if q[0] < 0:
            q = [-c for c in q]
        records.append(q + [0.0, 0.0, rng.uniform(-1e-3, 1e-3)])
        tick += rng.randrange(1, 4000) + rng.random()
        epochs.append(tick)
    return records, epochs


def segment_words(records, epochs, interval_records):
    n = len(records)
    epoch_dir = [epochs[100 * (j + 1) - 1] for j in range((n - 1) // 100)]
    starts = [epochs[i] for i in interval_records]
    nints = len(starts)
    int_dir = [starts[100 * (j + 1) - 1] for j in range((nints - 1) // 100)]
    words = [w for rec in records for w in rec] + epochs + epoch_dir + starts + int_dir + [float(nints), float(n)]
    assert len(words) == ck.type3_expected_length(n, nints)
    return words


def build_file(endian: str, specs, comment_records: int = 3):
    """specs: list of (inst, frame, axis, n, interval_records, start_tick)."""
    fward = 2 + comment_records
    data_word = (fward + 1) * 128 + 1  # after summary + name records
    payload_words = []
    summaries = []
    truth = []
    for inst, frame, axis, n, intervals, start_tick in specs:
        rng = random.Random(hash((inst, n, start_tick)) & 0xFFFF)
        records, epochs = gimbal_records(n, axis, rng, start_tick)
        words = segment_words(records, epochs, intervals)
        start = data_word + len(payload_words)
        end = start + len(words) - 1
        payload_words.extend(words)
        summaries.append((epochs[0] - 0.5, epochs[-1] + 0.5, inst, frame, 3, 1, start, end))
        truth.append((inst, epochs[0], [r[0] for r in records]))
    free = data_word + len(payload_words)
    record = bytearray(1024)
    record[0:8] = b"DAF/CK  "
    struct.pack_into(endian + "ii", record, 8, 2, 6)
    record[16:76] = b"< DAFCAT: CK CONCATENATION >".ljust(60)
    struct.pack_into(endian + "iii", record, 76, fward, fward, free)
    record[88:96] = b"BIG-IEEE" if endian == ">" else b"LTL-IEEE"
    record[699:727] = b"FTPSTR:\r:\n:\r\n:\r\x00:\x81:\x10\xce:ENDFTP"
    comments = bytearray(1024 * comment_records)
    comments[:20] = b"synthetic comments\x00\x04"
    summary_rec = bytearray(1024)
    struct.pack_into(endian + "ddd", summary_rec, 0, 0.0, 0.0, float(len(summaries)))
    for i, s in enumerate(summaries):
        struct.pack_into(endian + "dd6i", summary_rec, 24 + 40 * i, *s)
    name_rec = bytearray(b" " * 1024)
    data = struct.pack(f"{endian}{len(payload_words)}d", *payload_words)
    blob = bytes(record) + bytes(comments) + bytes(summary_rec) + bytes(name_rec) + data
    pad = (-len(blob)) % 1024
    return blob + b"\x00" * pad, truth


def decode_gimbal(blob: bytes, rover: str, gimbal: str) -> bytes:
    header, summaries = ck.read_kernel(blob)
    ck.check_known_pairs(summaries, rover)
    axis = ck.GIMBALS[(rover, gimbal)][2]
    out = b""
    for ordinal, s in ck.gimbal_segments(summaries, rover, gimbal):
        raw = blob[(s["start_word"] - 1) * 8 : s["end_word"] * 8]
        out += ck.split_type3(raw, header["endian"], s, axis, label=f"seg {ordinal}")["q0_le"]
    return out


def expect_error(func, *args, **kwargs) -> None:
    try:
        func(*args, **kwargs)
    except ck.CKError:
        return
    raise AssertionError(f"expected CKError from {func.__name__}")


def test_files() -> None:
    for rover, base in (("msl", -76200), ("m2020", -168200)):
        az = (base - 2, base - 1, 3)
        el = (base - 4, base - 3, 2)
        # Descriptors deliberately out of SCLK order (second azimuth piece first).
        specs = [
            (*az, 250, [0, 100, 201], 5.0e12),
            (*az, 1, [0], 1.0e12),
            (*az, 101, [0, 50], 2.0e12),
            (*el, 1000, [0] + list(range(5, 1000, 5)), 1.0e12),
            (*el, 2345, [0, 7, 1500], 3.0e12),
        ]
        for endian in (">", "<"):
            blob, truth = build_file(endian, specs)
            for gimbal, (inst, _f, _a) in (("azimuth", az), ("elevation", el)):
                want = [q for t in sorted(x for x in truth if x[0] == inst) for q in t[2]]
                got = decode_gimbal(blob, rover, gimbal)
                assert got == struct.pack(f"<{len(want)}d", *want), f"{rover} {gimbal} {endian} mismatch"
    print("selftest: synthetic MSL/M2020 kernels (BIG-IEEE and LTL-IEEE) decoded bit-exactly in SCLK order")


def test_rejections() -> None:
    specs = [(-76202, -76201, 3, 250, [0, 100, 201], 1.0e12), (-76204, -76203, 2, 120, [0], 1.0e12)]
    blob, _ = build_file(">", specs)
    header, summaries = ck.read_kernel(blob)
    s = summaries[0]
    raw = blob[(s["start_word"] - 1) * 8 : s["end_word"] * 8]
    words = list(struct.unpack(f">{len(raw) // 8}d", raw))
    n = 250

    def pack(ws):
        return struct.pack(f">{len(ws)}d", *ws)

    expect_error(ck.split_type3, raw[:-8], ">", s, 3)
    bad = words[:]
    bad[-1] = 251.0
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    bad = words[:]
    bad[7 * n + 10] = bad[7 * n + 9]
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    bad = words[:]
    bad[8 * n] += 1.0
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    bad = words[:]
    bad[7 * 3 + 1] = 1e-3  # q1 non-zero: not a single-axis rotation
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    bad = words[:]
    bad[0] = 2.0  # norm
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    bad = words[:]
    bad[5] = float("nan")
    expect_error(ck.split_type3, pack(bad), ">", s, 3)
    expect_error(ck.split_type3, raw, ">", s, 2)  # wrong axis for azimuth data
    expect_error(ck.split_type3, raw, ">", dict(s, sclk_begin=words[7 * n] + 1), 3)
    # Whole-file corruptions.
    expect_error(ck.read_kernel, blob[:-1])
    bad = bytearray(blob)
    bad[0:8] = b"DAF/SPK "
    expect_error(ck.read_kernel, bytes(bad))
    bad = bytearray(blob)
    bad[88:96] = b"VAX-GFLT"
    expect_error(ck.read_kernel, bytes(bad))
    bad = bytearray(blob)
    struct.pack_into(">i", bad, 80, header["bward"] + 1)  # BWARD mismatch
    expect_error(ck.read_kernel, bytes(bad))
    expect_error(ck.read_kernel, blob[: len(blob) - 1024])  # truncated: segment beyond EOF
    # Foreign frame pair in an rsm_tlmenc kernel.
    foreign, _ = build_file(">", [(-76202, -76201, 3, 10, [0], 1.0e12), (-76000, 1, 3, 10, [0], 1.0e12)])
    _, fsum = ck.read_kernel(foreign)
    expect_error(ck.check_known_pairs, fsum, "msl")
    expect_error(ck.check_known_pairs, summaries, "m2020")
    print("selftest: malformed kernels and segments rejected")


def main() -> int:
    test_files()
    test_rejections()
    print("selftest: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
