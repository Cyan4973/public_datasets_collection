"""Synthetic WFDB format-212 fixtures for the build and verify self-tests.

The encoder here is written from the WFDB format-212 definition (two 12-bit
two's-complement samples per 3 bytes: byte0 = low 8 bits of sample A, low
nibble of byte1 = high 4 bits of A, high nibble of byte1 = high 4 bits of B,
byte2 = low 8 bits of B) and is independent of both decoders.
"""
from __future__ import annotations

import random


def encode_212(values: list[int]) -> bytes:
    if len(values) % 2:
        raise ValueError("synthetic encoder only handles an even sample count")
    out = bytearray()
    for i in range(0, len(values), 2):
        a = values[i]
        b = values[i + 1]
        for v in (a, b):
            if not -2048 <= v <= 2047:
                raise ValueError(f"value {v} outside 12-bit range")
        ua = a & 0xFFF
        ub = b & 0xFFF
        out.append(ua & 0xFF)
        out.append(((ua >> 8) & 0x0F) | (((ub >> 8) & 0x0F) << 4))
        out.append(ub & 0xFF)
    return bytes(out)


def wfdb_checksum(values: list[int]) -> int:
    s = sum(values) & 0xFFFF
    return s - 0x10000 if s >= 0x8000 else s


def synthetic_signals(seed: int = 212, n: int = 6000) -> dict[str, list[int]]:
    """Two foot signals with every edge code: -2048 (invalid/rail), 2047,
    -1, 0, 1, sign-boundary codes -2047/2046, and a gait-like square/ramp
    waveform with noise."""
    rng = random.Random(seed)
    left = [-2048, 2047, -1, 0, 1, -2047, 2046, 0x7FF - 4096 + 1]
    while len(left) < n:
        phase = len(left) % 330
        base = -1900 if phase < 130 else 600 + (phase - 130) * 2
        left.append(max(-2048, min(2047, base + rng.randint(-40, 40))))
    right = []
    while len(right) < n:
        phase = (len(right) + 165) % 330
        base = -2048 if phase < 100 else (-1800 if phase < 130 else 400 + phase)
        right.append(max(-2048, min(2047, base + rng.randint(-25, 25))))
    right[0] = -2048  # header initial value will be written as -32768
    return {"let": left[:n], "rit": right[:n]}


def synthetic_header(record: str, sig: dict[str, list[int]], gain: int = 3000) -> str:
    n = len(sig["let"])
    lines = [f"{record} 2 300 {n}"]
    for ext, desc in (("let", "left-foot"), ("rit", "right-foot")):
        v = sig[ext]
        init = -32768 if v[0] == -2048 else v[0]
        lines.append(f"{record}.{ext} 212 {gain} 12 0 {init} {wfdb_checksum(v)} 0 {desc}")
    return "\n".join(lines) + "\n"
