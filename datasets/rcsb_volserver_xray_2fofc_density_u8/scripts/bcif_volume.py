#!/usr/bin/env python3
"""Pure-stdlib MessagePack + BinaryCIF decoder for Mol* VolumeServer responses.

Only the subset needed for VolumeServer `cell` responses is implemented:
MessagePack maps/arrays/str/bin/int/float/bool/nil, and BinaryCIF column
decoding for the encodings the server emits (ByteArray, IntegerPacking,
FixedPoint, IntervalQuantization, RunLength, Delta, StringArray).

For volume values we deliberately do NOT dequantize: `quantized_volume_codes`
returns the raw ByteArray(type=4, uint8) bytes that sit under the
IntervalQuantization encoding, i.e. the server's stored 8-bit codes.
"""
from __future__ import annotations

import struct
from typing import Any


class MsgpackError(ValueError):
    pass


def unpackb(buf: bytes) -> Any:
    mv = memoryview(buf)
    obj, pos = _unpack(mv, 0)
    if pos != len(mv):
        raise MsgpackError(f"trailing bytes after msgpack object: {len(mv) - pos}")
    return obj


def _need(mv: memoryview, pos: int, n: int) -> None:
    if pos + n > len(mv):
        raise MsgpackError(f"truncated msgpack at offset {pos} (need {n})")


def _unpack(mv: memoryview, pos: int) -> tuple[Any, int]:
    _need(mv, pos, 1)
    b = mv[pos]
    pos += 1
    if b <= 0x7F:
        return b, pos
    if 0x80 <= b <= 0x8F:
        return _map(mv, pos, b & 0x0F)
    if 0x90 <= b <= 0x9F:
        return _arr(mv, pos, b & 0x0F)
    if 0xA0 <= b <= 0xBF:
        return _str(mv, pos, b & 0x1F)
    if b >= 0xE0:
        return b - 0x100, pos
    if b == 0xC0:
        return None, pos
    if b == 0xC2:
        return False, pos
    if b == 0xC3:
        return True, pos
    if b in (0xC4, 0xC5, 0xC6):
        w = {0xC4: 1, 0xC5: 2, 0xC6: 4}[b]
        n, pos = _uint(mv, pos, w)
        _need(mv, pos, n)
        return bytes(mv[pos:pos + n]), pos + n
    if b == 0xCA:
        _need(mv, pos, 4)
        return struct.unpack_from(">f", mv, pos)[0], pos + 4
    if b == 0xCB:
        _need(mv, pos, 8)
        return struct.unpack_from(">d", mv, pos)[0], pos + 8
    if b in (0xCC, 0xCD, 0xCE, 0xCF):
        w = {0xCC: 1, 0xCD: 2, 0xCE: 4, 0xCF: 8}[b]
        return _uint(mv, pos, w)
    if b in (0xD0, 0xD1, 0xD2, 0xD3):
        w = {0xD0: 1, 0xD1: 2, 0xD2: 4, 0xD3: 8}[b]
        _need(mv, pos, w)
        return int.from_bytes(mv[pos:pos + w], "big", signed=True), pos + w
    if b in (0xD9, 0xDA, 0xDB):
        w = {0xD9: 1, 0xDA: 2, 0xDB: 4}[b]
        n, pos = _uint(mv, pos, w)
        return _str(mv, pos, n)
    if b in (0xDC, 0xDD):
        n, pos = _uint(mv, pos, 2 if b == 0xDC else 4)
        return _arr(mv, pos, n)
    if b in (0xDE, 0xDF):
        n, pos = _uint(mv, pos, 2 if b == 0xDE else 4)
        return _map(mv, pos, n)
    raise MsgpackError(f"unsupported msgpack type byte 0x{b:02x} at offset {pos - 1}")


def _uint(mv: memoryview, pos: int, w: int) -> tuple[int, int]:
    _need(mv, pos, w)
    return int.from_bytes(mv[pos:pos + w], "big"), pos + w


def _str(mv: memoryview, pos: int, n: int) -> tuple[str, int]:
    _need(mv, pos, n)
    return bytes(mv[pos:pos + n]).decode("utf-8"), pos + n


def _arr(mv: memoryview, pos: int, n: int) -> tuple[list, int]:
    out = []
    for _ in range(n):
        v, pos = _unpack(mv, pos)
        out.append(v)
    return out, pos


def _map(mv: memoryview, pos: int, n: int) -> tuple[dict, int]:
    out = {}
    for _ in range(n):
        k, pos = _unpack(mv, pos)
        v, pos = _unpack(mv, pos)
        if isinstance(k, (list, dict)):
            raise MsgpackError("unhashable msgpack map key")
        out[k] = v
    return out, pos


# ---------------------------------------------------------------- BinaryCIF
_BYTEARRAY_FMT = {1: "b", 2: "h", 3: "i", 4: "B", 5: "H", 6: "I", 32: "f", 33: "d"}


def _bytearray(data: bytes, typ: int) -> list:
    fmt = _BYTEARRAY_FMT.get(typ)
    if fmt is None:
        raise ValueError(f"unsupported ByteArray type {typ}")
    size = struct.calcsize(fmt)
    if len(data) % size:
        raise ValueError("ByteArray length not a multiple of element size")
    return list(struct.unpack("<" + fmt * (len(data) // size), data))


def decode_column_data(enc_data: dict) -> list:
    """Fully decode a BinaryCIF EncodedData object to a Python list."""
    data: Any = enc_data["data"]
    for enc in reversed(enc_data["encoding"]):
        kind = enc["kind"]
        if kind == "ByteArray":
            data = _bytearray(data, enc["type"])
        elif kind == "FixedPoint":
            f = float(enc["factor"])
            data = [v / f for v in data]
        elif kind == "IntervalQuantization":
            lo, hi, steps = float(enc["min"]), float(enc["max"]), int(enc["numSteps"])
            d = (hi - lo) / (steps - 1)
            data = [lo + d * v for v in data]
        elif kind == "RunLength":
            out = []
            for i in range(0, len(data), 2):
                out.extend([data[i]] * data[i + 1])
            if len(out) != enc["srcSize"]:
                raise ValueError("RunLength size mismatch")
            data = out
        elif kind == "Delta":
            out = []
            acc = enc["origin"]
            for v in data:
                acc += v
                out.append(acc)
            data = out
        elif kind == "IntegerPacking":
            bs = enc["byteCount"]
            unsigned = enc["isUnsigned"]
            upper = (1 << (8 * bs - 1)) - 1 if not unsigned else (1 << (8 * bs)) - 1
            lower = -(1 << (8 * bs - 1)) if not unsigned else 0
            out = []
            acc = 0
            for v in data:
                if v == upper or (not unsigned and v == lower):
                    acc += v
                    continue
                out.append(acc + v)
                acc = 0
            if len(out) != enc["srcSize"]:
                raise ValueError("IntegerPacking size mismatch")
            data = out
        elif kind == "StringArray":
            offsets = decode_column_data({"data": enc["offsets"], "encoding": enc["offsetEncoding"]})
            indices = decode_column_data({"data": data, "encoding": enc["dataEncoding"]})
            s = enc["stringData"]
            strings = [s[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]
            data = [strings[i] if i >= 0 else None for i in indices]
        else:
            raise ValueError(f"unsupported BinaryCIF encoding {kind}")
    return data


def blocks(doc: dict) -> dict:
    """Map data-block header -> {category_name -> {column_name -> column}}."""
    out = {}
    for blk in doc["dataBlocks"]:
        cats = {}
        for cat in blk["categories"]:
            cats[cat["name"]] = {"rowCount": cat["rowCount"], "columns": {c["name"]: c for c in cat["columns"]}}
        out[blk["header"]] = cats
    return out


def category_row(cat: dict) -> dict:
    """Decode a single-row category into {column: value}."""
    row = {}
    for name, col in cat["columns"].items():
        vals = decode_column_data(col["data"])
        row[name] = vals[0] if len(vals) == 1 else vals
    return row


def volume_info(cat: dict) -> dict:
    """Decode _volume_data_3d_info (one row) to a dict, folding indexed columns."""
    raw = category_row(cat)
    if cat["rowCount"] != 1:
        raise ValueError("_volume_data_3d_info must have exactly one row")
    return raw


def quantized_volume_codes(cat: dict) -> tuple[bytes, dict]:
    """Return (uint8 code bytes, IntervalQuantization params) of _volume_data_3d.values.

    Requires the encoding chain to be exactly
    [IntervalQuantization(numSteps=255, srcType=32), ByteArray(type=4)].
    """
    col = cat["columns"]["values"]
    if col.get("mask") is not None:
        raise ValueError("volume values column carries a mask")
    enc = col["data"]["encoding"]
    if len(enc) != 2 or enc[0]["kind"] != "IntervalQuantization" or enc[1]["kind"] != "ByteArray":
        raise ValueError(f"unexpected volume encoding chain {[e['kind'] for e in enc]}")
    iq, ba = enc
    if ba["type"] != 4:
        raise ValueError(f"ByteArray type {ba['type']} is not uint8 (4)")
    if int(iq["numSteps"]) != 255:
        raise ValueError(f"IntervalQuantization numSteps {iq['numSteps']} != 255")
    data = col["data"]["data"]
    if not isinstance(data, bytes):
        raise ValueError("volume data payload is not msgpack bin")
    if len(data) != cat["rowCount"]:
        raise ValueError(f"volume byte count {len(data)} != rowCount {cat['rowCount']}")
    return data, {"min": float(iq["min"]), "max": float(iq["max"]), "numSteps": int(iq["numSteps"]),
                  "srcType": iq.get("srcType")}
