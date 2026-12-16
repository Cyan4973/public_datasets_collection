#!/usr/bin/env python3
"""Synthetic self-test of the pure-stdlib MessagePack/BinaryCIF decoder.

An independent minimal MessagePack *encoder* below builds documents covering
every type family the decoder supports, plus a synthetic VolumeServer-shaped
BinaryCIF document, and checks exact round-trips and rejection paths.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bcif_volume as bv  # noqa: E402


def pack(o) -> bytes:
    if o is None:
        return b"\xc0"
    if o is True:
        return b"\xc3"
    if o is False:
        return b"\xc2"
    if isinstance(o, int):
        if 0 <= o <= 0x7F:
            return bytes([o])
        if -32 <= o < 0:
            return struct.pack("b", o)
        if 0 <= o <= 0xFF:
            return b"\xcc" + struct.pack(">B", o)
        if 0 <= o <= 0xFFFF:
            return b"\xcd" + struct.pack(">H", o)
        if 0 <= o <= 0xFFFFFFFF:
            return b"\xce" + struct.pack(">I", o)
        if o >= 0:
            return b"\xcf" + struct.pack(">Q", o)
        if o >= -0x80:
            return b"\xd0" + struct.pack(">b", o)
        if o >= -0x8000:
            return b"\xd1" + struct.pack(">h", o)
        if o >= -0x80000000:
            return b"\xd2" + struct.pack(">i", o)
        return b"\xd3" + struct.pack(">q", o)
    if isinstance(o, float):
        return b"\xcb" + struct.pack(">d", o)
    if isinstance(o, str):
        b = o.encode()
        n = len(b)
        if n < 32:
            return bytes([0xA0 | n]) + b
        if n <= 0xFF:
            return b"\xd9" + bytes([n]) + b
        if n <= 0xFFFF:
            return b"\xda" + struct.pack(">H", n) + b
        return b"\xdb" + struct.pack(">I", n) + b
    if isinstance(o, (bytes, bytearray)):
        n = len(o)
        if n <= 0xFF:
            return b"\xc4" + bytes([n]) + bytes(o)
        if n <= 0xFFFF:
            return b"\xc5" + struct.pack(">H", n) + bytes(o)
        return b"\xc6" + struct.pack(">I", n) + bytes(o)
    if isinstance(o, list):
        n = len(o)
        head = bytes([0x90 | n]) if n < 16 else (b"\xdc" + struct.pack(">H", n) if n <= 0xFFFF else b"\xdd" + struct.pack(">I", n))
        return head + b"".join(pack(x) for x in o)
    if isinstance(o, dict):
        n = len(o)
        head = bytes([0x80 | n]) if n < 16 else (b"\xde" + struct.pack(">H", n) if n <= 0xFFFF else b"\xdf" + struct.pack(">I", n))
        return head + b"".join(pack(k) + pack(v) for k, v in o.items())
    raise TypeError(type(o))


def col_scalar(name, value):
    if isinstance(value, str):
        # StringArray with one string, offsets/indices as ByteArray int32
        return {"name": name, "mask": None, "data": {
            "data": struct.pack("<i", 0),
            "encoding": [{"kind": "StringArray", "dataEncoding": [{"kind": "ByteArray", "type": 3}],
                          "stringData": value,
                          "offsetEncoding": [{"kind": "ByteArray", "type": 3}],
                          "offsets": struct.pack("<ii", 0, len(value))}]}}
    if isinstance(value, int):
        return {"name": name, "mask": None, "data": {"data": struct.pack("<i", value),
                                                     "encoding": [{"kind": "ByteArray", "type": 3}]}}
    return {"name": name, "mask": None, "data": {"data": struct.pack("<d", value),
                                                 "encoding": [{"kind": "ByteArray", "type": 33}]}}


def main() -> int:
    rnd = random.Random(7)
    # 1. scalar/container round trips across every width boundary
    samples = [0, 1, 127, 128, 255, 256, 65535, 65536, 2**32 - 1, 2**32, 2**63,
               -1, -32, -33, -128, -129, -32768, -32769, -2**31, -2**31 - 1, -2**62,
               0.0, -1.5, 3.141592653589793, 1e-300, "", "a" * 31, "b" * 32, "c" * 300, "d" * 70000,
               b"", b"\x00" * 255, b"\x01" * 256, bytes(range(256)) * 300, None, True, False,
               list(range(15)), list(range(16)), list(range(70000)),
               {str(i): i for i in range(15)}, {str(i): i for i in range(16)}]
    for s in samples:
        got = bv.unpackb(pack(s))
        assert got == s, (repr(s)[:60], repr(got)[:60])
    # float32
    assert bv.unpackb(b"\xca" + struct.pack(">f", 0.5)) == 0.5
    # truncation and trailing bytes are rejected
    for bad in (pack("hello")[:-1], pack([1, 2, 3]) + b"\x00", b"\xc1"):
        try:
            bv.unpackb(bad)
        except bv.MsgpackError:
            pass
        else:
            raise AssertionError("bad msgpack accepted")

    # 2. BinaryCIF encodings
    def roundtrip(enc_data, want):
        got = bv.decode_column_data(bv.unpackb(pack(enc_data)))
        assert got == want, (got[:10], want[:10])
    roundtrip({"data": struct.pack("<3i", 5, -2, 7), "encoding": [{"kind": "Delta", "origin": 10, "srcType": 3},
                                                                  {"kind": "ByteArray", "type": 3}]}, [15, 13, 20])
    roundtrip({"data": struct.pack("<4i", 9, 3, 4, 2), "encoding": [{"kind": "RunLength", "srcType": 3, "srcSize": 5},
                                                                    {"kind": "ByteArray", "type": 3}]}, [9, 9, 9, 4, 4])
    roundtrip({"data": struct.pack("<3b", 127, 5, -3), "encoding": [
        {"kind": "IntegerPacking", "byteCount": 1, "isUnsigned": False, "srcSize": 2},
        {"kind": "ByteArray", "type": 1}]}, [132, -3])

    # 3. synthetic VolumeServer cell document
    n = [5, 4, 3]
    nv = n[0] * n[1] * n[2]
    codes = bytes([0, 254] + [rnd.randrange(255) for _ in range(nv - 2)])
    info_cols = [col_scalar("name", "2Fo-Fc"), col_scalar("sample_rate", 1)] + \
        [col_scalar(f"sample_count[{i}]", n[i]) for i in range(3)] + [col_scalar("min_source", -1.25)]
    vol_col = {"name": "values", "mask": None, "data": {"data": codes, "encoding": [
        {"kind": "IntervalQuantization", "min": -1.25, "max": 3.5, "numSteps": 255, "srcType": 32},
        {"kind": "ByteArray", "type": 4}]}}
    doc = {"version": "0.3.0", "encoder": "VolumeServer 0.9.8", "dataBlocks": [
        {"header": "2FO-FC", "categories": [
            {"name": "_volume_data_3d_info", "rowCount": 1, "columns": info_cols},
            {"name": "_volume_data_3d", "rowCount": nv, "columns": [vol_col]}]}]}
    bl = bv.blocks(bv.unpackb(pack(doc)))
    info = bv.volume_info(bl["2FO-FC"]["_volume_data_3d_info"])
    assert info["name"] == "2Fo-Fc" and info["sample_rate"] == 1 and info["min_source"] == -1.25
    assert [info[f"sample_count[{i}]"] for i in range(3)] == n
    got, iq = bv.quantized_volume_codes(bl["2FO-FC"]["_volume_data_3d"])
    assert got == codes and iq == {"min": -1.25, "max": 3.5, "numSteps": 255, "srcType": 32}
    deq = bv.decode_column_data(bv.unpackb(pack(vol_col["data"])))
    assert abs(deq[1] - 3.5) < 1e-12 and deq[0] == -1.25
    # wrong ByteArray type must be rejected
    vol_col["data"]["encoding"][1]["type"] = 5
    bad = bv.blocks(bv.unpackb(pack(doc)))
    try:
        bv.quantized_volume_codes(bad["2FO-FC"]["_volume_data_3d"])
    except ValueError:
        pass
    else:
        raise AssertionError("non-uint8 ByteArray accepted")
    print("selftest_bcif ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
