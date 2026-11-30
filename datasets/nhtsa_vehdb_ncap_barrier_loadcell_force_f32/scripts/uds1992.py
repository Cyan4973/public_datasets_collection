#!/usr/bin/env python3
"""Minimal pure-stdlib reader for NHTSA UDS-1992 curve files.

Layout established empirically on NHTSA vehicle-database UDS zips and checked
value-for-value against the same test's ISO-MME ASCII channel export:

* the file is a sequence of 512-byte records; every record starts with a
  12-byte ASCII tag ("UDS-1992    ", "CURVE HDR   ", "Y DATA      ");
* record 0 is the file header: bytes 26..29 name the number format
  ("SUN " = big-endian IEEE, "IEEE" = little-endian IEEE), bytes 49..52 hold
  the NHTSA test number as int32;
* record 1 is the curve header (offsets below are relative to its start);
* records 2.. are "Y DATA" records, each carrying 125 float32 values
  (500 bytes) after the tag. The curve holds last-first+1 values; unused
  slots of the final record are zero padding.
"""
from __future__ import annotations

from array import array
import struct
import sys

RECORD = 512
TAG = 12
PER_RECORD = (RECORD - TAG) // 4  # 125

# curve-header field offsets (relative to the CURVE HDR record start)
F_CURVE_NO = (26, 30)
F_ATTACHMENT = (42, 72)
F_AXIS = (86, 88)
F_SENSOR = (88, 108)
F_UNITS = (108, 128)
F_XNAME = (128, 148)
F_XUNITS = (148, 168)
F_STATUS = (168, 188)
F_CURVE_TYPE = (188, 208)
F_COMMENT = (208, 278)
F_FIRST = 278
F_LAST = 282
F_INCR = 286
F_BARRIER_COMMENT = (372, 444)


class UdsError(ValueError):
    pass


def _text(rec: bytes, span: tuple[int, int]) -> str:
    return rec[span[0]:span[1]].decode("latin-1").strip(" \x00")


def parse(data: bytes, decode_values: bool = True) -> dict:
    if len(data) < 3 * RECORD or len(data) % RECORD:
        raise UdsError(f"size {len(data)} is not a multiple of {RECORD} with >=3 records")
    nrec = len(data) // RECORD
    if data[0:TAG] != b"UDS-1992    ":
        raise UdsError("record 0 is not a UDS-1992 file header")
    if data[RECORD:RECORD + TAG] != b"CURVE HDR   ":
        raise UdsError("record 1 is not a CURVE HDR")
    fmt_word = data[26:30].decode("latin-1")
    if fmt_word == "SUN ":
        bo = ">"
    elif fmt_word == "IEEE":
        bo = "<"
    else:
        raise UdsError(f"unknown number format {fmt_word!r}")
    test_no = struct.unpack(bo + "i", data[49:53])[0]
    h = data[RECORD:2 * RECORD]
    first, last = struct.unpack(bo + "ii", h[F_FIRST:F_FIRST + 8])
    incr_bits = h[F_INCR:F_INCR + 4] if bo == ">" else h[F_INCR:F_INCR + 4][::-1]
    incr = struct.unpack(">f", incr_bits)[0]
    out = {
        "number_format": fmt_word.strip(),
        "byte_order": "big" if bo == ">" else "little",
        "test_no": test_no,
        "curve_no": struct.unpack(bo + "i", h[F_CURVE_NO[0]:F_CURVE_NO[1]])[0],
        "attachment": _text(h, F_ATTACHMENT),
        "axis": _text(h, F_AXIS),
        "sensor": _text(h, F_SENSOR),
        "units": _text(h, F_UNITS),
        "x_name": _text(h, F_XNAME),
        "x_units": _text(h, F_XUNITS),
        "status": _text(h, F_STATUS),
        "curve_type": _text(h, F_CURVE_TYPE),
        "comment": _text(h, F_COMMENT),
        "barrier_comment": _text(h, F_BARRIER_COMMENT),
        "first": first,
        "last": last,
        "incr_bits": incr_bits.hex(),
        "incr": incr,
        "records": nrec,
    }
    n = last - first + 1
    if n <= 0:
        raise UdsError(f"non-positive point count {n}")
    need = -(-n // PER_RECORD)
    # Some little-endian ("IEEE") exports append one extra, entirely empty
    # Y DATA record when the point count is an exact multiple of 125; the
    # zero-padding check below covers its payload.
    if nrec - 2 not in (need, need + 1) or (nrec - 2 == need + 1 and n % PER_RECORD):
        raise UdsError(f"{nrec - 2} Y DATA records for {n} points (need {need})")
    out["value_count"] = n
    if not decode_values:
        return out
    payload = bytearray()
    for r in range(2, nrec):
        rec = data[r * RECORD:(r + 1) * RECORD]
        if rec[:TAG] != b"Y DATA      ":
            raise UdsError(f"record {r} tag {rec[:TAG]!r} is not Y DATA")
        payload += rec[TAG:]
    slack = payload[4 * n:]
    if any(slack):
        raise UdsError("non-zero padding after the declared last point")
    vals = array("f")
    vals.frombytes(bytes(payload[:4 * n]))
    if (bo == ">") == (sys.byteorder == "little"):
        vals.byteswap()
    out["values"] = vals  # native-order array('f')
    return out


def selftest() -> None:
    """Round-trip a synthetic big-endian and little-endian UDS curve."""
    import math
    for bo, word, n, first in ((">", b"SUN ", 3300, -300), ("<", b"IEEE", 3500, -500),
                               (">", b"SUN ", 3500, -500), ("<", b"IEEE", 3300, -300)):
        vals = [math.sin(i / 7.0) * 1000.0 + (i % 13) for i in range(n)]
        hdr = bytearray(b" " * RECORD)
        hdr[0:TAG] = b"UDS-1992    "
        hdr[26:30] = word
        hdr[49:53] = struct.pack(bo + "i", 12345)
        ch = bytearray(b" " * RECORD)
        ch[0:TAG] = b"CURVE HDR   "
        ch[26:30] = struct.pack(bo + "i", 7)
        ch[42:72] = b"LOAD CELL ROW 3 COLUMN 14".ljust(30)
        ch[86:88] = b"XG"
        ch[88:108] = b"FORCE".ljust(20)
        ch[108:128] = b"NEWTONS".ljust(20)
        ch[168:188] = b"AS MEASURED".ljust(20)
        ch[208:278] = b"BARRIER FX".ljust(70)
        ch[278:290] = struct.pack(bo + "iif", first, first + n - 1, 1e-4)
        ch[372:444] = b"ADVANCED RESEARCH LOAD CELL BARRIER".ljust(72)
        body = bytearray()
        packed = struct.pack(bo + "%df" % n, *vals)
        for k in range(0, len(packed), 4 * PER_RECORD):
            chunk = packed[k:k + 4 * PER_RECORD]
            body += b"Y DATA      " + chunk + b"\0" * (4 * PER_RECORD - len(chunk))
        blob = bytes(hdr + ch + body)
        p = parse(blob)
        assert p["test_no"] == 12345 and p["curve_no"] == 7, p
        assert p["attachment"] == "LOAD CELL ROW 3 COLUMN 14"
        assert (p["axis"], p["sensor"], p["units"]) == ("XG", "FORCE", "NEWTONS")
        assert p["comment"] == "BARRIER FX" and p["status"] == "AS MEASURED"
        assert p["barrier_comment"] == "ADVANCED RESEARCH LOAD CELL BARRIER"
        assert (p["first"], p["last"], p["incr_bits"]) == (first, 2999, "38d1b717")
        expect = array("f", vals)
        assert p["values"].tobytes() == expect.tobytes(), "value mismatch"
            # an appended empty Y DATA record (seen in IEEE exports, n % 125 == 0)
        # is accepted when entirely zero
        extra = blob + b"Y DATA      " + b"\0" * (RECORD - TAG)
        if n % PER_RECORD:
            try:
                parse(extra)
                raise AssertionError("surplus record accepted for n % 125 != 0")
            except UdsError:
                pass
        else:
            assert parse(extra)["values"].tobytes() == expect.tobytes()
        bad = bytearray(extra)
        bad[-5] = 7
        try:
            parse(bytes(bad))
            raise AssertionError("non-empty extra record not detected")
        except UdsError:
            pass
        # a corrupted padding byte and a wrong tag must both be rejected
        if n % PER_RECORD:
            bad = bytearray(blob)
            bad[-1] = 1
            try:
                parse(bytes(bad))
                raise AssertionError("padding corruption not detected")
            except UdsError:
                pass
        bad = bytearray(blob)
        bad[3 * RECORD:3 * RECORD + TAG] = b"X DATA      "
        try:
            parse(bytes(bad))
            raise AssertionError("tag corruption not detected")
        except UdsError:
            pass
    print("uds1992 selftest ok")


if __name__ == "__main__":
    selftest()
