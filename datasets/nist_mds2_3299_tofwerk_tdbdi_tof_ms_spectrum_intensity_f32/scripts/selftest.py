#!/usr/bin/env python3
"""Synthetic self-test of the additions tofh5.py makes on top of isis_h5.py.

  1. userblock handling: a synthetic HDF5 file (from the repository's
     isis_sans2d synth_h5 writer) is prefixed with a 512-byte Tofwerk-style
     userblock, base address 512 and absolute eof, exactly like TofDaq; TofH5
     must read the same dataset bytes as H5File reads from the bare file.
  2. version-1 attribute messages: float64, signed int32 and string values.
  3. spectrum statistics: exact LSB lattice accepted, a 2-ulp perturbation and
     negative values are flagged, zero counting and stored-f32 min/max.
  4. zip member inflation: size and CRC-32 are enforced.
Runs from build.sh before any real data is touched.
"""
from __future__ import annotations

import struct
import sys
import tempfile
import zlib
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tofh5  # noqa: E402
from tofh5 import H5File, TofH5  # noqa: E402

sys.path.insert(0, str(tofh5._ISIS))
import synth_h5  # noqa: E402


def test_userblock() -> None:
    bare = synth_h5.make_run([3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5], [4, 7], 5, 1, 6, list(range(30)))
    ref = H5File(bare).read_raw("/raw_data_1/detector_1/counts")[1]
    ub = bytearray(b"=" * 60 + b"\r\nTofwerk AG (http://www.tofwerk.com) HDF5 data file\r\n")
    ub += b"\0" * (tofh5.USERBLOCK - len(ub))
    body = bytearray(bare)
    struct.pack_into("<Q", body, 24, tofh5.USERBLOCK)
    struct.pack_into("<Q", body, 40, len(body) + tofh5.USERBLOCK)
    wrapped = bytes(ub) + bytes(body)
    got = TofH5(wrapped).read_raw("/raw_data_1/detector_1/counts")[1]
    assert got == ref, "userblock-wrapped read differs"
    bad = bytearray(wrapped)
    struct.pack_into("<Q", bad, tofh5.USERBLOCK + 40, len(body))  # relative eof: must be rejected
    try:
        TofH5(bytes(bad))
    except tofh5.H5Error:
        pass
    else:
        raise AssertionError("relative eof accepted")


def _attr_msg(name: str, dt: bytes, value: bytes) -> bytes:
    nb = name.encode() + b"\0"
    ds = struct.pack("<BBBB4x", 1, 0, 0, 0)  # scalar dataspace v1
    pad = lambda b: b + b"\0" * ((-len(b)) % 8)  # noqa: E731
    return struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(ds)) + pad(nb) + pad(dt) + pad(ds) + value


class _Stub:
    def __init__(self, msgs):
        self._m = msgs

    def messages(self, addr):
        return self._m


def test_attrs() -> None:
    f64 = struct.pack("<BBBBI", 0x11, 0x20, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
    i32 = struct.pack("<BBBBI", 0x10, 0x08, 0, 0, 4) + struct.pack("<HH", 0, 32)
    s16 = struct.pack("<BBBBI", 0x13, 0x00, 0, 0, 16)
    msgs = [
        (0x0C, _attr_msg("FullScale", f64, struct.pack("<d", 1.899999976158142))),
        (0x0C, _attr_msg("Threshold", i32, struct.pack("<i", -99))),
        (0x0C, _attr_msg("IonMode", s16, b"negative".ljust(16, b"\0"))),
        (0x01, b"ignored"),
    ]
    a = tofh5.attrs(_Stub(msgs), 0)
    assert a == {"FullScale": 1.899999976158142, "Threshold": -99, "IonMode": "negative"}, a


def test_stats() -> None:
    lsb = tofh5.lsb_mv(1.899999976158142, 2.75)
    assert abs(lsb - 0.0421697437890) < 1e-12
    vals = array("f", [0.0]) * tofh5.NBINS
    ks = [25, 26, 31, 99, 1000, 30346, 165362]
    for i, k in enumerate(ks * 10):
        vals[1000 + 7 * i] = k * lsb
    st = tofh5.spectrum_stats(vals.tobytes(), lsb)
    assert st["nonzero_count"] == 70 and st["distinct_nonzero"] == 7, st
    assert st["lattice_worst_ulp"] == 0 and st["k_min"] == 25 and st["k_max"] == 165362, st
    assert st["min"] == 0.0 and st["max"] == array("f", [165362 * lsb])[0]
    assert tofh5.lattice_ok(st) and not tofh5.eligible(st)
    off = array("f", vals)
    u = struct.unpack("<i", struct.pack("<f", off[1000]))[0] + 2
    off[1000] = struct.unpack("<f", struct.pack("<i", u))[0]
    assert tofh5.spectrum_stats(off.tobytes(), lsb)["lattice_worst_ulp"] == 2
    neg = array("f", vals)
    neg[1000] = -neg[1000]
    assert not tofh5.lattice_ok(tofh5.spectrum_stats(neg.tobytes(), lsb))
    dense = array("f", [25 * lsb]) * tofh5.NBINS
    assert not tofh5.lattice_ok(tofh5.spectrum_stats(dense.tobytes(), lsb))


def test_inflate() -> None:
    payload = bytes(range(256)) * 4000
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    raw = co.compress(payload) + co.flush()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "m.deflate"
        p.write_bytes(raw)
        assert tofh5.inflate_member(p, len(payload), zlib.crc32(payload)) == payload
        for size, crc in ((len(payload) - 1, zlib.crc32(payload)), (len(payload), zlib.crc32(payload) ^ 1)):
            try:
                tofh5.inflate_member(p, size, crc)
            except ValueError:
                continue
            raise AssertionError("bad size/CRC accepted")


if __name__ == "__main__":
    test_userblock()
    test_attrs()
    test_stats()
    test_inflate()
    print("selftest ok")
