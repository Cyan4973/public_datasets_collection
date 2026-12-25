"""Synthetic processed-trial CSV generator for the build/verify self-tests.

Mimics the release layout: ASCII, CRLF line ends (including a final CRLF),
header HEADER, 7 columns, Time on the 0.01 s lattice from 0 printed MATLAB
style ('0', '0.01', '57.04'), Flow as up to 15-significant-digit decimals with
'-0' / '0' deadband runs, plus a few exponent-notation tokens to exercise the
parsers beyond what the probed files contain."""
from __future__ import annotations

import random

HEADER = "Time [s],Pressure [cmH2O],Flow [L/s],V_tidal [L],Chest [mm],Abd [mm],InspInd"


def fmt_time(i: int) -> str:
    s, c = divmod(i, 100)
    if c == 0:
        return str(s)
    return f"{s}.{c:02d}".rstrip("0")


def synthetic_trial(seed: int, n: int, eol: str = "\r\n") -> tuple[str, list[float], list[str]]:
    rng = random.Random(seed)
    toks: list[str] = []
    while len(toks) < n:
        r = rng.random()
        if r < 0.15:
            toks.extend(["-0"] * rng.randrange(1, 30))
        elif r < 0.22:
            toks.extend(["0"] * rng.randrange(1, 10))
        elif r < 0.24:
            toks.append(f"{rng.uniform(-9, 9) * 1e-4:.4e}")
        else:
            x = rng.uniform(-1.2, 1.2)
            toks.append(repr(float(f"{x:.15g}")) if rng.random() < 0.5 else f"{x:.15g}")
    toks = toks[:n]
    lines = [HEADER]
    vt = 0.0
    for i, t in enumerate(toks):
        vt += float(t) * 0.01
        lines.append(",".join([fmt_time(i), f"{rng.uniform(-3, 10):.15g}", t, f"{vt:.15g}",
                               f"{rng.uniform(800, 950):.15g}", f"{rng.uniform(800, 950):.15g}",
                               str(rng.randrange(1, 5000)) if i < 5 else "0"]))
    text = eol.join(lines) + eol
    return text, [float(t) for t in toks], toks
