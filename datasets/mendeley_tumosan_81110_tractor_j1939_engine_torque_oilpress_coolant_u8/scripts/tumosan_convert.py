"""Converter A (build): decoded J1939 TSV values -> raw J1939 u8 codes.

Inverts the published DBC linear scaling exactly:
  SPN 513 ActualEngine_PercTorque: physical = code * 1 - 125  -> code = v + 125
  SPN 100 EngOilPress:             physical = code * 4 + 0    -> code = v / 4
Any value that is not exactly on the lattice or outside the DBC range is fatal.
"""
from decimal import Decimal, InvalidOperation


class ConvertError(Exception):
    pass


def _dec(s):
    if not s or s.strip() != s:
        raise ConvertError("blank or padded value %r" % s)
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ConvertError("not a decimal: %r" % s)
    if not v.is_finite():
        raise ConvertError("non-finite value %r" % s)
    return v


def torque_code(s):
    v = _dec(s)
    if v != v.to_integral_value():
        raise ConvertError("torque not an integer percent: %r" % s)
    i = int(v)
    if not -125 <= i <= 125:
        raise ConvertError("torque outside DBC range -125..125: %r" % s)
    return i + 125


def oil_code(s):
    v = _dec(s)
    if v != v.to_integral_value():
        raise ConvertError("oil pressure not an integer kPa: %r" % s)
    i = int(v)
    if i % 4 or not 0 <= i <= 1000:
        raise ConvertError("oil pressure not a multiple of 4 kPa in 0..1000: %r" % s)
    return i // 4


CONVERTERS = {"ActualEngine_PercTorque": torque_code, "EngOilPress": oil_code}


def parse_table(text, header, expected_rows, keypad):
    """Return {column: bytearray of codes} for the converted columns.

    Requires the exact header, 18 fields per row, time_ms == 100 * row index
    (no gaps, no duplicates), the pinned README row count, and a constant
    KeypadButton equal to the expected implement code.
    """
    lines = text.split("\n")
    if lines[-1] != "":
        raise ConvertError("file does not end with a newline")
    lines.pop()
    if lines[0].rstrip("\r").split("\t") != header:
        raise ConvertError("unexpected header")
    idx = {c: header.index(c) for c in CONVERTERS}
    k_kp = header.index("KeypadButton")
    out = {c: bytearray() for c in CONVERTERS}
    n = 0
    for line in lines[1:]:
        f = line.rstrip("\r").split("\t")
        if len(f) != len(header):
            raise ConvertError("row %d has %d fields" % (n, len(f)))
        if f[0] != str(100 * n):
            raise ConvertError("row %d time_ms %r breaks the 100 ms grid" % (n, f[0]))
        if f[k_kp] != keypad:
            raise ConvertError("row %d KeypadButton %r != %r" % (n, f[k_kp], keypad))
        for c, conv in CONVERTERS.items():
            out[c].append(conv(f[idx[c]]))
        n += 1
    if n != expected_rows:
        raise ConvertError("row count %d != README %d" % (n, expected_rows))
    return out
