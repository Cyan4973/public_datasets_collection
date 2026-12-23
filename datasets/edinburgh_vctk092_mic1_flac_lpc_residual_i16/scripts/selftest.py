#!/usr/bin/env python3
"""Self-test of both residual decoders on synthetic, fully valid FLAC streams.

A tiny stdlib FLAC encoder writes a 48 kHz / mono / 16-bit / blocksize-4096
stream with the pinned vendor string, 140 frames (frame numbers > 127 need
2-byte UTF-8 coding), a short final frame (16-bit blocksize code 7, plus streams whose final
frame uses the table blocksize codes 1, 3, 4, 8 and 11), and
subframes of every kind:
- CONSTANT and VERBATIM;
- FIXED orders 0-4;
- LPC orders 1-12, with precisions 12-15 and shifts 9-13;
- wasted-bits FIXED and LPC subframes;
- Rice (4-bit) and Rice2 (5-bit) partitions, partition orders 0-3, an
  escaped partition and a zero-width escaped partition.

Checks:
- flacres.decode_residuals and flacbits.decode both return exactly the
  residuals written (warm-up excluded, frame order);
- both verify the PCM MD5;
- a flipped byte makes both fail;
- a stream with a residual outside int16 raises the range error in both.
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
import flacbits  # noqa: E402
import flacres  # noqa: E402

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


FIXED_BS_CODES = {192: 1, 576: 2, 1152: 3, 2304: 4, 256: 8, 512: 9, 1024: 10, 2048: 11, 4096: 12}


def frame_header(fn: int, bs: int) -> bytes:
    if bs in FIXED_BS_CODES:
        # libFLAC codes a short final frame with a table size when one fits
        h = bytes([0xFF, 0xF8, (FIXED_BS_CODES[bs] << 4) | 0x0A, 0x08]) + utf8_num(fn)
    else:
        h = bytes([0xFF, 0xF8, 0x7A, 0x08]) + utf8_num(fn) + (bs - 1).to_bytes(2, "big")
    return h + bytes([flacres.crc8_of(h)])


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
            width = max((abs(r).bit_length() + 1 for r in chunk if r), default=0)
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


def assemble(frames: list, pcm_all: list, total: int) -> bytes:
    pcm = array("h", pcm_all)
    if sys.byteorder != "little":
        pcm.byteswap()
    md5 = hashlib.md5(pcm.tobytes()).digest()
    vendor = flacres.PINNED_VENDOR.encode()
    si = struct.pack(">HH", BS, BS) + (0).to_bytes(3, "big") + (0).to_bytes(3, "big")
    si += ((48000 << 44) | (0 << 41) | (15 << 36) | total).to_bytes(8, "big") + md5
    vc = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
    meta = bytes([0]) + (34).to_bytes(3, "big") + si
    meta += bytes([4]) + len(vc).to_bytes(3, "big") + vc
    meta += bytes([0x81]) + (8192).to_bytes(3, "big") + b"\x00" * 8192
    return b"fLaC" + meta + b"".join(frames)


def make_stream(seed: int = 11, last_bs: int = 1234):
    rng = random.Random(seed)
    nframes = 140
    pcm_all: list = []
    frames: list = []
    expected: list = []
    for fn in range(nframes):
        bs = last_bs if fn == nframes - 1 else BS
        w = BW()
        w.put(0, 1)
        if fn % 7 == 0:
            kind = "LPC"
        elif fn % 7 in (1, 4):
            kind = "FIXED"
        elif fn in (2, 62):
            kind = "CONSTANT"
        elif fn in (3, 90):
            kind = "VERBATIM"
        else:
            kind = "LPC" if fn % 2 else "FIXED"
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
            wasted = {30: 2, 41: 1, 44: 3}.get(fn, 0)
            eff = 16 - wasted
            amp = 4000 >> wasted
            ph = rng.random() * 6.283
            sig = []
            acc = 0.0
            silent = fn == 46  # zero-width escape partition
            for i in range(bs):
                acc = 0.95 * acc + rng.gauss(0, 150 >> wasted)
                sig.append(0 if silent else int(amp * math.sin(ph + i * 0.011 * (1 + fn % 5)) + acc))
            sig = [max(-(1 << (eff - 1)), min((1 << (eff - 1)) - 1, s)) for s in sig]
            if kind == "FIXED":
                order = fn % 5
                coefs, shift = FIXED_C[order], 0
                w.put(8 + order, 6)
            else:
                order = 1 + (fn % 12)
                shift = 9 + fn % 5
                prec = 12 + fn % 4
                lim = (1 << (prec - 1)) - 1
                # stable predictor: sum |c_j| / 2^shift < 0.9
                budget = int(0.9 * (1 << shift))
                c0 = min(lim, rng.randint(budget // 2, budget * 3 // 4))
                coefs = [c0]
                left = budget - c0
                for _ in range(order - 1):
                    c = rng.randint(0, max(0, left // 2))
                    left -= c
                    coefs.append(min(lim, c) * rng.choice((-1, 1)))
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
                w.put(prec - 1, 4)
                w.put(shift, 5)
                for c in coefs:
                    w.put(c, prec)
            res = [sig[i] - predict(sig, i, coefs, shift) for i in range(order, bs)]
            if kind == "LPC":
                # LPC: draw the residual first, then synthesize the signal
                res = [int(rng.gauss(0, 120 >> wasted)) for _ in range(order, bs)]
                if fn == 49:
                    res[5] = 9000 >> wasted
                sig = sig[:order]
                for i in range(order, bs):
                    sig.append(res[i - order] + predict(sig, i, coefs, shift))
                assert all(abs(v) < (1 << (eff - 1)) for v in sig), "synthetic LPC overflow"
            method = 1 if fn % 2 else 0
            porder = 0 if bs != BS else fn % 4
            esc_part = 0 if fn in (21, 46) else None
            put_residual(w, res, order, bs, method, porder, esc_part)
            expected.extend(res)
            x = [v << wasted for v in sig]
        body = frame_header(fn, bs) + w.bytes()
        frames.append(body + flacres.crc16_of(body).to_bytes(2, "big"))
        pcm_all.extend(x)
    total = BS * (nframes - 1) + last_bs
    return assemble(frames, pcm_all, total), expected


def make_overflow_stream() -> bytes:
    # one FIXED order-1 frame whose residual (+60000) does not fit int16
    sig = [(-30000 if i % 2 else 30000) for i in range(BS)]
    w = BW()
    w.put(0, 1)
    w.put(9, 6)
    w.put(0, 1)
    w.put(sig[0], 16)
    res = [sig[i] - sig[i - 1] for i in range(1, BS)]
    put_residual(w, res, 1, BS, 1, 0, None)
    body = frame_header(0, BS) + w.bytes()
    return assemble([body + flacres.crc16_of(body).to_bytes(2, "big")], sig, BS)


def main() -> None:
    data, expected = make_stream()
    info, got, st = flacres.decode_residuals(data)
    assert list(got) == expected, "flacres residuals differ"
    assert st["frames"] == 140 and st["CONSTANT"] == 2 and st["VERBATIM"] == 2, st
    assert st["wasted_bits_subframes"] == 3 and st["escape_partitions"] == 2, st
    assert set(st["fixed_orders"]) == {"0", "1", "2", "3", "4"}, st["fixed_orders"]
    assert len(st["lpc_orders"]) == 12 and set(st["lpc_precisions"]) == {"12", "13", "14", "15"}, st
    meta, got2, md5, nfr = flacbits.decode(data)
    assert list(got2) == expected, "flacbits residuals differ"
    assert md5 == info["md5"] and nfr == 140
    assert got.tobytes() == got2.tobytes()
    # final short frames coded with fixed table blocksize codes (as libFLAC does)
    for code_bs in (192, 1152, 2304, 256, 2048):
        d2, exp2 = make_stream(seed=code_bs, last_bs=code_bs)
        _, r1, _ = flacres.decode_residuals(d2)
        _, r2, _, _ = flacbits.decode(d2)
        assert list(r1) == exp2 and list(r2) == exp2, f"table blocksize {code_bs}"
    bad = bytearray(data)
    bad[len(data) - 3000] ^= 0x10
    bad = bytes(bad)
    for name, fn in (("flacres", lambda: flacres.decode_residuals(bad)), ("flacbits", lambda: flacbits.decode(bad))):
        try:
            fn()
        except (flacres.FlacError, flacbits.BitsError):
            continue
        raise AssertionError(f"{name} accepted a corrupted stream")
    ov = make_overflow_stream()
    for name, fn, exc in (("flacres", lambda: flacres.decode_residuals(ov), flacres.ResidualRangeError),
                          ("flacbits", lambda: flacbits.decode(ov), flacbits.RangeExceeded)):
        try:
            fn()
        except exc:
            continue
        raise AssertionError(f"{name} did not flag an out-of-int16 residual")
    print(f"selftest ok: {st['frames']} frames, {len(expected)} residuals, kinds "
          f"{dict((k, st[k]) for k in ('CONSTANT', 'VERBATIM', 'FIXED', 'LPC'))}, "
          f"wasted={st['wasted_bits_subframes']} escapes={st['escape_partitions']}")


if __name__ == "__main__":
    main()
