#!/usr/bin/env python3
"""Synthetic self-test for hz_zarr.py and derive.py (pure stdlib).

Builds LZ4 blocks with a small greedy encoder, c-blosc v1 frames (split,
non-split, stored streams, memcpy, leftover block, out-of-order blocks, zero
padding), pax/GNU-L tar members, and a complete synthetic mission (tar ranges
of an intensity chunk, two time chunks and the valid chunk, plus a
targets.json) that is pushed through derive.decode_mission / iter_sweeps.
Every malformed variant must be rejected.
"""
from __future__ import annotations

import array
import json
import os
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hz_zarr as hz  # noqa: E402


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
        sh = hz.byte_shuffle(block, typesize)
        nstreams = typesize if (split and not leftover and blocksize // typesize >= 128) else 1
        ne = len(sh) // nstreams
        body = bytearray()
        for s in range(nstreams):
            part = sh[s * ne:(s + 1) * ne]
            comp = part if store_streams else lz4_encode(part)
            if len(comp) >= len(part):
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


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except hz.DecodeError:
        return
    raise AssertionError(f"{what} accepted")


def check_lz4(rng: random.Random) -> None:
    cases = [b"", b"a" * 1000, bytes(range(256)) * 40, bytes(rng.getrandbits(8) for _ in range(3000)),
             b"abc" * 5000 + bytes(rng.getrandbits(8) for _ in range(300)) + b"\0" * 70000]
    for c in cases:
        assert bytes(hz.lz4_block_decode(lz4_encode(c), len(c))) == c
    blk = bytes([0x2F]) + b"ab" + struct.pack("<H", 2) + _varlen(300 - 4 - 15) + bytes([0x50]) + b"tail!"
    assert bytes(hz.lz4_block_decode(blk, 2 + 300 + 5)) == b"ab" * 151 + b"tail!"
    expect_fail(lambda: hz.lz4_block_decode(blk[:-1], 307), "truncated lz4 block")
    expect_fail(lambda: hz.lz4_block_decode(bytes([0x10]) + b"a" + struct.pack("<H", 5) + b"\x00", 307),
                "bad lz4 offset")
    print("lz4 ok")


def check_blosc(rng: random.Random) -> None:
    raw = bytes(rng.choice((0, 0, 1, 2, 3, 7, 200)) for _ in range(40000)) * 2 + bytes(range(256)) * 10
    for kw in [{}, {"split": False}, {"store_streams": True}, {"memcpy": True}, {"shuffle_order": random.Random(7)}]:
        for blocksize in (8192, 12000):  # 12000: leftover last block
            frame = build_frame(raw, 4, blocksize, **kw)
            assert hz.blosc_decode_full(frame) == raw, (kw, blocksize)
    frame = bytearray(build_frame(raw, 4, 8192))
    frame[12:16] = struct.pack("<I", len(frame) + 1)
    expect_fail(lambda: hz.blosc_decode_full(bytes(frame)), "bad cbytes")
    frame = bytes(build_frame(raw, 4, 8192)) + b"\0"
    frame = frame[:12] + struct.pack("<I", len(frame)) + frame[16:]
    expect_fail(lambda: hz.blosc_decode_full(frame), "trailing bytes outside blocks")
    # prefix decode with zero padding (the `valid` array layout)
    logical = struct.pack("<500I", *[rng.randint(30000, 60000) for _ in range(500)])
    padded = logical + b"\0" * (40000 * 4 - len(logical))
    for kw in [{}, {"memcpy": True}, {"shuffle_order": random.Random(3)}]:
        f = build_frame(padded, 4, 16384, **kw)
        assert hz.blosc_decode_prefix(f, len(logical)) == logical
        expect_fail(lambda: hz.blosc_decode_prefix(f, len(logical) - 4), f"short prefix {kw}")
    bad = bytearray(padded)
    bad[16384 * 6 + 5] = 1
    expect_fail(lambda: hz.blosc_decode_prefix(build_frame(bytes(bad), 4, 16384), len(logical)), "non-zero padding")
    print("blosc full/prefix/split/non-split/stored/memcpy/leftover/out-of-order ok")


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


def pax_member(name: str, payload: bytes) -> bytes:
    pax = pax_record("path", name)
    return tar_header(b"././@PaxHeader", len(pax), b"x") + pad(pax) + tar_header(b"short", len(payload), b"0") + payload


def check_tar() -> None:
    p1 = os.urandom(3000)
    p2 = b'{"zarr_format": 2}'
    n1 = "hesai_points/intensity/3.0"
    n2 = "hesai_points/" + "x" * 120 + "/.zarray"
    m1 = pax_member(n1, p1)
    assert bytes(hz.parse_member_range(m1, n1)) == p1
    expect_fail(lambda: hz.parse_member_range(m1 + b"\0", n1), "over-long tar range")
    expect_fail(lambda: hz.parse_member_range(m1, n1 + "x"), "wrong member name")
    ln = n2.encode() + b"\0"
    m2 = tar_header(b"././@LongLink", len(ln), b"L") + pad(ln) + tar_header(b"trunc", len(p2), b"0") + p2
    assert bytes(hz.parse_member_range(m2, n2)) == p2
    d = tar_header(b"hesai_points/", 0, b"5")
    archive = d + pad(m1) + pad(m2) + b"\0" * 1024
    got = list(hz.walk_tar(lambda o, k: archive[o:o + k], len(archive)))
    assert [g["name"] for g in got] == ["hesai_points/", n1, n2], got
    assert got[1]["header_start"] == 512 and got[1]["size"] == len(p1)
    assert archive[got[1]["data_offset"]:got[1]["data_offset"] + len(p1)] == p1
    bad = bytearray(archive)
    bad[512 + 1024 + 100] ^= 1
    expect_fail(lambda: list(hz.walk_tar(lambda o, k: bytes(bad[o:o + k]), len(bad))), "bad tar checksum")
    expect_fail(lambda: list(hz.walk_tar(lambda o, k: archive[o:o + k], len(archive) - 1024)), "missing EOA")
    print("tar pax/GNU-L/walk ok")


def check_narrow() -> None:
    vals = [0.0, 1.0, 2.0, 17.0, 254.0, 255.0]
    assert hz.narrow_f32_row(struct.pack(f"<{len(vals)}f", *vals)) == bytes([0, 1, 2, 17, 254, 255])
    for bad in (0.5, -1.0, 256.0, -0.0, float("nan"), 3.0000002):
        expect_fail(lambda: hz.narrow_f32_row(struct.pack("<3f", 1.0, bad, 2.0)), f"narrow {bad}")
    print("f32->u8 narrowing ok")


def zarray(dtype, shape, chunks) -> dict:
    return {"chunks": chunks, "compressor": {"blocksize": 0, "clevel": 5, "cname": "lz4", "id": "blosc", "shuffle": 1},
            "dtype": dtype, "fill_value": 0.0 if dtype[1] == "f" else 0, "filters": None, "order": "C",
            "shape": shape, "zarr_format": 2}


def check_mission(rng: random.Random) -> None:
    import derive
    # shrink the padded row width so the synthetic chunks stay small (the
    # contract is otherwise identical; the real width 69000 is restored after)
    W = 2000
    saved = (hz.ROW_WIDTH, dict(hz._CONTRACT), derive.W)
    hz.ROW_WIDTH, derive.W = W, W
    hz._CONTRACT.update({k: (v[0], v[1], v[2], W if v[3] != 1 else 1) for k, v in hz._CONTRACT.items()})
    try:
        _mission_cases(rng, derive, W)
    finally:
        hz.ROW_WIDTH, derive.W = saved[0], saved[2]
        hz._CONTRACT.clear()
        hz._CONTRACT.update(saved[1])
    print("synthetic mission (valid/time trimming, narrowing, contract violations) ok")


def _mission_cases(rng: random.Random, derive, W: int) -> None:
    N = 1100  # 3 intensity chunks -> middle chunk 1 = rows 512..1023; time chunks 2, 3
    lo, hi = 512, 1024
    valid = [0] * N
    inten_rows, time_rows = [], []
    for g in range(N):
        n = rng.randint(1200, 1500) if g >= lo else 0
        if g == lo + 5:
            n = 900  # below MIN_VALUES: kept by derive, excluded by build
        valid[g] = n
    for g in range(lo, hi):
        n = valid[g]
        iv = [float(rng.choice((0, 1, 1, 2, 3, 9, 40, 255))) for _ in range(n)]
        inten_rows.append(struct.pack(f"<{n}f", *iv) + b"\0" * ((W - n) * 4))
        t0 = 1.7e9 + g * 0.1
        time_rows.append(struct.pack(f"<{n}d", *[t0 + i * 1e-6 for i in range(n)]) + b"\0" * ((W - n) * 8))
    za = {"intensity": zarray("<f4", [N, W], [512, W]), "time": zarray("<f8", [N, W], [256, W]),
          "valid": zarray("<u4", [N, 1], [4096, 1])}
    inten = b"".join(inten_rows)
    payloads = {
        "hesai_points/intensity/1.0": build_frame(inten, 4, 524288, store_streams=True),
        "hesai_points/time/2.0": build_frame(b"".join(time_rows[:256]), 8, 1048576, store_streams=True),
        "hesai_points/time/3.0": build_frame(b"".join(time_rows[256:]), 8, 1048576, shuffle_order=random.Random(5), store_streams=True),
        "hesai_points/valid/0.0": build_frame(struct.pack(f"<{N}I", *valid) + b"\0" * ((4096 - N) * 4), 4, 4096),
    }
    with tempfile.TemporaryDirectory() as td:
        ddir = Path(td)
        (ddir / "ranges").mkdir()
        members, off = [], 0
        for name, frame in payloads.items():
            rng_bytes = pax_member(name, frame)
            derive.range_path(ddir, "M", name).write_bytes(rng_bytes)
            role = name.split("/")[1]
            members.append({"role": role, "member": name, "header_start": off,
                            "data_offset": off + len(rng_bytes) - len(frame), "size": len(frame)})
            off += len(pad(rng_bytes))
        t = {"mission": "M", "zarrays": za, "intensity_chunk": 1, "rows": [lo, hi], "n_sweeps": N, "members": members}
        dec = derive.decode_mission(ddir, t)
        out = list(derive.iter_sweeps(t, dec))
        assert len(out) == hi - lo
        for (g, n, u8, ts), row in zip(out, inten_rows):
            assert n == valid[g] and len(u8) == n
            ref = array.array("f")
            ref.frombytes(row[:n * 4])
            assert bytes(int(x) for x in ref) == u8
            assert ts["t_first"] == 1.7e9 + g * 0.1
        # selection rule must be enforced
        expect_fail(lambda: derive.decode_mission(ddir, {**t, "intensity_chunk": 0, "rows": [0, 512]}), "wrong chunk")

        def corrupt(name: str, data: bytes):
            fr = {**payloads, name: data}
            rb = pax_member(name, fr[name])
            derive.range_path(ddir, "M", name).write_bytes(rb)
            ms = [dict(m) for m in members]
            for m in ms:
                if m["member"] == name:
                    m["size"] = len(fr[name])
                    m["data_offset"] = m["header_start"] + len(rb) - len(fr[name])
            tt = {**t, "members": ms}
            try:
                return list(derive.iter_sweeps(tt, derive.decode_mission(ddir, tt)))
            finally:
                derive.range_path(ddir, "M", name).write_bytes(pax_member(name, payloads[name]))

        # fractional intensity
        bad = bytearray(inten)
        bad[7 * W * 4:7 * W * 4 + 4] = struct.pack("<f", 2.5)
        expect_fail(lambda: corrupt("hesai_points/intensity/1.0", build_frame(bytes(bad), 4, 524288, store_streams=True)), "fractional")
        # non-zero intensity padding
        bad = bytearray(inten)
        bad[3 * W * 4 + (W - 1) * 4:3 * W * 4 + W * 4] = struct.pack("<f", 1.0)
        expect_fail(lambda: corrupt("hesai_points/intensity/1.0", build_frame(bytes(bad), 4, 524288, store_streams=True)), "padding")
        # valid count one larger than the time span -> zero time inside valid span
        v2 = list(valid)
        v2[lo + 9] += 1
        expect_fail(lambda: corrupt("hesai_points/valid/0.0",
                                    build_frame(struct.pack(f"<{N}I", *v2) + b"\0" * ((4096 - N) * 4), 4, 4096)),
                    "valid > time span")
        # valid count one smaller -> non-zero time / intensity beyond the valid span
        v2 = list(valid)
        v2[lo + 9] -= 1
        expect_fail(lambda: corrupt("hesai_points/valid/0.0",
                                    build_frame(struct.pack(f"<{N}I", *v2) + b"\0" * ((4096 - N) * 4), 4, 4096)),
                    "valid < time span")
        # wrong dtype contract
        expect_fail(lambda: derive.decode_mission(ddir, {**t, "zarrays": {**za, "intensity": zarray("<f8", [N, W], [512, W])}}),
                    "intensity dtype")
        expect_fail(lambda: hz.check_zarray("time", {**za["time"], "chunks": [512, W]}), "time chunks")
        bad_comp = dict(za["intensity"])
        bad_comp["compressor"] = {**bad_comp["compressor"], "shuffle": 2}
        expect_fail(lambda: hz.check_zarray("intensity", bad_comp), "bitshuffle compressor")
        assert json.dumps(t)  # targets must stay JSON-serializable


def main() -> None:
    rng = random.Random(1234)
    check_lz4(rng)
    check_blosc(rng)
    check_tar()
    check_narrow()
    check_mission(rng)
    print("selftest ok")


if __name__ == "__main__":
    main()
