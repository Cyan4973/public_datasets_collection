#!/usr/bin/env python3
"""Bit-level IEEE 754 binary16 decoding, independent of struct's 'e' format."""
from __future__ import annotations

import math

F16_EXP_ALL_ONES = 0x7C00  # first non-finite pattern among non-negative words


def half_bits_to_float(word: int) -> float:
    sign = -1.0 if word & 0x8000 else 1.0
    exponent = (word >> 10) & 0x1F
    mantissa = word & 0x3FF
    if exponent == 0:
        return sign * math.ldexp(mantissa, -24)
    if exponent == 31:
        return sign * math.inf if mantissa == 0 else math.nan
    return sign * math.ldexp(1024 + mantissa, exponent - 25)


def float_to_half_bits_exact(value: float) -> int:
    """Pattern of a non-negative float exactly representable in binary16."""
    for word in range(F16_EXP_ALL_ONES):
        if half_bits_to_float(word) == value:
            return word
    raise ValueError(f"{value} is not an exact non-negative binary16 value")
