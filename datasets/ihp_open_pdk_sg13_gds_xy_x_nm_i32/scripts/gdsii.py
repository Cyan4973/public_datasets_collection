#!/usr/bin/env python3
"""Minimal pure-stdlib GDSII stream reader used by the IHP SG13G2 X recipe.

Only the structure needed for this recipe is decoded:

* every record header ``>HBB`` (total length incl. header, record type, data type)
* HEADER / BGNLIB / LIBNAME / UNITS (IBM System/360 8-byte reals) / ENDLIB
* element openers (BOUNDARY, PATH, SREF, AREF, TEXT, NODE, BOX) for statistics
* XY records (record type 0x10, data type 3 = signed 4-byte big-endian ints)

The emitted X stream is ``v[0::2]`` of every XY record in stream order. No
other int32 payload (WIDTH, BGNEXTN, ENDEXTN, COLROW, ...) is ever read as a
coordinate.
"""
from __future__ import annotations

import struct
from array import array
import sys

REC_HEADER = 0x00
REC_BGNLIB = 0x01
REC_LIBNAME = 0x02
REC_UNITS = 0x03
REC_ENDLIB = 0x04
REC_BGNSTR = 0x05
REC_ENDSTR = 0x07
REC_XY = 0x10
REC_ENDEL = 0x11

DT_NONE = 0
DT_INT4 = 3
DT_REAL8 = 5

ELEMENT_NAMES = {
    0x08: "BOUNDARY",
    0x09: "PATH",
    0x0A: "SREF",
    0x0B: "AREF",
    0x0C: "TEXT",
    0x15: "NODE",
    0x2D: "BOX",
}


class GdsError(ValueError):
    pass


def ibm_real8(b: bytes) -> float:
    """Decode one IBM System/360 excess-64 base-16 8-byte real."""
    if len(b) != 8:
        raise GdsError("REAL8 must be 8 bytes")
    sign = -1.0 if b[0] & 0x80 else 1.0
    exponent = (b[0] & 0x7F) - 64
    mantissa = int.from_bytes(b[1:8], "big")
    if mantissa == 0:
        return 0.0
    return sign * (mantissa / float(1 << 56)) * (16.0 ** exponent)


def encode_ibm_real8(x: float) -> bytes:
    """Encode a float as IBM 8-byte real (used only by the self-test)."""
    if x == 0:
        return b"\x00" * 8
    sign = 0x80 if x < 0 else 0
    x = abs(x)
    exponent = 0
    while x >= 1.0:
        x /= 16.0
        exponent += 1
    while x < 1.0 / 16.0:
        x *= 16.0
        exponent -= 1
    mantissa = int(round(x * (1 << 56)))
    if mantissa >= (1 << 56):
        mantissa >>= 4
        exponent += 1
    return bytes([sign | (exponent + 64)]) + mantissa.to_bytes(7, "big")


def parse_x(data: bytes) -> dict:
    """Walk one GDSII stream; return X values and structural statistics.

    Raises GdsError on any structural problem: truncated records, odd or
    too-short lengths, zero-length records before ENDLIB, XY records with the
    wrong data type or a length not a multiple of 8, missing UNITS/ENDLIB, or
    non-zero bytes after ENDLIB.
    """
    n = len(data)
    pos = 0
    xs = array("i")
    units = None
    libname = None
    saw_header = False
    endlib_at = None
    xy_records = 0
    xy_points = 0
    element_counts: dict[str, int] = {}
    xy_by_element: dict[str, int] = {}
    current_element = None
    structures = 0
    record_count = 0
    unpack_from = struct.unpack_from
    while pos < n:
        if pos + 4 > n:
            raise GdsError(f"truncated record header at {pos}")
        length, rtype, dtype = unpack_from(">HBB", data, pos)
        if length == 0:
            raise GdsError(f"zero-length record before ENDLIB at {pos}")
        if length < 4 or length & 1:
            raise GdsError(f"invalid record length {length} at {pos}")
        if pos + length > n:
            raise GdsError(f"record overruns file at {pos}")
        body_start = pos + 4
        body_len = length - 4
        record_count += 1
        if record_count == 1:
            if rtype != REC_HEADER:
                raise GdsError("first record is not HEADER")
            saw_header = True
        if rtype == REC_XY:
            if dtype != DT_INT4 or body_len % 8 != 0 or body_len == 0:
                raise GdsError(f"bad XY record dtype={dtype} len={length} at {pos}")
            if current_element is None:
                raise GdsError(f"XY record outside an element at {pos}")
            v = array("i", data[body_start:body_start + body_len])
            if sys.byteorder == "little":
                v.byteswap()
            pts = body_len // 8
            xs.extend(v[0::2])
            xy_records += 1
            xy_points += pts
            xy_by_element[current_element] = xy_by_element.get(current_element, 0) + pts
        elif rtype in ELEMENT_NAMES:
            current_element = ELEMENT_NAMES[rtype]
            element_counts[current_element] = element_counts.get(current_element, 0) + 1
        elif rtype == REC_ENDEL:
            current_element = None
        elif rtype == REC_UNITS:
            if dtype != DT_REAL8 or body_len != 16:
                raise GdsError("bad UNITS record")
            units = (ibm_real8(data[body_start:body_start + 8]),
                     ibm_real8(data[body_start + 8:body_start + 16]))
        elif rtype == REC_LIBNAME:
            libname = data[body_start:body_start + body_len].rstrip(b"\x00").decode("ascii", "replace")
        elif rtype == REC_BGNSTR:
            structures += 1
        elif rtype == REC_ENDLIB:
            endlib_at = pos
            pos += length
            break
        pos += length
    if not saw_header:
        raise GdsError("empty stream")
    if endlib_at is None:
        raise GdsError("missing ENDLIB")
    trailing = data[pos:]
    if trailing.strip(b"\x00"):
        raise GdsError(f"non-zero bytes after ENDLIB ({len(trailing)} trailing bytes)")
    if units is None:
        raise GdsError("missing UNITS")
    return {
        "x": xs,
        "units": units,
        "libname": libname,
        "structures": structures,
        "records": record_count,
        "xy_records": xy_records,
        "xy_points": xy_points,
        "element_counts": element_counts,
        "xy_points_by_element": xy_by_element,
        "trailing_zero_bytes": len(trailing),
    }


def units_ok(units) -> bool:
    user, meters = units
    return abs(user - 1e-3) <= 1e-12 and abs(meters - 1e-9) <= 1e-18


# ---------------------------------------------------------------- self-test

def _rec(rtype: int, dtype: int, body: bytes = b"") -> bytes:
    return struct.pack(">HBB", 4 + len(body), rtype, dtype) + body


def _synthetic_stream(pad_to: int | None = None) -> tuple[bytes, list[int]]:
    """Build a synthetic library exercising every element kind and the
    int32 non-coordinate records that must NOT be read as X."""
    ints = lambda *v: struct.pack(">%di" % len(v), *v)
    shorts = lambda *v: struct.pack(">%dh" % len(v), *v)
    out = bytearray()
    out += _rec(REC_HEADER, 2, shorts(600))
    out += _rec(REC_BGNLIB, 2, shorts(*([2026, 1, 1, 0, 0, 0] * 2)))
    out += _rec(REC_LIBNAME, 6, b"selftest")
    out += _rec(REC_UNITS, DT_REAL8, encode_ibm_real8(1e-3) + encode_ibm_real8(1e-9))
    out += _rec(REC_BGNSTR, 2, shorts(*([2026, 1, 1, 0, 0, 0] * 2)))
    out += _rec(0x06, 6, b"TOP\x00")
    expected: list[int] = []
    # BOUNDARY rectangle (5-point closed)
    out += _rec(0x08, DT_NONE) + _rec(0x0D, 2, shorts(8)) + _rec(0x0E, 2, shorts(0))
    pts = [(-240, 0), (-240, 3780), (1395, 3780), (1395, 0), (-240, 0)]
    out += _rec(REC_XY, DT_INT4, ints(*[c for p in pts for c in p]))
    expected += [p[0] for p in pts]
    out += _rec(REC_ENDEL, DT_NONE)
    # PATH with WIDTH and extensions (int32 values that are not coordinates)
    out += _rec(0x09, DT_NONE) + _rec(0x0D, 2, shorts(10)) + _rec(0x0E, 2, shorts(0))
    out += _rec(0x21, 2, shorts(4))  # PATHTYPE
    out += _rec(0x0F, DT_INT4, ints(777777))  # WIDTH
    out += _rec(0x30, DT_INT4, ints(888888))  # BGNEXTN
    out += _rec(0x31, DT_INT4, ints(999999))  # ENDEXTN
    pts = [(2147483000, -5), (-2147483000, 10)]
    out += _rec(REC_XY, DT_INT4, ints(*[c for p in pts for c in p]))
    expected += [p[0] for p in pts]
    out += _rec(REC_ENDEL, DT_NONE)
    # SREF
    out += _rec(0x0A, DT_NONE) + _rec(0x12, 6, b"SUB\x00")
    out += _rec(REC_XY, DT_INT4, ints(123455, 65))
    expected += [123455]
    out += _rec(REC_ENDEL, DT_NONE)
    # AREF: COLROW then 3 points
    out += _rec(0x0B, DT_NONE) + _rec(0x12, 6, b"SUB\x00") + _rec(0x13, 2, shorts(4, 2))
    pts = [(0, 0), (4800, 0), (0, 7560)]
    out += _rec(REC_XY, DT_INT4, ints(*[c for p in pts for c in p]))
    expected += [p[0] for p in pts]
    out += _rec(REC_ENDEL, DT_NONE)
    # TEXT
    out += _rec(0x0C, DT_NONE) + _rec(0x0D, 2, shorts(8)) + _rec(0x16, 2, shorts(25))
    out += _rec(REC_XY, DT_INT4, ints(-15, 20))
    out += _rec(0x19, 6, b"VDD\x00")
    expected += [-15]
    out += _rec(REC_ENDEL, DT_NONE)
    # BOX
    out += _rec(0x2D, DT_NONE) + _rec(0x0D, 2, shorts(1)) + _rec(0x2E, 2, shorts(0))
    pts = [(1, 1), (1, 2), (2, 2), (2, 1), (1, 1)]
    out += _rec(REC_XY, DT_INT4, ints(*[c for p in pts for c in p]))
    expected += [p[0] for p in pts]
    out += _rec(REC_ENDEL, DT_NONE)
    out += _rec(REC_ENDSTR, DT_NONE)
    out += _rec(REC_ENDLIB, DT_NONE)
    if pad_to:
        out += b"\x00" * ((-len(out)) % pad_to)
    return bytes(out), expected


def selftest() -> None:
    for val in (1e-3, 1e-9, 1.0, -2.5, 0.0, 123456.789):
        got = ibm_real8(encode_ibm_real8(val))
        assert abs(got - val) <= abs(val) * 1e-15, (val, got)
    # Known-good literal encodings (as written by KLayout/Calma for 1e-3 / 1e-9)
    assert abs(ibm_real8(bytes.fromhex("3e4189374bc6a7f0")) - 1e-3) < 1e-15
    assert abs(ibm_real8(bytes.fromhex("3944b82fa09b5a54")) - 1e-9) < 1e-21
    for pad in (None, 2048):
        stream, expected = _synthetic_stream(pad)
        r = parse_x(stream)
        assert list(r["x"]) == expected, (list(r["x"]), expected)
        assert units_ok(r["units"]), r["units"]
        assert r["libname"] == "selftest"
        assert r["xy_records"] == 6
        assert r["element_counts"] == {"BOUNDARY": 1, "PATH": 1, "SREF": 1, "AREF": 1, "TEXT": 1, "BOX": 1}
        assert 777777 not in r["x"] and 888888 not in r["x"] and 999999 not in r["x"]
    stream, _ = _synthetic_stream()
    for bad, why in (
        (stream[:-4], "missing ENDLIB"),
        (stream + b"\x01", "trailing garbage"),
        (stream[:-2], "truncated"),
    ):
        try:
            parse_x(bad)
        except GdsError:
            pass
        else:
            raise AssertionError(f"accepted invalid stream ({why})")
    # zero-length record before ENDLIB
    i = stream.index(bytes([0, 4, REC_ENDSTR, 0]))
    bad = stream[:i] + b"\x00\x00\x00\x00" + stream[i:]
    try:
        parse_x(bad)
    except GdsError:
        pass
    else:
        raise AssertionError("accepted zero-length record")
    print("gdsii selftest ok")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
    else:
        for p in sys.argv[1:]:
            with open(p, "rb") as fh:
                r = parse_x(fh.read())
            x = r["x"]
            off = sum(1 for v in x if v % 5)
            print(p, r["libname"], r["units"], len(x), min(x) if x else None,
                  max(x) if x else None, "offgrid", off, r["element_counts"],
                  r["xy_points_by_element"], "trail", r["trailing_zero_bytes"])
