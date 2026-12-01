#!/usr/bin/env python3
"""Statistics over raw little-endian binary16 flow samples [H, W, 2].

Everything is computed from the stored 16-bit words (per-component word
histograms), so min/max are exactly the stored float16 values.  NaN and Inf
words are counted, never decoded into the range.  ``word_stats`` decodes the
distinct words with ``struct``'s ``'e'`` codec; ``half_bits_to_float`` is an
independent bit-level decoder that verify.py uses instead (cross-checked
against ``'e'`` over all 65,536 words in selftest.py).
"""
from __future__ import annotations

import array
import collections
import struct
import sys


def half_bits_to_float(word: int) -> float:
    sign = -1.0 if word & 0x8000 else 1.0
    exp = (word >> 10) & 0x1F
    mant = word & 0x03FF
    if exp == 0x1F:
        return float("nan") if mant else sign * float("inf")
    if exp == 0:
        return sign * mant * 2.0 ** -24
    return sign * (1024 + mant) * 2.0 ** (exp - 25)


def _decode_struct(word: int) -> float:
    return struct.unpack("<e", struct.pack("<H", word))[0]


def is_nan_word(w: int) -> bool:
    return (w & 0x7C00) == 0x7C00 and (w & 0x03FF) != 0


def is_inf_word(w: int) -> bool:
    return (w & 0x7FFF) == 0x7C00


def word_hist(raw: bytes) -> tuple[collections.Counter, collections.Counter]:
    words = array.array("H")
    words.frombytes(raw)
    if sys.byteorder != "little":
        words.byteswap()
    return collections.Counter(words[0::2]), collections.Counter(words[1::2])


def _component(hist: collections.Counter, decode) -> dict:
    finite = [(decode(w), w) for w in hist if not (w & 0x7C00) == 0x7C00]
    return {
        "nan": sum(c for w, c in hist.items() if is_nan_word(w)),
        "inf": sum(c for w, c in hist.items() if is_inf_word(w)),
        "min": min(finite)[0] if finite else None,
        "max": max(finite)[0] if finite else None,
    }


def word_stats(raw: bytes, decode=_decode_struct) -> dict:
    if len(raw) % 4:
        raise ValueError("flow sample length is not a multiple of 4 bytes (u, v binary16 pairs)")
    hu, hv = word_hist(raw)
    total = collections.Counter(hu)
    total.update(hv)
    cu, cv = _component(hu, decode), _component(hv, decode)
    ct = _component(total, decode)
    n = len(raw) // 2
    top_word, top_count = total.most_common(1)[0]
    finite_count = n - ct["nan"] - ct["inf"]
    return {
        "nan_value_count": ct["nan"],
        "inf_value_count": ct["inf"],
        "finite_value_count": finite_count,
        "zero_value_count": total.get(0x0000, 0) + total.get(0x8000, 0),
        "min": ct["min"],
        "max": ct["max"],
        "u_min": cu["min"],
        "u_max": cu["max"],
        "v_min": cv["min"],
        "v_max": cv["max"],
        "u_nan_count": cu["nan"],
        "v_nan_count": cv["nan"],
        "distinct_word_count": len(total),
        "top_word": f"{top_word:04x}",
        "top_word_fraction": round(top_count / n, 6),
    }
