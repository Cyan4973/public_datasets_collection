#!/usr/bin/env python3
"""Self-test of the binary decoders and the transposition on synthetic inputs.

* lookup3 against the published hashlittle test vectors
* bitunshuffle(bitshuffle(x)) == x on random and structured int16 data, and
  bitshuffle against an independent bit-by-bit definition
* a synthetic blosc1 frame (flags 0x94, typesize 2, 3 blocks: two zstd
  compressed, one stored raw) built with the zstd CLI decodes byte-exactly;
  wrong flags and a wrong nbytes are rejected
* a hand-built version-1 chunk B-tree (two levels) resolves every chunk and
  rejects an absent one
* a synthetic full-size twente frame (16384 x 128 int16, 524,288-byte blosc
  blocks stored in shuffled order, as multi-threaded blosc writes them)
  decodes to exactly 4,194,304 bytes; the element-major transposition puts
  stored value (a, e) at position e * 16384 + a; check_download's frame check
  accepts it and rejects a truncated frame; blosc_decode rejects a frame
  whose header claims a short nbytes
* the shared content rules: a plausible noise-plus-burst frame passes; a
  constant frame, an even-lattice frame and a frame with one flat element
  are fatal
* the frame plan is six evenly spaced frames inside 0..399
"""
from __future__ import annotations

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
    return subprocess.run(["zstd", "-q", "-7", "-c"], input=data, capture_output=True, check=True).stdout


def make_frame(raw: bytes, blocksize: int, rng: random.Random | None = None, raw_block: int | None = None) -> bytes:
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    payloads = []
    for i, block in enumerate(blocks):
        shuffled = z.bitshuffle(block, 2)
        body = shuffled if i == raw_block else zstd_compress(shuffled)
        payloads.append(struct.pack("<I", len(body)) + body)
    order = list(range(len(blocks)))
    if rng is not None:
        rng.shuffle(order)
    starts = [0] * len(blocks)
    body, pos = b"", 16 + 4 * len(blocks)
    for i in order:
        starts[i] = pos
        body += payloads[i]
        pos += len(payloads[i])
    head = struct.pack("<BBBBIII", 2, 1, 0x94, 2, len(raw), blocksize, pos)
    return head + b"".join(struct.pack("<I", s) for s in starts) + body


def test_blosc() -> None:
    rng = random.Random(99)
    blocksize = 4096
    n = (2 * blocksize + 1024) // 2
    raw = struct.pack(f"<{n}h", *[int(3000 * ((i % 50) / 50.0)) + rng.randint(-40, 40) for i in range(n)])
    frame = make_frame(raw, blocksize, raw_block=2)
    check(z.blosc_decode(frame, len(raw)) == raw, "blosc1 0x94 frame (2 zstd blocks + 1 raw block) decodes byte-exactly")
    bad = bytearray(frame)
    bad[2] = 0x95
    expect_fail(lambda: z.blosc_decode(bytes(bad), len(raw)), z.H5Error, "blosc rejects unexpected flags")
    expect_fail(lambda: z.blosc_decode(frame, len(raw) + 2), z.H5Error, "blosc rejects nbytes mismatch")


def test_btree() -> None:
    buf = bytearray(4096)

    def key(f: int, second: int = 0) -> bytes:
        return struct.pack("<II", 100, 0) + struct.pack("<QQQ", f, second, 0)

    def node(addr: int, level: int, keys: list[bytes], children: list[int]) -> None:
        body = b"TREE" + bytes([1, level]) + struct.pack("<H", len(children)) + struct.pack("<QQ", z.UNDEF, z.UNDEF)
        for i, child in enumerate(children):
            body += keys[i] + struct.pack("<Q", child)
        body += keys[-1]
        buf[addr:addr + len(body)] = body

    node(512, 0, [key(0), key(1), key(2), key(3)], [2000, 2100, 2200])
    node(1024, 0, [key(3), key(4), key(5), key(5, 4)], [2300, 2400, 2500])
    node(128, 1, [key(0), key(3), key(5, 4)], [512, 1024])
    zf = z.ZeaFile.__new__(z.ZeaFile)
    zf.raw = z.BytesReader(bytes(buf))
    info = {"shape": (6, 4), "btree": 128}
    check(all(zf.find_chunk(info, (f, 0))[0] == 2000 + 100 * f for f in range(6)),
          "chunk B-tree v1 descent resolves all 6 chunks")
    expect_fail(lambda: zf.find_chunk(info, (2, 1)), z.H5Error, "absent chunk raises")


def synthetic_frame(rng: random.Random) -> list[int]:
    """(16384 axial, 128 element) C order: noise floor plus a burst, like a probe frame."""
    out = []
    for a in range(16384):
        burst = 6000 <= a < 6400
        for e in range(128):
            x = round(rng.gauss(0, 2.2))
            if burst:
                x += int(300 * (((a * 3 + e) % 7) / 7.0 - 0.5))
            out.append(x)
    return out


def test_full_frame() -> None:
    import check_download as cd
    import common as c
    import twente_plan as tp
    rng = random.Random(7)
    vals = synthetic_frame(rng)
    raw = struct.pack(f"<{len(vals)}h", *vals)
    check(len(raw) == tp.CHUNK_NBYTES, "synthetic frame is 4,194,304 bytes")
    frame = make_frame(raw, 524288, rng=rng)
    decoded = z.blosc_decode(frame, tp.CHUNK_NBYTES)
    check(decoded == raw, "full-size frame with out-of-order blosc blocks decodes byte-exactly")
    em = c.to_element_major(decoded)
    ok = len(em) == tp.CHUNK_NBYTES
    for _ in range(20000):
        a, e = rng.randrange(16384), rng.randrange(128)
        ok &= struct.unpack_from("<h", em, 2 * (e * 16384 + a))[0] == vals[a * 128 + e]
    check(ok, "element-major transposition: stored (a, e) -> e * 16384 + a")
    check(em[:2 * 16384] == struct.pack("<16384h", *vals[0::128]), "element 0 trace is contiguous")
    with tempfile.TemporaryDirectory() as tmp:
        good = Path(tmp) / "c.blosc"
        good.write_bytes(frame)
        check(cd.chunk(good, len(frame)) == 0, "check_download accepts the synthetic frame")
        bad = Path(tmp) / "b.blosc"
        bad.write_bytes(frame[:-1])
        check(cd.chunk(bad, len(frame) - 1) != 0, "check_download rejects a truncated frame")
    short = bytearray(frame)
    short[4:8] = struct.pack("<I", tp.CHUNK_NBYTES - 2)
    expect_fail(lambda: z.blosc_decode(bytes(short), tp.CHUNK_NBYTES), z.H5Error, "blosc rejects a short-nbytes frame")
    st = c.frame_stats(em)
    c.check_frame("synthetic", st)
    check(True, f"plausible frame passes the content rules (stdev {st['stdev']}, distinct {st['distinct']})")
    expect_fail(lambda: c.check_frame("constant", c.frame_stats(bytes(tp.CHUNK_NBYTES))), SystemExit,
                "constant frame is fatal")
    even = struct.pack(f"<{len(vals)}h", *[2 * (x // 2) for x in vals])
    expect_fail(lambda: c.check_frame("even", c.frame_stats(even)), SystemExit, "even-lattice frame is fatal")
    flat = bytearray(em)
    flat[5 * 32768:6 * 32768] = bytes(32768)
    expect_fail(lambda: c.check_frame("flat", c.frame_stats(bytes(flat))), SystemExit, "flat element trace is fatal")


def test_plan() -> None:
    import twente_plan as tp
    check(tp.FRAMES == (33, 100, 166, 233, 300, 366), "six evenly spaced frames (33, 100, 166, 233, 300, 366)")
    check(all(0 <= f < tp.N_FRAMES for f in tp.FRAMES), "frames inside 0..399")


def main() -> None:
    test_lookup3()
    test_bitshuffle()
    test_blosc()
    test_btree()
    test_full_frame()
    test_plan()
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
