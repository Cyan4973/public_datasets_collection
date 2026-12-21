#!/usr/bin/env python3
"""Synthetic self-test for gt_zarr.py (pure stdlib).

Builds LZ4 blocks with a small greedy encoder (overlapping matches, long
literal and match lengths), then c-blosc v1 frames covering: split streams,
non-split blocks (flag 0x10), stored (incompressible) streams, memcpy frames
(0x02), a leftover last block, out-of-order block placement (multithreaded
c-blosc), and zero-padded single chunks where only the data blocks are
decoded. Also checks pax 'x' / GNU 'L' tar headers and the tar walker.
Every malformed variant must be rejected.
"""
from __future__ import annotations

import math
import os
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gt_zarr as gz  # noqa: E402


def _varlen(n: int) -> bytes:
    out = bytearray()
    while n >= 255:
        out.append(255)
        n -= 255
    out.append(n)
    return bytes(out)


def lz4_encode(data: bytes) -> bytes:
    n = len(data)
    out = bytearray()
    table: dict[bytes, int] = {}
    i = anchor = 0
    limit = n - 12
    while i < limit:
        key = data[i:i + 4]
        cand = table.get(key)
        table[key] = i
        if cand is not None and i - cand <= 65535:
            m = 4
            while i + m < n - 5 and data[cand + m] == data[i + m]:
                m += 1
            lit = data[anchor:i]
            ml = m - 4
            out.append((min(len(lit), 15) << 4) | min(ml, 15))
            if len(lit) >= 15:
                out += _varlen(len(lit) - 15)
            out += lit
            out += struct.pack("<H", i - cand)
            if ml >= 15:
                out += _varlen(ml - 15)
            i += m
            anchor = i
        else:
            i += 1
    lit = data[anchor:]
    out.append(min(len(lit), 15) << 4)
    if len(lit) >= 15:
        out += _varlen(len(lit) - 15)
    out += lit
    return bytes(out)


def build_frame(raw: bytes, typesize: int, blocksize: int, *, split=True, memcpy=False,
                store_streams=False, shuffle_order=None) -> bytes:
    nbytes = len(raw)
    flags = 0x01 | (0x20 if not memcpy else 0)
    if memcpy:
        flags |= 0x02
        hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, 16 + nbytes)
        return hdr + raw
    if not split:
        flags |= 0x10
    nblocks = (nbytes + blocksize - 1) // blocksize
    encoded = []
    for b in range(nblocks):
        block = raw[b * blocksize:(b + 1) * blocksize]
        leftover = len(block) != blocksize
        sh = gz.byte_shuffle(block, typesize)
        nstreams = typesize if (split and not leftover and blocksize // typesize >= 128) else 1
        ne = len(sh) // nstreams
        body = bytearray()
        for s in range(nstreams):
            part = sh[s * ne:(s + 1) * ne]
            comp = lz4_encode(part)
            if store_streams or len(comp) >= len(part):
                comp = part
            body += struct.pack("<i", len(comp)) + comp
        encoded.append(bytes(body))
    order = list(range(nblocks))
    if shuffle_order is not None:
        shuffle_order.shuffle(order)
    base = 16 + 4 * nblocks
    starts = [0] * nblocks
    body = bytearray()
    for b in order:
        starts[b] = base + len(body)
        body += encoded[b]
    cbytes = base + len(body)
    hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, cbytes)
    return hdr + struct.pack(f"<{nblocks}i", *starts) + bytes(body)


def joint_values(rng: random.Random, n: int) -> bytes:
    q = struct.unpack("<f", struct.pack("<f", 2 * math.pi / 2 ** 18))[0]
    vals = []
    k = -9000
    for i in range(n):
        if (i // 400) % 3:
            k += rng.choice((-2, -1, 0, 1, 2, 3))
        f32 = struct.unpack("<f", struct.pack("<f", k * q))[0]
        vals.append(f32)
    return struct.pack(f"<{n}d", *vals)


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except gz.DecodeError:
        return
    raise AssertionError(f"{what} accepted")


def check_lz4(rng: random.Random) -> None:
    cases = [
        b"",
        b"a" * 1000,
        bytes(range(256)) * 40,
        bytes(rng.getrandbits(8) for _ in range(3000)),
        b"abc" * 5000 + bytes(rng.getrandbits(8) for _ in range(300)) + b"\0" * 70000,
    ]
    for c in cases:
        assert bytes(gz.lz4_block_decode(lz4_encode(c), len(c))) == c
    blk = bytes([0x2F]) + b"ab" + struct.pack("<H", 2) + _varlen(300 - 4 - 15) + bytes([0x50]) + b"tail!"
    assert bytes(gz.lz4_block_decode(blk, 2 + 300 + 5)) == b"ab" * 151 + b"tail!"
    expect_fail(lambda: gz.lz4_block_decode(blk[:-1], 307), "truncated lz4 block")
    expect_fail(lambda: gz.lz4_block_decode(bytes([0x10]) + b"a" + struct.pack("<H", 5) + b"\x00", 307),
                "bad lz4 offset")
    print("lz4 ok")


def check_blosc(rng: random.Random) -> None:
    n = 9000
    chunk = 40000
    logical = joint_values(rng, n)
    raw = logical + b"\0" * ((chunk - n) * 8)
    variants = [{}, {"split": False}, {"store_streams": True}, {"memcpy": True},
                {"shuffle_order": random.Random(7)}]
    for kw in variants:
        for blocksize in (16384, 24000):  # 24000: leftover block (320000 % 24000)
            frame = build_frame(raw, 8, blocksize, **kw)
            got, info = gz.decode_f8_chunk(frame, n, chunk)
            assert got == logical, (kw, blocksize)
            if not kw.get("memcpy"):
                assert info["data_blocks"] == (n * 8 + blocksize - 1) // blocksize
            # too-small N must fail: real data would sit in the "padding"
            expect_fail(lambda: gz.decode_f8_chunk(frame, n - 3, chunk), f"short N {kw}")
            expect_fail(lambda: gz.decode_f8_chunk(frame, n, chunk * 2), "wrong chunk length")
    frame = bytearray(build_frame(raw, 8, 16384))
    frame[12:16] = struct.pack("<I", len(frame) + 1)
    expect_fail(lambda: gz.decode_f8_chunk(bytes(frame), n, chunk), "bad cbytes")
    frame = bytes(build_frame(raw, 8, 16384)) + b"\0"
    frame = frame[:12] + struct.pack("<I", len(frame)) + frame[16:]
    expect_fail(lambda: gz.decode_f8_chunk(frame, n, chunk), "trailing bytes outside blocks")
    # corrupt a padding block (non-zero data after logical end)
    bad = bytearray(raw)
    bad[-5] = 1
    expect_fail(lambda: gz.decode_f8_chunk(build_frame(bytes(bad), 8, 16384), n, chunk), "non-zero padding")
    bad = bytearray(raw)
    bad[16384 * 12 + 77] = 1  # a later full padding block (compared, not decoded)
    expect_fail(lambda: gz.decode_f8_chunk(build_frame(bytes(bad), 8, 16384), n, chunk), "non-zero mid padding")
    bad = bytearray(raw)
    bad[n * 8 + 3] = 1
    expect_fail(lambda: gz.decode_f8_chunk(build_frame(bytes(bad), 8, 16384), n, chunk), "non-zero tail")
    print("blosc split/non-split/stored/memcpy/leftover/out-of-order/padding ok")


def tar_header(nm: bytes, size: int, typ: bytes) -> bytes:
    h = bytearray(512)
    h[0:len(nm)] = nm
    h[100:108] = b"0000644\0"
    h[124:136] = f"{size:011o}\0".encode()
    h[156:157] = typ
    h[257:263] = b"ustar\0"
    h[263:265] = b"00"
    h[148:156] = b" " * 8
    h[148:156] = f"{sum(h):06o}\0 ".encode()
    return bytes(h)


def pad(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 512)


def pax_record(key: str, val: str) -> bytes:
    rec = f"{key}={val}\n"
    ln = len(rec) + 3
    ln = len(str(ln)) + 1 + len(rec)
    return f"{ln} {rec}".encode()


def check_tar() -> None:
    p1 = os.urandom(3000)
    p2 = b'{"zarr_format": 2}'
    n1 = "anymal_state_actuator/00_state_joint_position/0"
    n2 = "anymal_state_actuator/" + "x" * 120 + "/.zarray"
    pax = pax_record("path", n1)
    m1 = tar_header(b"././@PaxHeader", len(pax), b"x") + pad(pax) + tar_header(b"short", len(p1), b"0") + p1
    assert bytes(gz.parse_member_range(m1, n1)) == p1
    expect_fail(lambda: gz.parse_member_range(m1 + b"\0", n1), "over-long tar range")
    expect_fail(lambda: gz.parse_member_range(m1, n1 + "x"), "wrong member name")
    ln = n2.encode() + b"\0"
    m2 = tar_header(b"././@LongLink", len(ln), b"L") + pad(ln) + tar_header(b"trunc", len(p2), b"0") + p2
    assert bytes(gz.parse_member_range(m2, n2)) == p2
    d = tar_header(b"anymal_state_actuator/", 0, b"5")
    archive = d + pad(m1) + pad(m2) + b"\0" * 1024
    got = list(gz.walk_tar(lambda o, k: archive[o:o + k], len(archive)))
    assert [g["name"] for g in got] == ["anymal_state_actuator/", n1, n2], got
    assert got[1]["header_start"] == 512 and got[1]["size"] == len(p1)
    assert archive[got[1]["data_offset"]:got[1]["data_offset"] + len(p1)] == p1
    bad = bytearray(archive)
    bad[512 + 1024 + 100] ^= 1
    expect_fail(lambda: list(gz.walk_tar(lambda o, k: bytes(bad[o:o + k]), len(bad))), "bad tar checksum")
    expect_fail(lambda: list(gz.walk_tar(lambda o, k: archive[o:o + k], len(archive) - 1024)), "missing EOA")
    print("tar pax/GNU-L/walk ok")


def main() -> None:
    rng = random.Random(1234)
    check_lz4(rng)
    check_blosc(rng)
    check_tar()
    print("selftest ok")


if __name__ == "__main__":
    main()
