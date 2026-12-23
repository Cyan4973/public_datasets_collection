"""Strict parser for one 'Rate Gyroscopes.txt' member (build path).

Format (README.pdf): CRLF lines, 5 tab-separated LabVIEW %.16E fields:
time (s), X / Y / Z angular velocity (rad/s), temperature (C).
Returns the column-2 (Y angular velocity) doubles exactly as float() parses
the stored decimal text; nothing is rounded, re-quantized or filled.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gyro_common as gc  # noqa: E402


class FormatError(ValueError):
    pass


def parse_gyro_y(text):
    if not text.endswith(b"\r\n"):
        raise FormatError("member does not end with CRLF")
    lines = text[:-2].split(b"\r\n")
    out = []
    prev_t = -math.inf
    full = gc.FULL_PRECISION_RE.match
    step = gc.STEP
    tol = gc.LATTICE_REL_TOL
    for i, line in enumerate(lines):
        f = line.split(b"\t")
        if len(f) != gc.N_COLUMNS:
            raise FormatError("line %d has %d fields" % (i + 1, len(f)))
        try:
            vals = [float(x) for x in f]
        except ValueError:
            raise FormatError("line %d has a non-numeric field" % (i + 1))
        for x in vals:
            if not math.isfinite(x):
                raise FormatError("line %d has a non-finite field" % (i + 1))
        t = vals[gc.TIME_COL]
        if not t > prev_t:
            raise FormatError("line %d time not increasing" % (i + 1))
        prev_t = t
        tok = f[gc.GYRO_COL]
        if not full(tok):
            raise FormatError("line %d gyro token %r is not %%.16E full precision" % (i + 1, tok))
        v = vals[gc.GYRO_COL]
        k = v / step
        if abs(k - round(k)) > tol * max(1.0, abs(k)):
            raise FormatError("line %d gyro value %r is off the 0.005 deg/s lattice" % (i + 1, tok))
        out.append(v)
    return out
