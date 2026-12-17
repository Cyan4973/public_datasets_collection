#!/usr/bin/env python3
"""Synthetic self-test for octave_bin.parse and the independent verifier
decoder (verify_dcs.decode_histodata): builds Octave-1-L buffers covering
scalar, matrix (every precision code), string and string-array types, checks
round-trips, column-major handling, and rejection of malformed input."""
from __future__ import annotations

import gzip
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import octave_bin as ob  # noqa: E402
import verify_dcs as vd  # noqa: E402


def expect_fail(fn, *a):
    try:
        fn(*a)
    except (ob.OctaveFormatError, vd.VerifyError, ValueError):
        return
    raise AssertionError("expected failure")


def main() -> None:
    rows, cols = 4, 3
    hist = [float((c * 7 + r * 3) % 11) for c in range(cols) for r in range(rows)]  # column-major
    variables = [
        ("command", "string", b"DCS core program"),
        ("comments", "string", b"thymine 4.8A T=300K"),
        ("duration", "scalar", (7, 1802.0)),
        ("ncycles", "scalar", (5, 3)),
        ("highsource", "strarr", [b"abc", b"", b"de"]),
    ]
    for prec in range(8):
        n = 6
        if prec in (3, 4, 5):
            vals = [-3, -1, 0, 1, 2, 3]
        elif prec in (6, 7):
            vals = [0.5, -1.25, 2.0, 3.0, 4.75, 1e3]
        else:
            vals = [0, 1, 2, 3, 200, 255]
        variables.append((f"m{prec}", "matrix", (prec, 2, 3, vals)))
    variables.append(("histodata", "matrix", (7, rows, cols, hist)))
    buf = ob.write(variables)
    d = ob.parse(buf)
    assert ob.text(d["command"]) == "DCS core program"
    assert ob.text(d["comments"]).startswith("thymine")
    assert ob.scalar(d["duration"]) == 1802.0 and ob.scalar(d["ncycles"]) == 3
    assert d["highsource"][1] == [b"abc", b"", b"de"]
    assert ob.text(d["highsource"]) == "abc\n\nde"
    for prec in range(8):
        p, r, c, v = d[f"m{prec}"][1]
        assert (p, r, c) == (prec, 2, 3) and len(v) == 6, prec
    p, r, c, v = d["histodata"][1]
    assert (p, r, c) == (7, rows, cols) and list(v) == hist
    # element (row=1, col=2) is at index 2*rows+1 in column-major order
    assert v[2 * rows + 1] == float((2 * 7 + 1 * 3) % 11)
    # want= skips other matrices but still bounds-checks
    d2 = ob.parse(buf, want={"histodata"})
    assert d2["m7"][1][3] is None and list(d2["histodata"][1][3]) == hist
    # independent verifier decoder agrees (expects exact shape)
    meta, vals = vd.decode_histodata(gzip.compress(buf), rows, cols)
    assert vals == [int(x) for x in hist] and meta["comments"].startswith("thymine")
    expect_fail(vd.decode_histodata, gzip.compress(buf), 1024, 913)  # wrong shape
    # malformed inputs
    expect_fail(ob.parse, b"Octave-1-B\x00")
    expect_fail(ob.parse, buf[:-3])  # truncated histodata
    expect_fail(ob.parse, b"Octave-1-L\x01")
    bad_type = bytearray(ob.write([("x", "scalar", (7, 1.0))]))
    bad_type[11 + 4 + 1 + 4 + 1] = 9  # type code byte -> 9
    expect_fail(ob.parse, bytes(bad_type))
    nd = bytearray(ob.write([("x", "matrix", (7, 1, 1, [1.0]))]))
    struct.pack_into("<i", nd, 11 + 4 + 1 + 4 + 1 + 1, -2)  # N-d header
    expect_fail(ob.parse, bytes(nd))
    # non-integral / negative / overflow histodata detected by verifier
    for bad in (0.5, -1.0, 65536.0):
        h2 = list(hist)
        h2[5] = bad
        b2 = ob.write([("comments", "string", b"x"), ("histodata", "matrix", (7, rows, cols, h2))])
        expect_fail(vd.decode_histodata, gzip.compress(b2), rows, cols)
    # wrong precision code for histodata rejected by verifier
    b3 = ob.write([("comments", "string", b"x"), ("histodata", "matrix", (6, rows, cols, hist))])
    expect_fail(vd.decode_histodata, gzip.compress(b3), rows, cols)
    print("selftest_octave ok")


if __name__ == "__main__":
    main()
