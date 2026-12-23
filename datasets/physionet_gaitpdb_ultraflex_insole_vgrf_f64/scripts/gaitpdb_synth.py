"""Synthetic gaitpdb-style walk text for the download-check, build and verify
self-tests.

Writes rows the way the release files look: 19 tab-separated decimal tokens
(time with 4 decimals; VGRF tokens with 0, 1 or 2 decimals and trailing zeros
stripped, e.g. "0", "33", "99.5", "5.06"), CRLF line ends. Column 18 is the
exact sum of columns 2-9 and column 19 the sum of columns 10-17, computed in
integer centinewtons so the fixture is exact. Also returns the expected
column-2 and column-18 doubles, derived from the integer centinewton values
with correctly rounded int/int division (independent of float(str)).
"""
from __future__ import annotations

import random


def fmt_cents(c: int) -> str:
    sign = "-" if c < 0 else ""
    a = abs(c)
    whole, frac = divmod(a, 100)
    if frac == 0:
        return f"{sign}{whole}"
    s = f"{frac:02d}".rstrip("0")
    return f"{sign}{whole}.{s}"


def synthetic_walk(seed: int = 100, n: int = 1500) -> tuple[str, list[float], list[float]]:
    rng = random.Random(seed)
    lines, l1, lt = [], [], []
    edge = [0, 1, 10, 99, 100, 101, 506, 924, 1617, 1859, 45364, 120868]
    for i in range(n):
        phase = i % 110
        stance = phase < 65
        left = []
        for k in range(8):
            if stance:
                c = rng.choice(edge) if rng.random() < 0.2 else rng.randint(0, 40000)
            else:
                c = 0 if rng.random() < 0.9 else rng.randint(0, 500)
            left.append(c)
        right = [0 if stance else rng.randint(0, 30000) for _ in range(8)]
        t = f"{i * 0.01 + (0.0001 if i % 37 == 5 else 0):.4f}"
        row = [t] + [fmt_cents(c) for c in left] + [fmt_cents(c) for c in right]
        row += [fmt_cents(sum(left)), fmt_cents(sum(right))]
        lines.append("\t".join(row))
        l1.append(left[0] / 100)
        lt.append(sum(left) / 100)
    return "\r\n".join(lines) + "\r\n", l1, lt
