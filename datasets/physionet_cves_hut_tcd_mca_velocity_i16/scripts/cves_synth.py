"""Synthetic 10-signal WFDB format-16 head-up-tilt-like record for self-tests.

Built with struct (explicit little-endian), independent of the decoders.
mcar carries a pulsatile envelope on a DAQ lattice, updated every 10 samples
(the 50 Hz envelope hold of the kept regime) with +/-1 DAQ step of in-hold
noise (active in every window);
mcal is a disconnected-probe-like level with +/-3 DAQ steps of noise (never
active); the other eight signals are simple ramps or sinusoids.
"""
from __future__ import annotations

import math
import random
import struct

NAMES = ("marker", "ecg", "abp", "mcar", "mcal", "radi", "thermst", "flow_rate", "o2", "co2")
UNITS = ("NU", "mV", "mmHg", "cm/s", "cm/s", "cm/s", "NU", "NU", "mmHg", "mmHg")


def make_record(record: str = "s9999-head-up-tilt", nsamp: int = 130_000, seed: int = 7):
    """Return (header_text, dat_bytes, columns) for a synthetic record."""
    rng = random.Random(seed)
    q = 20.0 / 65536.0
    gains = [1000.0, 2000.0, 300.0, 17347.90898203593, 19661.0, 15000.0, 50.0, 80.0, 900.0, 1300.0]
    baselines = [0, -100, -31000, -39840, -100, -20000, 10, 20, -4000, -30000]
    cols: list[list[int]] = [[] for _ in NAMES]
    for n in range(nsamp):
        t = n / 500.0
        th = (n - n % 10) / 500.0  # envelope value held for 10 samples
        volts_r = 1.2 + 0.6 * max(0.0, math.sin(2 * math.pi * 1.1 * th)) ** 0.5 + 0.1 * math.sin(2 * math.pi * 0.05 * th)
        volts_r += q * rng.randint(-1, 1)
        volts_l = 0.002 + q * rng.randint(-3, 3)
        phys = [
            float(n % 5000 == 0),
            0.5 * math.sin(2 * math.pi * 1.1 * t),
            90 + 20 * math.sin(2 * math.pi * 1.1 * t),
            round(volts_r / q) * q,
            volts_l,
            0.3 + 0.2 * math.sin(2 * math.pi * 1.1 * t + 0.4),
            36.5,
            1.0 + math.sin(t),
            4.0 + 0.5 * math.sin(0.2 * t),
            23.0 + 7 * math.sin(2 * math.pi * 0.25 * t),
        ]
        for i, value in enumerate(phys):
            code = int(round(value * gains[i] + baselines[i]))
            cols[i].append(max(-32767, min(32767, code)))
    frames = bytearray()
    pack = struct.Struct("<10h").pack
    for n in range(nsamp):
        frames += pack(*(cols[i][n] for i in range(10)))
    lines = [f"{record} 10 500 {nsamp}"]
    for i, name in enumerate(NAMES):
        checksum = sum(cols[i]) % 65536
        lines.append(
            f"{record}.dat 16 {gains[i]!r}({baselines[i]})/{UNITS[i]} 16 0 {cols[i][0]} {checksum} 0 {name}"
        )
    return "\n".join(lines) + "\n", bytes(frames), cols
