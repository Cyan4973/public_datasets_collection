#!/usr/bin/env python3
"""Strict pure-stdlib reader for the Octave 'Octave-1-L' binary save format.

This is the format DCS run files (*.dcs.gz, after gunzip) are written in:

  magic          10 bytes  b"Octave-1-L" (little-endian; "Octave-1-B" is rejected)
  float format    1 byte   0 (IEEE little-endian) required
  then, repeated until EOF, one variable:
    int32  name length, name bytes
    int32  doc length,  doc bytes
    uint8  global flag
    uint8  type code
      1  scalar        uint8 precision code, one value
      2  matrix        int32 rows, int32 cols, uint8 precision, rows*cols values
                       (column-major)
      5  string        int32 length, bytes
      7  string array  int32 n, then n x (int32 length, bytes)
  precision codes: 0 uint8, 1 uint16, 2 uint32, 3 int8, 4 int16, 5 int32,
                   6 float32, 7 float64 (all little-endian)

Old Octave (2.x) also wrote matrices with a negative "rows" field meaning an
N-d header; that and every other type code (complex, ranges, cells, structs,
bools, ...) are rejected here rather than guessed. Values are returned as
Python lists (numbers) or raw bytes, plus the precision code so callers can
enforce the stored dtype.
"""
from __future__ import annotations

import struct

MAGIC = b"Octave-1-L"
PREC = {0: ("B", 1), 1: ("H", 2), 2: ("I", 4), 3: ("b", 1), 4: ("h", 2),
        5: ("i", 4), 6: ("f", 4), 7: ("d", 8)}


class OctaveFormatError(ValueError):
    pass


class _Reader:
    def __init__(self, buf: bytes) -> None:
        self.buf = buf
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.buf):
            raise OctaveFormatError(f"truncated at offset {self.pos} (need {n})")
        out = self.buf[self.pos:self.pos + n]
        self.pos += n
        return out

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def u8(self) -> int:
        return self.take(1)[0]


def parse(buf: bytes, want: set[str] | None = None) -> dict:
    """Parse a whole Octave-1-L buffer.

    Returns {name: (type_code, payload, extra)} where payload is
      scalar: (precision, value)
      matrix: (precision, rows, cols, values-as-tuple-or-bytes)
      string: bytes
      string array: list[bytes]
    If `want` is given, matrix payloads for names not in `want` are skipped
    (bytes are still bounds-checked) to save memory.
    """
    r = _Reader(buf)
    if r.take(10) != MAGIC:
        raise OctaveFormatError("bad magic (expected b'Octave-1-L')")
    if r.u8() != 0:
        raise OctaveFormatError("float format byte != 0 (not IEEE little-endian)")
    out: dict = {}
    while r.pos < len(buf):
        nlen = r.i32()
        if not (0 < nlen <= 256):
            raise OctaveFormatError(f"bad name length {nlen} at {r.pos - 4}")
        name = r.take(nlen).decode("ascii")
        dlen = r.i32()
        if not (0 <= dlen <= 1 << 20):
            raise OctaveFormatError(f"bad doc length {dlen} for {name}")
        r.take(dlen)
        glob = r.u8()
        if glob not in (0, 1):
            raise OctaveFormatError(f"bad global flag {glob} for {name}")
        typ = r.u8()
        if name in out:
            raise OctaveFormatError(f"duplicate variable {name}")
        if typ == 1:
            prec = r.u8()
            if prec not in PREC:
                raise OctaveFormatError(f"bad scalar precision {prec} for {name}")
            code, size = PREC[prec]
            out[name] = (1, (prec, struct.unpack("<" + code, r.take(size))[0]))
        elif typ == 2:
            rows = r.i32()
            cols = r.i32()
            if rows < 0 or cols < 0:
                raise OctaveFormatError(f"negative/N-d matrix header for {name}")
            prec = r.u8()
            if prec not in PREC:
                raise OctaveFormatError(f"bad matrix precision {prec} for {name}")
            code, size = PREC[prec]
            n = rows * cols
            raw = r.take(n * size)
            if want is not None and name not in want:
                vals = None
            else:
                vals = struct.unpack(f"<{n}{code}", raw)
            out[name] = (2, (prec, rows, cols, vals))
        elif typ == 5:
            ln = r.i32()
            out[name] = (5, r.take(ln))
        elif typ == 7:
            n = r.i32()
            if not (0 <= n <= 1 << 16):
                raise OctaveFormatError(f"bad string-array count {n} for {name}")
            items = []
            for _ in range(n):
                ln = r.i32()
                items.append(r.take(ln))
            out[name] = (7, items)
        else:
            raise OctaveFormatError(f"unsupported type code {typ} for {name}")
    return out


def text(entry) -> str:
    """Decode a string / string-array entry to one str (rows joined by \\n)."""
    typ, payload = entry[0], entry[1]
    if typ == 5:
        return payload.decode("latin-1")
    if typ == 7:
        return "\n".join(x.decode("latin-1") for x in payload)
    raise OctaveFormatError("not a string entry")


def scalar(entry) -> float:
    typ, payload = entry[0], entry[1]
    if typ == 1:
        return payload[1]
    if typ == 2 and payload[1] * payload[2] == 1 and payload[3] is not None:
        return payload[3][0]
    raise OctaveFormatError("not a scalar entry")


# ----------------------------------------------------------------- writer
# Used only by the synthetic self-test (selftest_octave.py).
def write(variables: list[tuple]) -> bytes:
    """variables: list of (name, kind, value[, extra]) with kind in
    'scalar'(prec,value) | 'matrix'(prec,rows,cols,values) | 'string'(bytes)
    | 'strarr'(list[bytes])."""
    out = bytearray(MAGIC + b"\x00")
    for name, kind, val in variables:
        nb = name.encode("ascii")
        out += struct.pack("<i", len(nb)) + nb + struct.pack("<i", 0) + b"\x00"
        if kind == "scalar":
            prec, v = val
            out += b"\x01" + bytes([prec]) + struct.pack("<" + PREC[prec][0], v)
        elif kind == "matrix":
            prec, rows, cols, vals = val
            out += b"\x02" + struct.pack("<ii", rows, cols) + bytes([prec])
            out += struct.pack(f"<{rows * cols}{PREC[prec][0]}", *vals)
        elif kind == "string":
            out += b"\x05" + struct.pack("<i", len(val)) + val
        elif kind == "strarr":
            out += b"\x07" + struct.pack("<i", len(val))
            for s in val:
                out += struct.pack("<i", len(s)) + s
        else:
            raise ValueError(kind)
    return bytes(out)
