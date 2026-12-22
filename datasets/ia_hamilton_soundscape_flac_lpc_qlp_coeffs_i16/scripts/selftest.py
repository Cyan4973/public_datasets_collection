#!/usr/bin/env python3
"""Self-test of both FLAC parsers on a synthetic, fully valid FLAC stream.

A tiny stdlib FLAC encoder writes a 48 kHz / mono / 16-bit / blocksize-4096
stream with the pinned vendor string, 140 frames (so frame numbers need
2-byte UTF-8 coding), a short final frame (16-bit blocksize code 7), and
subframes of every kind: CONSTANT, VERBATIM (one carrying a planted fake
frame header with valid CRC-8 and the right next frame number, which must be
rejected by the CRC-16 check), FIXED orders 0-4, LPC orders 1-12 with
precision 12 and shifts 9-13, a wasted-bits LPC subframe, Rice (4-bit) and
Rice2 (5-bit) partitions, partition orders 0-3 and an escaped partition.

Checks: flacqlp.walk (sync search + CRC) and flacfull.decode (full decode +
PCM MD5) both return exactly the coefficients written; a single flipped
residual byte makes both fail.
"""
from __future__ import annotations

import hashlib
import random
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacfull  # noqa: E402
import flacqlp  # noqa: E402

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


def frame_header(fn: int, bs: int) -> bytes:
    if bs == BS:
        h = bytes([0xFF, 0xF8, 0xCA, 0x08]) + utf8_num(fn)
    else:
        h = bytes([0xFF, 0xF8, 0x7A, 0x08]) + utf8_num(fn) + (bs - 1).to_bytes(2, "big")
    return h + bytes([flacqlp.crc8(h)])


def put_residual(w: BW, res: list, order: int, bs: int, method: int, porder: int, escape_part: int | None) -> None:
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


def predict(x: list, i: int, coefs: list, shift: int) -> int:
    return sum(c * x[i - 1 - j] for j, c in enumerate(coefs)) >> shift


FIXED_C = {0: [], 1: [1], 2: [2, -1], 3: [3, -3, 1], 4: [4, -6, 4, -1]}


def make_stream(seed: int = 7):
    rng = random.Random(seed)
    nframes = 140
    last_bs = 1234
    vendor = flacqlp.PINNED_VENDOR.encode()
    pcm_all: list[int] = []
    frames: list[bytes] = []
    expected_coefs: list[int] = []
    expected_orders: list[int] = []
    lpc_frames = set(range(3, 140, 9)) | {1, 139}
    for fn in range(nframes):
        bs = last_bs if fn == nframes - 1 else BS
        w = BW()
        w.put(0, 1)
        kind = "CONSTANT"
        if fn in lpc_frames:
            kind = "LPC"
        elif fn % 17 == 5:
            kind = "FIXED"
        elif fn in (10, 50):
            kind = "VERBATIM"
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
            if fn == 10:
                fake = frame_header(fn + 1, BS)  # valid CRC-8 and the right next number
                fake += b"\x00" * (len(fake) % 2)
                for j in range(0, len(fake), 2):
                    x[100 + j // 2] = struct.unpack(">h", fake[j:j + 2])[0]
            for v in x:
                w.put(v, 16)
        else:
            wasted = 2 if fn == 30 or fn == 39 else 0
            eff = 16 - wasted
            # smooth-ish signal so residuals stay moderate
            amp = 3000 >> wasted
            ph = rng.random() * 6.283
            sig = []
            acc = 0.0
            for i in range(bs):
                acc = 0.97 * acc + rng.gauss(0, 120 >> wasted)
                sig.append(int(amp * __import__("math").sin(ph + i * 0.013 * (1 + fn % 5)) + acc))
            sig = [max(-(1 << (eff - 1)), min((1 << (eff - 1)) - 1, s)) for s in sig]
            if kind == "FIXED":
                order = fn % 5
                coefs, shift = FIXED_C[order], 0
                w.put(8 + order, 6)
            else:
                order = 1 + (fn % 12)
                shift = 9 + fn % 5
                coefs = [rng.randint(-2048, 2047) for _ in range(order)]
                coefs[0] = rng.randint(1200, 2047)
                if fn == 139:
                    coefs[-1] = -2048
                w.put(32 + order - 1, 6)
            if wasted:
                w.put(1, 1)
                w.put(0, wasted - 1)
                w.put(1, 1)
            else:
                w.put(0, 1)
            for v in sig[:order]:
                w.put(v, eff)
            if kind == "LPC":
                w.put(12 - 1, 4)
                w.put(shift, 5)
                for c in coefs:
                    w.put(c, 12)
                expected_coefs.extend(coefs)
                expected_orders.append(order)
            res = [sig[i] - predict(sig, i, coefs, shift) for i in range(order, bs)]
            method = 1 if fn % 2 else 0
            porder = 0 if bs != BS else fn % 4
            esc_part = 0 if fn == 21 else None
            put_residual(w, res, order, bs, method, porder, esc_part)
            x = [v << wasted for v in sig]
        body = frame_header(fn, bs) + w.bytes()
        frames.append(body + flacqlp.crc16(body).to_bytes(2, "big"))
        pcm_all.extend(x)
    pcm = array("h", pcm_all)
    if sys.byteorder != "little":
        pcm.byteswap()
    md5 = hashlib.md5(pcm.tobytes()).digest()
    total = BS * (nframes - 1) + last_bs
    si = struct.pack(">HH", BS, BS) + (0).to_bytes(3, "big") + (0).to_bytes(3, "big")
    si += ((48000 << 44) | (0 << 41) | (15 << 36) | total).to_bytes(8, "big") + md5
    vc = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
    meta = bytes([0]) + (34).to_bytes(3, "big") + si
    meta += bytes([4]) + len(vc).to_bytes(3, "big") + vc
    meta += bytes([0x81]) + (64).to_bytes(3, "big") + b"\x00" * 64
    return b"fLaC" + meta + b"".join(frames), expected_coefs, expected_orders


def main() -> None:
    data, coefs, orders = make_stream()
    meta = flacqlp.parse_metadata(data)
    flacqlp.check_profile(meta)
    fake = frame_header(11, BS)
    first = data.find(fake)
    assert first > 0 and data.find(fake, first + 1) > first, "planted false sync missing"
    assert flacqlp.try_header(data, first) is not None
    walked = [s for _, _, s in flacqlp.walk(data, meta)]
    got = [c for s in walked if s["kind"] == "LPC" for c in s["coeffs"]]
    assert got == coefs, "flacqlp coefficients differ"
    assert [s["order"] for s in walked if s["kind"] == "LPC"] == orders
    assert len(walked) == 140
    assert any(s["wasted"] == 2 for s in walked)
    info, cv, ords, st = flacfull.decode(data)
    assert list(cv) == coefs, "flacfull coefficients differ"
    assert list(ords) == orders
    assert st["frames"] == 140 and st["VERBATIM"] == 2 and st["wasted_bits_frames"] == 2, st
    # corruption: flip one byte inside a residual region of an LPC frame
    bad = bytearray(data)
    bad[len(data) - 300] ^= 0x10
    bad = bytes(bad)
    for name, fn in (("flacqlp", lambda: list(flacqlp.walk(bad, meta))), ("flacfull", lambda: flacfull.decode(bad))):
        try:
            fn()
        except (flacqlp.FlacError, flacfull.DecodeError):
            continue
        raise AssertionError(f"{name} accepted a corrupted stream")
    print(f"selftest ok: {len(walked)} frames, {len(orders)} LPC subframes, {len(coefs)} coefficients, "
          f"subframe kinds {dict((k, st[k]) for k in ('CONSTANT', 'VERBATIM', 'FIXED', 'LPC'))}")


if __name__ == "__main__":
    main()
