#!/usr/bin/env python3
"""Self-test of the binary decoders, the frame rule and the content rules on synthetic inputs.

* lookup3 against the published hashlittle test vectors
* bitunshuffle(bitshuffle(x)) == x on random and structured int16 data, and
  bitshuffle against an independent bit-by-bit definition
* a synthetic blosc1 frame (flags 0x94, typesize 2, 3 blocks: two zstd
  compressed, one stored raw) built with the zstd CLI decodes byte-exactly;
  wrong flags and a wrong nbytes are rejected
* a hand-built version-1 chunk B-tree (two levels, 5-D keys like raw_data
  with 15-transmit chunks) resolves every chunk and rejects an absent one
* a synthetic full-size weizmann chunk (8,355,840 bytes: 15 blocks of 524,288
  bytes and a last block of 491,520, stored out of order as multi-threaded
  blosc writes them) decodes to exactly the bytes the bit planes define
  (checked bit by bit at 20,000 positions, as verify does); check_download
  accepts it and rejects a truncated frame
* the shared content rules: a plausible noise + echo chunk passes; an all-zero
  chunk, a chunk with one flat element, a chunk with one flat transmit and an
  even-lattice chunk break a rule
* the frame rule: bases n*k//4, fallback to the next non-dropped frame,
  failure after MAX_SKIP dropped frames
"""
from __future__ import annotations

import array
import random
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402


def check(cond: bool, what: str) -> None:
    if not cond:
        raise SystemExit(f"SELFTEST FAIL: {what}")
    print(f"ok  {what}")


def expect_fail(fn, exc, what: str) -> None:
    try:
        fn()
    except exc:
        check(True, what)
        return
    check(False, what)


def test_lookup3() -> None:
    check(z.lookup3(b"") == 0xDEADBEEF, "lookup3('') == 0xdeadbeef")
    check(z.lookup3(b"Four score and seven years ago") == 0x17770551, "lookup3 vector 1")
    check(z.lookup3(b"Four score and seven years ago", 1) == 0xCD628161, "lookup3 vector 2")


def test_bitshuffle() -> None:
    rng = random.Random(1234)
    n = 8 * 97
    raw = struct.pack(f"<{n}h", *[rng.randint(-32768, 32767) for _ in range(n)])
    shuffled = z.bitshuffle(raw, 2)
    plane = n // 8
    ok = True
    for e in range(0, n, 13):
        for byte_pos in range(2):
            for bit in range(8):
                got = (shuffled[(byte_pos * 8 + bit) * plane + e // 8] >> (e % 8)) & 1
                ok &= got == (raw[e * 2 + byte_pos] >> bit) & 1
    check(ok, "bitshuffle matches the plane layout definition")
    check(z.bitunshuffle(shuffled, 2) == raw, "bitunshuffle inverts bitshuffle (random int16)")
    smooth = struct.pack(f"<{n}h", *[int(12000 * ((i % 37) / 37 - 0.5)) for i in range(n)])
    check(z.bitunshuffle(z.bitshuffle(smooth, 2), 2) == smooth, "bitunshuffle inverts bitshuffle (structured int16)")


def zstd_compress(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-3", "-c"], input=data, capture_output=True, check=True).stdout


def assemble(nbytes: int, blocksize: int, bodies: list[bytes], order: list[int]) -> bytes:
    payloads = [struct.pack("<I", len(b)) + b for b in bodies]
    starts = [0] * len(bodies)
    body, pos = b"", 16 + 4 * len(bodies)
    for i in order:
        starts[i] = pos
        body += payloads[i]
        pos += len(payloads[i])
    head = struct.pack("<BBBBIII", 2, 1, 0x94, 2, nbytes, blocksize, pos)
    return head + b"".join(struct.pack("<I", s) for s in starts) + body


def test_blosc() -> None:
    rng = random.Random(99)
    blocksize = 4096
    n = (2 * blocksize + 1024) // 2
    raw = struct.pack(f"<{n}h", *[int(3000 * ((i % 50) / 50.0)) + rng.randint(-40, 40) for i in range(n)])
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    bodies = [z.bitshuffle(b, 2) if i == 2 else zstd_compress(z.bitshuffle(b, 2)) for i, b in enumerate(blocks)]
    frame = assemble(len(raw), blocksize, bodies, list(range(len(blocks))))
    check(z.blosc_decode(frame, len(raw)) == raw, "blosc1 0x94 frame (2 zstd blocks + 1 raw block) decodes byte-exactly")
    bad = bytearray(frame)
    bad[2] = 0x95
    expect_fail(lambda: z.blosc_decode(bytes(bad), len(raw)), z.H5Error, "blosc rejects unexpected flags")
    expect_fail(lambda: z.blosc_decode(frame, len(raw) + 2), z.H5Error, "blosc rejects nbytes mismatch")


def test_btree() -> None:
    buf = bytearray(4096)

    def key(f: int, tx: int) -> bytes:
        return struct.pack("<II", 100, 0) + struct.pack("<QQQQQQ", f, tx, 0, 0, 0, 0)

    def node(addr: int, level: int, keys: list[bytes], children: list[int]) -> None:
        body = b"TREE" + bytes([1, level]) + struct.pack("<H", len(children)) + struct.pack("<QQ", z.UNDEF, z.UNDEF)
        for i, child in enumerate(children):
            body += keys[i] + struct.pack("<Q", child)
        body += keys[-1]
        buf[addr:addr + len(body)] = body

    node(512, 0, [key(0, 0), key(0, 15), key(0, 30), key(1, 0)], [2000, 2100, 2200])
    node(1024, 0, [key(1, 0), key(1, 15), key(1, 30), key(1, 45)], [2300, 2400, 2500])
    node(128, 1, [key(0, 0), key(1, 0), key(1, 45)], [512, 1024])
    zf = z.ZeaFile.__new__(z.ZeaFile)
    zf.raw = z.BytesReader(bytes(buf))
    info = {"shape": (2, 45, 2176, 128, 1), "btree": 128}
    coords = [(0, 0), (0, 15), (0, 30), (1, 0), (1, 15), (1, 30)]
    addrs = [2000, 2100, 2200, 2300, 2400, 2500]
    check(all(zf.find_chunk(info, (f, t, 0, 0, 0))[0] == a for (f, t), a in zip(coords, addrs)),
          "chunk B-tree v1 descent resolves all 6 chunks (5-D keys)")
    expect_fail(lambda: zf.find_chunk(info, (0, 20, 0, 0, 0)), z.H5Error, "absent chunk raises")


def bit_value(shuffled: bytes, e: int) -> int:
    plane = len(shuffled) // 16
    v = 0
    for bitpos in range(16):
        v |= ((shuffled[bitpos * plane + e // 8] >> (e % 8)) & 1) << bitpos
    return v - 65536 if v >= 32768 else v


def test_full_chunk() -> None:
    import check_download as cd
    import weizmann_plan as wp
    rng = random.Random(7)
    nbytes, bs = wp.CHUNK_NBYTES, 524288
    sizes = [min(bs, nbytes - i) for i in range(0, nbytes, bs)]
    check(len(sizes) == 16 and sizes[-1] == 491520, "chunk splits into 15 x 524,288 + 491,520-byte blocks")
    shuffled = []
    for s in sizes:   # sparse bit planes (low planes busy, high planes rare) like RF
        rows = []
        for p in range(16):
            density = 0.5 if p < 6 else 0.02
            rows.append(bytes(rng.getrandbits(8) if rng.random() < density else 0 for _ in range(s // 16)))
        shuffled.append(b"".join(rows))
    bodies = [zstd_compress(b) for b in shuffled]
    order = list(range(16))
    rng.shuffle(order)
    frame = assemble(nbytes, bs, bodies, order)
    decoded = z.blosc_decode(frame, nbytes)
    check(len(decoded) == nbytes, "full-size chunk with out-of-order blocks decodes to 8,355,840 bytes")
    ok = True
    for _ in range(20000):
        p = rng.randrange(wp.CHUNK_VALUES)
        b, e = divmod(p * 2, bs)
        ok &= struct.unpack_from("<h", decoded, 2 * p)[0] == bit_value(shuffled[b], e // 2)
    check(ok, "decoded values equal the bit-by-bit plane definition at 20,000 positions")
    with tempfile.TemporaryDirectory() as tmp:
        good = Path(tmp) / "c.blosc"
        good.write_bytes(frame)
        check(cd.chunk(good, len(frame)) == 0, "check_download accepts the synthetic chunk")
        bad = Path(tmp) / "b.blosc"
        bad.write_bytes(frame[:-1])
        check(cd.chunk(bad, len(frame) - 1) != 0, "check_download rejects a truncated chunk")


def synthetic_chunk(rng: random.Random) -> array.array:
    """(15 tx, 2176 axial, 128 element): noise floor + a decaying echo band + ringdown."""
    import weizmann_plan as wp
    noise = [round(rng.gauss(0, 3)) for _ in range(65536)]
    v = array.array("h", bytes(wp.CHUNK_NBYTES))
    i = 0
    for t in range(wp.TX_PER_CHUNK):
        for a in range(wp.N_AX):
            amp = 2000 if a < 60 else int(400 * 0.998 ** a)
            for e in range(wp.N_EL):
                x = noise[(i * 40503) & 0xFFFF]
                if amp and (a + e + t) % 3 == 0:
                    x += ((a * 7 + e * 3) % 2 * 2 - 1) * (amp * ((a * 13 + e) % 11) // 11)
                v[i] = x
                i += 1
    return v


def test_rules() -> None:
    import common as c
    import weizmann_plan as wp
    rng = random.Random(11)
    v = synthetic_chunk(rng)
    st = c.chunk_stats(v.tobytes())
    check(not c.rule_problems(st), f"plausible chunk passes the content rules (stdev {st['stdev']}, "
                                   f"distinct {st['distinct']}, zeros {st['zeros'] / st['value_count']:.3f})")
    check(bool(c.rule_problems(c.chunk_stats(bytes(wp.CHUNK_NBYTES)))), "all-zero chunk breaks the rules")
    flat_el = array.array("h", v)
    for k in range(17, wp.CHUNK_VALUES, wp.N_EL):
        flat_el[k] = 0
    check(any("element" in p for p in c.rule_problems(c.chunk_stats(flat_el.tobytes()))), "flat element breaks the rules")
    flat_tx = array.array("h", v)
    flat_tx[3 * c.SLAB:4 * c.SLAB] = array.array("h", bytes(2 * c.SLAB))
    check(any("transmit" in p for p in c.rule_problems(c.chunk_stats(flat_tx.tobytes()))), "flat transmit breaks the rules")
    even = array.array("h", [2 * (x // 2) for x in v])
    check(any("odd" in p for p in c.rule_problems(c.chunk_stats(even.tobytes()))), "even-lattice chunk breaks the rules")


def test_frame_rule() -> None:
    import weizmann_plan as wp
    check(wp.targets(144, set()) == [(36, 36), (72, 72), (108, 108)], "bases n*k//4 for n=144")
    check(wp.targets(144, {72, 73}) == [(36, 36), (72, 74), (108, 108)], "dropped frames fall back to the next frame")
    expect_fail(lambda: wp.targets(144, set(range(36, 36 + wp.MAX_SKIP))), z.H5Error,
                f"more than {wp.MAX_SKIP} consecutive dropped frames is fatal")
    check(wp.TX_START == 60 and wp.CHUNK_VALUES == 4177920, "transmit chunk 4 = transmits 60..74, 4,177,920 values")


def main() -> None:
    test_lookup3()
    test_bitshuffle()
    test_blosc()
    test_btree()
    test_full_chunk()
    test_rules()
    test_frame_rule()
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
