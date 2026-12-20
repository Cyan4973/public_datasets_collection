#!/usr/bin/env python3
"""Self-test for jpegcoef.py on synthetic baseline JPEGs built by a tiny encoder.

The encoder writes random quantized coefficient blocks directly (no pixel DCT)
into a syntactically complete baseline JPEG: SOI, DQT, SOF0, DHT x4, optional
DRI, SOS, entropy data (DPCM DC, run-length AC with ZRL/EOB, 0xFF00 stuffing,
1-padding and RSTn at restart boundaries), EOI.  Both decoders must recover the
exact luma coefficients in native MCU order, and must reject corrupted input.
"""
from __future__ import annotations

import random
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jpegcoef  # noqa: E402


def canonical_counts(nsym: int, desired: list[int]) -> list[int]:
    counts = [0] * 16
    left = nsym
    for i, d in enumerate(desired):
        take = min(d, left)
        counts[i] = take
        left -= take
    counts[15] += left
    kraft = sum(c * 2.0 ** -(i + 1) for i, c in enumerate(counts))
    assert kraft < 1.0, kraft
    return counts


def make_table(symbols: list[int], desired: list[int], rng: random.Random):
    syms = symbols[:]
    rng.shuffle(syms)
    counts = canonical_counts(len(syms), desired)
    codes = {}
    code = 0
    k = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            codes[syms[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return counts, bytes(syms), codes


class BitWriter:
    def __init__(self):
        self.out = bytearray()
        self.acc = 0
        self.n = 0

    def put(self, v: int, n: int):
        for i in range(n - 1, -1, -1):
            self.acc = (self.acc << 1) | ((v >> i) & 1)
            self.n += 1
            if self.n == 8:
                self.out.append(self.acc)
                if self.acc == 0xFF:
                    self.out.append(0)
                self.acc = 0
                self.n = 0

    def flush(self):
        if self.n:
            self.put((1 << (8 - self.n)) - 1, 8 - self.n)


def magnitude(v: int) -> tuple[int, int]:
    if v == 0:
        return 0, 0
    s = abs(v).bit_length()
    bits = v if v > 0 else v + (1 << s) - 1
    return s, bits


def random_block(rng: random.Random, dc_prev: int) -> list[int]:
    b = [0] * 64
    b[0] = max(-1000, min(1000, dc_prev + rng.choice([0, 0, 1, -1, rng.randint(-2047, 2047) // 4])))
    style = rng.random()
    for k in range(1, 64):
        p = 0.6 * (1 - k / 64) if style < 0.8 else 0.05
        if k > 50 and rng.random() < 0.02:
            b[k] = rng.choice([-1, 1])
        if rng.random() < p:
            b[k] = rng.choice([rng.randint(-3, 3), rng.randint(-60, 60), rng.randint(-1023, 1023)])
    if rng.random() < 0.05:
        b[63] = rng.choice([1, -1, 1023, -1023])  # forces long runs and no EOB
    if rng.random() < 0.05:
        b = [b[0]] + [0] * 63
        b[rng.choice([17, 33, 48, 63])] = rng.choice([5, -5])  # ZRL paths
    return b


def encode(width, height, sampling, dri, rng):
    hmax = max(h for h, v in sampling)
    vmax = max(v for h, v in sampling)
    mx = -(-width // (8 * hmax))
    my = -(-height // (8 * vmax))
    dc_syms = list(range(12))
    ac_syms = [0x00, 0xF0] + [(r << 4) | s for r in range(16) for s in range(1, 11)]
    t_dc = [make_table(dc_syms, [0, 1, 2, 3, 2, 1, 1, 1, 1], rng) for _ in range(2)]
    t_ac = [make_table(ac_syms, [0, 1, 1, 2, 3, 4, 6, 8, 10, 12, 14, 16, 20, 20, 10], rng) for _ in range(2)]
    nc = len(sampling)
    truth = []
    bw = BitWriter()
    data = bytearray()
    preds = [0] * nc
    dc_state = [0] * nc
    total = mx * my
    rst = 0
    for mcu in range(total):
        if dri and mcu and mcu % dri == 0:
            bw.flush()
            data += bw.out
            bw = BitWriter()
            data += bytes((0xFF, 0xD0 + rst))
            rst = (rst + 1) & 7
            preds = [0] * nc
        for ci, (h, v) in enumerate(sampling):
            tsel = 0 if ci == 0 else 1
            for _ in range(h * v):
                blk = random_block(rng, dc_state[ci])
                dc_state[ci] = blk[0]
                if ci == 0:
                    truth.extend(blk)
                diff = blk[0] - preds[ci]
                preds[ci] = blk[0]
                s, bits = magnitude(diff)
                c, l = t_dc[tsel][2][s]
                bw.put(c, l)
                if s:
                    bw.put(bits, s)
                run = 0
                last = max([k for k in range(1, 64) if blk[k]] or [0])
                for k in range(1, last + 1):
                    if blk[k] == 0:
                        run += 1
                        continue
                    while run > 15:
                        c, l = t_ac[tsel][2][0xF0]
                        bw.put(c, l)
                        run -= 16
                    s, bits = magnitude(blk[k])
                    c, l = t_ac[tsel][2][(run << 4) | s]
                    bw.put(c, l)
                    bw.put(bits, s)
                    run = 0
                if last < 63:
                    c, l = t_ac[tsel][2][0x00]
                    bw.put(c, l)
    bw.flush()
    data += bw.out
    out = bytearray(b"\xff\xd8")
    out += b"\xff\xe2" + struct.pack(">H", 2 + 14) + b"ICC_PROFILE\x00\x01\x01"
    for tq in range(2):
        out += b"\xff\xdb" + struct.pack(">H", 67) + bytes((tq,)) + bytes(rng.randint(1, 50) for _ in range(64))
    sof = struct.pack(">BHHB", 8, height, width, nc)
    for ci, (h, v) in enumerate(sampling):
        sof += bytes((ci + 1, (h << 4) | v, 0 if ci == 0 else 1))
    out += b"\xff\xc0" + struct.pack(">H", 2 + len(sof)) + sof
    for tc, tabs in ((0, t_dc), (1, t_ac)):
        for th in range(2):
            counts, vals, _ = tabs[th]
            body = bytes((tc << 4 | th,)) + bytes(counts) + vals
            out += b"\xff\xc4" + struct.pack(">H", 2 + len(body)) + body
    if dri:
        out += b"\xff\xdd" + struct.pack(">HH", 4, dri)
    sos = bytes((nc,))
    for ci in range(nc):
        t = 0 if ci == 0 else 1
        sos += bytes((ci + 1, (t << 4) | t))
    sos += bytes((0, 63, 0))
    out += b"\xff\xda" + struct.pack(">H", 2 + len(sos)) + sos
    out += data + b"\xff\xd9"
    return bytes(out), array("h", truth)


def main() -> int:
    rng = random.Random(20261220)
    cases = [
        (64, 48, [(2, 2), (1, 1), (1, 1)], 0),
        (64, 48, [(2, 2), (1, 1), (1, 1)], 5),
        (48, 64, [(2, 2), (1, 1), (1, 1)], 1),
        (40, 24, [(2, 1), (1, 1), (1, 1)], 7),
        (32, 32, [(1, 1)], 0),
        (128, 96, [(2, 2), (1, 1), (1, 1)], 3),
    ]
    n_ok = 0
    ff_bytes = 0
    for width, height, sampling, dri in cases:
        for rep in range(3):
            jpg, truth = encode(width, height, sampling, dri, rng)
            ff_bytes += jpg.count(b"\xff\x00")
            info = jpegcoef.parse_headers(jpg)
            a = jpegcoef.decode_luma_lut(jpg, info)
            b = jpegcoef.decode_luma_ref(jpg, info)
            if a != truth:
                first = next(i for i in range(min(len(a), len(truth))) if a[i] != truth[i]) if len(a) == len(truth) else -1
                print(f"FAIL lut case={width}x{height} {sampling} dri={dri} len {len(a)} vs {len(truth)} first_diff={first}")
                return 1
            if b != truth:
                print(f"FAIL ref case={width}x{height} {sampling} dri={dri}")
                return 1
            n_ok += 1
            # corruption must be detected or change output
            bad = bytearray(jpg)
            pos = info["scan_start"] + (len(jpg) - info["scan_start"]) // 2
            bad[pos] ^= 0x5A
            if bad[pos] == 0xFF or bad[pos - 1] == 0xFF:
                bad[pos] ^= 0x01
            for fn in (jpegcoef.decode_luma_lut, jpegcoef.decode_luma_ref):
                try:
                    got = fn(bytes(bad))
                except (jpegcoef.JpegError, IndexError):
                    continue
                if got == truth and len(sampling) == 1:
                    # with chroma present a flip may land in chroma bits only
                    print(f"FAIL corruption undetected by {fn.__name__}")
                    return 1
            # truncation must fail
            for fn in (jpegcoef.decode_luma_lut, jpegcoef.decode_luma_ref):
                try:
                    fn(jpg[:-40] + b"\xff\xd9")
                except (jpegcoef.JpegError, IndexError):
                    pass
                else:
                    print(f"FAIL truncation undetected by {fn.__name__}")
                    return 1
    if ff_bytes == 0:
        print("FAIL synthetic streams never exercised 0xFF00 stuffing")
        return 1
    print(f"selftest ok cases={n_ok} stuffed_ff={ff_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
