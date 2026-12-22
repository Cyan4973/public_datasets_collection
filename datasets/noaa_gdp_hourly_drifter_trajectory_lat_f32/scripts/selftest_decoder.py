#!/usr/bin/env python3
"""Synthetic self-test for gdp_zarr.py (pure stdlib).

The LZ4 encoder and c-blosc v1 frame builder are adapted from the accepted
datasets/hf_grandtour_anymal_anydrive_joint_position_f32/scripts/selftest_decoder.py.
Covers: LZ4 overlapping matches and long literal/match lengths; c-blosc frames
with split streams, non-split blocks (flag 0x10), stored (incompressible)
streams, memcpy frames (0x02), a leftover last block, out-of-order block
placement (multithreaded c-blosc), typesize 1/4/8; malformed variants must be
rejected. Optionally (argv[1] = a real lat chunk file) decodes a real chunk and
checks its header.
"""
from __future__ import annotations

import math
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdp_zarr as gz  # noqa: E402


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
        nstreams = typesize if (split and not leftover and typesize <= 16 and blocksize // typesize >= 128) else 1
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


def track_values(rng: random.Random, n: int) -> bytes:
    """float32-exact latitudes along a smooth random walk, stored widened as <f8."""
    vals = []
    x = 12.5
    for _ in range(n):
        x += rng.gauss(0, 0.01)
        vals.append(struct.unpack("<f", struct.pack("<f", x))[0])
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
    expect_fail(lambda: gz.lz4_block_decode(blk, 306), "lz4 overflow")
    expect_fail(lambda: gz.lz4_block_decode(bytes([0x10]) + b"a" + struct.pack("<H", 5) + b"\x00", 307),
                "bad lz4 offset")
    print("lz4 ok")


def check_blosc(rng: random.Random) -> None:
    chunk = 20000
    raw8 = track_values(rng, chunk)
    raw4 = struct.pack(f"<{chunk}i", *[rng.randrange(1000, 70000) for _ in range(chunk)])
    raw1 = bytes(rng.choice((0, 1)) for _ in range(chunk))
    variants = [{}, {"split": False}, {"store_streams": True}, {"memcpy": True},
                {"shuffle_order": random.Random(7)}]
    seen_split = False
    for raw, ts in ((raw8, 8), (raw4, 4), (raw1, 1)):
        for kw in variants:
            for blocksize in (16384, 24000):  # 24000: leftover last block
                frame = build_frame(raw, ts, blocksize, **kw)
                got, info = gz.decode_chunk(frame, ts, chunk)
                assert got == raw, (ts, kw, blocksize)
                if not kw.get("memcpy"):
                    assert info["nblocks"] == (len(raw) + blocksize - 1) // blocksize
                    seen_split |= info["split_blocks"] > 0
                expect_fail(lambda: gz.decode_chunk(frame, ts, chunk + 1), f"wrong chunk length {kw}")
                if ts > 1:
                    expect_fail(lambda: gz.decode_chunk(frame, 1, chunk * ts), f"wrong typesize {kw}")
    assert seen_split
    frame = bytearray(build_frame(raw8, 8, 16384))
    frame[12:16] = struct.pack("<I", len(frame) + 1)
    expect_fail(lambda: gz.decode_chunk(bytes(frame), 8, chunk), "bad cbytes")
    frame = bytes(build_frame(raw8, 8, 16384)) + b"\0"
    frame = frame[:12] + struct.pack("<I", len(frame)) + frame[16:]
    expect_fail(lambda: gz.decode_chunk(frame, 8, chunk), "trailing bytes outside blocks")
    frame = bytearray(build_frame(raw8, 8, 16384))
    frame[2] = (frame[2] & 0x1F) | (3 << 5)  # zlib compformat
    expect_fail(lambda: gz.decode_chunk(bytes(frame), 8, chunk), "non-LZ4 codec")
    frame = bytearray(build_frame(raw8, 8, 16384))
    frame[0] = 3
    expect_fail(lambda: gz.decode_chunk(bytes(frame), 8, chunk), "header version 3")
    frame = bytearray(build_frame(raw8, 8, 16384))
    frame[16:20] = struct.pack("<i", 17)  # first block start inside the start table
    expect_fail(lambda: gz.decode_chunk(bytes(frame), 8, chunk), "bad block start")
    frame = bytearray(build_frame(raw8, 8, 16384, memcpy=True))
    expect_fail(lambda: gz.decode_chunk(bytes(frame[:-1]), 8, chunk), "short memcpy frame")
    print("blosc split/non-split/stored/memcpy/leftover/out-of-order/typesize 1-4-8 ok")


def check_real(path: Path) -> None:
    frame = path.read_bytes()
    h = gz.blosc_header(frame)
    assert h["version"] == 2 and h["typesize"] == 8 and h["shuffle"] and h["compformat"] == 1, h
    assert h["nbytes"] == 385186 * 8 and h["cbytes"] == len(frame), h
    raw, info = gz.decode_chunk(frame, 8, 385186)
    vals = struct.unpack(f"<{385186}d", raw)
    assert all(math.isfinite(v) and -90.0 <= v <= 90.0 for v in vals)
    print(f"real chunk {path.name}: nbytes={h['nbytes']} blocksize={h['blocksize']} "
          f"nblocks={info['nblocks']} split_blocks={info['split_blocks']} ok")


def main() -> None:
    rng = random.Random(1234)
    check_lz4(rng)
    check_blosc(rng)
    for p in sys.argv[1:]:
        check_real(Path(p))
    print("selftest ok")


if __name__ == "__main__":
    main()
