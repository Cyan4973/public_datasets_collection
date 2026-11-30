"""Synthetic EDA_<id>.csv inputs for the build and verify parser self-tests.

The good input mimics the release layout: an LF-terminated header
'datetime, eda', CRLF-terminated 'YYYY-MM-DD HH:MM:SS.fff,value' rows at 4 Hz,
values printed as Python float reprs (including 0.0, binary-artefact tails
such as 0.026905000000000002 and an exponent form), a midnight rollover, a
forward gap, a backward jump, a row without fractional seconds, an LF-only
row and a padded field. The bad inputs must all be rejected.
"""
from __future__ import annotations

import struct

HEADER = b"datetime, eda\n"

# (timestamp text, value text, line ending)
_GOOD_ROWS = [
    (b"2020-02-13 23:59:59.000", b"0.0", b"\r\n"),
    (b"2020-02-13 23:59:59.250", b"0.001281", b"\r\n"),
    (b"2020-02-13 23:59:59.500", b"0.026905000000000002", b"\r\n"),
    (b"2020-02-13 23:59:59.750", b"0.028186000000000003", b"\r\n"),
    (b"2020-02-14 00:00:00.000", b"11.576253999999999", b"\r\n"),
    (b"2020-02-14 00:00:00.250", b"24.564161", b"\r\n"),
    (b"2020-02-14 00:00:00.500", b"7.3751240000000005", b"\r\n"),
    # forward gap of 2 h (device off / charging)
    (b"2020-02-14 02:00:00.500", b"0.0", b"\r\n"),
    (b"2020-02-14 02:00:00.750", b"2.67e-05", b"\r\n"),
    (b"2020-02-14 02:00:01", b"0.358686", b"\r\n"),
    (b"2020-02-14 02:00:01.250", b" 0.358686 ", b"\r\n"),
    # backward jump of 30 s
    (b"2020-02-14 01:59:31.500", b"0.0", b"\n"),
    (b"2020-02-14 01:59:31.750", b"1.2298209999999998", b"\r\n"),
    (b"2020-02-14 01:59:32.000", b"-0.0", b"\r\n"),
]

GOOD_DISCONTINUITIES = [
    [7, "2020-02-14 00:00:00.500", "2020-02-14 02:00:00.500", 7_200_000_000],
    [11, "2020-02-14 02:00:01.250", "2020-02-14 01:59:31.500", -29_750_000],
]


def good(trailing_newline: bool = True) -> tuple[bytes, bytes, list]:
    """Return (file bytes, expected float32 little-endian payload, discontinuities)."""
    lines = []
    for ts, value, ending in _GOOD_ROWS:
        lines.append(ts + b"," + value + ending)
    data = HEADER + b"".join(lines)
    if not trailing_newline:
        data = data[: -len(_GOOD_ROWS[-1][2])]
    payload = b"".join(struct.pack("<f", float(value)) for _, value, _ in _GOOD_ROWS)
    return data, payload, GOOD_DISCONTINUITIES


def _row(ts: bytes = b"2020-02-13 15:28:50.000", value: bytes = b"0.5") -> bytes:
    return ts + b"," + value + b"\r\n"


def bad() -> list[tuple[str, bytes]]:
    base = HEADER + _row(value=b"0.1") + _row(b"2020-02-13 15:28:50.250", b"0.2")
    return [
        ("header without space", b"datetime,eda\n" + _row()),
        ("header missing", _row() + _row(b"2020-02-13 15:28:50.250")),
        ("header extra column", b"datetime, eda, temp\n" + _row()),
        ("header only", HEADER),
        ("empty file", b""),
        ("extra column", base + b"2020-02-13 15:28:50.500,0.3,0.4\r\n"),
        ("single column", base + b"2020-02-13 15:28:50.500\r\n"),
        ("empty value", base + _row(b"2020-02-13 15:28:50.500", b"")),
        ("nan value", base + _row(b"2020-02-13 15:28:50.500", b"nan")),
        ("inf value", base + _row(b"2020-02-13 15:28:50.500", b"inf")),
        ("text value", base + _row(b"2020-02-13 15:28:50.500", b"abc")),
        ("quoted value", base + _row(b"2020-02-13 15:28:50.500", b'"0.3"')),
        ("underscore value", base + _row(b"2020-02-13 15:28:50.500", b"1_000")),
        ("plus-signed value", base + _row(b"2020-02-13 15:28:50.500", b"+0.3")),
        ("overflowing value", base + _row(b"2020-02-13 15:28:50.500", b"1e999")),
        ("float32-overflowing value", base + _row(b"2020-02-13 15:28:50.500", b"1e39")),
        ("month 13", base + _row(b"2020-13-13 15:28:50.500")),
        ("february 30", base + _row(b"2020-02-30 15:28:50.500")),
        ("hour 24", base + _row(b"2020-02-13 24:28:50.500")),
        ("ISO T separator", base + _row(b"2020-02-13T15:28:50.500")),
        ("seven fractional digits", base + _row(b"2020-02-13 15:28:50.5000000")),
        ("empty timestamp", base + _row(b"")),
        ("blank line", base + b"\r\n" + _row(b"2020-02-13 15:28:50.500")),
        ("bare carriage return", base + b"2020-02-13 15:28:50.500,0.3\r2020-02-13 15:28:50.750,0.4\r\n"),
        ("double carriage return", base + b"2020-02-13 15:28:50.500,0.3\r\r\n"),
        ("non-ascii", base + _row(b"2020-02-13 15:28:50.500", b"0.3\xc2\xb5")),
    ]
