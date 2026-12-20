#!/usr/bin/env python3
"""Self-test of the binary decoders in zea_h5.py on synthetic inputs.

* lookup3 against the published hashlittle test vectors
* bitunshuffle(bitshuffle(x)) == x on random and structured int16 data, and
  bitshuffle against an independent bit-by-bit definition
* a synthetic blosc1 frame (flags 0x94, typesize 2, 3 blocks: two zstd
  compressed, one stored raw) built with the zstd CLI decodes byte-exactly
* a hand-built version-1 chunk B-tree (two levels) resolves every chunk
* a synthetic full-size us4us chunk (17 events x 470 x 512 int16, 524,288-byte
  blosc blocks stored in shuffled order, as multi-threaded blosc writes them)
  decodes to exactly 8,181,760 bytes and splits back into the 17 events;
  check_download's frame check accepts it and rejects a truncated frame
* the shared content rules: a no-transmission event is classified as such,
  an off-lattice event is fatal, a plausible event passes
* the receive column -> element rule E(tx, j) = sorted(A(tx))[j] at
  tx = 0, 256, 257, 500, 767, 768, 1019
* the chunk plan avoids every damaged transmitter and the partial last chunk

Copied from datasets/hf_openhrf_ulmshare_mouse_brain_iq_i16/scripts/selftest.py
and extended for this recipe.
"""
from __future__ import annotations

import random
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402


def check(cond: bool, what: str) -> None:
    if not cond:
        raise SystemExit(f"SELFTEST FAIL: {what}")
    print(f"ok  {what}")


def test_lookup3() -> None:
    check(z.lookup3(b"") == 0xDEADBEEF, "lookup3('') == 0xdeadbeef")
    check(z.lookup3(b"Four score and seven years ago") == 0x17770551, "lookup3 vector 1")
    check(z.lookup3(b"Four score and seven years ago", 1) == 0xCD628161, "lookup3 vector 2")


def reference_bit(buf: bytes, n: int, element: int, byte_pos: int, bit: int) -> int:
    return (buf[element * 2 + byte_pos] >> bit) & 1


def test_bitshuffle() -> None:
    rng = random.Random(1234)
    n = 8 * 97
    vals = [rng.randint(-32768, 32767) for _ in range(n)]
    raw = struct.pack(f"<{n}h", *vals)
    shuffled = z.bitshuffle(raw, 2)
    plane = n // 8
    ok = True
    for e in range(0, n, 13):
        for byte_pos in range(2):
            for bit in range(8):
                got = (shuffled[(byte_pos * 8 + bit) * plane + e // 8] >> (e % 8)) & 1
                ok &= got == reference_bit(raw, n, e, byte_pos, bit)
    check(ok, "bitshuffle matches the plane layout definition")
    check(z.bitunshuffle(shuffled, 2) == raw, "bitunshuffle inverts bitshuffle (random int16)")
    smooth = struct.pack(f"<{n}h", *[int(12000 * ((i % 37) / 37 - 0.5)) for i in range(n)])
    check(z.bitunshuffle(z.bitshuffle(smooth, 2), 2) == smooth, "bitunshuffle inverts bitshuffle (structured int16)")


def zstd_compress(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-7", "-c"], input=data, capture_output=True, check=True).stdout


def test_blosc() -> None:
    rng = random.Random(99)
    blocksize = 4096
    n = (2 * blocksize + 1024) // 2
    vals = [int(3000 * ((i % 50) / 50.0)) + rng.randint(-40, 40) for i in range(n)]
    raw = struct.pack(f"<{n}h", *vals)
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    payloads = []
    for i, block in enumerate(blocks):
        shuffled = z.bitshuffle(block, 2)
        if i == 2:
            payloads.append(struct.pack("<I", len(shuffled)) + shuffled)  # stored raw
        else:
            comp = zstd_compress(shuffled)
            payloads.append(struct.pack("<I", len(comp)) + comp)
    header_len = 16 + 4 * len(blocks)
    starts, pos = [], header_len
    for p in payloads:
        starts.append(pos)
        pos += len(p)
    frame = struct.pack("<BBBBIII", 2, 1, 0x94, 2, len(raw), blocksize, pos)
    frame += b"".join(struct.pack("<I", s) for s in starts) + b"".join(payloads)
    check(z.blosc_decode(frame, len(raw)) == raw, "blosc1 0x94 frame decodes byte-exactly")
    bad = bytearray(frame)
    bad[2] = 0x95
    try:
        z.blosc_decode(bytes(bad), len(raw))
        check(False, "blosc rejects unexpected flags")
    except z.H5Error:
        check(True, "blosc rejects unexpected flags")
    try:
        z.blosc_decode(frame, len(raw) + 2)
        check(False, "blosc rejects nbytes mismatch")
    except z.H5Error:
        check(True, "blosc rejects nbytes mismatch")


def test_btree() -> None:
    # rank-2 dataset (frames, 4) chunked (1, 4): chunk coordinate (f, 0).
    rank = 2
    key_size = 8 + 8 * (rank + 1)

    def key(f: int, second: int = 0) -> bytes:
        return struct.pack("<II", 100, 0) + struct.pack("<QQQ", f, second, 0)

    buf = bytearray(4096)
    leaves = {}
    # leaf A at 512: chunks 0..2, leaf B at 1024: chunks 3..5; root at 128
    def node(addr: int, level: int, keys: list[bytes], children: list[int]) -> None:
        body = b"TREE" + bytes([1, level]) + struct.pack("<H", len(children)) + struct.pack("<QQ", z.UNDEF, z.UNDEF)
        for i, child in enumerate(children):
            body += keys[i] + struct.pack("<Q", child)
        body += keys[-1]
        buf[addr:addr + len(body)] = body

    node(512, 0, [key(0), key(1), key(2), key(3)], [2000, 2100, 2200])
    node(1024, 0, [key(3), key(4), key(5), key(5, 4)], [2300, 2400, 2500])
    node(128, 1, [key(0), key(3), key(5, 4)], [512, 1024])
    reader = z.BytesReader(bytes(buf))
    zf = z.ZeaFile.__new__(z.ZeaFile)
    zf.raw = reader
    info = {"shape": (6, 4), "btree": 128}
    ok = all(zf.find_chunk(info, (f, 0))[0] == 2000 + 100 * f for f in range(6))
    check(ok, "chunk B-tree v1 descent resolves all 6 chunks")
    try:
        zf.find_chunk(info, (2, 1))
        check(False, "absent chunk raises")
    except z.H5Error:
        check(True, "absent chunk raises")
    del key_size, leaves


def synthetic_event(rng: random.Random, scale: int) -> list[int]:
    """Noise floor on the x4 lattice plus a burst, shaped like a probe event."""
    out = []
    for t in range(470):
        burst = 120 <= t < 200
        for r in range(512):
            if burst:
                x = int(scale * ((((t * 7 + r) % 29) / 29.0) - 0.5) * 2) + rng.randint(-200, 200)
            else:
                x = int(rng.gauss(0, 18))
            out.append(max(-32768, min(32764, x)) // 4 * 4)
    return out


def test_full_chunk() -> None:
    import common as c
    import us4us_plan as up
    import check_download as cd
    import tempfile
    rng = random.Random(7)
    events = [synthetic_event(rng, 9000 + 300 * k) for k in range(up.TX_PER_CHUNK)]
    raw = b"".join(struct.pack(f"<{len(e)}h", *e) for e in events)
    check(len(raw) == up.CHUNK_NBYTES, "synthetic chunk is 8,181,760 bytes")
    blocksize = 524288
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    payloads = []
    for block in blocks:
        comp = zstd_compress(z.bitshuffle(block, 2)) if len(block) % 16 == 0 else None
        payloads.append(struct.pack("<I", len(comp)) + comp)
    order = list(range(len(blocks)))
    rng.shuffle(order)                       # blocks written in completion order
    header_len = 16 + 4 * len(blocks)
    starts = [0] * len(blocks)
    body, pos = b"", header_len
    for i in order:
        starts[i] = pos
        body += payloads[i]
        pos += len(payloads[i])
    frame = struct.pack("<BBBBIII", 2, 1, 0x94, 2, len(raw), blocksize, pos)
    frame += b"".join(struct.pack("<I", s) for s in starts) + body
    decoded = z.blosc_decode(frame, up.CHUNK_NBYTES)
    check(decoded == raw, "full-size chunk with out-of-order blocks decodes byte-exactly")
    split_ok = all(decoded[k * up.EVENT_NBYTES:(k + 1) * up.EVENT_NBYTES] == struct.pack(f"<{240640}h", *events[k])
                   for k in range(up.TX_PER_CHUNK))
    check(split_ok, "decoded chunk splits into the 17 events at 481,280-byte boundaries")
    with tempfile.TemporaryDirectory() as tmp:
        good = Path(tmp) / "c.blosc"
        good.write_bytes(frame)
        check(cd.chunk(good, len(frame)) == 0, "check_download accepts the synthetic frame")
        bad = Path(tmp) / "b.blosc"
        bad.write_bytes(frame[:-1])
        check(cd.chunk(bad, len(frame) - 1) != 0, "check_download rejects a truncated frame")
    stats = c.event_stats(decoded[:up.EVENT_NBYTES])
    check(not c.is_no_transmit(stats), "burst event is not classified as no-transmission")
    c.check_event("synthetic", stats)
    check(True, "plausible event passes the content rules")
    quiet = struct.pack("<240640h", *[(rng.randint(-11, 11)) * 4 for _ in range(240640)])
    check(c.is_no_transmit(c.event_stats(quiet)), "noise-only event is classified as no-transmission")
    off = bytearray(decoded[:up.EVENT_NBYTES])
    off[0:2] = struct.pack("<h", 3)
    try:
        c.check_event("off_lattice", c.event_stats(bytes(off)))
        check(False, "off-lattice value is fatal")
    except SystemExit:
        check(True, "off-lattice value is fatal")


def test_plan_rule() -> None:
    import us4us_plan as up
    check(len(up.ALLOWED) == 51 and max(up.ALLOWED) == 59, "51 full chunks remain after removing damaged transmitters")
    bad = [c for c in up.ALLOWED if any(c * 17 <= d < c * 17 + 17 for d in up.DAMAGED)]
    check(not bad, "no allowed chunk contains a damaged transmitter")
    plans = [up.planned_chunks(i) for i in range(16)]
    check(all(len({s for s, _ in p}) == 3 for p in plans), "three distinct slices per file")
    check(len({c for p in plans for _, c in p}) >= 40, "transmit positions spread around the ring")


def test_rx_mapping() -> None:
    import common as c
    def rule(tx: int, j: int) -> int:
        if 257 <= tx <= 767:
            return j if j <= tx - 257 else j + 512
        return (tx + 256 + j) % 1024
    for tx in (0, 256, 257, 500, 767, 768, 1019):
        ap = c.rx_aperture(tx)
        check(len(set(ap)) == 512 and ap == sorted(ap), f"tx {tx}: 512 distinct ascending elements")
        check(all(ap[j] == rule(tx, j) for j in range(512)), f"tx {tx}: E(tx, j) matches the piecewise rule")
        check(set(ap) == {(tx + 256 + m) % 1024 for m in range(512)}, f"tx {tx}: aperture is the opposite half")
    check(c.rx_aperture(0)[0] == 256 and c.rx_aperture(0)[-1] == 767, "tx 0 receives on 256-767")
    check(c.rx_aperture(500)[243] == 243 and c.rx_aperture(500)[244] == 756, "tx 500 seam at column 244")
    check(c.rx_seam_column(500) == 244 and c.rx_seam_column(256) is None and c.rx_seam_column(768) is None,
          "seam column only for wrapped apertures")
    check(c.rx_column0_element(500) == 0 and c.rx_column0_element(1019) == 251, "column-0 element")


def main() -> None:
    test_lookup3()
    test_bitshuffle()
    test_blosc()
    test_btree()
    test_full_chunk()
    test_plan_rule()
    test_rx_mapping()
    print("SELFTEST PASS")


if __name__ == "__main__":
    main()
