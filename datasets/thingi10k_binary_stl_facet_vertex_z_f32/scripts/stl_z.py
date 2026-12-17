#!/usr/bin/env python3
"""Binary STL facet-vertex Z extraction (pure stdlib).

Binary STL: 80-byte header, uint32 LE facet count n, then n 50-byte records
'<12fH' = normal(3f), v1(3f), v2(3f), v3(3f), attribute(H). The vertex Z
floats are record float indices 5, 8, 11, i.e. byte offsets 20, 32, 44.

extract_z() copies those 4-byte little-endian IEEE-754 binary32 words verbatim
(no float conversion) in facet order: v1.z, v2.z, v3.z, next facet ...
"""
import itertools
import struct
from array import array

Z_RECORD = struct.Struct("<20x4s8x4s8x4s2x")
assert Z_RECORD.size == 50


class StlError(ValueError):
    pass


def facet_count(data):
    if len(data) < 84:
        raise StlError("shorter than 84-byte binary STL header")
    n = struct.unpack_from("<I", data, 80)[0]
    if 84 + 50 * n != len(data):
        raise StlError(f"size {len(data)} != 84 + 50*{n} (not a binary STL)")
    return n


def extract_z(data):
    """Return (n_facets, raw little-endian f32 bytes of 3*n vertex Z values)."""
    n = facet_count(data)
    body = memoryview(data)[84:]
    raw = b"".join(itertools.chain.from_iterable(Z_RECORD.iter_unpack(body)))
    assert len(raw) == 12 * n
    return n, raw


def finite_stats(raw):
    """Return (nonfinite_count, distinct_count, min, max, top_value_share) of f32 LE bytes."""
    words = array("I")
    words.frombytes(raw)
    if words.itemsize != 4:
        raise RuntimeError("array('I') is not 32-bit")
    if struct.pack("=I", 1) != struct.pack("<I", 1):
        words.byteswap()
    nonfinite = sum(1 for w in words if (w & 0x7F800000) == 0x7F800000)
    vals = array("f")
    vals.frombytes(raw)
    if struct.pack("=I", 1) != struct.pack("<I", 1):
        vals.byteswap()
    counts = {}
    for w in words:
        counts[w] = counts.get(w, 0) + 1
    top = max(counts.values()) / len(words) if words else 1.0
    if nonfinite:
        return nonfinite, len(counts), None, None, top
    return 0, len(counts), min(vals), max(vals), top


def _self_test():
    import math
    import random
    rng = random.Random(7)
    facets = []
    for _ in range(257):
        f = [rng.uniform(-1, 1) for _ in range(3)] + [rng.uniform(-500, 500) for _ in range(9)]
        facets.append((f, rng.randrange(65536)))
    facets[3][0][5] = -0.0
    data = bytearray(b"solid fake header that starts with solid".ljust(80, b" "))
    data += struct.pack("<I", len(facets))
    for f, a in facets:
        data += struct.pack("<12fH", *f, a)
    data = bytes(data)
    n, raw = extract_z(data)
    assert n == len(facets)
    want = b"".join(struct.pack("<f", f[i]) for f, _ in facets for i in (5, 8, 11))
    assert raw == want, "z bytes mismatch"
    assert raw[12 * 3:12 * 3 + 4] == struct.pack("<f", -0.0)
    nf, distinct, lo, hi, top = finite_stats(raw)
    assert nf == 0 and distinct == 3 * n and lo == min(struct.unpack(f"<{3*n}f", raw))
    bad = bytearray(data)
    struct.pack_into("<f", bad, 84 + 50 * 10 + 32, math.inf)
    assert finite_stats(extract_z(bytes(bad))[1])[0] == 1
    struct.pack_into("<f", bad, 84 + 50 * 11 + 44, math.nan)
    assert finite_stats(extract_z(bytes(bad))[1])[0] == 2
    for broken in (data[:-1], data + b"\0", b"solid x\n facet normal 0 0 1\n" * 10):
        try:
            extract_z(broken)
        except StlError:
            pass
        else:
            raise AssertionError("malformed STL accepted")
    print("stl_z self-test ok")


if __name__ == "__main__":
    _self_test()
