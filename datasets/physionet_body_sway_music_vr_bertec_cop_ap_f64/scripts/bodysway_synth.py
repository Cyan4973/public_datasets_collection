"""Synthetic body-sway trial CSV text for parser self-tests (no network).

Mimics the upstream layout: header 'Time,Fz,Mx,My,CoPx,CoPy', CRLF line ends,
every token printed with exactly 6 decimals, Time = row index / 1000 s,
CoPx = -My/Fz and CoPy = Mx/Fz rounded to 6 decimals, and whole-row
sample-and-hold repeats."""
from __future__ import annotations

import random

HEADER = "Time,Fz,Mx,My,CoPx,CoPy"


def synthetic_trial(seed: int, n: int, fz_base: float = 700.0, negative_zero_row: int | None = None):
    """Return (csv_text, expected CoPy doubles, expected min Fz double)."""
    rng = random.Random(seed)
    lines = [HEADER]
    cops: list[float] = []
    fz_min = float("inf")
    prev = None
    mx_state = rng.uniform(-60.0, 60.0)
    my_state = rng.uniform(-20.0, 20.0)
    for i in range(n):
        if prev is not None and rng.random() < 0.2:
            fz_t, mx_t, my_t, cx_t, cy_t = prev  # DAQ sample-and-hold repeat
        else:
            fz = fz_base + rng.uniform(-5.0, 5.0)
            mx_state += rng.uniform(-0.5, 0.5)
            my_state += rng.uniform(-0.3, 0.3)
            fz_t = f"{fz:.6f}"
            mx_t = f"{mx_state:.6f}"
            my_t = f"{my_state:.6f}"
            fzv, mxv, myv = float(fz_t), float(mx_t), float(my_t)
            cx_t = f"{-myv / fzv:.6f}"
            cy_t = f"{mxv / fzv:.6f}"
            if negative_zero_row is not None and i == negative_zero_row:
                mx_t = "-0.000000"
                cy_t = "-0.000000"
        prev = (fz_t, mx_t, my_t, cx_t, cy_t)
        lines.append(f"{i // 1000}.{i % 1000:03d}000,{fz_t},{mx_t},{my_t},{cx_t},{cy_t}")
        cops.append(float(cy_t))
        fz_min = min(fz_min, float(fz_t))
    return "\r\n".join(lines) + "\r\n", cops, fz_min
