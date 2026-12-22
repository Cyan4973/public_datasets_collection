#!/usr/bin/env python3
"""Self-test of the adapted flacfull decoder on synthetic FLAC streams.

A tiny stdlib FLAC encoder writes mono 16-bit streams shaped like Vallen
DataFormat-2 BLOBs (STREAMINFO 44.1 kHz placeholder, blocksize 4096) and
variants: frame rate code 9 / 0 / 10, sample-size code 4 / 0, an all-zero
STREAMINFO MD5 and a real MD5, single-frame and multi-frame streams with a
short final frame, and subframes of every kind (CONSTANT, VERBATIM, FIXED
0-4, LPC 1-12, wasted bits, Rice and Rice2, escaped partitions).

Checks: the decoded PCM equals the encoded PCM exactly; a flipped residual
byte, a wrong non-zero MD5, a wrong total-sample count and a reserved
sample-size code are all rejected.
"""
from __future__ import annotations

import hashlib
import math
import random
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacfull  # noqa: E402

BS = 4096


class BW:
    def __init__(self):
        self.v = 0
        self.n = 0

    def put(self, val: int, k: int) -> None:
        if k:
            self.v = (self.v << k) | (val & ((1 << k) - 1))
            self.n += k

    def unary(self, q: int) -> None:
        self.put(0, q)
        self.put(1, 1)

    def bytes(self) -> bytes:
        pad = (-self.n) % 8
        return (self.v << pad).to_bytes((self.n + pad) // 8, "big")


def utf8_num(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    if n < 0x800:
        return bytes([0xC0 | (n >> 6), 0x80 | (n & 63)])
    return bytes([0xE0 | (n >> 12), 0x80 | ((n >> 6) & 63), 0x80 | (n & 63)])


def frame_header(fn: int, bs: int, rate_code: int, size_code: int) -> bytes:
    b3 = size_code << 1  # mono (channel code 0), reserved bit 0
    if bs == BS:
        h = bytes([0xFF, 0xF8, (12 << 4) | rate_code, b3]) + utf8_num(fn)
    else:
        h = bytes([0xFF, 0xF8, (7 << 4) | rate_code, b3]) + utf8_num(fn) + (bs - 1).to_bytes(2, "big")
    return h + bytes([flacfull.crc8_of(h)])


def put_residual(w: BW, res: list, order: int, bs: int, method: int, porder: int, escape_part) -> None:
    w.put(method, 2)
    w.put(porder, 4)
    pbits, esc = (4, 15) if method == 0 else (5, 31)
    per = bs >> porder
    i = 0
    for part in range(1 << porder):
        n = per - (order if part == 0 else 0)
        chunk = res[i:i + n]
        i += n
        if part == escape_part:
            width = max(1, max((abs(r).bit_length() + 1 for r in chunk), default=1))
            w.put(esc, pbits)
            w.put(width, 5)
            for r in chunk:
                w.put(r, width)
            continue
        mean = sum(abs(r) for r in chunk) / max(1, len(chunk))
        k = max(0, min(esc - 1, int(mean).bit_length()))
        w.put(k, pbits)
        for r in chunk:
            u = (r << 1) if r >= 0 else ((-r) << 1) - 1
            w.unary(u >> k)
            w.put(u, k)


FIXED_C = {0: [], 1: [1], 2: [2, -1], 3: [3, -3, 1], 4: [4, -6, 4, -1]}


def predict(x: list, i: int, coefs: list, shift: int) -> int:
    return sum(c * x[i - 1 - j] for j, c in enumerate(coefs)) >> shift


def ae_burst(rng: random.Random, n: int, amp: float, eff: int) -> list:
    """Pretrigger noise + decaying ringing burst (an AE-hit-like waveform)."""
    lo, hi = -(1 << (eff - 1)), (1 << (eff - 1)) - 1
    out = []
    for i in range(n):
        v = rng.gauss(0, 1.2)
        if i >= 500:
            t = i - 500
            v += amp * math.exp(-t / 700.0) * math.sin(t * 0.24 + 0.3 * math.sin(t * 0.01))
        out.append(max(lo, min(hi, int(round(v)))))
    return out


def make_stream(seed: int, nframes: int, last_bs: int, rate_code: int, size_code: int, real_md5: bool,
                kinds: list[str]):
    rng = random.Random(seed)
    frames, pcm_all = [], []
    for fn in range(nframes):
        bs = last_bs if fn == nframes - 1 else BS
        kind = kinds[fn % len(kinds)]
        w = BW()
        w.put(0, 1)
        if kind == "CONSTANT":
            val = rng.randint(-300, 300)
            w.put(0, 6)
            w.put(0, 1)
            w.put(val, 16)
            x = [val] * bs
        elif kind == "VERBATIM":
            w.put(1, 6)
            w.put(0, 1)
            x = [rng.randint(-32768, 32767) for _ in range(bs)]
            for v in x:
                w.put(v, 16)
        else:
            wasted = 2 if kind.endswith("W") else 0
            eff = 16 - wasted
            sig = ae_burst(rng, bs, (9000 >> wasted) * rng.random() + 20, eff)
            if kind.startswith("FIXED"):
                order = fn % 5
                coefs, shift = FIXED_C[order], 0
                w.put(8 + order, 6)
            else:
                order = 1 + (fn * 5 + seed) % 12
                shift = 9 + fn % 5
                coefs = [rng.randint(-2048, 2047) for _ in range(order)]
                coefs[0] = rng.randint(1200, 2047)
                w.put(32 + order - 1, 6)
            if wasted:
                w.put(1, 1)
                w.put(0, wasted - 1)
                w.put(1, 1)
            else:
                w.put(0, 1)
            for v in sig[:order]:
                w.put(v, eff)
            if kind.startswith("LPC"):
                w.put(12 - 1, 4)
                w.put(shift, 5)
                for c in coefs:
                    w.put(c, 12)
            res = [sig[i] - predict(sig, i, coefs, shift) for i in range(order, bs)]
            porder = 0 if bs != BS else (fn + seed) % 5
            put_residual(w, res, order, bs, (fn + seed) % 2, porder, 0 if (fn + seed) % 3 == 0 else None)
            x = [v << wasted for v in sig]
        body = frame_header(fn, bs, rate_code, size_code) + w.bytes()
        frames.append(body + flacfull.crc16_of(body).to_bytes(2, "big"))
        pcm_all.extend(x)
    pcm = array("h", pcm_all)
    le = array("h", pcm_all)
    if sys.byteorder != "little":
        le.byteswap()
    md5 = hashlib.md5(le.tobytes()).digest() if real_md5 else b"\x00" * 16
    total = BS * (nframes - 1) + last_bs
    si = struct.pack(">HH", BS, BS) + (0).to_bytes(3, "big") + (0).to_bytes(3, "big")
    si += ((44100 << 44) | (0 << 41) | (15 << 36) | total).to_bytes(8, "big") + md5
    meta = bytes([0x80]) + (34).to_bytes(3, "big") + si
    return b"fLaC" + meta + b"".join(frames), pcm


def expect_fail(data: bytes, why: str) -> None:
    try:
        flacfull.decode(data, want_pcm=True)
    except (flacfull.DecodeError, IndexError):
        return
    raise AssertionError(f"decoder accepted {why}")


def main() -> None:
    cases = [
        # (seed, nframes, last_bs, rate_code, size_code, real_md5, kinds)
        (1, 1, BS, 9, 4, False, ["LPC"]),          # exactly the Vallen shape
        (2, 1, BS, 9, 4, False, ["FIXED"]),
        (3, 1, BS, 9, 4, False, ["LPCW"]),
        (4, 1, BS, 0, 0, False, ["LPC"]),
        (5, 1, BS, 10, 4, True, ["LPC"]),
        (6, 1, BS, 9, 4, False, ["VERBATIM"]),
        (7, 1, BS, 9, 4, False, ["CONSTANT"]),
        (8, 24, 777, 9, 4, True, ["LPC", "FIXED", "CONSTANT", "VERBATIM", "LPCW", "FIXEDW"]),
        (9, 140, 1234, 9, 0, False, ["LPC", "FIXED", "LPCW"]),
    ]
    streams = []
    for c in cases:
        data, pcm = make_stream(*c)
        info, _cv, _o, st, got = flacfull.decode(data, want_pcm=True)
        assert got == pcm, f"PCM mismatch for case {c[:6]}"
        assert st["md5_checked"] == c[5], st
        assert info["sample_rate"] == 44100 and info["total_samples"] == len(pcm)
        streams.append((c, data))
    # corruptions
    _c, single = streams[0]
    bad = bytearray(single)
    bad[len(single) - 400] ^= 0x10
    expect_fail(bytes(bad), "a flipped residual byte")
    _c, md5case = streams[4]
    bad = bytearray(md5case)
    bad[4 + 4 + 18] ^= 0x01  # first MD5 byte in STREAMINFO
    expect_fail(bytes(bad), "a wrong non-zero MD5")
    bad = bytearray(single)
    tot_off = 4 + 4 + 10  # STREAMINFO byte 10..17 hold rate/ch/bps/total
    tot = int.from_bytes(bad[tot_off:tot_off + 8], "big") + 1
    bad[tot_off:tot_off + 8] = tot.to_bytes(8, "big")
    expect_fail(bytes(bad), "a wrong STREAMINFO total")
    data, _pcm = make_stream(11, 1, BS, 9, 2, False, ["LPC"])  # size code 2 = 12 bit
    expect_fail(data, "sample-size code 2")
    print(f"selftest ok: {len(cases)} synthetic streams decoded bit-exact, 4 corruptions rejected")


if __name__ == "__main__":
    main()
